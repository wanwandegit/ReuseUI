"""Instance-level matching evaluation runner (runs only up to the matching stage;
no generation or compilation).

Following the ten-page evaluation: parsing (including the instance tree) ->
matching (semantic labeling + candidate pre-filtering + model-based component
matching) -> extract instance-level predictions from tagged_tree (nodes that
carry kg_component plus bbox) -> compare against the instance-level ground truth.

Ground-truth convention: "N reuses = N instances"; sample 05 (news) has 4 article
instances (1 hero card + 3 list rows). Bounding boxes are in design-pixel
coordinates, in the same coordinate system as tagged_tree.

Scoring operators (pure functions in scoring.py):
- instance recall: ground-truth component names intersected with predicted names
  (recall / missed / spurious)
- count exact: predicted instance count per component name against the GT count
- bbox IoU (grounded = IoU >= threshold, one-to-one matching to avoid double
  counts)

Dependencies: Neo4j (candidate fetch) + kg_server (bge ranking, soft-degrading) +
a model endpoint.
Usage: python -m Agent.eval_matching.run_eval_match [--samples 01 05]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.eval_matching.scoring import score_predictions  # noqa: E402

SAMPLES = ['01', '02', '03', '04', '05',
           '06', '07', '08', '09', '10']
SRC_ROOT = _PROJ_ROOT / "datasets" / "UIReuse-30"


# Instance-level ground truth (visual instances; sample 05 news = 1 card + 3 rows = 4)
GT_SAMPLES = {
    "01": [
        {"component": "VvWaterSearch", "count": 1, "instances": [{"bbox": [18, 167, 341, 50]}]},
        {"component": "VvCartProductItem", "count": 1, "instances": [{"bbox": [12, 450, 343, 104]}]},
        {"component": "VvCartCheckout", "count": 1, "instances": [{"bbox": [16, 625, 343, 64]}]},
    ],
    "02": [
        {"component": "VvConversationItem", "count": 1, "instances": [{"bbox": [15.5, 48.5, 342, 71]}]},
        {"component": "VvConversationComposer", "count": 1, "instances": [{"bbox": [0, 518, 410, 58]}]},
        {"component": "VvPieChatBubble", "count": 2,
         "instances": [{"bbox": [27, 129, 309, 95]}, {"bbox": [146, 245, 218, 97]}]},
    ],
    "03": [
        {"component": "VvMusicPlayList", "count": 1, "instances": [{"bbox": [16, 153, 343, 220]}]},
        {"component": "VvMusicAlbumHeader", "count": 1, "instances": [{"bbox": [17, 541, 343, 250]}]},
    ],
    "04": [
        {"component": "VvLoginBrandHeader", "count": 1, "instances": [{"bbox": [132, 61, 95, 100]}]},
        {"component": "VvLoginFormPanel", "count": 1, "instances": [{"bbox": [21.56, 177.62, 316.88, 77.86]}]},
    ],
    "05": [
        {"component": "VvNewsTabBar", "count": 1, "instances": [{"bbox": [55, 151, 312, 26]}]},
        # 1 hero card + 3 list cards (the acceptance criterion is 4 instances)
        {"component": "VvNewsCard", "count": 4,
         "instances": [
             {"bbox": [14, 205, 400, 220]},
             {"bbox": [27, 448, 342, 75]},
             {"bbox": [27, 572, 360, 83]},
             {"bbox": [27, 685, 368, 82]},
         ]},
        {"component": "VvCommunityBottomTabs", "count": 1, "instances": [{"bbox": [57, 810, 328, 66]}]},
    ],
    "06": [
        {"component": "VvCommunitySearchBar", "count": 1, "instances": [{"bbox": [12.88, 28, 348.25, 52]}]},
        {"component": "VvWeekCalendar", "count": 1, "instances": [{"bbox": [-19, 102, 400, 150]}]},
        {"component": "VvHealthTaskList", "count": 1, "instances": [{"bbox": [19, 252, 343, 318]}]},
    ],
    "07": [
        {"component": "VvCommunitySearchBar", "count": 1, "instances": [{"bbox": [5.91, 149.81, 363.18, 42.37]}]},
    ],
    "08": [
        {"component": "VvPedometerCurrentSituation", "count": 1, "instances": [{"bbox": [17, 543, 400, 220]}]},
        {"component": "VvCommunityBottomTabs", "count": 1, "instances": [{"bbox": [7, 806, 400, 66]}]},
    ],
    "09": [
        # The target is the complete time-picker dialog for "目标设置" (target
        # setting), not the time input row on the page below.
        {"component": "VvHealthTargetTimePicker", "count": 1, "instances": [{"bbox": [8, 357, 359, 192]}]},
    ],
    "10": [
        {"component": "VvLoginFormPanel", "count": 1, "instances": [{"bbox": [2, 182, 371, 275]}]},
    ],
}


def _find_inputs(sample: str):
    ref = SRC_ROOT / sample
    if not ref.exists():
        raise FileNotFoundError(f"{ref} 不存在")
    sketches = sorted(ref.glob("*.sketch"))
    images = sorted(p for p in ref.glob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg"))
    if not sketches or not images:
        raise FileNotFoundError(f"{ref} 下无 .sketch 或 png")
    return str(sketches[0]), str(images[0])


def extract_pred_from_tagged(tagged_tree: dict) -> list[dict]:
    """Recursively collect kg_component annotations (matching has already
    de-duplicated a parent and child that resolve to the same component).

    An instance-owner node (_instance_owner) uses the union bbox of the instance
    (one instance = one predicted box); any other hit node uses its own node
    bbox. A member node (instance_member) never receives kg_component (matching
    already excludes it), so it is only skipped defensively here.
    """
    comps: dict[str, list[list]] = {}

    def walk(n):
        kg = n.get("kg_component")
        if kg and not n.get("instance_member"):
            comps.setdefault(kg, []).append([
                float(n.get("x") or 0), float(n.get("y") or 0),
                float(n.get("width") or 0), float(n.get("height") or 0),
            ])
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                walk(c)

    walk(tagged_tree)
    return [{"component": k, "instances": [{"bbox": b} for b in v]}
            for k, v in comps.items()]


def instance_tree_stats(instance_tree: dict) -> dict:
    """Instance-tree level statistics: instance count / repeat-group count /
    unassigned-node count / repeat-occupancy rate."""
    instances = (instance_tree or {}).get("instances") or []
    groups = {i.get("repeat_group_id") for i in instances if i.get("repeat_group_id")}
    unassigned = (instance_tree or {}).get("unassigned_node_ids") or []
    total_nodes = 0

    def _count(tree: dict) -> None:
        nonlocal total_nodes
        total_nodes += 1
        for c in tree.get("layers", []) or []:
            if isinstance(c, dict):
                _count(c)
    return {
        "instance_count": len(instances),
        "repeat_group_count": len(groups),
        "unassigned_node_count": len(unassigned),
    }


async def run_sample(sample: str, out_dir: Path) -> dict:
    from Agent.perception.processor import PerceptionProcessor
    from Agent.matching.processor import MatchingProcessor

    sketch, image = _find_inputs(sample)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    # State 1: parsing (local only, plus instance-tree derivation)
    spatial = PerceptionProcessor().run(sketch, design_image_path=image, output_dir=str(out_dir))
    itree = spatial.instance_tree
    stats = instance_tree_stats(itree) if itree else {"instance_count": 0, "repeat_group_count": 0,
                                                      "unassigned_node_count": -1}
    # State 2: matching (multimodal labeling + instance projection + component matching)
    matching = await MatchingProcessor().run(spatial, design_image_path=image, output_dir=str(out_dir))
    elapsed = time.monotonic() - t0

    pred = extract_pred_from_tagged(matching.tagged_tree)
    pred_path = out_dir / "match_pred.json"
    pred_path.write_text(json.dumps(pred, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{sample}] {elapsed:.0f}s  kg_lib={matching.kg_lib or '-'}  预测 {len(pred)} 组件  {stats}",
          flush=True)
    return {sample: pred, "_stats": {sample: stats}}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", nargs="*", default=SAMPLES)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "_match_only_verify"),
                    help="输出根目录")
    args = ap.parse_args()

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    _TMP = out_root / ".tmp"
    _TMP.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_TMP)

    pred_all: dict = {}
    stats_all: dict = {}
    t_start = time.monotonic()
    for s in args.samples:
        try:
            result = await run_sample(s, out_root / s)
            pred_all.update({k: v for k, v in result.items() if k != "_stats"})
            stats_all.update(result.get("_stats", {}))
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[{s}] 失败: {e}", flush=True)
            pred_all[s] = []

    rep = score_predictions(GT_SAMPLES, pred_all, iou_threshold=0.3)
    rep["instance_stats"] = stats_all
    rep["_meta"] = {
        "note": "实例树 + 匹配阶段端到端（不含 generation）；GT 按视觉实例定义（05=4）",
        "elapsed_sec": round(time.monotonic() - t_start, 1),
        "samples": args.samples,
    }
    rep_path = out_root / "instance_report.json"
    rep_path.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    agg = rep["aggregate"]
    print("\n=== 聚合（实例树 + 匹配阶段）===")
    for k, v in agg.items():
        print(f"  {k}: {v}")
    print("\n=== 分样例 ===")
    for s in args.samples:
        r = rep["samples"].get(s)
        if not r:
            continue
        miss = ",".join(r["name_miss"]) or "-"
        extra = ",".join(r["name_extra"][:6]) or "-"
        print(f"  {s:20s} recall={r['name_recall']:>5s} count_exact={r['count_exact']}/{len(r['name_hit'])}"
              f"  miss=[{miss}]  extra=[{extra}]")
    print(f"\n报告已写: {rep_path}")


if __name__ == "__main__":
    asyncio.run(main())
