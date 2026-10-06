"""Tests for the instance-level scoring primitives: iou / score_sample / score_predictions."""
import sys
from pathlib import Path

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.eval_matching.scoring import (  # noqa: E402
    iou,
    score_sample,
    score_predictions,
)


def test_iou_identical_disjoint_partial():
    assert iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert iou([0, 0, 10, 10], [20, 20, 10, 10]) == 0.0
    # Half overlap: intersection 5x10=50, union 100+100-50=150 → 1/3
    assert abs(iou([0, 0, 10, 10], [5, 0, 10, 10]) - 1 / 3) < 1e-6


def test_score_sample_count_error_over_count():
    gt = [{"component": "VvLoginBrandHeader", "count": 1,
           "instances": [{"bbox": [132, 61, 95, 100]}]}]
    pred = [{"component": "VvLoginBrandHeader", "lib": "custom:vcl",
             "instances": [
                 {"node": "logo", "bbox": [156, 61, 46, 51]},
                 {"node": "t", "bbox": [151, 120, 56, 22]},
                 {"node": "s", "bbox": [132, 146, 95, 14]},
             ]}]
    r = score_sample(gt, pred)
    assert r["name_miss"] == [] and r["name_extra"] == []
    d = r["details"][0]
    assert d["count_gt"] == 1 and d["count_pred"] == 3 and d["count_error"] == 2


def test_score_sample_miss_and_extra():
    gt = [
        {"component": "VvA", "count": 1, "instances": [{"bbox": [0, 0, 10, 10]}]},
        {"component": "VvB", "count": 1, "instances": [{"bbox": [0, 20, 10, 10]}]},
    ]
    pred = [
        {"component": "VvA", "lib": "x", "instances": [{"node": "a", "bbox": [0, 0, 10, 10]}]},
        {"component": "VvNoise", "lib": "x", "instances": [{"node": "n", "bbox": [50, 50, 10, 10]}]},
    ]
    r = score_sample(gt, pred)
    assert r["name_hit"] == ["VvA"]
    assert r["name_miss"] == ["VvB"]
    assert r["name_extra"] == ["VvNoise"]


def test_score_predictions_aggregate():
    gt = {"s": [{"component": "VvA", "count": 1, "instances": [{"bbox": [0, 0, 10, 10]}]}]}
    pred = {"s": [{"component": "VvA", "lib": "x",
                   "instances": [{"node": "a", "bbox": [0, 0, 10, 10]}]}]}
    rep = score_predictions(gt, pred)
    assert rep["aggregate"]["name_recall"] == "1/1"
    assert rep["aggregate"]["count_exact"] == "1/1"
    assert rep["aggregate"]["grounded"] == "1/1"


def test_instance_metrics_are_one_to_one_not_best_per_gt_reuse():
    """One predicted box must not cover two ground-truth instances at once."""
    gt = {
        "s": [{
            "component": "VvCard",
            "count": 2,
            "instances": [
                {"bbox": [0, 0, 10, 10]},
                {"bbox": [1, 0, 10, 10]},
            ],
        }]
    }
    pred = {"s": [{
        "component": "VvCard",
        "instances": [{"bbox": [0, 0, 10, 10]}],
    }]}
    rep = score_predictions(gt, pred, iou_threshold=0.3)
    inst = rep["aggregate"]["instance"]
    assert inst["gt"] == 2 and inst["pred"] == 1
    assert inst["tp"] == 1 and inst["fp"] == 0 and inst["fn"] == 1
    assert inst["recall"] == 0.5


def test_root_guid_is_strict_when_available():
    """The same bbox under a different canonical root is not the same instance."""
    gt = {
        "s": [{
            "component": "VvDialog",
            "count": 1,
            "instances": [{"root_guid": "gold-root", "bbox": [0, 0, 20, 20]}],
        }]
    }
    pred = {"s": [{
        "component": "VvDialog",
        "instances": [{"root_guid": "wrong-root", "bbox": [0, 0, 20, 20]}],
    }]}
    rep = score_predictions(gt, pred)
    inst = rep["aggregate"]["instance"]
    assert inst["tp"] == 0 and inst["fp"] == 1 and inst["fn"] == 1


def test_root_guid_equal_can_match_even_with_bbox_threshold():
    """Equal root_guid means the same carrier; the bbox is kept for diagnostics only."""
    gt = {
        "s": [{
            "component": "VvDialog",
            "count": 1,
            "instances": [{"root_guid": "same-root", "bbox": [0, 0, 20, 20]}],
        }]
    }
    pred = {"s": [{
        "component": "VvDialog",
        "instances": [{"root_guid": "same-root", "bbox": [100, 100, 5, 5]}],
    }]}
    rep = score_predictions(gt, pred, iou_threshold=0.3)
    inst = rep["aggregate"]["instance"]
    assert inst["tp"] == 1 and inst["fn"] == 0
