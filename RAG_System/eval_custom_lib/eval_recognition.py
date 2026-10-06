"""Layer 0: recognition and matching end to end, design-intent screenshot to
image annotation to component matching to kg_component.

The earlier evaluation layers (extraction, retrieval, generation) only measure
retrieval and generation once the component name is known, and the recognition
and matching step had no automated check: whether a design draft actually maps
to the right library component was verified only by manual runs. This layer
fills that gap and reuses exactly the production code path:

  1. Image annotation: the variant_catalog preview screenshot (the design
     intent) goes through Annotator.annotate (generate_with_image,
     AGENT_MATCHING_MODEL) to produce a semantic label;
  2. Component matching: the semantic label tree plus full-library candidates
     go through _match_components (the component-matching LLM,
     AGENT_MATCHING_MATCH_MODEL, plus prescreening, bge, geometric guard and
     deduplication) and are marked with kg_component;
  3. Verdict: kg_component equal to the target means exact_hit, marked as some
     other component means mislabeled, unmarked means no_hit (recognition
     failure).

Dependencies: LLM endpoint, Neo4j (7687, candidate retrieval) and kg_server
(8089, bge ranking, soft degradation).
Cost: 2 LLM calls per case (1 image annotation + 1 matching); sampled runs
(--limit).
"""

from __future__ import annotations

import asyncio
import io
import sys
from pathlib import Path

from . import dataset

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
for _p in (str(_PROJ_ROOT), str(_PROJ_ROOT / "RAG_System")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PIL import Image  # noqa: E402


def _load_preview(case) -> tuple[bytes, int, int]:
    """Load the first preview screenshot and return (PNG bytes, w, h)."""
    p = Path(case.preview_paths[0])
    img = Image.open(p).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), img.width, img.height


async def _annotate_preview(image_bytes: bytes, case) -> str:
    """Image annotation: preview screenshot to semantic label (the real Annotator path)."""
    from Agent.claude_cli.client import build_matching_generator
    from Agent.matching.annotator import Annotator

    gen = build_matching_generator()
    ann = Annotator(generator=gen)
    layer = {"name": case.component, "_class": "group"}
    try:
        label, _raw = await ann.annotate(
            image_bytes, child_labels=[], layer=layer,
            page_context=f"该截图是组件 {case.display_name} 的设计意图预览",
        )
        return label or ""
    except Exception as e:  # noqa: BLE001: evaluation layer, one failing case must not abort the run
        print(f"[recognition] 读图标注异常 {case.component}: {type(e).__name__}: {e}")
        return ""


def _build_page_tree(case, label: str, w: int, h: int) -> dict:
    """Build a single-component tagged_tree for the screenshot (isomorphic to the
    parsing output).

    The component node spans the whole page (y=0, height=h, so the geometric
    center sits exactly on the lower-half boundary and the geometric guard
    filters no candidate, which is fair to bottom-navigation components); the
    subtree text uses the catalog's spec_text (display name, category and
    adaptation note, the equivalent of text visible in a real design draft).
    """
    return {
        "name": "识别评估页", "_class": "artboard", "semantic_label": "[页面]",
        "x": 0, "y": 0, "width": w, "height": h,
        "layers": [{
            "name": f"组件截图-{case.component}", "_class": "group",
            "semantic_label": label,
            "x": 0, "y": 0, "width": w, "height": h,
            "layers": [
                {"name": "设计文案", "_class": "text", "text": case.spec_text or ""},
            ],
        }],
    }


async def _match_components(tree: dict, w: int, h: int, out_dir: Path) -> str:
    """Component matching: the full _match_components path (retrieval, prescreening, bge, guard)."""
    from Agent.matching.processor import MatchingProcessor

    proc = MatchingProcessor()
    full_image = Image.new("RGB", (w, h))  # only the size is used (geometric guard/width); pixels are never read
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        return await proc._match_components(tree, full_image, out_dir, page_context="")
    except Exception as e:  # noqa: BLE001
        print(f"[recognition] 组件匹配异常 {tree['name']}: {type(e).__name__}: {e}")
        return ""


def _classify(tree: dict, target: str) -> tuple[str, str]:
    """Read the component node's kg_component from the synthetic page tree and classify it."""
    for child in tree.get("layers", []):
        if isinstance(child, dict):
            got = child.get("kg_component") or ""
            if got == target:
                return "exact_hit", got
            if got:
                return "mislabeled", got
            return "no_hit", ""
    return "no_hit", ""


def run(lib_name: str | None = None, group: str | None = None, limit: int | None = None,
        out_dir: Path | None = None) -> dict:
    lib_name = lib_name or dataset.default_lib_name()
    cases = dataset.load_cases(lib_name=lib_name, group=group, limit=limit)
    namespace = f"custom:{lib_name}"

    # Pre-check: an unregistered library yields no candidates and every match
    # would miss, so skip early and save LLM calls
    if not dataset.lib_registered(lib_name):
        results = [{"component": c.component, "status": "lib_not_registered", "skipped": True}
                   for c in cases]
        return {"summary": {
            "layer": "recognition", "lib": lib_name, "namespace": namespace,
            "total_cases": len(cases), "evaluated": 0, "skipped_or_failed": len(cases),
            "lib_not_registered": len(cases),
            "exact_hit_rate": 0.0, "mislabeled_rate": 0.0, "no_hit_rate": 0.0,
            "annotate_failed": 0,
        }, "details": results}

    out_dir = Path(out_dir or dataset.workdir() / f"out_recog_{lib_name}")
    results = []
    for c in cases:
        try:
            image_bytes, w, h = _load_preview(c)
        except Exception as e:  # noqa: BLE001
            results.append({"component": c.component, "status": "preview_failed",
                            "error": f"{type(e).__name__}: {e}"})
            continue
        label = asyncio.run(_annotate_preview(image_bytes, c))
        tree = _build_page_tree(c, label, w, h)
        asyncio.run(_match_components(tree, w, h, out_dir))
        kind, got = _classify(tree, c.component)
        results.append({
            "component": c.component,
            "annotate_label": (label or "")[:80],
            "kg_component": got,
            "result": kind,
            "annotate_failed": not label,
        })
        print(f"[recognition] {c.component:32s} label={label[:40]!r:44s} → {got or '-'} ({kind})")

    done = [r for r in results if not r.get("status")]
    n = len(done) or 1
    summary = {
        "layer": "recognition", "lib": lib_name, "namespace": namespace,
        "total_cases": len(cases),
        "evaluated": len(done),
        "skipped_or_failed": len(results) - len(done),
        "lib_not_registered": 0,
        "annotate_failed": sum(1 for r in done if r.get("annotate_failed")),
        "exact_hit_rate": round(sum(1 for r in done if r["result"] == "exact_hit") / n, 3),
        "mislabeled_rate": round(sum(1 for r in done if r["result"] == "mislabeled") / n, 3),
        "no_hit_rate": round(sum(1 for r in done if r["result"] == "no_hit") / n, 3),
    }
    return {"summary": summary, "details": results}
