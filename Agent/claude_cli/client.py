"""Unified LLM client: either an SDK provider or a Claude Code CLI relay provider.

By default the client talks to an Anthropic/OpenAI endpoint through the SDK; when
LLM_PROVIDER=claude_cli it relays only the normalized messages through
``claude -p`` while the business tools still run inside the Python process.

It keeps the same interface as the former Generator: ``async generate(system_prompt,
user_prompt) -> str``, so the higher-level stages only need a new constructor, not
a new call site.

Notes:
- SDK credentials come from the project-root .env or the environment; the CLI
  provider uses the Claude Code login state
- Model aliases (sonnet/opus/haiku) map to full model names via MODEL_SONNET etc.
- agent_name selects Agent/prompts/<name>.md, whose body becomes the system prompt
- SDK multimodal input is sent inline as base64; CLI multimodal input uses a
  restricted Read tool and cleans up temporary images
- Supports tool-use (kg_query), so the model can query the knowledge graph for
  exact API signatures
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from pathlib import Path

from Agent.claude_cli.providers import (
    AnthropicProvider,
    ClaudeCLIProvider,
    LLMProvider,
    OpenAIProvider,
    ProviderResponse,
    ResponsesProvider,
    get_text,
    get_tool_uses,
    text_block,
    tool_result_block,
)
from Agent.claude_cli.tool_executor import (
    DEFAULT_TOOLS,
    COMMON_TOOLS,
    LocalToolExecutor,
    ToolExecutor,
)

log = logging.getLogger(__name__)

# Project root: this file lives at Agent/claude_cli/client.py, so go up three levels
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_env() -> None:
    """Load the project-root .env into the environment (without overriding existing vars).

    Precedence: process environment > project-root .env. If python-dotenv is not
    installed this is silently skipped, and credentials must come from the
    environment.
    """
    try:
        from dotenv import load_dotenv
        load_dotenv(_PROJECT_ROOT / ".env", override=False)
    except ImportError:
        pass


_load_env()

# Model alias -> environment variable key (project-root .env or environment)
_MODEL_ALIAS_ENV_KEY = {
    "sonnet": "MODEL_SONNET",
    "opus": "MODEL_OPUS",
    "haiku": "MODEL_HAIKU",
    "fable": "MODEL_FABLE",
}

# ── Tool definitions ─────────────────────────────────────────────

# Tool definitions live in tool_executor.py
# DEFAULT_TOOLS (generation: kg_query) / COMMON_TOOLS (project repair: all tools)
_DEFAULT_TOOLS = list(DEFAULT_TOOLS)
_FIX_TOOLS = list(COMMON_TOOLS)


def _cfg(key: str, default: str = "") -> str:
    """Read a configuration value, preferring the process environment (the
    project-root .env is injected at module load).

    All credentials and model settings come from the environment and are never
    hard-coded. Configure them either in the project-root .env (recommended,
    gitignored) or as shell environment variables.
    """
    return os.environ.get(key, default)


def _cfg_int(key: str, default: int, *, minimum: int = 0) -> int:
    raw = (_cfg(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        log.warning("%s 非整数，回退默认值 %d: %r", key, default, raw)
        return default
    if value < minimum:
        log.warning("%s 小于允许值 %d，回退默认值 %d: %r", key, minimum, default, raw)
        return default
    return value


def _cfg_float(key: str, default: float, *, minimum: float = 0.0) -> float:
    raw = (_cfg(key) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        log.warning("%s 非数字，回退默认值 %.1f: %r", key, default, raw)
        return default
    if value < minimum:
        log.warning("%s 小于允许值 %.1f，回退默认值 %.1f: %r", key, minimum, default, raw)
        return default
    return value


def _cfg_bool(key: str, default: bool) -> bool:
    raw = (_cfg(key) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    log.warning("%s 非布尔值，回退默认值 %s: %r", key, default, raw)
    return default


def _claude_cli_model_alias(model: str) -> str:
    """Map a full backend model name back to the CLI alias Claude Code accepts.

    Claude Code's settings.json can map sonnet/opus/haiku/fable to custom backend
    models, but ``--model`` still only accepts those CLI aliases. The per-stage
    configuration stores the full backend model name, so the CLI provider boundary
    maps it back; SDK providers keep receiving the full name unchanged.
    """
    normalized = (model or "").split("[")[0].strip()
    if not normalized:
        return ""
    if normalized.lower() in _MODEL_ALIAS_ENV_KEY:
        return normalized.lower()
    for alias, env_key in _MODEL_ALIAS_ENV_KEY.items():
        configured = (_cfg(env_key) or "").split("[")[0].strip()
        if configured and configured.casefold() == normalized.casefold():
            return alias
    return normalized


def _build_default_provider(
    model: str,
    max_tokens: int,
    timeout: int,
    *,
    cli_effort: str = "",
) -> LLMProvider:
    """Build the default LLM provider.

    LLM_PROVIDER picks the protocol (project-root .env or environment):
        anthropic   - Anthropic Messages protocol (default)
        openai      - OpenAI-compatible endpoint
        responses   - OpenAI Responses API
        claude_cli  - Claude Code CLI relays messages, Python still runs tool-use
    All credentials come from the project-root .env or the environment and are
    never hard-coded.
    """
    provider_name = _cfg("LLM_PROVIDER", "anthropic").strip().lower()
    temp_raw = (_cfg("LLM_TEMPERATURE") or "").strip()
    temperature: float | None = None
    if temp_raw:
        try:
            temperature = float(temp_raw)
        except (TypeError, ValueError):
            log.warning("LLM_TEMPERATURE 非数值，忽略: %r", temp_raw)

    if provider_name == "claude_cli":
        cli_timeout = _cfg_int("CLAUDE_CLI_TIMEOUT", timeout, minimum=1)
        cli_model = _claude_cli_model_alias(_cfg("CLAUDE_CLI_MODEL") or model)
        global_cli_cap = _cfg_int("CLAUDE_CLI_MAX_OUTPUT_TOKENS", 16384, minimum=1)
        # Claude Code receives its output budget through an environment variable,
        # so the per-stage budget must be clamped against the global cap before it
        # reaches the child process.
        effective_cli_cap = min(max(int(max_tokens), 1), global_cli_cap)
        return ClaudeCLIProvider(
            model=cli_model,
            max_tokens=max_tokens,
            timeout=cli_timeout,
            temperature=temperature,
            command=_cfg("CLAUDE_CLI_COMMAND", "claude"),
            max_concurrent=_cfg_int("CLAUDE_CLI_MAX_CONCURRENT", 2, minimum=1),
            transport_retries=_cfg_int("CLAUDE_CLI_TRANSPORT_RETRIES", 2, minimum=0),
            retry_delay=_cfg_float("CLAUDE_CLI_RETRY_DELAY", 2.0, minimum=0.0),
            max_output_tokens=effective_cli_cap,
            effort=cli_effort,
            bare=_cfg_bool("CLAUDE_CLI_BARE", False),
            limit_internal_turns=_cfg_bool("CLAUDE_CLI_LIMIT_INTERNAL_TURNS", True),
            image_transport=_cfg("CLAUDE_CLI_IMAGE_TRANSPORT", "read"),
            safe_mode=_cfg_bool("CLAUDE_CLI_SAFE_MODE", True),
            no_session_persistence=_cfg_bool("CLAUDE_CLI_NO_SESSION_PERSISTENCE", True),
        )

    if provider_name in ("openai", "responses"):
        base_url = _cfg("OPENAI_BASE_URL")
        api_key = _cfg("OPENAI_API_KEY")
        if not base_url:
            raise RuntimeError(
                f"LLM_PROVIDER={provider_name} 但未设置 OPENAI_BASE_URL，"
                f"请在项目根 .env 或环境变量中配置"
            )
        provider_cls = ResponsesProvider if provider_name == "responses" else OpenAIProvider
        return provider_cls(
            model=model, max_tokens=max_tokens, timeout=timeout,
            base_url=base_url, api_key=api_key, temperature=temperature,
        )

    if provider_name != "anthropic":
        # Unknown value: warn and fall back to anthropic
        log.warning("未知 LLM_PROVIDER=%r，回退到 anthropic", provider_name)

    # Default anthropic: read from .env / environment
    base_url = _cfg("ANTHROPIC_BASE_URL")
    api_key = _cfg("ANTHROPIC_AUTH_TOKEN")
    if not api_key:
        raise RuntimeError(
            "未找到 ANTHROPIC_AUTH_TOKEN。请在项目根 .env 或环境变量中配置 "
            "ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN"
        )
    return AnthropicProvider(
        model=model, max_tokens=max_tokens, timeout=timeout,
        base_url=base_url, api_key=api_key, temperature=temperature,
    )


def _resolve_model(model_alias: str = "") -> str:
    """Resolve a model alias to a full model name.

    Precedence: alias mapping (MODEL_SONNET etc.), then the alias text itself.
    A trailing [1M] suffix is stripped (for example "DeepSeek-V4-Flash-0731[1M]"
    becomes "DeepSeek-V4-Flash-0731") because the API rejects it.
    An empty model_alias returns the LLM_MODEL global override, or an empty string
    when that is unset, leaving the provider to use the endpoint default model.
    Note: LLM_MODEL / AGENT_<STAGE>_MODEL overrides are handled in _stage_model;
    this function only resolves.
    """
    if not model_alias:
        # Empty alias: use the LLM_MODEL global override (else the endpoint default)
        return _cfg("LLM_MODEL").split("[")[0].strip()
    env_key = _MODEL_ALIAS_ENV_KEY.get(model_alias)
    if env_key:
        full = _cfg(env_key)
        if full:
            return full.split("[")[0].strip()
    return model_alias.split("[")[0].strip()  # The alias itself may also carry a suffix


def _stage_model(stage_env_key: str, default_alias: str) -> str:
    """Resolve the final model name for one stage.

    Precedence (project-root .env or environment):
        LLM_MODEL (global override), then AGENT_<STAGE>_MODEL (stage override),
        then default_alias.
    The return value is the final model name with the [1M] suffix stripped.
    """
    chosen = _cfg("LLM_MODEL") or _cfg(stage_env_key) or default_alias
    return _resolve_model(chosen)


def _stage_max_tokens(stage_env_key: str, default: int) -> int:
    """Read one stage's max_tokens (AGENT_<STAGE>_MAX_TOKENS).

    Reasoning models emit thinking before the answer, and max_tokens caps the
    total output (thinking, answer and tool calls). Thinking cannot be disabled
    through an API parameter, so the per-stage defaults leave room for it and the
    environment variable allows tuning per model or stage.
    """
    raw = _cfg(stage_env_key)
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return value
        except ValueError:
            pass
        log.warning("非法 %s=%r（须为正整数），回退默认 %d", stage_env_key, raw, default)
    return default


def _stage_cli_effort(stage_env_key: str, default: str) -> str:
    """Read the Claude CLI reasoning effort for a stage; SDK providers ignore it."""
    value = (_cfg(stage_env_key) or default or "").strip().lower()
    if value in {"low", "medium", "high", "xhigh", "max"}:
        return value
    log.warning("非法 %s=%r，回退默认 %s", stage_env_key, value, default)
    return default


def _load_agent_prompt(agent_name: str) -> str:
    """Read the body of Agent/prompts/<name>.md as the system prompt."""
    agent_path = _PROJECT_ROOT / "Agent" / "prompts" / f"{agent_name}.md"
    if not agent_path.is_file():
        log.warning("Agent 文件 %s 未找到，使用空 system prompt", agent_path)
        return ""
    content = agent_path.read_text(encoding="utf-8")
    # Strip the frontmatter (YAML between the --- markers)
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            return parts[2].strip()
    return content.strip()


# ── Tool execution ─────────────────────────────────────────────

# Tool definitions and execution logic live in tool_executor.py,
# managed by LocalToolExecutor / AgentToolExecutor.


def _short_exc(e: Exception, limit: int = 200) -> str:
    """Summarize an exception: report only a rate-limit type for 429, truncate otherwise.

    A full error dict would flood the log, and the 429 message contains the full
    api_key, so it must be filtered out.
    """
    msg = str(e)
    if not msg:
        return type(e).__name__
    low = msg.lower()
    if "429" in msg or "rate limit" in low or "max_parallel_requests" in low:
        return "Rate limit exceeded (429)"
    return f"{type(e).__name__}: {msg.replace(chr(10), ' ')[:limit]}"


def _whole_call_retry_allowed(e: Exception) -> bool:
    """Return whether a whole-call retry is allowed: CLI transport and protocol
    errors are already retried inside the provider for the current round, so tools
    must not be replayed from the first round."""
    try:
        from Agent.claude_cli.cli_runner import CLITransportError
        from Agent.claude_cli.relay_protocol import RelayProtocolError
        return not isinstance(e, (CLITransportError, RelayProtocolError))
    except ImportError:
        return True


class ClaudeCLI:
    """Unified LLM orchestrator backed by either an SDK or a Claude Code CLI relay.

    The interface is compatible with the former Generator.generate, so callers
    need no change. agent_name selects the agent in Agent/prompts/<name>.md. With
    use_tools=True the kg_query tool is injected so the model can query the
    knowledge graph on its own.
    """

    def __init__(
        self,
        max_turns: int = 1,
        allowed_tools: str = "",
        use_skills: bool = False,
        add_dir: str | Path | None = None,
        timeout: int = 300,
        max_retries: int = 2,
        retry_delay: float = 20.0,
        model: str = "",
        agent_name: str = "",
        max_tokens: int = 4096,
        use_tools: bool = False,
        tools: list | None = None,
        keep_tools: bool = False,
        provider: LLMProvider | None = None,
        tool_executor: ToolExecutor | None = None,
        cli_effort: str = "",
    ):
        # Kept for backwards compatibility (allowed_tools/use_skills are inert in SDK mode)
        self.max_turns = max_turns
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.max_tokens = max_tokens
        # Scope for the file read/write tools
        project_dir = str(add_dir) if add_dir else ""
        self.project_dir = project_dir
        # Tool executor: a caller-supplied executor or the default LocalToolExecutor
        self.tool_executor = tool_executor or LocalToolExecutor(project_dir=project_dir)
        # Tool list: an explicit list wins; otherwise use_tools=True selects the default kg_query
        if tools is not None:
            self.tools = list(tools)
        elif use_tools:
            self.tools = list(_DEFAULT_TOOLS)
        else:
            self.tools = None
        # keep_tools=True keeps tools every round (editing needs several); False drops them after the first
        self.keep_tools = keep_tools
        # Model alias (sonnet/opus/haiku) or a full name; empty means LLM_MODEL or the endpoint default
        self.model = _resolve_model(model)
        # The agent defined in Agent/prompts/<name>.md
        self.agent_name = agent_name
        # LLM provider: an explicit one, or the default Anthropic provider
        self.provider = provider or _build_default_provider(
            self.model, max_tokens, timeout, cli_effort=cli_effort,
        )

    # ── Public interface ──────────────────────────────────────

    async def generate(self, system_prompt: str, user_prompt: str, *, node_name: str = "") -> str:
        """Call the LLM asynchronously and return the text.

        node_name identifies the current generation node in the usage log.
        """
        for retry in range(self.max_retries + 1):
            if retry > 0:
                delay = self.retry_delay * (2 ** (retry - 1))
                log.info("等待 %.0f 秒后重试...", delay)
                await asyncio.sleep(delay)
            try:
                return await asyncio.to_thread(
                    self._call_api, system_prompt, user_prompt, node_name=node_name
                )
            except Exception as e:
                # Keep output short: report only the rate limit for 429, never the full error dict
                log.warning("API 调用失败（第 %d/%d 次尝试）: %s",
                            retry + 1, self.max_retries + 1, _short_exc(e))
                if not _whole_call_retry_allowed(e):
                    raise
                if retry >= self.max_retries:
                    raise
        raise RuntimeError("API 调用意外退出重试循环")

    def generate_sync(self, system_prompt: str, user_prompt: str, *, node_name: str = "") -> str:
        """Call the LLM synchronously (for synchronous flows such as project repair).

        node_name identifies the node in the usage log.
        """
        for retry in range(self.max_retries + 1):
            if retry > 0:
                delay = self.retry_delay * (2 ** (retry - 1))
                log.info("等待 %.0f 秒后重试...", delay)
                time.sleep(delay)
            try:
                return self._call_api(system_prompt, user_prompt, node_name=node_name)
            except Exception as e:
                log.warning("API 调用失败（第 %d/%d 次尝试）: %s",
                            retry + 1, self.max_retries + 1, _short_exc(e))
                if not _whole_call_retry_allowed(e):
                    raise
                if retry >= self.max_retries:
                    raise
        raise RuntimeError("API 调用失败")

    def generate_with_image(
        self, user_prompt: str, image_bytes: bytes, *, node_name: str = "",
    ) -> str:
        """Call the multimodal LLM synchronously with the image inline as base64.

        Multimodal labeling does not use a system prompt (the agent file already
        carries its instructions), so the arguments are only user_prompt and
        image_bytes.
        """
        b64_data = base64.b64encode(image_bytes).decode("utf-8")
        for retry in range(self.max_retries + 1):
            if retry > 0:
                delay = self.retry_delay * (2 ** (retry - 1))
                log.info("多模态 API 调用重试 %d/%d，等待 %.0f 秒...", retry, self.max_retries, delay)
                time.sleep(delay)
            try:
                return self._call_api_multimodal(
                    b64_data, user_prompt, node_name=node_name,
                )
            except Exception as e:
                log.warning("多模态 API 调用失败（第 %d/%d 次尝试）: %s",
                            retry + 1, self.max_retries + 1, e)
                if not _whole_call_retry_allowed(e):
                    raise
                if retry >= self.max_retries:
                    raise
        raise RuntimeError("多模态 API 调用失败")

    # ── Internal methods ──────────────────────────────────────

    def _resolve_system_prompt(self, system_prompt: str) -> str:
        """Fall back to the agent file when no system prompt was passed in."""
        if system_prompt:
            return system_prompt
        if self.agent_name:
            return _load_agent_prompt(self.agent_name)
        return ""

    def _call_api(self, system_prompt: str, user_prompt: str, *, node_name: str = "") -> str:
        """Call the Anthropic Messages API synchronously (text only) with a tool-use loop.

        - keep_tools=False (generation): after the first tool round, append a
          force-generation instruction so the model stops calling kg_query and
          produces code.
        - keep_tools=True (project repair): keep the tools for several editing
          rounds (read/edit/write/kg_query); the model edits files then emits final
          text, or the caller recompiles to verify.
        node_name identifies the generated code node (a block or page) in the usage log.
        """
        sp = self._resolve_system_prompt(system_prompt)
        tools = self.tools

        # Initial messages
        messages = [{"role": "user", "content": user_prompt}]

        # Tool-use loop: max_turns bounds the round count (one round = one model inference plus tool calls)
        max_rounds = max(self.max_turns, 1) if tools else 1
        for _round in range(max_rounds):
            resp = self.provider.complete(system=sp, messages=messages, tools=tools)
            # Record usage once per round (label is the agent name per stage; generation has an empty one)
            self._record_usage(self.agent_name or "generation", resp, node_name=node_name)

            # Check for tool_use. Completed calls (end_turn) are not logged line by
            # line; only abnormal endings (max_tokens truncation, a tool request)
            # leave a trace, to avoid flooding the log.
            if resp.stop_reason != "end_turn":
                log.debug("tool round %d/%d, stop_reason=%s, block types: %s",
                          _round + 1, max_rounds, resp.stop_reason,
                          [b.get("type") for b in resp.content])
            tool_use_blocks = get_tool_uses(resp)
            if not tool_use_blocks:
                    # Plain-text response: finish (skip thinking, take the first text block)
                text = get_text(resp).strip()
                if text:
                    # Detect truncation: an unclosed code fence or
                    # stop_reason=max_tokens (output hit the cap, so it may be
                    # incomplete even with the fence closed). Retry: a rerun
                    # usually completes.
                    if text.count("```") % 2 == 1:
                        log.warning("模型输出围栏未闭合（疑似截断），重试: %s...", text[-80:])
                        raise RuntimeError("模型输出被截断（围栏未闭合）")
                    if resp.stop_reason == "max_tokens":
                        log.warning("输出达 max_tokens 上限（stop_reason=max_tokens），"
                                    "可能不完整，重试: ...%s", text[-80:])
                        raise RuntimeError("模型输出被截断（stop_reason=max_tokens）")
                    return text
                # Response with no text: raise to trigger a retry
                raise RuntimeError(f"模型返回空文本（content 类型: {[b.get('type') for b in resp.content]}）")

            # Even with tools removed, a reasoning model may hallucinate a
            # tool_use block; treat it as plain text and execute no tools.
            if not tools:
                text = get_text(resp).strip()
                if text:
                    return text
                # Only tool_use and no text: fall back to plain-text extraction
                raise RuntimeError(f"tools 已移除但模型仍输出 tool_use，无文本: {[b.get('type') for b in resp.content]}")

            # Has tool_use: append the assistant response (content is already a normalized block list)
            messages.append({"role": "assistant", "content": resp.content})

            # Execute each tool and collect tool_result blocks
            tool_results = []
            for block in tool_use_blocks:
                fn_name = block["name"]
                fn_input = block["input"]
                log.info("模型调用 tool: %s(%s)", fn_name, json.dumps(fn_input, ensure_ascii=False))
                output = self._execute_tool(fn_name, dict(fn_input))
                tool_results.append(tool_result_block(block["id"], output))

            # Send back the tool_result
            if self.keep_tools:
                # Project repair: keep tools for several editing rounds; the model reads/edits/queries until it emits final text
                messages.append({"role": "user", "content": tool_results})
            else:
                # Generation: keep the tools so the model cannot invent tool names,
                # and append an instruction to stop querying and output code now.
                # If it still calls kg_query, the call is cheap and runs until
                # max_turns is exhausted.
                messages.append({
                    "role": "user",
                    "content": [
                        *tool_results,
                        text_block("以上是知识图谱查询结果。你已获得足够信息，请直接输出代码，不要再查询任何内容。"),
                    ],
                })

        # Still no text after max_turns rounds: take the last assistant text
        for msg in reversed(messages):
            if msg.get("role") == "assistant":
                content = msg.get("content", "")
                if isinstance(content, list):
                    for block in content:
                        if block.get("type") == "text":
                            return block.get("text", "")
                elif isinstance(content, str):
                    return content
        return ""

    def _execute_tool(self, name: str, fn_input: dict) -> str:
        """Dispatch a tool call to the current executor.

        A tool exception is not raised upward: that would abort the whole API call
        and trigger a retry, wasting the output already generated and the backoff
        delay. Instead the error text is returned as the tool_result so the model
        can correct itself within the same conversation.
        """
        try:
            return self.tool_executor.execute(name, fn_input)
        except Exception as e:  # noqa: BLE001: tool-layer errors always become a tool result
            log.warning("工具执行失败（%s）: %s", name, e)
            return f"（错误：工具 {name} 执行失败：{e}。请检查参数后重试）"

    def _call_api_multimodal(
        self, b64_image: str, user_prompt: str, *, node_name: str = "",
    ) -> str:
        """Call the multimodal endpoint synchronously with the image inline as base64.

        The provider handles the image-format differences.
        """
        # Multimodal labeling: the agent file already carries instructions, so no external system_prompt
        sp = _load_agent_prompt(self.agent_name) if self.agent_name else ""
        resp = self.provider.complete_multimodal(sp, user_prompt, b64_image)
        self._record_usage("multimodal", resp, node_name=node_name)
        return get_text(resp).strip()

    def _record_usage(self, label: str, resp: ProviderResponse, node_name: str = "") -> None:
        """Record the token usage of one LLM call.

        - Log one concise usage line (stage, node, total tokens)
        - Accumulate into the usage module, which writes a summary at the end of a run
        - If LLM_USAGE_LOG is set, append one JSON line to that file for scripted rollups
        """
        if not resp.usage:
            return
        total = resp.usage.get("total_tokens", 0)
        ctx = f" | {node_name}" if node_name else ""
        # DEBUG: per-call token detail is a debugging concern and would flood the
        # log during concurrent labeling; the total is summarized at run end by
        # report.py.
        log.debug("LLM usage | %s%s | 总token=%d", label, ctx, total)
        record = {
            "label": label,
            "model": self.model,
            "provider": type(self.provider).__name__,
            "node_name": node_name,
            "usage": resp.usage,
            "metadata": resp.metadata,
        }
        # Accumulate (a run summary is written at process exit)
        try:
            from Agent.claude_cli import report
            report.record_usage(record)
        except Exception:
            pass
        # Optional JSONL persistence
        usage_log = _cfg("LLM_USAGE_LOG")
        if usage_log:
            try:
                with open(usage_log, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError as e:
                log.warning("写 LLM usage 日志失败: %s", e)


# ── Factory functions ─────────────────────────────────────────


def build_generation_generator(max_turns: int = 5, use_skills: bool = False) -> ClaudeCLI:
    """Generation-stage generator: text-only generation with the kg_query tool enabled.

    The model can query the knowledge graph while generating to get exact API
    signatures instead of inventing properties. keep_tools=False still keeps the
    tools in place (tools plus a firm instruction) so a reasoning model cannot
    invent nonexistent tool names once the tools are removed.
    max_turns=5 leaves room for a first graph query plus code generation, so tool
    calls cannot exhaust the rounds before code is emitted.
    Reasoning models emit thinking before code and max_tokens caps total output,
    so the 24000 default leaves room for thinking plus code (override with
    AGENT_GENERATION_MAX_TOKENS).
    Model: LLM_MODEL global override, then AGENT_GENERATION_MODEL, then sonnet.
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_GENERATION_MODEL", "sonnet"),
        agent_name="",
        max_tokens=_stage_max_tokens("AGENT_GENERATION_MAX_TOKENS", 24000),
        cli_effort=_stage_cli_effort("AGENT_GENERATION_CLI_EFFORT", "medium"),
        use_tools=True,  # Default tool set [kg_query], forced generation after the first query
        max_turns=5,
    )


def build_abstraction_generator() -> ClaudeCLI:
    """Parsing-stage tree abstraction: plain-text classification, no tools needed.

    Model: LLM_MODEL, then AGENT_ABSTRACTION_MODEL, then sonnet.
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_ABSTRACTION_MODEL", "sonnet"),
        agent_name="tree-abstract",
        max_tokens=_stage_max_tokens("AGENT_ABSTRACTION_MAX_TOKENS", 4096),
        cli_effort=_stage_cli_effort("AGENT_ABSTRACTION_CLI_EFFORT", "low"),
    )


def build_matching_generator(max_turns: int = 3, max_tokens: int = 2048) -> ClaudeCLI:
    """Semantic labeling generator: multimodal, the model reads the image and labels
    nodes (needs a multimodal model, set via AGENT_MATCHING_MODEL).

    Model: LLM_MODEL, then AGENT_MATCHING_MODEL, then empty (the provider endpoint
    default). Thinking consumes the budget, so the 2048 default leaves room for the
    labels (override with AGENT_MATCHING_MAX_TOKENS).
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_MATCHING_MODEL", ""),  # empty means LLM_MODEL or endpoint default (multimodal)
        agent_name="matching",
        max_tokens=_stage_max_tokens("AGENT_MATCHING_MAX_TOKENS", max_tokens),
        cli_effort=_stage_cli_effort("AGENT_MATCHING_CLI_EFFORT", "low"),
    )


def build_component_match_generator(max_tokens: int = 12000) -> ClaudeCLI:
    """Component-library matching generator: plain text, no image, the model emits
    a JSON array mapping nodes to component names.

    Decoupled from image labeling (build_matching_generator): labeling needs a
    vision model, while component matching is plain-text semantic similarity plus
    JSON classification, like generation and repair, so a text model suffices
    (default sonnet, i.e. the MODEL_SONNET backend), and it is no longer tied to
    the vision model configured by AGENT_MATCHING_MODEL.

    Model: LLM_MODEL, then AGENT_MATCHING_MATCH_MODEL, then sonnet.
    max_tokens: AGENT_MATCHING_MATCH_MAX_TOKENS (default 12000, since many
    candidates and a JSON array output plus thinking truncate easily).
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_MATCHING_MATCH_MODEL", "sonnet"),
        agent_name="matching",
        max_tokens=_stage_max_tokens("AGENT_MATCHING_MATCH_MAX_TOKENS", max_tokens),
        cli_effort=_stage_cli_effort("AGENT_MATCHING_MATCH_CLI_EFFORT", "low"),
        max_turns=1,
    )


def build_query_understanding_generator() -> ClaudeCLI:
    """Query-understanding generator (LLM interpreter): single round, plain text,
    JSON output, no tool attached.

    Only built by build_llm_interpreter when RAG_QU_LLM=1; by default the retriever
    uses the rule layer.

    Model: LLM_MODEL, then AGENT_QU_MODEL, then haiku. max_tokens defaults to 4096
    (override with AGENT_QU_MAX_TOKENS): thinking consumes the budget and 2048
    truncates the JSON body.
    max_retries=0: this layer is optional, so a failure falls back to the rule layer
    instead of waiting through exponential backoff.
    timeout defaults to 30s (override with AGENT_QU_TIMEOUT) and must be capped,
    since this layer is an order of magnitude slower and must not block the whole
    retrieval request.
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_QU_MODEL", "haiku"),
        agent_name="",
        max_tokens=_stage_max_tokens("AGENT_QU_MAX_TOKENS", 4096),
        timeout=_cfg_int("AGENT_QU_TIMEOUT", 30, minimum=1),
        max_retries=0,
        max_turns=1,
    )


def build_distill_generator() -> ClaudeCLI:
    """LLM distillation generator (distill_adapter): single round, plain text, no tool.

    Distills a custom component library and never queries the official knowledge
    graph:
    - max_turns=1: one JSON round, no tool-use loop needed
    - use_tools=False: kg_query is not attached (a custom library is being distilled)
    - max_retries=2 built in (network and rate-limit layer, exponential backoff)
    - max_tokens comes from AGENT_DISTILL_MAX_TOKENS (JSON output cap, default 8192;
      independent of AGENT_DISTILL_TOKEN_BUDGET, which slices the input)
    Model: LLM_MODEL, then AGENT_DISTILL_MODEL, then sonnet.
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_DISTILL_MODEL", "sonnet"),
        agent_name="",
        max_tokens=_stage_max_tokens("AGENT_DISTILL_MAX_TOKENS", 8192),
        cli_effort=_stage_cli_effort("AGENT_DISTILL_CLI_EFFORT", "medium"),
        max_turns=1,
        use_tools=False,
        max_retries=2,
    )


def build_fix_generator(max_turns: int = 8, use_skills: bool = False,
                        add_dir: str | Path | None = None,
                        timeout: int = 240,
                        tool_executor: ToolExecutor | None = None) -> ClaudeCLI:
    """Project-repair generator: the model reads files, makes precise edits, writes
    files, queries the knowledge graph, searches code, and runs shell commands.

    Tool set [kg_query, read_file, edit_file, write_file, grep, glob, bash];
    keep_tools=True allows several editing rounds (the model edits files then emits
    final text, or the caller recompiles to verify).
    agent_name="code-fix" loads the instructions in Agent/prompts/code-fix.md.
    Model: LLM_MODEL, then AGENT_FIX_MODEL, then sonnet.
    The 8192 default leaves room for thinking, file reads and edits (override with
    AGENT_FIX_MAX_TOKENS).
    tool_executor: a custom executor can proxy tools to an agent's built-in
    abilities; the default is LocalToolExecutor (local Python implementation).
    """
    return ClaudeCLI(
        model=_stage_model("AGENT_FIX_MODEL", "sonnet"),
        agent_name="code-fix",
        max_tokens=_stage_max_tokens("AGENT_FIX_MAX_TOKENS", 8192),
        cli_effort=_stage_cli_effort("AGENT_FIX_CLI_EFFORT", "medium"),
        timeout=timeout,
        add_dir=add_dir,
        tools=_FIX_TOOLS,
        keep_tools=True,
        max_turns=max_turns,
        tool_executor=tool_executor,
    )


def build_page_generation_generator() -> ClaudeCLI:
    """Whole-page multimodal code generation.

    By default it reuses the labeling vision model; AGENT_GENERATION_PAGE_MODEL can
    name a model with both vision and code ability. Component APIs are pre-injected
    into the page prompt, so no tool is attached, avoiding compatibility issues
    with multimodal providers that do not support tool-use.
    """
    page_default = _cfg("AGENT_MATCHING_MODEL") or "sonnet"
    return ClaudeCLI(
        model=_stage_model("AGENT_GENERATION_PAGE_MODEL", page_default),
        agent_name="code-gen",
        # Current vision endpoints cap output at 16384; if a whole-page response
        # still exceeds it, the completeness gate falls back to per-node generation
        # rather than passing an invalid parameter to request more output.
        max_tokens=_stage_max_tokens("AGENT_GENERATION_PAGE_MAX_TOKENS", 16384),
        cli_effort=_stage_cli_effort("AGENT_GENERATION_PAGE_CLI_EFFORT", "medium"),
        use_tools=False,
        max_turns=1,
    )
