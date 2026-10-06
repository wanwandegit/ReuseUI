r"""Run parsing + matching only (no generation) for an arbitrary design file.

Usage:
  python -m Agent.eval_matching.run_single_design --sketch designs/1/1.sketch --image designs/1/1.png --out output_design1
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))


def _fmt(s: float) -> str:
    if s >= 60:
        return f"{s/60:.1f}min ({s:.1f}s)"
    return f"{s:.1f}s"


def instance_stats(itree: dict | None) -> dict:
    if not itree:
        return {"instance_count": 0, "repeat_group_count": 0, "unassigned_node_count": -1}
    instances = itree.get("instances") or []
    groups = {i.get("repeat_group_id") for i in instances if i.get("repeat_group_id")}
    return {
        "instance_count": len(instances),
        "repeat_group_count": len(groups),
        "unassigned_node_count": len(itree.get("unassigned_node_ids") or []),
    }


async def main() -> None:
    ap = argparse.ArgumentParser(description="perception + matching only runner")
    ap.add_argument("--sketch", required=True, help="path to .sketch file")
    ap.add_argument("--image", required=True, help="path to design PNG")
    ap.add_argument("--out", default="output_match_only", help="output directory")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    from Agent.utils.logger import setup_logging
    setup_logging(log_file=str(out_dir / "agent.log"), debug=False)

    # Environment: Neo4j (candidate fetch) + kg_server (bge ranking, soft-degrade)
    from Agent.workflow.env_check import ensure_environment
    ensure_environment()
    from Agent.workflow.engine import UIWorkflow
    UIWorkflow._ensure_kg_server()

    from Agent.perception.processor import PerceptionProcessor
    from Agent.matching.processor import MatchingProcessor

    t_all = time.monotonic()

    t0 = time.monotonic()
    spatial = PerceptionProcessor().run(args.sketch, design_image_path=args.image, output_dir=str(out_dir))
    t_perception = time.monotonic() - t0
    stats = instance_stats(getattr(spatial, "instance_tree", None))
    print(f"[perception] {_fmt(t_perception)}  实例: {stats}", flush=True)

    t0 = time.monotonic()
    matching = await MatchingProcessor().run(spatial, design_image_path=args.image, output_dir=str(out_dir))
    t_matching = time.monotonic() - t0
    total = time.monotonic() - t_all

    pred_path = out_dir / "match_pred.json"
    comps: dict[str, list[list[float]]] = {}

    def walk(n: dict) -> None:
        kg = n.get("kg_component")
        if kg and not n.get("instance_member"):
            comps.setdefault(kg, []).append([
                float(n.get("x") or 0), float(n.get("y") or 0),
                float(n.get("width") or 0), float(n.get("height") or 0),
            ])
        for c in n.get("layers") or []:
            if isinstance(c, dict):
                walk(c)

    walk(matching.tagged_tree)
    pred = [{"component": k, "instances": [{"bbox": b} for b in v]} for k, v in comps.items()]
    pred_path.write_text(json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[matching ] {_fmt(t_matching)}", flush=True)
    print(f"[total    ] {_fmt(total)}", flush=True)
    print(f"kg_lib={matching.kg_lib or '-'}  命中 {len(pred)} 组件", flush=True)
    for p in pred:
        print(f"  - {p['component']}: {len(p['instances'])} 实例", flush=True)
    print(f"tagged_tree -> {out_dir / 'tagged_tree.json'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
