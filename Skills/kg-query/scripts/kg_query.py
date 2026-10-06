#!/usr/bin/env python3
"""Knowledge-graph and vector-database retrieval CLI.

Retrieves UI framework documentation from the knowledge graph and the vector database and
prints structured JSON, for use by Skills of CLI tools such as Claude Code and Trae.

Usage:
    python kg_query.py "List组件的属性有哪些"
    python kg_query.py "Button onClick 事件签名" --top-k 10
    python kg_query.py "Navigation组件的API" --mode graph
    python kg_query.py "如何使用Tabs组件" --health  # check service availability first
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import sys
import time

# ── Force UTF-8 output on Windows terminals ────────────────────────
# The default Windows terminal encoding is GBK (cp936), so Chinese UTF-8 output would be
# garbled. Rebinding stdout/stderr to UTF-8 does not affect the --json pipe or programmatic
# callers.
if sys.platform == "win32":
    for _attr in ("stdout", "stderr"):
        _stream = getattr(sys, _attr)
        if _stream and hasattr(_stream, "buffer"):
            setattr(sys, _attr, io.TextIOWrapper(
                _stream.buffer, encoding="utf-8", errors="replace",
                line_buffering=True,
            ))

# ── Path fixup: make RAG_System/src importable ───────────────────
# The script lives at Skills/kg-query/scripts/kg_query.py, three levels below the project root
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_SCRIPT_DIR)))  # ReuseUI/
_RAG_ROOT = os.path.join(_PROJECT_ROOT, "RAG_System")
_RAG_SRC = os.path.join(_RAG_ROOT, "src")

for _p in (_RAG_ROOT, _RAG_SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# RAG_System's .env (only for configuration such as KG_SERVER_PORT; retrieval is not
# initialized in this process)
_env_file = os.path.join(_RAG_ROOT, ".env")
if os.path.exists(_env_file):
    from dotenv import load_dotenv
    load_dotenv(_env_file, override=False)
# Project-root .env with override=True: matches kg_server so KG_SERVER_PORT and keys share one source
_root_env_file = os.path.join(_PROJECT_ROOT, ".env")
if os.path.exists(_root_env_file):
    from dotenv import load_dotenv
    load_dotenv(_root_env_file, override=True)


# ── Persistent service address ─────────────────────────────────────
# kg_server.py (RAG_System/scripts/kg_server.py) provides persistent retrieval so that
# every skill call does not cold-start the bge model. The port matches kg_server's default
# of 8089.


def _kg_server_url() -> str:
    port = os.getenv("KG_SERVER_PORT", "8089")
    host = os.getenv("KG_SERVER_HOST", "127.0.0.1")
    return f"http://{host}:{port}"


# ── kg_server process management (lazy spawn) ─────────────────

def _kg_server_script() -> str:
    """Absolute path of kg_server.py: <project root>/RAG_System/scripts/kg_server.py"""
    return os.path.join(_RAG_ROOT, "scripts", "kg_server.py")


def _pid_file() -> str:
    """PID file path. It lives in the user home directory so that one service instance is
    shared across projects.

    The file holds a single line, pid:port; the port confirms the PID belongs to this
    port's service.
    """
    return os.path.join(os.path.expanduser("~"), ".kg_server.pid")


def _read_pid() -> tuple[int, str] | tuple[None, None]:
    """Read the PID file and return (pid, port_labeled). A missing or corrupt file returns (None, None)."""
    path = _pid_file()
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, encoding="utf-8") as f:
            line = f.readline().strip()
        # Format: pid:port
        if ":" in line:
            pid_str, port = line.split(":", 1)
            return int(pid_str), port.strip()
        return int(line), None
    except (ValueError, OSError):
        return None, None


def _write_pid(pid: int, port: str) -> None:
    try:
        with open(_pid_file(), "w", encoding="utf-8") as f:
            f.write(f"{pid}:{port}\n")
    except OSError:
        pass


def _clear_pid() -> None:
    try:
        os.remove(_pid_file())
    except OSError:
        pass


def _is_process_alive(pid: int) -> bool:
    """Cross-platform check of whether the process for a PID is alive."""
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            # Windows: check with tasklist (os.kill(pid, 0) has a different meaning on Windows)
            import subprocess as _sp
            r = _sp.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                        capture_output=True, text=True, timeout=5)
            return str(pid) in r.stdout
        else:
            os.kill(pid, 0)
            return True
    except (OSError, Exception):
        return False


def _probe_health(timeout: float = 2.0) -> bool:
    """Probe /health and report whether it is healthy. Timeout, connection refused, and any non-healthy status all return False."""
    import urllib.request
    url = f"{_kg_server_url()}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
            return d.get("status") == "healthy"
    except Exception:
        return False


def _ensure_server(spawn_timeout: int = 120) -> None:
    """Ensure kg_server is running: spawn it if the health probe fails, then poll until
    healthy.

    Strategy:
    1. Probe /health (2s timeout); return on success.
    2. On failure, read the PID file. If the process is alive it is starting up or stuck,
       so keep polling.
    3. If the process does not exist, spawn a new detached process and write the PID file.
    4. Poll /health until healthy, exiting with an error after the spawn_timeout.

    There is no fallback: if the service cannot start, the script exits non-zero, because
    falling back to in-process retrieval would reintroduce the cold start.

    Progress is printed to stderr so the caller knows the first cold start is waiting for
    the bge model to load (about 30-60s).
    """
    port = os.getenv("KG_SERVER_PORT", "8089")

    if _probe_health():
        return

    pid, port_labeled = _read_pid()
    needs_spawn = True
    if pid and _is_process_alive(pid):
        # Process is alive but /health is not ready yet, likely still starting up
        needs_spawn = False
        print(f"[kg-query] kg_server 启动中（PID {pid}），等待 bge 加载...",
              file=sys.stderr, flush=True)
    else:
        # No process (or a stale PID): spawn one
        script = _kg_server_script()
        if not os.path.exists(script):
            print(json.dumps({
                "error": f"kg_server.py 不存在: {script}",
                "hint": "检查 RAG_System/scripts/kg_server.py 是否就位",
            }, ensure_ascii=False), file=sys.stderr)
            sys.exit(2)

        env = os.environ.copy()
        env.setdefault("KG_SERVER_PORT", port)
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")

        import subprocess
        print(f"[kg-query] kg_server 未运行，自动拉起中（首次冷启动约 30-60s 加载 bge）...",
              file=sys.stderr, flush=True)

        kwargs = dict(
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        if sys.platform == "win32":
            # DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP detaches it to run in the background
            kwargs["creationflags"] = 0x00000008 | 0x00000200
            kwargs["close_fds"] = True
        else:
            kwargs["start_new_session"] = True
            kwargs["close_fds"] = True

        try:
            proc = subprocess.Popen([sys.executable, script], **kwargs)
        except OSError as e:
            print(json.dumps({"error": f"拉起 kg_server 失败: {e}"},
                             ensure_ascii=False), file=sys.stderr)
            sys.exit(2)

        pid = proc.pid
        _write_pid(pid, port)
        print(f"[kg-query] kg_server 后台启动（PID {pid}, port {port}）",
              file=sys.stderr, flush=True)

    # Poll until healthy
    deadline = time.monotonic() + spawn_timeout
    last_msg = 0.0
    while time.monotonic() < deadline:
        if _probe_health(timeout=3.0):
            print("[kg_query] kg_server 就绪，开始检索。", file=sys.stderr, flush=True)
            return
        elapsed = int(time.monotonic() - (deadline - spawn_timeout))
        if elapsed - last_msg >= 10:
            print(f"[kg_query] 仍在等待 kg_server 就绪...({elapsed}s)",
                  file=sys.stderr, flush=True)
            last_msg = elapsed
        time.sleep(2)

    print(json.dumps({
        "error": f"kg_server 启动超时（{spawn_timeout}s 未就绪）",
        "hint": f"手动排查: python {_kg_server_script()}，观察报错",
    }, ensure_ascii=False), file=sys.stderr)
    sys.exit(2)


# ── HTTP retrieval ───────────────────────────────────────────


def _http_retrieve(question: str, top_k: int = 3, max_hops: int = 1,
                   mode: str = "hybrid", timeout: int = 60, lib: str = "") -> dict:
    """Call the persistent kg_server endpoints for retrieval.

    - By default it uses /skill-retrieve (a skill structure returning intent/entities/meta).
    - With the environment variable KG_QUERY_NO_LLM=1 it uses /retrieve (a flat,
      retrieval-only structure).

    Query understanding is rule-based by default and costs no model call; only with
    RAG_QU_LLM=1 does it additionally run an LLM intent-understanding pass (milliseconds to
    tens of seconds). The /retrieve endpoint forces the rule layer, so KG_QUERY_NO_LLM=1 is
    a path that guarantees no LLM call and a fast return: in a RAG_QU_LLM=1 A/B it is the
    arm that measures pure retrieval while bypassing the LLM layer.

    If the service is unavailable it is started automatically (lazy spawn); there is no
    fallback to in-process retrieval. The return structure matches the original do_retrieve
    ({question, intent, entities, results, meta}).
    timeout: HTTP request timeout in seconds (default 60).
    """
    import urllib.request
    import urllib.error

    _ensure_server()  # lazy spawn: start kg_server in the background if the health probe fails

    use_no_llm = os.getenv("KG_QUERY_NO_LLM") == "1"
    endpoint = "/retrieve" if use_no_llm else "/skill-retrieve"

    payload = json.dumps({
        "question": question,
        "top_k": top_k,
        "max_hops": max_hops,
        "mode": mode,
        "lib": lib,
    }, ensure_ascii=False).encode("utf-8")

    url = f"{_kg_server_url()}{endpoint}"
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if use_no_llm:
                # /retrieve has a different shape: entities is list[str], with no meta or
                # intent_confidence. Normalize it to the /skill-retrieve-compatible structure.
                ents = [
                    {"name": e, "type": "unknown"}
                    for e in (data.get("entities") or [])
                ]
                results = data.get("results") or []
                data = {
                    "question": question,
                    "intent": data.get("intent") or "unknown",
                    "intent_confidence": 0.0,
                    "entities": ents,
                    "results": results,
                    "meta": {
                        "mode": mode,
                        "top_k": top_k,
                        "max_hops": max_hops,
                        "vector_hits": sum(1 for r in results if r.get("source") == "vector"),
                        "graph_hits": sum(1 for r in results if r.get("source") == "graph"),
                        "fused_hits": len(results),
                        "elapsed_sec": 0.0,
                    },
                }
            return data
    except urllib.error.URLError as e:
        print(json.dumps({
            "error": f"kg_server 不可达 ({_kg_server_url()}): {e.reason}",
            "hint": f"手动排查: python {_kg_server_script()}",
        }, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(json.dumps({"error": f"kg_server 调用失败: {e}"}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(3)


def _http_health() -> dict:
    """Call the /health endpoint of the persistent kg_server."""
    import urllib.request

    url = f"{_kg_server_url()}/health"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"status": "unhealthy", "error": str(e),
                "hint": "请先启动常驻检索服务: python RAG_System/scripts/kg_server.py"}


# ── Retrieval modes (HTTP forwarding) ─────────────────────────────


async def do_retrieve(question: str, top_k: int = 3, max_hops: int = 1,
                      mode: str = "hybrid", timeout: int = 60, lib: str = "") -> dict:
    """Retrieval entry point: HTTP call to the persistent kg_server.

    Keeps the original async signature for main() to call.
    Timing is measured server-side and filled into meta.elapsed_sec.
    lib: restrict to a named custom component library (namespace); empty means all.
    """
    result = _http_retrieve(question, top_k, max_hops, mode, timeout=timeout, lib=lib)
    _log_call(question, mode, lib, result)
    return result


# ── Call log (skill retrieval tracing) ───────────────────

def _log_call(question: str, mode: str, lib: str, result: dict) -> None:
    """If KG_QUERY_LOG_FILE is set, append one JSONL line recording this retrieval.

    The agent triggers this when it calls kg_query.py through Bash: the Python-side
    processor sets this environment variable, pointing at
    output_dir/debug/generation/kg_calls.log before generation, to trace every node's
    skill retrieval call (query, hit count, source, elapsed time).
    """
    log_file = os.getenv("KG_QUERY_LOG_FILE")
    if not log_file:
        return
    meta = result.get("meta") or {}
    record = {
        "ts": time.time(),
        "query": question,
        "mode": mode,
        "lib": lib,
        "intent": result.get("intent"),
        "intent_confidence": result.get("intent_confidence"),
        "entities": [e.get("name") for e in (result.get("entities") or [])],
        "vector_hits": meta.get("vector_hits", 0),
        "graph_hits": meta.get("graph_hits", 0),
        "fused_hits": meta.get("fused_hits", 0),
        "elapsed_sec": meta.get("elapsed_sec", 0.0),
        "results": [
            {"title": r.get("title"), "node_type": r.get("node_type"),
             "score": r.get("score"), "source": r.get("source")}
            for r in (result.get("results") or [])
        ],
    }
    try:
        os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


async def do_health() -> dict:
    """Health check: delegated to the persistent kg_server."""
    return _http_health()


# ── CLI entry point ─────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="知识图谱 + 向量检索 CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
示例:
  python kg_query.py "List组件的属性"
  python kg_query.py "Button onClick" --top-k 10
  python kg_query.py "Navigation API" --mode graph
  python kg_query.py --health
  python kg_query.py "Tabs用法" --json > result.json
  python kg_query.py "Text组件" --compact  # 精简输出，适合 CLI 上下文
""",
    )
    parser.add_argument("question", nargs="?", help="自然语言查询")
    parser.add_argument("--top-k", type=int, default=3, help="检索结果数量（默认 3）")
    parser.add_argument("--max-hops", type=int, default=1,
                        help="图谱扩展开关：1=单跳（默认），0=不扩展")
    parser.add_argument("--mode", choices=["hybrid", "vector", "graph"],
                        default="hybrid", help="检索模式（默认 hybrid）")
    parser.add_argument("--health", action="store_true", help="检查服务健康状态")
    parser.add_argument("--json", action="store_true",
                        help="输出完整 JSON（默认人类可读格式）")
    parser.add_argument("--compact", action="store_true",
                        help="精简输出：每条结果仅显示标题+得分+前200字")
    parser.add_argument("--text-only", action="store_true",
                        help="仅输出检索文本内容（适合管道接入 LLM prompt）")
    parser.add_argument("--timeout", type=int, default=60,
                        help="HTTP 请求超时秒数（默认 60，含 LLM 调用）")
    parser.add_argument("--lib", default="",
                        help="限定命名的自定义组件库（namespace，如 advanced_ui / custom:advanced_ui）；空=全量")

    args = parser.parse_args()

    if args.health:
        result = asyncio.run(do_health())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    if not args.question:
        parser.error("请输入查询问题，或使用 --health 检查服务状态")

    try:
        result = asyncio.run(
            do_retrieve(args.question, args.top_k, args.max_hops, args.mode,
                        timeout=args.timeout, lib=args.lib)
        )
    except Exception as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    # Output format
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.text_only:
        # Plain text only, for feeding into an LLM prompt
        parts = []
        for r in result["results"]:
            parts.append(f"【{r['title']}】({r['node_type']})\n{r['text']}")
        print("\n\n".join(parts))
    elif args.compact:
        # Compact output
        print(f"查询: {result['question']}")
        print(f"意图: {result['intent']} (置信度 {result['intent_confidence']})")
        ents = ", ".join(e["name"] for e in result["entities"]) or "无"
        print(f"实体: {ents}")
        print(f"检索: 向量 {result['meta']['vector_hits']}, "
              f"图谱 {result['meta']['graph_hits']}, "
              f"融合 {result['meta']['fused_hits']}"
              f" ({result['meta']['elapsed_sec']}s)")
        print("-" * 60)
        for i, r in enumerate(result["results"], 1):
            src_tag = f"[{r['source']}]" if r["source"] else ""
            print(f"{i}. {r['title']} ({r['node_type']}) "
                  f"score={r['score']:.3f} {src_tag}")
            text = r["text"][:200].replace("\n", " ")
            if len(r["text"]) > 200:
                text += "..."
            print(f"   {text}")
            print()
    else:
        # Default human-readable format
        print(f"\n{'=' * 60}")
        print(f"查询: {result['question']}")
        print(f"意图: {result['intent']} (置信度 {result['intent_confidence']:.0%})")
        ents = "、".join(e["name"] for e in result["entities"]) or "无"
        print(f"实体: {ents}")
        print(f"检索: 向量 {result['meta']['vector_hits']} 条, "
              f"图谱 {result['meta']['graph_hits']} 条, "
              f"融合 {result['meta']['fused_hits']} 条"
              f" ({result['meta']['elapsed_sec']}s)")
        print("-" * 60)
        for i, r in enumerate(result["results"], 1):
            src_tag = f"[{r['source']}] " if r["source"] else ""
            print(f"\n[{i}] {src_tag}{r['title']} ({r['node_type']}) "
                  f"— score={r['score']:.3f}")
            print(r["text"][:500])
            if len(r["text"]) > 500:
                print("... (截断)")
        print(f"\n{'=' * 60}")


if __name__ == "__main__":
    main()
