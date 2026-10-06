"""Instance-level scoring primitives for component matching (pure functions, no LLM or network).

The instance metric is strictly one-to-one: a predicted instance claims at most one ground-truth instance, so a single prediction is never counted against several ground-truth boxes. The component-name and count fields are kept alongside it.

* when both sides carry a ``root_guid`` the identities must match exactly;
* otherwise bbox IoU is used as a localization fallback;
* the output carries instance TP/FP/FN, Precision/Recall/F1 and per-component detail.
"""

from __future__ import annotations

from collections import defaultdict


def _as_box(value) -> list[float] | None:
    """Normalize a bbox to four finite numbers; return None for an invalid box."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        box = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    if any(v != v or abs(v) == float("inf") for v in box):
        return None
    if box[2] <= 0 or box[3] <= 0:
        return None
    return box


def iou(a, b) -> float:
    """IoU of two ``[x, y, w, h]`` boxes; an invalid box scores 0."""
    a = _as_box(a)
    b = _as_box(b)
    if a is None or b is None:
        return 0.0
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _pred_by_name(pred_usage):
    """Predicted IR → ``{component: [instance, ...]}``."""
    out: dict[str, list[dict]] = {}
    for usage in pred_usage or []:
        name = usage.get("component") if isinstance(usage, dict) else None
        if not name:
            continue
        for raw in usage.get("instances", []) or []:
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            item["bbox"] = _as_box(raw.get("bbox"))
            out.setdefault(name, []).append(item)
    return out


def _gt_by_name(gt_entries):
    """Ground-truth entries → ``{component: [instance, ...]}``, padding count-only instances."""
    out: dict[str, list[dict]] = {}
    for entry in gt_entries or []:
        if not isinstance(entry, dict) or not entry.get("component"):
            continue
        name = entry["component"]
        instances: list[dict] = []
        for raw in entry.get("instances", []) or []:
            if not isinstance(raw, dict):
                continue
            item = dict(raw)
            item["bbox"] = _as_box(raw.get("bbox"))
            instances.append(item)
        count = max(len(instances), int(entry.get("count", len(instances)) or 0))
        instances.extend({"bbox": None, "_missing_bbox": True} for _ in range(count - len(instances)))
        out.setdefault(name, []).extend(instances)
    return out


def _compatible(gt_inst: dict, pred_inst: dict) -> bool:
    """When both sides carry a root_guid, the identities must match exactly."""
    gt_root = gt_inst.get("root_guid")
    pred_root = pred_inst.get("root_guid")
    return not (gt_root and pred_root) or str(gt_root) == str(pred_root)


def _one_to_one_match(gt_instances: list[dict], pred_instances: list[dict], iou_threshold: float) -> list[tuple[int, int, float]]:
    """Maximum-cardinality one-to-one matching; returns ``(gt_index, pred_index, iou)``."""
    edges: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for gi, gt in enumerate(gt_instances):
        for pi, pred in enumerate(pred_instances):
            if not _compatible(gt, pred):
                continue
            gt_root = gt.get("root_guid")
            pred_root = pred.get("root_guid")
            # When both sides carry a canonical root, root identity is the
            # primary matching key; bbox only diagnoses grounded/localization
            # quality, so a loose ground-truth box does not erase an identity TP.
            if gt_root and pred_root and str(gt_root) == str(pred_root):
                edge_score = 1.0
            else:
                edge_score = iou(gt.get("bbox"), pred.get("bbox"))
            if edge_score >= iou_threshold:
                edges[gi].append((edge_score, pi))
        edges[gi].sort(key=lambda pair: (-pair[0], pair[1]))

    pred_owner: dict[int, int] = {}

    def augment(gi: int, seen: set[int]) -> bool:
        for _score, pi in edges.get(gi, []):
            if pi in seen:
                continue
            seen.add(pi)
            old_gi = pred_owner.get(pi)
            if old_gi is None or augment(old_gi, seen):
                pred_owner[pi] = gi
                return True
        return False

    order = sorted(range(len(gt_instances)), key=lambda gi: (len(edges.get(gi, [])), gi))
    for gi in order:
        augment(gi, set())

    matches = []
    for pi, gi in pred_owner.items():
        score = iou(gt_instances[gi].get("bbox"), pred_instances[pi].get("bbox"))
        matches.append((gi, pi, score))
    return sorted(matches, key=lambda item: (item[0], item[1]))


def _metrics_from_maps(gt_by_name: dict[str, list[dict]], pred_by_name: dict[str, list[dict]], threshold: float) -> dict:
    """Match one-to-one per component name and aggregate the instance metrics."""
    tp = fp = fn = 0
    grounded = 0
    per_component = {}
    for name in sorted(set(gt_by_name) | set(pred_by_name)):
        gt_instances = gt_by_name.get(name, [])
        pred_instances = pred_by_name.get(name, [])
        matches = _one_to_one_match(gt_instances, pred_instances, threshold)
        ctp = len(matches)
        cfn = len(gt_instances) - ctp
        cfp = len(pred_instances) - ctp
        tp += ctp
        fn += cfn
        fp += cfp
        grounded += sum(1 for _gi, _pi, score in matches if score >= threshold)
        per_component[name] = {
            "gt": len(gt_instances), "pred": len(pred_instances),
            "tp": ctp, "fp": cfp, "fn": cfn,
            "matched_ious": [round(score, 3) for _gi, _pi, score in matches],
        }
    precision = tp / (tp + fp) if tp + fp else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "gt": tp + fn, "pred": tp + fp, "tp": tp, "fp": fp, "fn": fn,
        "precision": round(precision, 3), "recall": round(recall, 3),
        "f1": round(f1, 3), "grounded": grounded, "per_component": per_component,
    }


def score_sample(gt_entries, pred_usage, iou_threshold: float = 0.3) -> dict:
    """Single sample: ground-truth entries against the predicted IR, reporting both the legacy fields and the strict instance metric."""
    gt_by_name = _gt_by_name(gt_entries)
    pred = _pred_by_name(pred_usage)
    gt_names = [e["component"] for e in gt_entries]
    pred_names = set(pred)
    hit = [e for e in gt_entries if e["component"] in pred_names]
    miss = [n for n in gt_names if n not in pred_names]
    extra = sorted(n for n in pred_names if n not in set(gt_names))

    details = []
    for entry in hit:
        name = entry["component"]
        gt_instances = gt_by_name.get(name, [])
        pred_instances = pred[name]
        matches = _one_to_one_match(gt_instances, pred_instances, iou_threshold)
        matched_by_gt = {gi: score for gi, _pi, score in matches}
        ious = [matched_by_gt.get(gi, 0.0) for gi in range(len(gt_instances))]
        instance_tp = len(matches)
        count_gt = len(gt_instances)
        details.append({
            "component": name, "count_gt": count_gt, "count_pred": len(pred_instances),
            "count_error": abs(len(pred_instances) - count_gt),
            "iou_per_gt": [round(v, 3) for v in ious],
            "iou_mean": round(sum(ious) / len(ious), 3) if ious else None,
            "grounded": sum(1 for value in ious if value >= iou_threshold), "n_gt": count_gt,
            "instance_tp": instance_tp,
            "instance_fp": len(pred_instances) - instance_tp,
            "instance_fn": count_gt - instance_tp,
        })

    n_hit = len(hit)
    return {
        "name_recall": f"{n_hit}/{len(gt_entries)}",
        "name_hit": [d["component"] for d in details], "name_miss": miss, "name_extra": extra,
        "instance": _metrics_from_maps(gt_by_name, pred, iou_threshold),
        "count_exact": sum(1 for d in details if d["count_error"] == 0),
        "count_exact_rate": round(sum(1 for d in details if d["count_error"] == 0) / n_hit, 3) if n_hit else None,
        "details": details,
    }


def score_predictions(gt_samples, pred_samples, iou_threshold: float = 0.3) -> dict:
    """Whole-suite comparison; reports the legacy aggregate fields alongside aggregate.instance."""
    per = {}
    tot_gt = tot_hit = tot_exact = 0
    tot_gt_inst = tot_grounded = 0
    iou_sum = iou_n = 0
    instance_totals = {"gt": 0, "pred": 0, "tp": 0, "fp": 0, "fn": 0}
    per_component = {}
    for sample, gt_entries in gt_samples.items():
        r = score_sample(gt_entries, pred_samples.get(sample), iou_threshold)
        per[sample] = r
        tot_gt += len(gt_entries); tot_hit += len(r["name_hit"]); tot_exact += r["count_exact"]
        for key in instance_totals:
            instance_totals[key] += r["instance"][key]
        per_component.update({f"{sample}/{k}": v for k, v in r["instance"]["per_component"].items()})
        for d in r["details"]:
            tot_gt_inst += d["n_gt"]; tot_grounded += d["grounded"]
            if d["iou_mean"] is not None:
                iou_sum += d["iou_mean"] * d["n_gt"]; iou_n += d["n_gt"]

    tp = instance_totals["tp"]; fp = instance_totals["fp"]; fn = instance_totals["fn"]
    precision = tp / (tp + fp) if tp + fp else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    instance = {**instance_totals, "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3), "per_component": per_component}
    return {
        "aggregate": {
            "name_recall": f"{tot_hit}/{tot_gt}", "name_recall_rate": round(tot_hit / tot_gt, 3) if tot_gt else None,
            "count_exact": f"{tot_exact}/{tot_hit}", "count_exact_rate": round(tot_exact / tot_hit, 3) if tot_hit else None,
            "iou_mean": round(iou_sum / iou_n, 3) if iou_n else None,
            "grounded": f"{tot_grounded}/{tot_gt_inst}", "grounded_rate": round(tot_grounded / tot_gt_inst, 3) if tot_gt_inst else None,
            "instance": instance,
        },
        "samples": per,
    }
