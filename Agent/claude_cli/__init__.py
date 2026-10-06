"""Unified LLM orchestration and tool-execution package.

Core components:
- ClaudeCLI: wrapper around one LLM call (tool-use loop, retries, truncation detection)
- ToolExecutor: tool-execution abstraction (LocalToolExecutor / AgentToolExecutor)
- LLMProvider: backend abstraction (Anthropic / OpenAI / Responses / Claude CLI relay)
"""
