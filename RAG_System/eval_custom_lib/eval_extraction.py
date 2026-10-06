"""Layer 1: extraction quality, comparing the generated doc-spec MD against the real source API.

Measures how faithfully the adapter (distill_adapter, the only extraction path) turns source
code into retrieval documents:
  - coverage: fraction of source attributes/events covered by the doc (extraction misses)
  - precision: fraction of doc attributes that are correct (extraction hallucinations)
  - kind_correct: whether the declaration form is right, @Builder vs @Component, which
    decides the generated call form
  - import correctness: whether the doc's "## 导入模块" (import module) path is right

Requires the library to be registered (docs/custom/<lib>/<comp>.md already generated).
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from . import dataset, scoring


def run(lib_name: str | None = None, group: str | None = None, limit: int | None = None) -> dict:
    lib_name = lib_name or dataset.default_lib_name()
    cases = dataset.load_cases(lib_name=lib_name, group=group, limit=limit)
    docs_dir = Path(__file__).resolve().parent.parent / "data_pipeline" / "docs" / "custom" / lib_name
    results = []
    for c in cases:
        src_text = Path(c.source_path).read_text(encoding="utf-8", errors="replace") if c.source_path else ""
        api = scoring.ground_truth_api(c.source_path, c.component)
        if not api.found:
            results.append({"component": c.component, "candidate_id": c.candidate_id,
                            "status": "source_not_anchored", "skipped": True})
            continue
        # Locate the doc MD for this component (name may be the component name or the file stem).
        md = _find_doc_md(docs_dir, c.component, api.file_stem)
        if md is None:
            results.append({"component": c.component, "candidate_id": c.candidate_id,
                            "status": "doc_missing", "skipped": True})
            continue
        ds = scoring.score_doc_vs_source(md, api, src_text)
        results.append({
            "component": c.component,
            "candidate_id": c.candidate_id,
            "kind": api.kind,
            "kind_correct": ds.kind_correct,
            "src_attr_count": len(api.attributes),
            "doc_attr_count": len(ds.doc_attrs),
            "coverage": round(ds.coverage, 3),
            "precision": round(ds.precision, 3),
            "missing": sorted(ds.missing),
            "hallucinated": sorted(ds.hallucinated),
            "doc_md": str(md.name),
        })
    # summary
    done = [r for r in results if not r.get("skipped")]
    n = len(done) or 1
    summary = {
        "layer": "extraction",
        "lib": lib_name,
        "total_cases": len(cases),
        "evaluated": len(done),
        "skipped": len(results) - len(done),
        "mean_coverage": round(sum(r["coverage"] for r in done) / n, 3),
        "mean_precision": round(sum(r["precision"] for r in done) / n, 3),
        "kind_correct_rate": round(sum(1 for r in done if r["kind_correct"]) / n, 3),
        "docs_missing": sum(1 for r in results if r.get("status") == "doc_missing"),
        "source_not_anchored": sum(1 for r in results if r.get("status") == "source_not_anchored"),
    }
    return {"summary": summary, "details": results}


def _find_doc_md(docs_dir: Path, component: str, file_stem: str):
    if not docs_dir.is_dir():
        return None
    # try component-name.md first, then file_stem.md
    for cand in (component, file_stem):
        if cand:
            p = docs_dir / f"{cand}.md"
            if p.exists():
                return p
    # fallback: scan .md files whose text imports the component name
    for p in docs_dir.glob("*.md"):
        try:
            if component in p.read_text(encoding="utf-8")[:300]:
                return p
        except OSError:
            continue
    return None
