"""Layer 3, generation quality: the LLM writes code from the retrieved
component-library information, and the run scores import form, call form, and API
fidelity.

The flow reproduces the real generation path:
  1. Build a CodeBlockNode with kg_component/kg_lib set, so prompt_builder injects a
     component-library reuse instruction carrying the import path and a call-form
     hint but **no concrete properties**: the LLM must query the knowledge graph itself.
  2. Call build_generation_generator().generate(SYSTEM_PROMPT, _build_unified_prompt(node)).
     The generator carries the kg_query tool, so the LLM retrieves the component API
     on its own before emitting ```component_file:*.ets```.
  3. Extract the generated code through processor._extract_code / _extract_component_files.
  4. Score (scoring):
     - import correctness (import { Comp } from '@ohos.<lib>.<stem>')
     - call form (@Builder is not chained; @Component may be chained)
     - API fidelity (whether every passed property exists in the real source API;
       a hallucinated property is the main cause of a zero score)
     - whether kg_query was called (evidence that the LLM retrieved before writing)

Depends on an LLM endpoint, kg_server, and a registered library. KG_QUERY_LOG_FILE
captures the retrieval calls as evidence.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from dataclasses import asdict
from pathlib import Path

from . import dataset, scoring

_RAG_ROOT = Path(__file__).resolve().parent.parent
_PROJ_ROOT = _RAG_ROOT.parent
for _p in (str(_RAG_ROOT), str(_PROJ_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _build_node(case: dataset.EvalCase, lib_name: str):
    """Build a knowledge-graph reuse block node, as if matching had set kg_component."""
    from Agent.generation.models import CodeBlockNode
    from Agent.generation import prompt_builder
    safe_name = case.component or case.display_name
    node = CodeBlockNode(
        name=case.display_name or case.component,
        code_block_type="block",
        file_path="",
        semantic_label=case.spec_text,
        visual_props={},  # reuse leaf: no children or coordinates, so the LLM queries the library
        kg_component=case.component,
        kg_lib=f"custom:{lib_name}",
    )
    return node


def _build_prompt(case, lib_name: str) -> tuple[str, str]:
    from Agent.generation import prompt_builder
    node = _build_node(case, lib_name)
    user = prompt_builder._build_unified_prompt(node)
    return prompt_builder.SYSTEM_PROMPT, user


def _extract(code_raw: str) -> dict:
    """Extract like the processor: component_file blocks first, then bare arkts blocks."""
    try:
        from Agent.generation.processor import _extract_code, _extract_component_files
    except Exception:
        return {"main": code_raw, "files": {}}
    files = _extract_component_files(code_raw)
    main = _extract_code(code_raw)
    return {"main": main, "files": files}


def _generate_once(system_prompt: str, user_prompt: str, node_name: str) -> str:
    """Run the real generator, with the kg_query tool attached."""
    from Agent.claude_cli.client import build_generation_generator
    gen = build_generation_generator()
    # generate is async
    return asyncio.run(gen.generate(system_prompt, user_prompt, node_name=node_name))


def run(lib_name: str | None = None, group: str | None = None, limit: int | None = None,
        out_dir: Path | None = None) -> dict:
    lib_name = lib_name or dataset.default_lib_name()
    cases = dataset.load_cases(lib_name=lib_name, group=group, limit=limit)
    if not dataset.lib_registered(lib_name):
        # Guard for an unregistered library: with no library in the knowledge graph,
        # kg_query has nothing about it to return, so the LLM would only hallucinate
        # or query official components, burning tokens for meaningless metrics. Skip.
        results = [{"component": c.component, "candidate_id": c.candidate_id,
                    "status": "lib_not_registered", "skipped": True} for c in cases]
        done = [r for r in results if not r.get("skipped") and not r.get("status")]
        n = len(done) or 1
        return {
            "summary": {
                "layer": "generation",
                "lib": lib_name,
                "total_cases": len(cases),
                "evaluated": 0,
                "skipped_or_failed": len(results),
                "lib_not_registered": len(results),
                "import_correct_rate": 0.0,
                "call_form_correct_rate": 0.0,
                "mean_api_fidelity": 0.0,
                "zero_hallucination_rate": 0.0,
                "kg_query_called_rate": 0.0,
                "pass_rate": 0.0,
            },
            "details": results,
        }
    results = []
    # kg_query call log (evidence that the LLM really did retrieve)
    kg_log = dataset.workdir() / f"kg_calls_{lib_name}.jsonl"
    os.environ["KG_QUERY_LOG_FILE"] = str(kg_log)
    if kg_log.exists():
        kg_log.unlink()

    # Tool execution runs through _execute_kg_query then _http_retrieve, which never
    # reaches _log_call (_log_call fires only on the do_retrieve/CLI path), so
    # KG_QUERY_LOG_FILE is never written and kg_query_called would always be False.
    # This wrapper records each retrieval into kg_calls_<lib>.jsonl with its component.
    _import_te = __import__("Agent.claude_cli.tool_executor", fromlist=["_execute_kg_query"])
    _orig_execute_kg_query = _import_te._execute_kg_query
    _current = {"component": ""}

    def _logged_execute_kg_query(question: str) -> str:
        try:
            with open(kg_log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"component": _current["component"], "query": question},
                                   ensure_ascii=False) + "\n")
        except OSError:
            pass
        return _orig_execute_kg_query(question)

    _import_te._execute_kg_query = _logged_execute_kg_query
    try:
        for c in cases:
            _current["component"] = c.component
            row = {
                "component": c.component,
                "candidate_id": c.candidate_id,
                "kind": None,
            }
            api = scoring.ground_truth_api(c.source_path, c.component)
            row["kind"] = api.kind
            if not api.found:
                row["status"] = "source_not_anchored"
                row["skipped"] = True
                results.append(row)
                continue

            src_text = Path(c.source_path).read_text(encoding="utf-8", errors="replace")
            try:
                sys_p, user_p = _build_prompt(c, lib_name)
                raw = _generate_once(sys_p, user_p, node_name=c.component)
            except BaseException as e:  # catch SystemExit too, so one case cannot kill the run
                row["status"] = "generation_failed"
                row["error"] = f"{type(e).__name__}: {str(e)[:280]}"
                results.append(row)
                continue

            ext = _extract(raw)
            # take the first component_file block (or the main block) that mentions Comp
            code_candidates = list(ext["files"].values()) + [ext["main"]]
            code = ""
            for cc in code_candidates:
                if c.component in cc:
                    code = cc
                    break
            if not code and code_candidates:
                code = code_candidates[0]

            usage = scoring.extract_usage(code, c.component)
            imp = scoring.score_import(usage, f"custom:{lib_name}", api)
            cf = scoring.score_call_form(usage, api)
            apif = scoring.score_api_fidelity(usage, api, src_text)

            row.update({
                "has_import": imp.correct,
                "import_expected": imp.expected_module,
                "import_actual": usage.import_module,
                "import_reason": imp.reason,
                "call_form_correct": cf.correct,
                "call_form_reason": cf.reason,
                "used_props": sorted(apif.used),
                "hallucinated_props": sorted(apif.hallucinated),
                "missing_required": sorted(apif.missing_required),
                "api_fidelity": round(apif.score, 3),
                "kg_query_called": _kg_log_has_call(kg_log, c.component),
                "generated_code_preview": code[:400],
            })
            # write the full generated code to disk for manual review
            if out_dir:
                (out_dir / f"{c.candidate_id}.ets").write_text(code, encoding="utf-8")
            results.append(row)
    finally:
        # restore the original implementation for later calls in this process
        _import_te._execute_kg_query = _orig_execute_kg_query

    done = [r for r in results if not r.get("skipped") and not r.get("status")]
    n = len(done) or 1
    summary = {
        "layer": "generation",
        "lib": lib_name,
        "total_cases": len(cases),
        "evaluated": len(done),
        "skipped_or_failed": len(results) - len(done),
        "lib_not_registered": sum(1 for r in results if r.get("status") == "lib_not_registered"),
        "import_correct_rate": round(sum(1 for r in done if r["has_import"]) / n, 3),
        "call_form_correct_rate": round(sum(1 for r in done if r["call_form_correct"]) / n, 3),
        "mean_api_fidelity": round(sum(r["api_fidelity"] for r in done) / n, 3),
        "zero_hallucination_rate": round(sum(1 for r in done if not r["hallucinated_props"]) / n, 3),
        "kg_query_called_rate": round(sum(1 for r in done if r["kg_query_called"]) / n, 3),
        # overall pass: correct import and call form, no hallucinated property
        "pass_rate": round(sum(1 for r in done
                               if r["has_import"] and r["call_form_correct"]
                               and not r["hallucinated_props"]) / n, 3),
    }
    return {"summary": summary, "details": results}


def _kg_log_has_call(kg_log: Path, component: str) -> bool:
    """Whether the kg_query log holds a query for this component.

    The match is exact on the `"component": "Xxx"` field rather than a substring
    search over the whole line, so a query text that happens to contain the
    component name cannot be mistaken for a hit. The log is written by the wrapper
    in run().
    """
    if not kg_log.exists():
        return False
    needle = f'"component": "{component}"'
    try:
        for line in kg_log.read_text(encoding="utf-8", errors="replace").splitlines():
            if needle in line:
                return True
    except OSError:
        pass
    return False
