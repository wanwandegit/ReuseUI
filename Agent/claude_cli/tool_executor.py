"""Tool executor abstraction, decoupling tool execution from LLM orchestration.

Design goal: tool execution is pluggable, so moving to a different agent tool
only requires swapping the executor.
- LocalToolExecutor: local Python implementation (the current default)
- AgentToolExecutor: proxies to an agent tool's built-in capabilities (Codex or a domestic agent)

Two layers:
  General tools (read_file / edit_file / write_file / grep / glob / bash)
    -> can be proxied to the agent tool or implemented locally
  Domain tools (kg_query)
    -> keep the custom implementation; agent tools have no equivalent
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Project root: this file is Agent/claude_cli/tool_executor.py, so go up three levels
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# ── Tool definitions (JSON Schema, for LLM injection) ────────────────

KG_QUERY_TOOL = {
    "name": "kg_query",
    "description": (
        "查询 ArkUI/OpenHarmony 组件知识图谱，获取精确的组件 API 信息。"
        "包括：组件属性名及类型、事件回调签名、枚举值、import 路径、"
        "struct 方法等。对不确定的组件属性/事件/类型，先查询真实 API 再编写代码，禁止臆造。"
        "通用属性（width/height/padding/margin 等）可直接使用，无需查询。"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "查询问题，如 'List 组件的 divider 属性类型'、'Button onClick 事件签名'、'Stack 组件 zIndex 属性'",
            },
        },
        "required": ["question"],
    },
}

READ_FILE_TOOL = {
    "name": "read_file",
    "description": (
        "读取项目中的文件内容。支持 .ets / .ts / .json / .json5 / .css / .html 等源码文件。"
        "路径相对项目根目录（如 entry/src/main/ets/pages/HomePage.ets）。"
        "可指定 offset/limit 只读文件的一部分（行范围），避免大文件全量读取。"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "相对项目根目录的文件路径，如 entry/src/main/ets/pages/LoginPage.ets",
            },
            "offset": {
                "type": "integer",
                "description": "起始行号（从 1 开始，含），默认 1 = 从头读",
            },
            "limit": {
                "type": "integer",
                "description": "最多读取的行数（含 offset 起始行）。大文件建议 limit ≤ 500 行",
            },
        },
        "required": ["path"],
    },
}

EDIT_FILE_TOOL = {
    "name": "edit_file",
    "description": (
        "对项目中的文件做精确字符串替换修改。old_string 必须精确匹配文件中"
        "现有内容且唯一，new_string 为替换后的内容。替换失败会返回原因，"
        "请先用 read_file 确认当前内容。"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "相对项目根目录的文件路径，如 entry/src/main/ets/pages/LoginPage.ets",
            },
            "old_string": {
                "type": "string",
                "description": "要替换的精确原文（必须唯一存在于文件中）",
            },
            "new_string": {
                "type": "string",
                "description": "替换后的新内容",
            },
        },
        "required": ["path", "old_string", "new_string"],
    },
}

WRITE_FILE_TOOL = {
    "name": "write_file",
    "description": "用指定内容覆盖写入文件（用于创建新文件或整体重写整个文件）。",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "相对项目根目录的文件路径，如 entry/src/main/ets/pages/LoginPage.ets",
            },
            "content": {
                "type": "string",
                "description": "完整的文件内容",
            },
        },
        "required": ["path", "content"],
    },
}

GREP_TOOL = {
    "name": "grep",
    "description": (
        "在项目目录中搜索文本模式（支持正则）。返回匹配的文件路径和行号列表。"
        "用于查找特定 API 调用、组件引用、模式出现位置等。"
        "支持多个模式（用正则交替，如 'Button|TextInput'）和忽略目录。"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "要搜索的文本模式（Python 正则表达式，多模式用 '|' 连接）",
            },
            "include": {
                "type": "string",
                "description": "文件 glob 模式，如 '*.ets'、'*.json'，默认所有源码文件",
            },
            "exclude_dirs": {
                "type": "string",
                "description": "要忽略的目录名，逗号分隔，如 'node_modules,.git'。默认忽略 node_modules/.git/__pycache__/.claude/build/.hvigor",
            },
            "path": {
                "type": "string",
                "description": "限定搜索范围的相对项目根目录路径（文件或目录），如 'entry/src/main/ets/components'。不传时搜整个项目目录",
            },
        },
        "required": ["pattern"],
    },
}

GLOB_TOOL = {
    "name": "glob",
    "description": "按 glob 模式查找项目中的文件路径。用于发现项目结构、查找特定文件。",
    "input_schema": {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "glob 模式，如 '**/*.ets'、'**/pages/*.ets'、'**/*.json5'",
            },
            "path": {
                "type": "string",
                "description": "限定查找范围的相对项目根目录路径（文件或目录），如 'entry/src/main/ets'。不传时查整个项目目录",
            },
        },
        "required": ["pattern"],
    },
}

# bash tool definition (kept, but not injected into the LLM tool set by default; see the COMMON_TOOLS comment)
BASH_TOOL = {
    "name": "bash",
    "description": (
        "执行 shell 命令（如编译、运行脚本、文件操作）。命令在项目根目录下执行。"
        "注意：此工具会实际执行命令，请确保命令安全且不会造成破坏。"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "要执行的 shell 命令",
            },
            "timeout": {
                "type": "integer",
                "description": "超时时间（秒），默认 30",
            },
        },
        "required": ["command"],
    },
}

# Default tool group (generation stage): KG query only
DEFAULT_TOOLS = [KG_QUERY_TOOL]

# General tool group (repair stage and later): KG query + file read/write + search
# Note: the bash definition is kept but is not in the default tool set (the LLM
# will not call it on its own). Call it explicitly from code with
# executor.execute("bash", ...) when needed.
COMMON_TOOLS = [
    KG_QUERY_TOOL,
    READ_FILE_TOOL,
    EDIT_FILE_TOOL,
    WRITE_FILE_TOOL,
    GREP_TOOL,
    GLOB_TOOL,
]


# ── Safe relative-path resolution inside the project directory ────────

# File suffixes allowed for reading and writing
_ALLOWED_SUFFIXES = frozenset({
    ".ets", ".ts", ".js", ".json", ".json5", ".css", ".html", ".hml",
    ".txt", ".md", ".xml", ".yaml", ".yml", ".properties",
})


def _safe_resolve(project_dir: str, rel_path: str) -> Path | None:
    """Resolve a relative path safely: it must stay inside project_dir and have an allowed suffix, otherwise return None."""
    if not project_dir or not rel_path:
        return None
    root = Path(project_dir).resolve()
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if target.suffix not in _ALLOWED_SUFFIXES:
        return None
    return target


def _pick_args(input: dict, names: tuple[str, ...], defaults: dict) -> dict | str:
    """Extract tool arguments by whitelist.

    - Unknown arguments (hallucinated arguments outside the schema) are silently
      ignored and logged at debug level.
    - A whitelisted argument that is missing and has no default returns an error
      message, handed back to the model as a tool_result so it can correct
      itself, instead of raising TypeError and breaking the whole API call.
    - A None default marks an optional argument: omit it from kwargs when absent.
    """
    kwargs: dict = {}
    for k in names:
        if k in input and input[k] is not None:
            kwargs[k] = input[k]
        elif k in defaults:
            if defaults[k] is not None:
                kwargs[k] = defaults[k]
            # A None default means an optional argument: omit it
        else:
            return f"（错误：{k} 为必需参数）"
    unknown = set(input) - set(names)
    if unknown:
        log.debug("tool 参数白名单过滤: 忽略未知参数 %s", sorted(unknown))
    return kwargs


# ── kg_query execution (custom, no agent-tool equivalent) ────────

def _execute_kg_query(question: str) -> str:
    """Query the knowledge graph through kg_server and return a condensed text result for the model."""
    import sys as _sys
    _kg_scripts = str(_PROJECT_ROOT / "Skills" / "kg-query" / "scripts")
    if _kg_scripts not in _sys.path:
        _sys.path.insert(0, _kg_scripts)
    _rag_src = str(_PROJECT_ROOT / "RAG_System" / "src")
    _rag_root = str(_PROJECT_ROOT / "RAG_System")
    for _p in (_rag_root, _rag_src):
        if _p not in _sys.path:
            _sys.path.insert(0, _p)

    try:
        import kg_query as _kg
        result = _kg._http_retrieve(question, top_k=5, timeout=30)
        parts = []
        for r in result.get("results", []):
            title = r.get("title", "")
            node_type = r.get("node_type", "")
            text = r.get("text", "")
            parts.append(f"【{title}】({node_type})\n{text[:2000]}")
        formatted = "\n\n".join(parts) if parts else "（未检索到相关文档）"
        meta = result.get("meta", {})
        summary = (
            f"查询：{result.get('question', question)}\n"
            f"意图：{result.get('intent', 'unknown')}\n"
            f"检索到 {len(result.get('results', []))} 条结果"
        )
        if meta.get("elapsed_sec"):
            summary += f"，耗时 {meta['elapsed_sec']:.1f}s"
        return f"{summary}\n\n{formatted}"
    except Exception as e:
        log.warning("kg_query 执行失败: %s", e)
        return f"（知识图谱查询失败：{e}）"


# ── ToolExecutor abstraction ──────────────────────────────────────

class ToolExecutor(ABC):
    """Tool executor abstraction. Every executor implements this interface."""

    @abstractmethod
    def execute(self, name: str, input: dict) -> str:
        """Execute a tool call and return its result text."""

    @abstractmethod
    def get_tool_definitions(self) -> list[dict]:
        """Return the tool definitions this executor supports (JSON Schema format)."""


class LocalToolExecutor(ToolExecutor):
    """Local Python implementation: all tools run in the current process.

    General tools (read_file / edit_file / write_file / grep / glob) are
    implemented in local Python. Domain tools (kg_query) keep the custom
    implementation.
    """

    def __init__(self, project_dir: str = ""):
        self.project_dir = project_dir

    def execute(self, name: str, input: dict) -> str:
        if name == "kg_query":
            return _execute_kg_query(**input)
        # Extract arguments per the tool whitelist: the model occasionally
        # hallucinates arguments outside the schema (for example passing path to
        # grep, which is supported, or offset, which is not). Unknown arguments
        # are silently ignored and logged at debug level rather than raising
        # TypeError and breaking the whole API call, which once caused a 20s
        # retry and wasted the entire output.
        if name == "read_file":
            args = _pick_args(input, ("path", "offset", "limit"),
                              {"path": "", "offset": None, "limit": None})
            return self._read_file(**args) if isinstance(args, dict) else args
        if name == "edit_file":
            args = _pick_args(input, ("path", "old_string", "new_string"), {})
            return self._edit_file(**args) if isinstance(args, dict) else args
        if name == "write_file":
            args = _pick_args(input, ("path", "content"), {})
            return self._write_file(**args) if isinstance(args, dict) else args
        if name == "grep":
            args = _pick_args(
                input, ("pattern", "include", "exclude_dirs", "path"),
                {"include": "", "exclude_dirs": "", "path": ""},
            )
            return self._grep(**args) if isinstance(args, dict) else args
        if name == "glob":
            args = _pick_args(input, ("pattern", "path"), {"path": ""})
            return self._glob(**args) if isinstance(args, dict) else args
        # bash is not injected into the LLM tool set but stays callable from code
        # via execute("bash", ...)
        if name == "bash":
            args = _pick_args(input, ("command", "timeout"), {"timeout": 30})
            return self._bash(**args) if isinstance(args, dict) else args
        log.warning("未知 tool: %s", name)
        return f"（未知 tool：{name}）"

    def get_tool_definitions(self) -> list[dict]:
        return list(COMMON_TOOLS)

    # ── File read/write ──────────────────────────────────────────────

    def _read_file(self, path: str, offset: int | None = None, limit: int | None = None) -> str:
        """Read a file inside the project. Supports a line range (offset is 1-based and inclusive, limit is the maximum number of lines)."""
        target = _safe_resolve(self.project_dir, path)
        if target is None:
            return f"（错误：非法路径 {path}，必须为项目内源码文件）"
        if not target.is_file():
            return f"（错误：文件不存在：{path}）"
        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            return f"（错误：读取失败：{e}）"

        total = len(lines)
        # No line range: return everything (hint at the total line count for large files)
        if offset is None and limit is None:
            if total > 1000:
                return (
                    f"（文件共 {total} 行，为节省 token 建议用 offset/limit 分段读取）\n\n"
                    + "\n".join(lines[:500])
                    + f"\n\n...（截断，剩余 {total - 500} 行未显示，可用 offset={501} 继续）"
                )
            return "\n".join(lines)

        # Line range: offset is 1-based and inclusive, limit is the maximum number of lines
        start = max(int(offset or 1), 1)
        end = total
        if limit is not None:
            lim = int(limit)
            if lim > 0:
                end = min(total, start + lim - 1)
        if start > total:
            return f"（文件共 {total} 行，offset={start} 超出范围）"
        segment = lines[start - 1:end]
        return (
            f"（第 {start}–{end} 行 / 共 {total} 行）\n"
            + "\n".join(f"{start + i}: {seg}" for i, seg in enumerate(segment))
        )

    def _edit_file(self, path: str, old_string: str, new_string: str) -> str:
        """Modify a file by exact string replacement. old_string must be unique."""
        target = _safe_resolve(self.project_dir, path)
        if target is None:
            return f"（错误：非法路径 {path}，必须为项目内源码文件）"
        if not target.is_file():
            return f"（错误：文件不存在：{path}）"
        try:
            content = target.read_text(encoding="utf-8")
        except OSError as e:
            return f"（错误：读取失败：{e}）"
        count = content.count(old_string)
        if count == 0:
            return "（错误：old_string 未在文件中找到，请用 read_file 确认当前内容后重试）"
        if count > 1:
            return f"（错误：old_string 在文件中出现 {count} 次，请包含更多上下文使其唯一）"
        target.write_text(content.replace(old_string, new_string, 1), encoding="utf-8")
        return "修改成功"

    def _write_file(self, path: str, content: str) -> str:
        """Overwrite a file (create a new one or rewrite it entirely)."""
        target = _safe_resolve(self.project_dir, path)
        if target is None:
            return f"（错误：非法路径 {path}，必须为项目内源码文件）"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"写入成功（{len(content)} 字符）"

    # ── Search tools ─────────────────────────────────────────────────

    def _grep(self, pattern: str, include: str = "", exclude_dirs: str = "", path: str = "") -> str:
        """Search the project directory for a text pattern (regex, multiple patterns joined with |, and ignored directories).

        path is optional: restrict the search to a file or directory inside the
        project (relative to the project root).
        """
        root = Path(self.project_dir).resolve() if self.project_dir else Path.cwd()
        if not root.is_dir():
            return f"（错误：项目目录不存在：{root}）"

        try:
            compiled = re.compile(pattern, re.MULTILINE)
        except re.error as e:
            return f"（错误：正则表达式无效：{e}）"

        # Restrict by path (the LLM often passes path out of Claude Code habit; the schema declares support)
        search_root = root
        single_file: Path | None = None
        if path:
            candidate = (root / path).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                return f"（错误：path 超出项目目录：{path}）"
            if candidate.is_file():
                search_root, single_file = candidate.parent, candidate
            elif candidate.is_dir():
                search_root = candidate
            else:
                return f"（错误：path 不存在：{path}）"

        # Default ignored directories plus any extra ones from the caller
        exclude_dirs_set = {"node_modules", ".git", "__pycache__", ".claude", "build", ".hvigor"}
        if exclude_dirs:
            for d in exclude_dirs.split(","):
                d = d.strip()
                if d:
                    exclude_dirs_set.add(d)

        # By default match files with any allowed suffix
        if single_file is not None:
            files = [single_file]
        elif include:
            files = list(search_root.rglob(include))
        else:
            files = []
            for ext in _ALLOWED_SUFFIXES:
                files.extend(search_root.rglob(f"*{ext}"))

        files = [f for f in files
                 if f.is_file()
                 and not any(p in exclude_dirs_set for p in f.relative_to(root).parts)]

        results: list[str] = []
        for f in sorted(files)[:50]:  # search at most 50 files
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if compiled.search(line):
                    rel = f.relative_to(root)
                    results.append(f"{rel}:{lineno}: {line.strip()[:200]}")
                    if len(results) >= 100:  # at most 100 results
                        break
            if len(results) >= 100:
                break

        if not results:
            return f"（在 {root} 中未找到匹配 '{pattern}' 的结果）"
        return f"找到 {len(results)} 处匹配：\n" + "\n".join(results)

    def _glob(self, pattern: str, path: str = "") -> str:
        """Find file paths in the project by a glob pattern.

        path is optional: restrict the search to a file or directory inside the
        project (relative to the project root).
        """
        root = Path(self.project_dir).resolve() if self.project_dir else Path.cwd()
        if not root.is_dir():
            return f"（错误：项目目录不存在：{root}）"

        search_root = root
        if path:
            candidate = (root / path).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                return f"（错误：path 超出项目目录：{path}）"
            if candidate.is_file():
                rel = candidate.relative_to(root)
                return f"找到 1 个文件：\n{rel}"
            if not candidate.is_dir():
                return f"（错误：path 不存在：{path}）"
            search_root = candidate

        exclude_dirs = {"node_modules", ".git", "__pycache__", ".claude", "build", ".hvigor"}
        files = list(search_root.rglob(pattern))
        files = [f for f in files
                 if f.is_file()
                 and not any(p in exclude_dirs for p in f.relative_to(root).parts)]

        if not files:
            return f"（在 {search_root.relative_to(root) if search_root != root else root} 中未找到匹配 '{pattern}' 的文件）"
        rels = [str(f.relative_to(root)) for f in sorted(files)]
        return f"找到 {len(rels)} 个文件：\n" + "\n".join(rels)

    # ── Shell command ────────────────────────────────────────────────

    def _bash(self, command: str, timeout: int = 30) -> str:
        """Run a shell command and return its output."""
        cwd = Path(self.project_dir).resolve() if self.project_dir else Path.cwd()
        try:
            r = subprocess.run(
                command,
                shell=True,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            out = r.stdout.strip()
            err = r.stderr.strip()
            parts = []
            if out:
                # Truncate when the output is too long
                if len(out) > 5000:
                    out = out[:5000] + f"\n...（输出截断，共 {len(out)} 字符）"
                parts.append(out)
            if err:
                if len(err) > 2000:
                    err = err[:2000] + f"\n...（错误输出截断，共 {len(err)} 字符）"
                parts.append(f"STDERR:\n{err}")
            if r.returncode != 0:
                parts.append(f"（退出码: {r.returncode}）")
            return "\n".join(parts) if parts else "（命令执行完毕，无输出）"
        except subprocess.TimeoutExpired:
            return f"（错误：命令执行超时（{timeout}s））"
        except OSError as e:
            return f"（错误：命令执行失败：{e}）"


class AgentToolExecutor(ToolExecutor):
    """Proxy to an agent tool's built-in capabilities.

    General tools (read_file / edit_file / write_file / grep / glob / bash) are
    provided by the target agent tool (for example the Read/Edit/Write/Bash/
    Grep/Glob of the Claude Code CLI). Domain tools (kg_query) keep the local
    custom implementation.

    Each agent tool implements the concrete calls by subclassing and overriding
    the relevant methods.
    """

    def __init__(self, project_dir: str = ""):
        self.project_dir = project_dir

    def execute(self, name: str, input: dict) -> str:
        if name == "kg_query":
            return _execute_kg_query(**input)
        # Subclasses implement the concrete proxying below
        return self._dispatch(name, input)

    @abstractmethod
    def _dispatch(self, name: str, input: dict) -> str:
        """Proxy a tool call to the target agent tool."""

    def get_tool_definitions(self) -> list[dict]:
        return list(COMMON_TOOLS)