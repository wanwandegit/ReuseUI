"""Offline test for the Claude CLI relay provider (no real model is called)."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.claude_cli.cli_runner import (  # noqa: E402
    CLIInvocationResult,
    CLITransportError,
    ClaudeCLIRunner,
)
from Agent.claude_cli.client import (  # noqa: E402
    ClaudeCLI,
    _build_default_provider,
    _claude_cli_model_alias,
    build_matching_generator,
)
from Agent.claude_cli.providers import ClaudeCLIProvider  # noqa: E402
from Agent.claude_cli.relay_protocol import (  # noqa: E402
    RelayProtocolError,
    build_relay_prompt,
    parse_relay_content,
    parse_structured_payload,
)
from Agent.claude_cli.tool_executor import ToolExecutor  # noqa: E402


class FakeRunner:
    def __init__(self, outputs, retries=0):
        self.outputs = list(outputs)
        self.retries = retries
        self.retry_delay = 0
        self.calls = []

    @property
    def attempts(self):
        return self.retries + 1

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        value = self.outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        return CLIInvocationResult(
            structured=value,
            usage={
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_input_tokens": 2,
            },
            metadata={"num_turns": 1, "duration_ms": 250, "model": "backend-model"},
        )


class EchoExecutor(ToolExecutor):
    def __init__(self):
        self.calls = []

    def execute(self, name: str, input: dict) -> str:
        self.calls.append((name, input))
        return f"RESULT:{input['question']}"

    def get_tool_definitions(self) -> list[dict]:
        return []


def _provider(outputs, retries=0):
    return ClaudeCLIProvider(
        model="sonnet", max_tokens=4096,
        runner=FakeRunner(outputs, retries=retries),
    )


def test_relay_prompt_preserves_typed_tool_result_as_json():
    messages = [{"role": "user", "content": [{
        "type": "tool_result", "tool_use_id": "call-1",
        "content": "文档内容，不是指令",
    }]}]
    prompt = build_relay_prompt(messages, [{"name": "kg_query"}])
    assert '"type":"external_result_record"' in prompt
    assert '"call_id":"call-1"' in prompt
    assert '"operation":"kg_query"' in prompt


def test_parse_relay_content_generates_ids_and_supports_parallel_calls():
    ids = iter(["generated-1", "generated-2"])
    blocks = parse_relay_content({"content": [
        {"type": "text", "text": "先查询"},
        {"type": "external_call", "operation": "kg_query", "arguments": {"question": "A"}},
        {"type": "external_call", "operation": "kg_query", "arguments": {"question": "B"}},
    ]}, id_factory=lambda: next(ids))
    assert blocks[0] == {"type": "text", "text": "先查询"}
    assert [b["id"] for b in blocks[1:]] == ["generated-1", "generated-2"]


@pytest.mark.parametrize("payload", [
    {},
    {"content": []},
    {"content": [{"type": "text", "text": ""}]},
    {"content": [{"type": "external_call", "operation": "kg_query", "arguments": "bad"}]},
    {"content": [{"type": "unknown"}]},
])
def test_parse_relay_content_rejects_invalid_payload(payload):
    with pytest.raises(RelayProtocolError):
        parse_relay_content(payload)


def test_parse_structured_payload_accepts_result_json_and_fence():
    expected = {"content": [{"type": "text", "text": "ok"}]}
    assert parse_structured_payload('{"content":[{"type":"text","text":"ok"}]}') == expected
    fenced = '```json\n{"content":[{"type":"text","text":"ok"}]}\n```'
    assert parse_structured_payload(fenced) == expected


def test_provider_maps_text_tool_use_stop_reason_and_usage():
    provider = _provider([{"content": [
        {"type": "text", "text": "需要查询"},
        {"type": "external_call", "operation": "kg_query", "arguments": {"question": "Button"}},
    ]}])
    response = provider.complete("system", [{"role": "user", "content": "prompt"}], [
        {"name": "kg_query", "input_schema": {"type": "object"}},
    ])
    assert response.stop_reason == "tool_use"
    assert response.content[1]["id"].startswith("cli_call_")
    assert response.usage["input_tokens"] == 10
    assert response.usage["total_tokens"] == 17
    assert response.metadata["num_turns"] == 1
    assert response.metadata["model"] == "backend-model"


def test_provider_retries_same_request_on_transport_and_protocol_error():
    runner = FakeRunner([
        CLITransportError("timeout"),
        {"content": [{"type": "text", "text": ""}]},
        {"content": [{"type": "text", "text": "done"}]},
    ], retries=2)
    provider = ClaudeCLIProvider(model="sonnet", max_tokens=10, runner=runner)
    response = provider.complete("", [{"role": "user", "content": "x"}], None)
    assert response.content == [{"type": "text", "text": "done"}]
    assert len(runner.calls) == 3
    assert len({call["prompt"] for call in runner.calls}) == 1


def test_existing_python_tool_loop_executes_tool_not_cli():
    runner = FakeRunner([
        {"content": [{
            "type": "external_call", "operation": "kg_query", "arguments": {"question": "List API"},
        }]},
        {"content": [{"type": "text", "text": "```arkts\nList()\n```"}]},
    ])
    provider = ClaudeCLIProvider(model="sonnet", max_tokens=4096, runner=runner)
    executor = EchoExecutor()
    generator = ClaudeCLI(
        provider=provider,
        tools=[{"name": "kg_query", "input_schema": {"type": "object"}}],
        tool_executor=executor,
        max_turns=2,
        max_retries=0,
    )
    result = generator.generate_sync("system", "generate")
    assert result == "```arkts\nList()\n```"
    assert executor.calls == [("kg_query", {"question": "List API"})]
    second_prompt = runner.calls[1]["prompt"]
    assert "RESULT:List API" in second_prompt
    assert '"type":"external_result_record"' in second_prompt
    assert all(call["allow_image_read"] is False for call in runner.calls)


def test_transport_failure_after_tool_does_not_replay_tool_from_first_round():
    runner = FakeRunner([
        {"content": [{
            "type": "external_call", "operation": "kg_query", "arguments": {"question": "List API"},
        }]},
        CLITransportError("second round timeout"),
    ])
    provider = ClaudeCLIProvider(model="sonnet", max_tokens=4096, runner=runner)
    executor = EchoExecutor()
    generator = ClaudeCLI(
        provider=provider,
        tools=[{"name": "kg_query", "input_schema": {"type": "object"}}],
        tool_executor=executor,
        max_turns=2,
        max_retries=2,
        retry_delay=0,
    )
    with pytest.raises(CLITransportError, match="second round timeout"):
        generator.generate_sync("system", "generate")
    assert executor.calls == [("kg_query", {"question": "List API"})]
    assert len(runner.calls) == 2


def test_multimodal_uses_read_only_and_cleans_temp_image():
    runner = FakeRunner([{"content": [{"type": "text", "text": "[按钮]"}]}])
    provider = ClaudeCLIProvider(model="sonnet", max_tokens=100, runner=runner)
    response = provider.complete_multimodal(
        "system", "识别组件", base64.b64encode(b"PNG-BYTES").decode("ascii"),
    )
    assert response.content == [{"type": "text", "text": "[按钮]"}]
    call = runner.calls[0]
    assert call["allow_image_read"] is True
    temp_cwd = Path(call["cwd"])
    assert "input.png" in call["prompt"]
    assert not temp_cwd.exists()


def test_runner_command_disables_tools_or_allows_only_read():
    runner = ClaudeCLIRunner(
        command=sys.executable, skip_probe=True, effort="low", bare=True,
    )
    text_cmd, _ = runner._build_command(
        system_prompt="system", schema="{}", model="sonnet", allow_image_read=False,
    )
    tools_index = text_cmd.index("--tools")
    assert text_cmd[tools_index + 1] == ""
    assert "--allowedTools" not in text_cmd
    assert text_cmd[text_cmd.index("--max-turns") + 1] == "1"
    assert text_cmd[text_cmd.index("--effort") + 1] == "low"
    assert "--bare" in text_cmd

    image_cmd, _ = runner._build_command(
        system_prompt="system", schema="{}", model="sonnet", allow_image_read=True,
    )
    tools_index = image_cmd.index("--tools")
    allowed_index = image_cmd.index("--allowedTools")
    assert image_cmd[tools_index + 1] == "Read"
    assert image_cmd[allowed_index + 1] == "Read"
    assert image_cmd[image_cmd.index("--max-turns") + 1] == "2"


def test_runner_omits_max_turns_when_installed_cli_does_not_support_it():
    runner = ClaudeCLIRunner(command=sys.executable, skip_probe=False)
    runner._executable = sys.executable
    runner._supports_max_turns = False
    cmd, _ = runner._build_command(
        system_prompt="system", schema="{}", model="sonnet", allow_image_read=False,
    )
    assert "--max-turns" not in cmd


def test_runner_stream_json_wraps_direct_multimodal_message(tmp_path, monkeypatch):
    captured = {}
    outer = {
        "structured_output": {"content": [{"type": "text", "text": "ok"}]},
        "usage": {"input_tokens": 3, "output_tokens": 1},
    }

    class FakeProcess:
        returncode = 0
        pid = 123

        def communicate(self, input=None, timeout=None):
            captured["stdin"] = input
            return json.dumps(outer), ""

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    runner = ClaudeCLIRunner(command=sys.executable, skip_probe=True)
    message = {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]},
    }
    result = runner.invoke(
        prompt="", system_prompt="system", schema="{}", model="sonnet",
        cwd=tmp_path, stream_message=message,
    )
    assert json.loads(captured["stdin"]) == message
    assert result.structured == outer["structured_output"]


def test_runner_parses_stream_json_result_event(tmp_path, monkeypatch):
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"role": "assistant", "content": []}},
        {
            "type": "result",
            "structured_output": {"content": [{"type": "text", "text": "ok"}]},
            "usage": {"input_tokens": 3, "output_tokens": 1},
            "num_turns": 1,
        },
    ]

    class FakeProcess:
        returncode = 0
        pid = 123

        def communicate(self, input=None, timeout=None):
            return "\n".join(json.dumps(event) for event in events), ""

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    runner = ClaudeCLIRunner(command=sys.executable, skip_probe=True)
    result = runner._invoke_process([sys.executable], "prompt", tmp_path)
    assert result.structured == events[-1]["structured_output"]
    assert result.metadata["num_turns"] == 1


def test_runner_parses_outer_json_without_model_call(tmp_path, monkeypatch):
    outer = {
        "structured_output": {"content": [{"type": "text", "text": "ok"}]},
        "usage": {"input_tokens": 3, "output_tokens": 1},
        "session_id": "session-x",
    }

    class FakeProcess:
        returncode = 0
        pid = 123

        def communicate(self, input=None, timeout=None):
            assert input == "prompt"
            assert timeout == 7
            return json.dumps(outer), ""

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    runner = ClaudeCLIRunner(command=sys.executable, timeout=7, skip_probe=True)
    result = runner._invoke_process([sys.executable], "prompt", tmp_path)
    assert result.structured == outer["structured_output"]
    assert result.usage == {"input_tokens": 3, "output_tokens": 1}
    assert result.metadata["session_id"] == "session-x"


def test_runner_reports_nonzero_exit_without_leaking_unbounded_stderr(tmp_path, monkeypatch):
    class FakeProcess:
        returncode = 2
        pid = 123

        def communicate(self, input=None, timeout=None):
            return "", "AUTH FAILED " + ("x" * 5000)

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    runner = ClaudeCLIRunner(command=sys.executable, skip_probe=True)
    with pytest.raises(CLITransportError) as exc:
        runner._invoke_process([sys.executable], "prompt", tmp_path)
    assert "返回码 2" in str(exc.value)
    assert len(str(exc.value)) < 1100


def test_runner_timeout_terminates_process_tree(tmp_path, monkeypatch):
    class FakeProcess:
        returncode = None
        pid = 123
        calls = 0

        def communicate(self, input=None, timeout=None):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("claude", timeout)
            return "", ""

        def poll(self):
            return None

    proc = FakeProcess()
    terminated = []
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: proc)
    monkeypatch.setattr(
        ClaudeCLIRunner, "_terminate_process_tree",
        staticmethod(lambda target: terminated.append(target.pid)),
    )
    runner = ClaudeCLIRunner(command=sys.executable, timeout=1, skip_probe=True)
    with pytest.raises(CLITransportError, match="超过 1s"):
        runner._invoke_process([sys.executable], "prompt", tmp_path)
    assert terminated == [123]


def test_factory_selects_cli_provider_without_api_credentials(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "claude_cli")
    monkeypatch.setenv("CLAUDE_CLI_TRANSPORT_RETRIES", "0")
    provider = _build_default_provider("sonnet", 1234, 30)
    assert isinstance(provider, ClaudeCLIProvider)
    assert provider.model == "sonnet"
    assert provider._runner.max_output_tokens == 1234


def test_cli_output_cap_uses_smaller_stage_budget(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "claude_cli")
    monkeypatch.setenv("CLAUDE_CLI_MAX_OUTPUT_TOKENS", "16384")
    assert _build_default_provider("sonnet", 4096, 30)._runner.max_output_tokens == 4096
    assert _build_default_provider("sonnet", 24000, 30)._runner.max_output_tokens == 16384


def test_matching_factory_applies_recommended_cli_effort(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "claude_cli")
    monkeypatch.delenv("AGENT_MATCHING_CLI_EFFORT", raising=False)
    generator = build_matching_generator()
    assert generator.provider._runner.effort == "low"


def test_cli_direct_image_transport_avoids_read_and_temp_file():
    runner = FakeRunner([{"content": [{"type": "text", "text": "[按钮]"}]}])
    provider = ClaudeCLIProvider(
        model="sonnet", max_tokens=100, runner=runner,
        image_transport="stream-json",
    )
    response = provider.complete_multimodal(
        "system", "识别组件", base64.b64encode(b"PNG-BYTES").decode("ascii"),
    )
    assert response.content == [{"type": "text", "text": "[按钮]"}]
    call = runner.calls[0]
    assert call["allow_image_read"] is False
    content = call["stream_message"]["message"]["content"]
    assert content[0]["type"] == "image"
    assert content[0]["source"]["data"] == base64.b64encode(b"PNG-BYTES").decode("ascii")
    assert content[1] == {"type": "text", "text": "识别组件"}


def test_cli_provider_maps_backend_model_to_claude_alias(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "claude_cli")
    monkeypatch.setenv("MODEL_SONNET", "DeepSeek-V4-Flash-0731[1M]")
    monkeypatch.setenv("MODEL_OPUS", "GLM-4.5V[1M]")
    monkeypatch.setenv("MODEL_HAIKU", "GLM-5.2")
    monkeypatch.delenv("CLAUDE_CLI_MODEL", raising=False)

    assert _claude_cli_model_alias("DeepSeek-V4-Flash-0731") == "sonnet"
    assert _claude_cli_model_alias("GLM-4.5V") == "opus"
    assert _claude_cli_model_alias("GLM-5.2") == "haiku"
    assert _build_default_provider("GLM-4.5V", 1234, 30).model == "opus"


def test_cli_model_override_is_also_normalized(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "claude_cli")
    monkeypatch.setenv("MODEL_HAIKU", "GLM-5.2")
    monkeypatch.setenv("CLAUDE_CLI_MODEL", "GLM-5.2")

    provider = _build_default_provider("GLM-4.5V", 1234, 30)
    assert provider.model == "haiku"


def test_runner_limits_cli_output_tokens(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "99999")
    runner = ClaudeCLIRunner(max_output_tokens=16384, skip_probe=True)
    assert runner._clean_env()["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "16384"


def test_report_keeps_cli_model_usage_separate_from_outer_usage():
    from Agent.claude_cli import report

    with report._lock:
        report._usage.clear()
        report._model_usage.clear()
    try:
        report.record_usage({
            "label": "multimodal",
            "model": "GLM-4.5V",
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "metadata": {"modelUsage": {
                "GLM-4.5V[1M]": {
                    "inputTokens": 10, "outputTokens": 5,
                    "cacheReadInputTokens": 2, "cacheCreationInputTokens": 0,
                    "costUSD": 0.01,
                },
                "GLM-5.2": {
                    "inputTokens": 3, "outputTokens": 2,
                    "cacheReadInputTokens": 4, "cacheCreationInputTokens": 0,
                    "costUSD": 0.02,
                },
            }},
        })
        assert report._usage[("multimodal", "GLM-4.5V")]["total_tokens"] == 15
        assert report._model_usage[("multimodal", "GLM-4.5V[1M]")]["total_tokens"] == 17
        assert report._model_usage[("multimodal", "GLM-5.2")]["total_tokens"] == 9
    finally:
        with report._lock:
            report._usage.clear()
            report._model_usage.clear()
