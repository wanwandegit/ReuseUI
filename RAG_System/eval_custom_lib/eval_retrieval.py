"""Layer 2: retrieval quality. Whether kg_query --lib retrieves a target component's document into the top K.

Measures, for a registered component, whether the knowledge graph can find it and rank it well:
  - recall@1: the target component document is the highest-scoring result
  - recall@k: it appears in the top K (default 3)
  - whether the retrieved text contains the key APIs (attribute / event names), that is, whether the retrieved text can support generation

Depends on kg_server (port 8089) running and the library registered in Neo4j/ChromaDB.
Set KG_QUERY_NO_LLM=1 to skip query_understanding and speed up (a purer retrieval measurement).
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from . import dataset, scoring

# Add the kg-query script path so kg_query can be imported
_KG_SCRIPTS = Path(__file__).resolve().parent.parent.parent / "Skills" / "kg-query" / "scripts"
if str(_KG_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_KG_SCRIPTS))


def _import_kg_query():
    import kg_query  # noqa: E402
    return kg_query


def _query(question: str, lib: str, top_k: int = 5) -> dict:
    kg_query = _import_kg_query()
    # Call _http_retrieve synchronously (it runs asyncio.run internally) to avoid a nested event loop
    res = kg_query._http_retrieve(question, top_k=top_k, timeout=30, lib=lib)
    return res or {}


def _server_unavailable() -> str:
    """Probe kg_server; return an error description when it is down, an empty string when it is up.

    _http_retrieve calls sys.exit() when the service is unreachable, and SystemExit is
    not an Exception, so probing first lets the evaluation fail cleanly instead of
    killing the CLI.
    """
    kg_query = _import_kg_query()
    h = kg_query._http_health()  # does not raise; returns {"status": "unhealthy", ...} on failure
    if h.get("status") != "healthy":
        err = h.get("error", "")
        return f"kg_server 状态 {h.get('status')}" + (f": {err}" if err else "")
    return ""


def _hit_target(result: dict, component: str) -> bool:
    """Whether a retrieval result corresponds to the target component document."""
    blob = " ".join(filter(None, [
        str(result.get("title", "")),
        str(result.get("text", "")),
        str(result.get("source_path", "")),
        str(result.get("uid", "")),
    ]))
    return component in blob


def run(lib_name: str | None = None, group: str | None = None, limit: int | None = None,
        top_k: int = 5, offline_no_llm: bool = True) -> dict:
    lib_name = lib_name or dataset.default_lib_name()
    cases = dataset.load_cases(lib_name=lib_name, group=group, limit=limit)
    if offline_no_llm:
        os.environ["KG_QUERY_NO_LLM"] = "1"
    namespace = f"custom:{lib_name}"
    results = []
    # Preflight checks (skip the whole run when one fails, so time and tokens are
    # not spent on meaningless results):
    #   1. the library is not registered, so the retrieval target is not in the graph;
    #   2. kg_server is unreachable: _http_retrieve would sys.exit (SystemExit is not
    #      an Exception), so probing first fails the evaluation cleanly instead of
    #      killing the CLI, and avoids one 30s timeout per case.
    if not dataset.lib_registered(lib_name):
        results = [{"component": c.component, "candidate_id": c.candidate_id,
                    "status": "lib_not_registered", "skipped": True} for c in cases]
        done = [r for r in results if not r.get("status")]
        return _summarize(cases, done, results, lib_name, namespace)
    _unavail = _server_unavailable()
    if _unavail:
        results = [{"component": c.component, "candidate_id": c.candidate_id,
                    "status": "query_failed", "error": _unavail} for c in cases]
        done = [r for r in results if not r.get("status")]
        return _summarize(cases, done, results, lib_name, namespace)
    for c in cases:
        q = f"{c.component} 组件的属性、事件和调用方式"
        try:
            res = _query(q, lib=lib_name, top_k=top_k)
        except BaseException as e:  # catch SystemExit too (raised by _http_retrieve's sys.exit)
            results.append({"component": c.component, "candidate_id": c.candidate_id,
                            "status": "query_failed", "error": f"{type(e).__name__}: {e}"})
            continue
        items = res.get("results", []) or []
        hit_idx = None
        for i, it in enumerate(items):
            if _hit_target(it, c.component):
                hit_idx = i
                break
        # Whether the key API text appears in the matched result's text
        api = scoring.ground_truth_api(c.source_path, c.component)
        key_attrs = list(api.attributes)[:5]
        api_in_text = False
        if hit_idx is not None:
            text = items[hit_idx].get("text", "") or ""
            api_in_text = any(a and a in text for a in key_attrs)
        results.append({
            "component": c.component,
            "candidate_id": c.candidate_id,
            "total_hits": len(items),
            "rank": hit_idx + 1 if hit_idx is not None else None,
            "recall_at_1": hit_idx == 0,
            "recall_at_3": hit_idx is not None and hit_idx < 3,
            "api_key_attrs_in_text": api_in_text,
            "top_titles": [it.get("title", "")[:60] for it in items[:3]],
        })
    done = [r for r in results if not r.get("status")]
    return _summarize(cases, done, results, lib_name, namespace)


def _summarize(cases, done, results, lib_name: str, namespace: str) -> dict:
    """Shared summary (the normal and all-failed paths use the same accounting)."""
    n = len(done) or 1
    summary = {
        "layer": "retrieval",
        "lib": lib_name,
        "namespace": namespace,
        "total_cases": len(cases),
        "evaluated": len(done),
        "failed": len(results) - len(done),
        "lib_not_registered": sum(1 for r in results if r.get("status") == "lib_not_registered"),
        "recall_at_1": round(sum(1 for r in done if r["recall_at_1"]) / n, 3),
        "recall_at_3": round(sum(1 for r in done if r["recall_at_3"]) / n, 3),
        "api_key_attrs_in_text_rate": round(sum(1 for r in done if r["api_key_attrs_in_text"]) / n, 3),
    }
    return {"summary": summary, "details": results}
