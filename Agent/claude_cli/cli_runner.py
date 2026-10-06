"""A restricted, non-interactive process runner for the Claude Code CLI."""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


class CLITransportError(RuntimeError):
    """A CLI launch, timeout, exit-code or outer-JSON error."""


class CLICapabilityError(CLITransportError):
    """The local CLI lacks a capability the relay provider requires."""


@dataclass
class CLIInvocationResult:
    """A trimmed result from one Claude Code outer-JSON response."""

    structured: object
    usage: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)


class ClaudeCLIRunner:
    """Launch `claude -p`; it does not interpret business tools or the message protocol."""

    _REQUIRED_FLAGS = ("--json-schema", "--output-format", "--tools")

    def __init__(
        self,
        *,
        command: str = "claude",
        timeout: int = 180,
        max_concurrent: int = 2,
        retries: int = 2,
        retry_delay: float = 2.0,
        max_output_tokens: int = 16384,
        effort: str = "",
        bare: bool = False,
        limit_internal_turns: bool = True,
        safe_mode: bool = True,
        no_session_persistence: bool = True,
        skip_probe: bool = False,
    ):
        self.command = command or "claude"
        self.timeout = max(int(timeout), 1)
        self.retries = max(int(retries), 0)
        self.retry_delay = max(float(retry_delay), 0.0)
        self.max_output_tokens = max(int(max_output_tokens), 1)
        normalized_effort = (effort or "").strip().lower()
        if normalized_effort and normalized_effort not in {"low", "medium", "high", "xhigh", "max"}:
            raise ValueError(f"非法 Claude CLI effort: {effort!r}")
        self.effort = normalized_effort
        self.bare = bool(bare)
        self.limit_internal_turns = bool(limit_internal_turns)
        self.safe_mode = bool(safe_mode)
        self.no_session_persistence = bool(no_session_persistence)
        self.skip_probe = bool(skip_probe)
        self._semaphore = threading.BoundedSemaphore(max(int(max_concurrent), 1))
        self._probe_lock = threading.Lock()
        self._probed = False
        self._help = ""
        self._version = ""
        self._executable = ""
        self._supports_max_turns = False

    @property
    def attempts(self) -> int:
        return self.retries + 1

    @property
    def version(self) -> str:
        return self._version

    def _resolve_executable(self) -> str:
        if self._executable:
            return self._executable
        explicit = Path(self.command)
        if explicit.is_file():
            self._executable = str(explicit.resolve())
            return self._executable
        names = [self.command]
        if self.command.lower() == "claude":
            names = ["claude.cmd", "claude.exe", "claude"]
        for name in names:
            found = shutil.which(name)
            if found:
                self._executable = found
                return found
        raise CLICapabilityError(
            f"未找到 Claude CLI：{self.command!r}。请安装 Claude Code 或设置 CLAUDE_CLI_COMMAND"
        )

    def ensure_capabilities(self) -> None:
        """Probe the version and required flags once per runner."""
        if self._probed:
            return
        with self._probe_lock:
            if self._probed:
                return
            executable = self._resolve_executable()
            if self.skip_probe:
                self._probed = True
                return
            try:
                version = subprocess.run(
                    [executable, "--version"], capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=20,
                    env=self._clean_env(),
                )
                help_result = subprocess.run(
                    [executable, "--help"], capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=20,
                    env=self._clean_env(),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise CLICapabilityError(f"Claude CLI 能力探测失败：{exc}") from exc
            if version.returncode != 0 or help_result.returncode != 0:
                raise CLICapabilityError(
                    f"Claude CLI 能力探测失败：version={version.returncode}, help={help_result.returncode}"
                )
            self._version = (version.stdout or version.stderr or "").strip()
            self._help = help_result.stdout or ""
            missing = [flag for flag in self._REQUIRED_FLAGS if flag not in self._help]
            if missing:
                raise CLICapabilityError(
                    f"Claude CLI {self._version or '(unknown)'} 缺少必需参数：{', '.join(missing)}"
                )
            if self.safe_mode and "--safe-mode" not in self._help:
                raise CLICapabilityError("当前 Claude CLI 不支持 --safe-mode，拒绝以未隔离模式运行")
            if self.no_session_persistence and "--no-session-persistence" not in self._help:
                raise CLICapabilityError("当前 Claude CLI 不支持 --no-session-persistence")
            if self.effort and "--effort" not in self._help:
                raise CLICapabilityError("当前 Claude CLI 不支持 --effort，无法应用阶段推理强度")
            if self.bare and "--bare" not in self._help:
                raise CLICapabilityError("当前 Claude CLI 不支持 --bare")
            self._supports_max_turns = "--max-turns" in self._help
            if self.limit_internal_turns and not self._supports_max_turns:
                log.info("当前 Claude CLI %s 不支持 --max-turns，跳过内部轮数限制", self._version)
            self._probed = True

    def _clean_env(self) -> dict[str, str]:
        """Keep the CLI auth configuration; remove only the nested-run markers of the parent Claude session."""
        env = os.environ.copy()
        for key in (
            "CLAUDECODE", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID",
            "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PID",
        ):
            env.pop(key, None)
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("NO_COLOR", "1")
        # Claude Code may assign a default output budget above the limit of a
        # compatible endpoint for aliases such as Opus. The current CLI honors this
        # environment variable, so capping it explicitly keeps the request from being
        # rejected with a 400 before it reaches the model.
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(self.max_output_tokens)
        return env

    def _build_command(
        self,
        *,
        system_prompt: str,
        schema: str,
        model: str,
        allow_image_read: bool,
        input_format: str = "text",
    ) -> tuple[list[str], str]:
        executable = self._resolve_executable()
        stream_io = input_format == "stream-json"
        cmd = [
            executable, "-p",
            "--output-format", "stream-json" if stream_io else "json",
            "--json-schema", schema,
            "--tools", "Read" if allow_image_read else "",
        ]
        if stream_io:
            cmd += ["--input-format", "stream-json", "--verbose"]
        if allow_image_read:
            cmd += ["--allowedTools", "Read"]
        # Some Claude Code versions provide --max-turns; pass it only when the current
        # version advertises it, so an optimization never keeps the whole provider from
        # starting.
        if self.limit_internal_turns and (self._supports_max_turns or self.skip_probe):
            cmd += ["--max-turns", "2" if allow_image_read else "1"]
        if self.effort:
            cmd += ["--effort", self.effort]
        if self.bare:
            cmd.append("--bare")
        if self.safe_mode:
            cmd.append("--safe-mode")
        if self.no_session_persistence:
            cmd.append("--no-session-persistence")
        if model:
            cmd += ["--model", model]

        # A Windows command line has a total length limit. An ordinary stage prompt can
        # be passed as the real system prompt; an extremely long prompt is moved to
        # stdin, keeping a short system prompt that stresses its precedence.
        moved_system = ""
        if system_prompt:
            if len(system_prompt) <= 16000:
                cmd += ["--system-prompt", system_prompt]
            else:
                cmd += [
                    "--system-prompt",
                    "严格遵守用户输入中 <original_system_prompt> 的阶段指令和传话协议。",
                ]
                moved_system = system_prompt
        return cmd, moved_system

    @staticmethod
    def _terminate_process_tree(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, timeout=10,
                )
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill()
            except OSError:
                pass

    def invoke(
        self,
        *,
        prompt: str,
        system_prompt: str,
        schema: str,
        model: str = "",
        allow_image_read: bool = False,
        cwd: str | Path | None = None,
        stream_message: dict | None = None,
    ) -> CLIInvocationResult:
        """Run one side-effect-free CLI model request; retries are controlled by the provider on the same request."""
        self.ensure_capabilities()
        if allow_image_read and not self.skip_probe and "--allowedTools" not in self._help:
            raise CLICapabilityError("当前 Claude CLI 不支持 --allowedTools，无法安全开放只读图片")
        cmd, moved_system = self._build_command(
            system_prompt=system_prompt,
            schema=schema,
            model=model,
            allow_image_read=allow_image_read,
            input_format="stream-json" if stream_message is not None else "text",
        )
        actual_prompt = (
            json.dumps(stream_message, ensure_ascii=False, separators=(",", ":")) + "\n"
            if stream_message is not None else prompt
        )
        if moved_system:
            if stream_message is not None:
                raise CLITransportError("stream-json 多模态不支持超长 system prompt 回退")
            actual_prompt = (
                f"<original_system_prompt>{moved_system}</original_system_prompt>\n\n{prompt}"
            )

        with self._semaphore:
            if cwd is None:
                with tempfile.TemporaryDirectory(prefix="arkui-claude-relay-") as tmp:
                    return self._invoke_process(cmd, actual_prompt, Path(tmp))
            return self._invoke_process(cmd, actual_prompt, Path(cwd))

    def _invoke_process(
        self,
        cmd: list[str],
        prompt: str,
        cwd: Path,
    ) -> CLIInvocationResult:
        cwd.mkdir(parents=True, exist_ok=True)
        creationflags = 0
        start_new_session = os.name != "nt"
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(cwd),
                env=self._clean_env(),
                creationflags=creationflags,
                start_new_session=start_new_session,
            )
        except OSError as exc:
            raise CLITransportError(f"启动 Claude CLI 失败：{exc}") from exc
        try:
            stdout, stderr = proc.communicate(input=prompt, timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            self._terminate_process_tree(proc)
            try:
                proc.communicate(timeout=5)
            except subprocess.SubprocessError:
                pass
            raise CLITransportError(f"Claude CLI 单次请求超过 {self.timeout}s") from exc

        if proc.returncode != 0:
            detail = (stderr or stdout or "").strip().replace("\n", " ")[:1000]
            raise CLITransportError(f"Claude CLI 返回码 {proc.returncode}：{detail}")
        if not (stdout or "").strip():
            raise CLITransportError("Claude CLI 返回空 stdout")
        try:
            outer = json.loads(stdout)
        except json.JSONDecodeError as exc:
            # --input-format=stream-json also requires stream-json output. In that case
            # stdout is a JSONL event stream, and its final type=result event has the
            # same fields as a plain json output.
            events = []
            try:
                events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
            except json.JSONDecodeError as line_exc:
                raise CLITransportError(
                    f"Claude CLI 外层输出不是合法 JSON/JSONL：{line_exc}"
                ) from line_exc
            outer = next(
                (
                    event for event in reversed(events)
                    if isinstance(event, dict)
                    and (event.get("type") == "result" or "structured_output" in event)
                ),
                None,
            )
            if outer is None:
                raise CLITransportError("Claude CLI JSONL 输出缺少最终 result 事件") from exc
        if not isinstance(outer, dict):
            raise CLITransportError("Claude CLI 外层输出必须是 JSON object")
        if outer.get("is_error"):
            detail = str(outer.get("result") or outer.get("error") or "unknown error")[:1000]
            raise CLITransportError(f"Claude CLI 报告错误：{detail}")

        structured = outer.get("structured_output")
        if structured is None:
            structured = outer.get("result")
        metadata = {
            key: outer.get(key)
            for key in (
                "session_id", "model", "duration_ms", "duration_api_ms", "num_turns",
                "total_cost_usd", "subtype", "is_error", "modelUsage", "permission_denials",
            )
            if outer.get(key) is not None
        }
        metadata.update({
            "requested_max_output_tokens": self.max_output_tokens,
            "requested_effort": self.effort,
            "bare": self.bare,
            "internal_turn_limit_supported": self._supports_max_turns,
        })
        usage = outer.get("usage") if isinstance(outer.get("usage"), dict) else {}
        return CLIInvocationResult(structured=structured, usage=usage, metadata=metadata)
