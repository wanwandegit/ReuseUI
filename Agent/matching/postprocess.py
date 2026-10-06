"""Post-processing: structural cleanup of the annotated UI tree.

Pipeline steps:
1. fills extraction: pull simplified color information out of style.fills and
   lift it to a top-level field
2. drop false hasClippingMask: remove a redundant field
3. number normalization: keep floats to 2 decimals and remove -0.0
4. field ordering: base fields, semantic_label and structured semantic fields
   first, then layers

These steps keep tagged_tree.json compact and its fields consistent for
downstream consumers.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def color_dict_to_rgb(color: Any) -> Optional[List[float]]:
    """Extract an [r, g, b] list from a Sketch color dict, rounded to 2 decimals."""
    if not isinstance(color, dict):
        return None
    if "red" in color and "green" in color and "blue" in color:
        try:
            return [
                round(float(color.get("red", 0)), 2),
                round(float(color.get("green", 0)), 2),
                round(float(color.get("blue", 0)), 2),
            ]
        except Exception:
            return None
    return None


def simplify_fill(fill: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Simplify one fill entry, accepting two formats.

    ArkUI format (from the parsing layer's extract_fills_by_type), passed
    through unchanged:
      {"backgroundColor": "#FFFFFF"}
      {"linearGradient": {"angle": 180, "colors": [...]}}
      {"image_ref": "images/xxx.png"}

    Native Sketch format, converted to a compact structure:
      fillType: 0=solid to rgb, 1=gradient to gradient, 2/4=image to image,
      3=noise

    A disabled fill (isEnabled=False) returns None.
    """
    # ── ArkUI-friendly format: pass through as is ──
    if "backgroundColor" in fill or "linearGradient" in fill or "image_ref" in fill:
        return fill

    # ── Native Sketch format: convert ──
    if fill.get("isEnabled", True) is False:
        return None
    fill_type = fill.get("fillType", 0)
    out: Dict[str, Any] = {"fillType": fill_type}
    opacity = fill.get("opacity", 1.0)
    if isinstance(opacity, (int, float)):
        out["opacity"] = round(float(opacity), 2)

    if fill_type == 0 and "color" in fill:
        rgb = color_dict_to_rgb(fill["color"])
        if rgb is not None:
            out["rgb"] = rgb
    elif fill_type == 1:
        gradient = fill.get("gradient") or {}
        grad_out: Dict[str, Any] = {}
        if "gradientType" in gradient:
            grad_out["type"] = gradient["gradientType"]
        elif "type" in gradient:
            grad_out["type"] = gradient["type"]
        for key in ["from", "to"]:
            if key in gradient:
                val = gradient[key]
                if isinstance(val, dict) and "x" in val and "y" in val:
                    grad_out[key] = {"x": round(float(val["x"]), 2), "y": round(float(val["y"]), 2)}
        stops_out = []
        for stop in gradient.get("stops") or []:
            if not isinstance(stop, dict):
                continue
            stop_item = {}
            if "position" in stop and isinstance(stop["position"], (int, float)):
                stop_item["position"] = round(float(stop["position"]), 2)
            if "color" in stop:
                rgb = color_dict_to_rgb(stop["color"])
                if rgb is not None:
                    stop_item["rgb"] = rgb
            if stop_item:
                stops_out.append(stop_item)
        if stops_out:
            grad_out["stops"] = stops_out
        if grad_out:
            out["gradient"] = grad_out
    elif fill_type in [2, 4]:
        if "image" in fill:
            out["image"] = fill["image"]
    elif fill_type == 3:
        if "noiseIntensity" in fill and isinstance(fill["noiseIntensity"], (int, float)):
            out["noiseIntensity"] = round(float(fill["noiseIntensity"]), 2)
    return out


def extract_fills(layer: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """Extract and simplify the fill list from a layer's style.fills or top-level fills"""
    fills = None
    style = layer.get("style")
    if isinstance(style, dict):
        fills = style.get("fills")
    if not fills:
        fills = layer.get("fills")
    if not isinstance(fills, list) or not fills:
        return None
    out = []
    for fill in fills:
        if not isinstance(fill, dict):
            continue
        item = simplify_fill(fill)
        if item is not None:
            out.append(item)
    return out if out else None


def normalize_numbers_inplace(obj: Any) -> Any:
    """Recursively normalize numbers: floats to 2 decimals, no -0.0, ints unchanged"""
    if isinstance(obj, float):
        r = round(float(obj), 2)
        return 0.0 if r == -0.0 else r
    if isinstance(obj, int) and not isinstance(obj, bool):
        return obj
    if isinstance(obj, list):
        for i in range(len(obj)):
            obj[i] = normalize_numbers_inplace(obj[i])
        return obj
    if isinstance(obj, dict):
        for k in list(obj.keys()):
            obj[k] = normalize_numbers_inplace(obj[k])
        return obj
    return obj


def remove_false_has_clipping_mask_inplace(root: Any) -> int:
    """Recursively drop redundant hasClippingMask=False fields; returns the count removed"""
    removed = 0
    if isinstance(root, dict):
        if root.get("hasClippingMask") is False:
            root.pop("hasClippingMask", None)
            removed += 1
        for v in root.values():
            removed += remove_false_has_clipping_mask_inplace(v)
    elif isinstance(root, list):
        for item in root:
            removed += remove_false_has_clipping_mask_inplace(item)
    return removed


def reorder_layer_fields(layer: Dict) -> Dict:
    """Reorder layer fields into a fixed order: base fields, semantic_label and
    structured semantic fields first.

    The style field is dropped at this stage (fills are lifted to the top
    level). Child layers are ordered recursively.
    """
    if not isinstance(layer, dict):
        return layer
    field_order = [
        "name", "_class", "x", "y", "width", "height", "fills", "text",
        "semantic_label", "semantic_role", "content_kind", "semantic_layout",
        "semantic_child_kinds", "semantic_child_roles", "semantic_evidence",
        "semantic_confidence", "annotation_node_id", "repeat_group_id",
        "repeat_index", "repeat_count",
    ]
    existing_keys = set(layer.keys())
    if "style" in existing_keys:
        existing_keys.discard("style")
        layer.pop("style", None)

    ordered_keys = []
    for key in field_order:
        if key in existing_keys:
            ordered_keys.append(key)
            existing_keys.discard(key)
    remaining = sorted(k for k in existing_keys if k != "layers")
    ordered_keys.extend(remaining)
    if "layers" in layer:
        ordered_keys.append("layers")

    result = {}
    for key in ordered_keys:
        value = layer[key]
        if key == "layers" and isinstance(value, list):
            value = [reorder_layer_fields(child) for child in value]
        result[key] = value
    return result


def enrich_and_reorder_tree(node: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively extract fills, drop the style field and reorder fields"""
    if not isinstance(node, dict):
        return node
    fills = extract_fills(node)
    if fills:
        node["fills"] = fills
    node.pop("style", None)

    kids = node.get("layers")
    if isinstance(kids, list):
        new_kids = []
        for child in kids:
            if isinstance(child, dict):
                new_kids.append(enrich_and_reorder_tree(child))
            else:
                new_kids.append(child)
        node["layers"] = new_kids

    return reorder_layer_fields(node)


def postprocess(tree: Dict[str, Any]) -> Dict[str, Any]:
    """Full pipeline: fill extraction, false-mask removal, number normalization, field ordering"""
    tree = enrich_and_reorder_tree(tree)
    remove_false_has_clipping_mask_inplace(tree)
    normalize_numbers_inplace(tree)
    return tree
