"""LLM Provider abstraction: decouples ClaudeCLI orchestration from a concrete API protocol.

Design goal: migrating to another agent tool such as Codex/OpenAI needs only a new LLMProvider
implementation (message/tool format conversion); the ClaudeCLI orchestration (the tool-use loop,
retries, truncation detection) stays unchanged.

Canonical message block structure:
    text:       {"type": "text", "text": str}
    thinking:   {"type": "thinking"}            # marks presence only, content ignored
    tool_use:   {"type": "tool_use", "id": str, "name": str, "input": dict}
    tool_result (placed in a user message):
                {"type": "tool_result", "tool_use_id": str, "content": str}

messages: [{role: "user"|"assistant", content: str | list[block]}]
tools:    [{name, description, input_schema}]
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from anthropic import Anthropic
from openai import OpenAI

log = logging.getLogger(__name__)


@dataclass
class ProviderResponse:
    """Canonical response: content is a list of block dicts, usage is the token-consumption stats."""

    content: list[dict]
    stop_reason: str | None = None
    # Unified usage fields: input_tokens / output_tokens / cache_read_input_tokens /
    # cache_creation_input_tokens / total_tokens
    usage: dict = field(default_factory=dict)
    # Provider-specific observation data that does not take part in protocol orchestration
    # (CLI turns / duration / cost and similar). Kept as an empty dict by default so SDK
    # providers and existing test doubles are unaffected.
    metadata: dict = field(default_factory=dict)


# ── Canonical block builders and accessors ────────────────

def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def tool_result_block(tool_use_id: str, content: str) -> dict:
    return {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}


def get_text(resp: ProviderResponse) -> str:
    """Return the first text block's content."""
    for b in resp.content:
        if b.get("type") == "text":
            return b.get("text", "")
    return ""


def get_tool_uses(resp: ProviderResponse) -> list[dict]:
    """Return every tool_use block."""
    return [b for b in resp.content if b.get("type") == "tool_use"]


# ── Provider interface ───────────────────────────────────────────

class LLMProvider(ABC):
    """LLM backend abstraction. Every provider implements this interface."""

    def __init__(
        self, model: str, max_tokens: int, timeout: int = 300,
        temperature: float | None = None,
    ):
        self.model = model
        self.max_tokens = max_tokens
        self.timeout = timeout
        # None means "do not pass" (the API default sampling); LLM_TEMPERATURE=0 gives a deterministic run
        self.temperature = temperature

    @abstractmethod
    def complete(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict] | None,
    ) -> ProviderResponse:
        """Single-turn request. messages is in the canonical format; returns a canonical response (with usage)."""

    @abstractmethod
    def complete_multimodal(self, system: str, user_prompt: str, image_b64: str) -> ProviderResponse:
        """Single-turn multimodal request (no tools); returns a canonical response (with usage)."""


# ── Usage parsing helpers ──────────────────────────────────────

def _normalize_usage(input_tokens, output_tokens,
                     cache_read=0, cache_creation=0) -> dict:
    """Unify the usage fields, filling a missing or None value with 0.

    Note: the default in getattr(usage, field, 0) applies only when the attribute is absent; when
    the attribute exists but is None (such as cache_creation_input_tokens) it must be converted to
    0 explicitly.
    """
    input_tokens = int(input_tokens or 0)
    output_tokens = int(output_tokens or 0)
    cache_read = int(cache_read or 0)
    cache_creation = int(cache_creation or 0)
    total = input_tokens + output_tokens + cache_read + cache_creation
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_creation,
        "total_tokens": total,
    }


def _anthropic_usage(usage) -> dict:
    """Anthropic Messages API usage to canonical fields."""
    if usage is None:
        return {}
    return _normalize_usage(
        getattr(usage, "input_tokens", 0),
        getattr(usage, "output_tokens", 0),
        getattr(usage, "cache_read_input_tokens", 0),
        getattr(usage, "cache_creation_input_tokens", 0),
    )


def _openai_chat_usage(usage) -> dict:
    """OpenAI Chat Completions usage (prompt/completion) to canonical fields."""
    if usage is None:
        return {}
    return _normalize_usage(
        getattr(usage, "prompt_tokens", 0),
        getattr(usage, "completion_tokens", 0),
    )


def _openai_responses_usage(usage) -> dict:
    """OpenAI Responses API usage (input/output) to canonical fields."""
    if usage is None:
        return {}
    return _normalize_usage(
        getattr(usage, "input_tokens", 0),
        getattr(usage, "output_tokens", 0),
        getattr(usage, "input_tokens_cache_read", 0),
        getattr(usage, "input_tokens_cache_creation", 0),
    )


# ── Anthropic Messages API (ANTHROPIC_BASE_URL endpoint) ──────

class AnthropicProvider(LLMProvider):
    """Anthropic Messages API implementation.

    ANTHROPIC_BASE_URL points at an Anthropic-protocol endpoint, so this provider is essentially a
    pass-through: the canonical block structure closely matches the Anthropic SDK input format.
    """

    def __init__(
        self,
        model: str,
        max_tokens: int,
        timeout: int = 300,
        base_url: str = "",
        api_key: str = "",
        temperature: float | None = None,
    ):
        super().__init__(model, max_tokens, timeout, temperature=temperature)
        self._client = Anthropic(
            api_key=api_key,
            base_url=base_url if base_url else None,
            timeout=timeout,
        )

    def complete(self, system: str, messages: list[dict], tools: list[dict] | None) -> ProviderResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": messages,
        }
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = tools

        resp = self._client.messages.create(**kwargs)

        blocks: list[dict] = []
        for b in resp.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "thinking":
                blocks.append({"type": "thinking"})
            elif b.type == "tool_use":
                blocks.append({
                    "type": "tool_use",
                    "id": b.id,
                    "name": b.name,
                    "input": dict(b.input),
                })
        return ProviderResponse(
            content=blocks,
            stop_reason=getattr(resp, "stop_reason", None),
            usage=_anthropic_usage(getattr(resp, "usage", None)),
        )

    def complete_multimodal(self, system: str, user_prompt: str, image_b64: str) -> ProviderResponse:
        content_blocks = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": image_b64,
                },
            },
            {"type": "text", "text": user_prompt},
        ]
        messages = [{"role": "user", "content": content_blocks}]
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": messages,
        }
        if system:
            kwargs["system"] = system
        resp = self._client.messages.create(**kwargs)
        blocks: list[dict] = []
        for b in resp.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
        return ProviderResponse(
            content=blocks,
            stop_reason=getattr(resp, "stop_reason", None),
            usage=_anthropic_usage(getattr(resp, "usage", None)),
        )


# ── OpenAI Chat Completions implementation ───────────────

def _tool_to_openai(t: dict) -> dict:
    """Canonical tool definition to the OpenAI function-calling format."""
    return {
        "type": "function",
        "function": {
            "name": t["name"],
            "description": t.get("description", ""),
            "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
        },
    }


def _messages_to_openai(messages: list[dict], system: str) -> list[dict]:
    """Canonical messages to OpenAI Chat Completions messages.

    Block mapping:
        text        -> plain text (assistant content / user content)
        tool_use    -> the assistant message's tool_calls (function call)
        tool_result -> a separate {"role": "tool", "tool_call_id", "content"} message
    """
    oai: list[dict] = []
    if system:
        oai.append({"role": "system", "content": system})
    for m in messages:
        role = m["role"]
        content = m["content"]
        if isinstance(content, str):
            oai.append({"role": role, "content": content})
            continue
        # content is the canonical block list
        if role == "assistant":
            text_parts = [b["text"] for b in content if b.get("type") == "text"]
            tool_uses = [b for b in content if b.get("type") == "tool_use"]
            msg: dict[str, Any] = {"role": "assistant"}
            msg["content"] = "\n".join(text_parts) if text_parts else None
            if tool_uses:
                msg["tool_calls"] = [
                    {
                        "id": b["id"],
                        "type": "function",
                        "function": {
                            "name": b["name"],
                            "arguments": json.dumps(b.get("input", {}), ensure_ascii=False),
                        },
                    }
                    for b in tool_uses
                ]
            oai.append(msg)
        elif role == "user":
            # a user message may mix text and tool_result
            for b in content:
                if b.get("type") == "tool_result":
                    oai.append({
                        "role": "tool",
                        "tool_call_id": b["tool_use_id"],
                        "content": b["content"],
                    })
            text_parts = [b["text"] for b in content if b.get("type") == "text"]
            if text_parts:
                oai.append({"role": "user", "content": "\n".join(text_parts)})
    return oai


def _strip_leaked_tool_xml(text: str) -> str:
    """Strip the tool-call XML that OpenAI-compatible endpoints (DeepSeek and similar) leak into
    the content.

    When DeepSeek calls a tool, besides the structured tool_calls it also writes the call into
    message.content as XML text: `<｜｜DSML｜｜tool_calls>...`, where ｜ is the fullwidth vertical bar
    U+FF5C that DeepSeek uses as a private prefix. Left in place, the leaked XML is written to disk
    as text/code (for example a file starting with `<tool_calls>` fails to compile).

    Stripping handles both tag prefixes at once:
      DeepSeek private: `<｜｜DSML｜｜tool_calls>` (two U+FF5C bars on each side)
      standard:         `<tool_calls>`
    The whole tool_calls/invoke structure is removed, and residual orphan tag lines are cleaned up.
    """
    _FF = chr(0xFF5C)  # fullwidth vertical bar, DeepSeek's private prefix separator
    # private prefix: <｜｜(?:DSML)?｜｜ (open tag) or </｜｜(?:DSML)?｜｜ (closing tag)
    _P = _FF + _FF + "(?:DSML)?" + _FF + _FF
    # standard form: <tool_calls> and </tool_calls>
    text = re.sub(r"<tool_calls>.*?</tool_calls>", "", text, flags=re.DOTALL)
    text = re.sub(r"<invoke\s+name=[^>]*>.*?</invoke>", "", text, flags=re.DOTALL)
    text = re.sub(r"<parameter\s+name=[^>]*>.*?</parameter>", "", text, flags=re.DOTALL)
    # DeepSeek private form: <｜｜(?:DSML)?｜｜tool_calls> and </｜｜(?:DSML)?｜｜tool_calls>
    text = re.sub(
        "<" + _P + r"tool_calls>.*?</" + _P + r"tool_calls>",
        "", text, flags=re.DOTALL,
    )
    text = re.sub(
        "<" + _P + r"invoke\s+name=[^>]*>.*?</" + _P + r"invoke>",
        "", text, flags=re.DOTALL,
    )
    text = re.sub(
        "<" + _P + r"parameter\s+name=[^>]*>.*?</" + _P + r"parameter>",
        "", text, flags=re.DOTALL,
    )
    # residual orphan tag lines (unclosed or partial tags)
    text = re.sub(
        r"^\s*</?(?:tool_calls|invoke|parameter)\b[^>]*>?\s*$",
        "", text, flags=re.MULTILINE,
    )
    text = re.sub(
        r"^\s*<" + _P + r"</?(?:tool_calls|invoke|parameter)\b[^>]*>?\s*$",
        "", text, flags=re.MULTILINE,
    )
    return text


def _openai_to_provider(resp) -> ProviderResponse:
    """OpenAI Chat Completions response to the canonical block list.

    Endpoints such as DeepSeek leak XML into the content on a tool call, see _strip_leaked_tool_xml.
    """
    choice = resp.choices[0]
    message = choice.message
    blocks: list[dict] = []
    if message.content:
        content_text = _strip_leaked_tool_xml(message.content).strip()
        if content_text:
            blocks.append({"type": "text", "text": content_text})
    tool_calls = getattr(message, "tool_calls", None) or []
    for tc in tool_calls:
        try:
            fn_input = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            fn_input = {}
        blocks.append({
            "type": "tool_use",
            "id": tc.id,
            "name": tc.function.name,
            "input": fn_input,
        })
    return ProviderResponse(
        content=blocks,
        stop_reason=getattr(choice, "finish_reason", None),
        usage=_openai_chat_usage(getattr(resp, "usage", None)),
    )


class OpenAIProvider(LLMProvider):
    """OpenAI Chat Completions implementation, covering every OpenAI-compatible endpoint.

    Many agents (Tongyi Lingma, CodeGeeX, Doubao MarsCode and others) expose an OpenAI-compatible
    base_url, so passing base_url/api_key at construction connects directly.
    """

    def __init__(
        self,
        model: str,
        max_tokens: int,
        timeout: int = 300,
        base_url: str = "",
        api_key: str = "",
        temperature: float | None = None,
    ):
        super().__init__(model, max_tokens, timeout, temperature=temperature)
        if not api_key:
            log.warning(
                "%s 未配置 API key（OPENAI_API_KEY 环境变量），"
                "若端点需要认证请求将失败", type(self).__name__,
            )
        self._client = OpenAI(
            api_key=api_key or "sk-placeholder",  # placeholder only initializes the SDK, not a real credential
            base_url=base_url if base_url else None,
            timeout=timeout,
            max_retries=0,
        )

    def complete(self, system: str, messages: list[dict], tools: list[dict] | None) -> ProviderResponse:
        oai_tools = [_tool_to_openai(t) for t in tools] if tools else None
        oai_messages = _messages_to_openai(messages, system)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": oai_messages,
            "max_tokens": self.max_tokens,
        }
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if oai_tools:
            kwargs["tools"] = oai_tools
        resp = self._client.chat.completions.create(**kwargs)
        return _openai_to_provider(resp)

    def complete_multimodal(self, system: str, user_prompt: str, image_b64: str) -> str:
        content: list[dict] = [
            {"type": "text", "text": user_prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
        ]
        oai_messages: list[dict] = []
        if system:
            oai_messages.append({"role": "system", "content": system})
        oai_messages.append({"role": "user", "content": content})
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=oai_messages,
            max_tokens=self.max_tokens,
        )
        text = (resp.choices[0].message.content or "").strip()
        return ProviderResponse(
            content=[{"type": "text", "text": text}] if text else [],
            stop_reason=getattr(resp.choices[0], "finish_reason", None),
            usage=_openai_chat_usage(getattr(resp, "usage", None)),
        )


# ── OpenAI Responses API (Codex / OpenAI) ─────────────────

def _tool_to_responses(t: dict) -> dict:
    """Canonical tool definition to the Responses API tools format."""
    return {
        "type": "function",
        "name": t["name"],
        "description": t.get("description", ""),
        "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
    }


def _messages_to_responses(messages: list[dict], system: str) -> list[dict]:
    """Canonical messages to the Responses API input.

    Block mapping:
        text        -> input_text / output_text (by message role)
        tool_use    -> the assistant message's tool_calls (type=function_call)
        tool_result -> function_call_output inside the user message content
    """
    out: list[dict] = []
    if system:
        out.append({"role": "system", "content": [{"type": "input_text", "text": system}]})
    for m in messages:
        role = m["role"]
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": [{"type": "input_text", "text": content}]})
            continue
        if role == "assistant":
            text_parts = [b["text"] for b in content if b.get("type") == "text"]
            tool_uses = [b for b in content if b.get("type") == "tool_use"]
            msg: dict[str, Any] = {"role": "assistant", "content": []}
            for t in text_parts:
                msg["content"].append({"type": "output_text", "text": t})
            if tool_uses:
                msg["tool_calls"] = [
                    {
                        "type": "function_call",
                        "id": b["id"],
                        "call_id": b["id"],
                        "name": b["name"],
                        "arguments": json.dumps(b.get("input", {}), ensure_ascii=False),
                    }
                    for b in tool_uses
                ]
            out.append(msg)
        elif role == "user":
            blocks: list[dict] = []
            for b in content:
                if b.get("type") == "tool_result":
                    blocks.append({
                        "type": "function_call_output",
                        "call_id": b["tool_use_id"],
                        "output": b["content"],
                    })
                elif b.get("type") == "text":
                    blocks.append({"type": "input_text", "text": b["text"]})
            out.append({"role": "user", "content": blocks})
    return out


def _responses_to_provider(resp) -> ProviderResponse:
    """Responses API response to the canonical block list."""
    blocks: list[dict] = []
    output_text = getattr(resp, "output_text", None)
    if output_text:
        blocks.append({"type": "text", "text": output_text})
    for item in getattr(resp, "output", []) or []:
        if getattr(item, "type", "") == "function_call":
            try:
                fn_input = json.loads(item.arguments or "{}")
            except json.JSONDecodeError:
                fn_input = {}
            blocks.append({
                "type": "tool_use",
                "id": item.call_id or item.id,
                "name": item.name,
                "input": fn_input,
            })
    return ProviderResponse(
        content=blocks,
        stop_reason=getattr(resp, "status", None),
        usage=_openai_responses_usage(getattr(resp, "usage", None)),
    )


class ResponsesProvider(LLMProvider):
    """OpenAI Responses API implementation (the Codex / official OpenAI API generation).

    OpenAI-compatible endpoints of most agents do not support the Responses API, so this provider
    is for the official OpenAI or Codex scenario.
    """

    def __init__(
        self,
        model: str,
        max_tokens: int,
        timeout: int = 300,
        base_url: str = "",
        api_key: str = "",
        temperature: float | None = None,
    ):
        super().__init__(model, max_tokens, timeout, temperature=temperature)
        if not api_key:
            log.warning(
                "%s 未配置 API key（OPENAI_API_KEY 环境变量），"
                "若端点需要认证请求将失败", type(self).__name__,
            )
        self._client = OpenAI(
            api_key=api_key or "sk-placeholder",  # placeholder only initializes the SDK, not a real credential
            base_url=base_url if base_url else None,
            timeout=timeout,
            max_retries=0,
        )

    def complete(self, system: str, messages: list[dict], tools: list[dict] | None) -> ProviderResponse:
        resp_tools = [_tool_to_responses(t) for t in tools] if tools else None
        resp_input = _messages_to_responses(messages, system)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "input": resp_input,
            "max_output_tokens": self.max_tokens,
        }
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if resp_tools:
            kwargs["tools"] = resp_tools
        resp = self._client.responses.create(**kwargs)
        return _responses_to_provider(resp)

    def complete_multimodal(self, system: str, user_prompt: str, image_b64: str) -> str:
        content: list[dict] = [
            {"type": "input_image", "image_url": f"data:image/png;base64,{image_b64}"},
            {"type": "input_text", "text": user_prompt},
        ]
        input_msgs: list[dict] = [{"role": "user", "content": content}]
        if system:
            input_msgs.insert(0, {"role": "system", "content": [{"type": "input_text", "text": system}]})
        resp = self._client.responses.create(
            model=self.model,
            input=input_msgs,
            max_output_tokens=self.max_tokens,
        )
        text = (getattr(resp, "output_text", "") or "").strip()
        return ProviderResponse(
            content=[{"type": "text", "text": text}] if text else [],
            stop_reason=getattr(resp, "status", None),
            usage=_openai_responses_usage(getattr(resp, "usage", None)),
        )


# ── Claude Code CLI relay implementation ───────────────────────

def _claude_cli_usage(usage: dict) -> dict:
    """Claude Code JSON usage to the project's canonical usage fields."""
    if not usage:
        return {}
    return _normalize_usage(
        usage.get("input_tokens", 0),
        usage.get("output_tokens", 0),
        usage.get("cache_read_input_tokens", 0),
        usage.get("cache_creation_input_tokens", 0),
    )


class ClaudeCLIProvider(LLMProvider):
    """Use the Claude Code CLI as a tool-less relay model.

    The CLI returns only canonical text/tool_use. All business tools are still executed by
    client.py's tool-use loop and LocalToolExecutor, so `claude -p` does not block during
    kg_server cold start or the tool-permission stage.
    """

    def __init__(
        self,
        model: str,
        max_tokens: int,
        timeout: int = 180,
        temperature: float | None = None,
        *,
        command: str = "claude",
        max_concurrent: int = 2,
        transport_retries: int = 2,
        retry_delay: float = 2.0,
        max_output_tokens: int = 16384,
        effort: str = "",
        bare: bool = False,
        limit_internal_turns: bool = True,
        image_transport: str = "read",
        safe_mode: bool = True,
        no_session_persistence: bool = True,
        runner=None,
    ):
        super().__init__(model, max_tokens, timeout, temperature=temperature)
        from Agent.claude_cli.cli_runner import ClaudeCLIRunner

        self.image_transport = (image_transport or "read").strip().lower()
        if self.image_transport not in {"read", "stream-json"}:
            raise ValueError(
                f"CLAUDE_CLI_IMAGE_TRANSPORT 仅支持 read|stream-json，收到 {image_transport!r}"
            )

        self._runner = runner or ClaudeCLIRunner(
            command=command,
            timeout=timeout,
            max_concurrent=max_concurrent,
            retries=transport_retries,
            retry_delay=retry_delay,
            max_output_tokens=max_output_tokens,
            effort=effort,
            bare=bare,
            limit_internal_turns=limit_internal_turns,
            safe_mode=safe_mode,
            no_session_persistence=no_session_persistence,
        )
        if temperature is not None:
            log.warning("Claude CLI 不提供稳定的 temperature 参数，已忽略 LLM_TEMPERATURE")
        if max_tokens:
            log.debug(
                "Claude CLI 输出预算: 阶段=%d，子进程实际上限=%d",
                max_tokens, getattr(self._runner, "max_output_tokens", max_output_tokens),
            )

    def _invoke_and_parse(
        self,
        *,
        prompt: str,
        system_prompt: str,
        schema: str,
        allow_image_read: bool = False,
        cwd: str | Path | None = None,
        stream_message: dict | None = None,
    ) -> tuple[list[dict], dict, dict]:
        from Agent.claude_cli.cli_runner import CLICapabilityError, CLITransportError
        from Agent.claude_cli.relay_protocol import (
            RelayProtocolError,
            parse_relay_content,
            parse_structured_payload,
        )

        last_error: Exception | None = None
        for attempt in range(self._runner.attempts):
            try:
                result = self._runner.invoke(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    schema=schema,
                    model=self.model,
                    allow_image_read=allow_image_read,
                    cwd=cwd,
                    stream_message=stream_message,
                )
                payload = parse_structured_payload(result.structured)
                blocks = parse_relay_content(payload)
                metadata = dict(result.metadata)
                metadata["image_transport"] = (
                    self.image_transport if allow_image_read or stream_message is not None else ""
                )
                return blocks, _claude_cli_usage(result.usage), metadata
            except CLICapabilityError:
                # install/version/isolation capability will not recover through a retry, so report a configuration error directly.
                raise
            except (CLITransportError, RelayProtocolError) as exc:
                last_error = exc
                if attempt + 1 >= self._runner.attempts:
                    raise
                delay = self._runner.retry_delay * (2 ** attempt)
                log.warning(
                    "Claude CLI 传话失败（第 %d/%d 次）: %s；%.1fs 后重试同一请求",
                    attempt + 1, self._runner.attempts, exc, delay,
                )
                if delay:
                    time.sleep(delay)
        raise RuntimeError(f"Claude CLI 传话失败: {last_error}")

    def complete(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict] | None,
    ) -> ProviderResponse:
        from Agent.claude_cli.relay_protocol import (
            build_relay_prompt,
            build_relay_system_prompt,
            schema_json,
        )

        blocks, usage, metadata = self._invoke_and_parse(
            prompt=build_relay_prompt(messages, tools),
            system_prompt=build_relay_system_prompt(system),
            schema=schema_json(),
        )
        stop_reason = "tool_use" if any(b.get("type") == "tool_use" for b in blocks) else "end_turn"
        return ProviderResponse(
            content=blocks, stop_reason=stop_reason, usage=usage, metadata=metadata,
        )

    def complete_multimodal(
        self,
        system: str,
        user_prompt: str,
        image_b64: str,
    ) -> ProviderResponse:
        import base64
        import binascii

        from Agent.claude_cli.relay_protocol import (
            RelayProtocolError,
            build_multimodal_system_prompt,
            text_schema_json,
        )

        try:
            image_bytes = base64.b64decode(image_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise RelayProtocolError(f"多模态输入不是合法 base64：{exc}") from exc
        if not image_bytes:
            raise RelayProtocolError("多模态图片为空")

        if self.image_transport == "stream-json":
            stream_message = {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": image_b64,
                            },
                        },
                        {"type": "text", "text": user_prompt},
                    ],
                },
                "parent_tool_use_id": None,
                "session_id": "default",
            }
            blocks, usage, metadata = self._invoke_and_parse(
                prompt="",
                system_prompt=build_multimodal_system_prompt(system),
                schema=text_schema_json(),
                stream_message=stream_message,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="arkui-claude-image-") as tmp:
                image_path = Path(tmp) / "input.png"
                image_path.write_bytes(image_bytes)
                prompt = (
                    f"请先用 Read 读取且只读取这张图片：{image_path.resolve()}\n\n"
                    f"然后完成以下任务：\n{user_prompt}"
                )
                blocks, usage, metadata = self._invoke_and_parse(
                    prompt=prompt,
                    system_prompt=build_multimodal_system_prompt(system),
                    schema=text_schema_json(),
                    allow_image_read=True,
                    cwd=tmp,
                )
        if len(blocks) != 1 or blocks[0].get("type") != "text":
            raise RelayProtocolError("多模态 CLI 必须返回唯一 text block")
        return ProviderResponse(
            content=blocks, stop_reason="end_turn", usage=usage, metadata=metadata,
        )
