"""Cross-stage PageIR (schema 2.0): design facts, semantic annotations, and
generation constraints.

PageIR is built locally from ``ui_tree`` at the end of parsing. matching may only
append to ``semantic_annotations`` and ``generation_constraints``; it must never
modify ``source_facts``. generation then binds code-generation units, without
re-guessing the original geometry.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = "2.0"
_NODE_ID_KEY = "_page_ir_node_id"

_VISUAL_FACT_KEYS = (
    "text", "fills", "style", "opacity", "rotation", "borderRadius",
    "hasClippingMask", "clipsContent", "isMask", "borders", "shadows",
)
_SEMANTIC_KEYS = (
    "semantic_label", "semantic_role", "content_kind", "semantic_layout",
    "semantic_child_kinds", "semantic_child_roles", "semantic_evidence",
    "semantic_confidence", "repeat_group_id", "repeat_index", "repeat_count",
    "generation_unit_id", "generation_unit_kind", "matching_unit_id",
    "canonical_root_guid", "kg_component", "kg_lib", "slot_assignment",
    "resolved_component", "_instance_owner", "instance_id",
)
_BOTTOM_KEYWORDS = ("底部导航", "底栏", "bottom tab", "bottom nav", "tabbar")
_TOP_KEYWORDS = ("状态栏", "顶部导航", "标题栏", "status bar", "top bar")
_BOTTOM_COMPONENT_HINTS = ("bottomtab", "bottomnav", "tabbar", "bottomtabs")


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _bbox(node: dict) -> list[float]:
    return [
        round(_number(node.get("x")), 2),
        round(_number(node.get("y")), 2),
        round(_number(node.get("width")), 2),
        round(_number(node.get("height")), 2),
    ]


def _json_copy(value: Any) -> Any:
    """Keep only JSON-serializable data while isolating upstream mutable objects."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError):
        return None


def _stable_node_id(node: dict, path: tuple[int, ...]) -> str:
    existing = str(node.get(_NODE_ID_KEY) or "").strip()
    if existing:
        return existing
    source = node.get("_source") or {}
    guid = str(source.get("guid") or "").strip()
    if guid:
        return f"sketch:{guid}"
    raw = json.dumps({
        "path": path,
        "name": node.get("name") or "",
        "class": node.get("_class") or "",
        "bbox": _bbox(node),
        "text": node.get("text") or "",
    }, ensure_ascii=False, sort_keys=True)
    return "local:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _own_image_assets(node: dict, node_id: str) -> list[dict]:
    fills: list[Any] = []
    style = node.get("style")
    if isinstance(style, dict) and isinstance(style.get("fills"), list):
        fills.extend(style["fills"])
    if isinstance(node.get("fills"), list):
        fills.extend(node["fills"])

    result: list[dict] = []
    seen: set[str] = set()
    for fill in fills:
        if not isinstance(fill, dict):
            continue
        ref = fill.get("image_ref")
        if not ref:
            image = fill.get("image")
            if isinstance(image, dict):
                ref = image.get("image_ref") or image.get("ref")
        if not ref:
            continue
        filename = Path(str(ref)).name
        if not filename or filename in seen:
            continue
        seen.add(filename)
        resource_name = Path(filename).stem
        result.append({
            "node_id": node_id,
            "image_ref": filename,
            "resource_name": resource_name,
            "arkui_resource": f"$r('app.media.{resource_name}')",
            "required": True,
        })
    return result


def source_facts_fingerprint(source_facts: dict) -> str:
    raw = json.dumps(source_facts, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_source_page_ir(
    ui_tree: dict,
    *,
    page_name: str = "",
    provenance_stage: str = "perception",
) -> dict:
    """Build immutable design facts from the UI tree, writing stable identifiers
    back into the tree for later stages to reference."""
    if not isinstance(ui_tree, dict):
        raise TypeError("ui_tree 必须是 dict")

    nodes: dict[str, dict] = {}
    assets: list[dict] = []

    def walk(
        node: dict,
        path: tuple[int, ...],
        parent_id: str,
        parent_bbox: list[float] | None,
        source_order: int,
    ) -> str:
        node_id = _stable_node_id(node, path)
        # A few Sketch files repeat a guid. The facts map must not silently
        # overwrite, so the path disambiguates the identifier.
        if node_id in nodes:
            suffix = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:8]
            node_id = f"{node_id}:{suffix}"
        node[_NODE_ID_KEY] = node_id
        bbox = _bbox(node)
        pb = parent_bbox or bbox
        relative_bbox = [
            round(bbox[0] - pb[0], 2), round(bbox[1] - pb[1], 2),
            bbox[2], bbox[3],
        ]
        visual: dict[str, Any] = {}
        for key in _VISUAL_FACT_KEYS:
            if key in node and node[key] not in (None, "", [], {}):
                copied = _json_copy(node[key])
                if copied is not None:
                    visual[key] = copied
        source = node.get("_source") or {}
        fact = {
            "node_id": node_id,
            "parent_id": parent_id,
            "child_ids": [],
            "source_order": source_order,
            "z_index": source_order,
            "name": str(node.get("name") or ""),
            "class": str(node.get("_class") or ""),
            "bbox_canvas": bbox,
            "relative_bbox": relative_bbox,
            "clip": {
                "has_clipping_mask": bool(node.get("hasClippingMask")),
                "clips_content": bool(node.get("clipsContent")),
                "is_mask": bool(node.get("isMask")),
            },
            "source": {
                "guid": str(source.get("guid") or ""),
                "parent_guid": str(source.get("parent_guid") or ""),
                "symbol_id": str(source.get("symbol_id") or ""),
            },
            "visual": visual,
        }
        own_assets = _own_image_assets(node, node_id)
        if own_assets:
            fact["image_assets"] = own_assets
            assets.extend(own_assets)
        nodes[node_id] = fact

        child_ids: list[str] = []
        for index, child in enumerate(node.get("layers") or []):
            if isinstance(child, dict):
                child_ids.append(walk(child, path + (index,), node_id, bbox, index))
        fact["child_ids"] = child_ids
        return node_id

    root_id = walk(ui_tree, (), "", None, 0)
    viewport = _bbox(ui_tree)
    if viewport[2] <= 0 or viewport[3] <= 0:
        raise ValueError("PageIR viewport 宽高必须大于 0")
    source_facts = {
        "coordinate_space": "design_canvas",
        "root_node_id": root_id,
        "viewport": {
            "x": viewport[0], "y": viewport[1],
            "width": viewport[2], "height": viewport[3],
            "unit": "design_unit",
        },
        "nodes": nodes,
        "image_assets": assets,
    }
    fingerprint = source_facts_fingerprint(source_facts)
    page_ir = {
        "schema_version": SCHEMA_VERSION,
        "page": page_name or str(ui_tree.get("name") or "Page"),
        "source_facts": source_facts,
        "semantic_annotations": {},
        "generation_constraints": {
            "scale_policy": "fit_width_preserve_aspect",
            "fixed_layers": [],
            "overlays": [],
            "collections": [],
            "units": [],
        },
        "provenance": {
            "created_stage": provenance_stage,
            "source_tree": "ui_tree.json",
            "source_facts_sha256": fingerprint,
        },
    }
    validate_page_ir(page_ir, require_annotations=False)
    return page_ir


def _walk_tree(root: dict) -> Iterable[dict]:
    stack = [root]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        yield node
        children = [child for child in (node.get("layers") or [])
                    if isinstance(child, dict)]
        stack.extend(reversed(children))


def _intersection_ratio(a: list[float], b: list[float]) -> float:
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[0] + a[2], b[0] + b[2])
    bottom = min(a[1] + a[3], b[1] + b[3])
    area = max(0.0, right - left) * max(0.0, bottom - top)
    denom = min(max(a[2] * a[3], 0.0), max(b[2] * b[3], 0.0))
    return area / denom if denom > 0 else 0.0


def enrich_page_ir(
    page_ir: dict,
    tagged_tree: dict,
    *,
    instance_tree: dict | None = None,
) -> dict:
    """Attach matching results to PageIR; the source_facts fingerprint must stay unchanged."""
    validate_page_ir(page_ir, require_annotations=False)
    result = copy.deepcopy(page_ir)
    expected_hash = result["provenance"]["source_facts_sha256"]
    annotations: dict[str, dict] = {}

    for node in _walk_tree(tagged_tree):
        node_id = str(node.get(_NODE_ID_KEY) or "")
        if not node_id:
            source = node.get("_source") or {}
            guid = str(source.get("guid") or "")
            if guid:
                node_id = f"sketch:{guid}"
        if not node_id:
            # A matching-synthesized node has no source fact, so it is stored
            # only as a derived annotation.
            synthetic = (node.get("generation_unit_id") or node.get("matching_unit_id")
                         or node.get("instance_id"))
            if not synthetic:
                continue
            node_id = f"derived:{synthetic}"
        annotation: dict[str, Any] = {}
        for key in _SEMANTIC_KEYS:
            if key in node and node[key] not in (None, "", [], {}):
                copied = _json_copy(node[key])
                if copied is not None:
                    annotation[key] = copied
        if annotation:
            annotations[node_id] = annotation

    constraints = result.setdefault("generation_constraints", {})
    nodes = result["source_facts"]["nodes"]
    viewport = result["source_facts"]["viewport"]
    page_w = max(_number(viewport.get("width")), 1.0)
    page_h = max(_number(viewport.get("height")), 1.0)
    fixed_layers: list[dict] = []

    for node_id, annotation in annotations.items():
        fact = nodes.get(node_id)
        if not fact:
            continue
        x, y, width, height = fact["bbox_canvas"]
        label = " ".join(str(annotation.get(key) or "")
                         for key in ("semantic_label", "semantic_role")).lower()
        component = str(annotation.get("kg_component") or "").lower()
        full_width = width / page_w >= 0.8
        at_top = (y - _number(viewport.get("y"))) / page_h <= 0.15
        at_bottom = (y + height - _number(viewport.get("y"))) / page_h >= 0.85
        top_signal = any(word in label for word in _TOP_KEYWORDS)
        bottom_signal = (any(word in label for word in _BOTTOM_KEYWORDS)
                         or any(word in component for word in _BOTTOM_COMPONENT_HINTS))
        edge = "top" if top_signal and full_width and at_top else ""
        if bottom_signal and full_width and at_bottom:
            edge = "bottom"
        if edge:
            fixed_layers.append({
                "node_id": node_id,
                "edge": edge,
                "bbox_canvas": list(fact["bbox_canvas"]),
                "evidence": "semantic_and_geometry",
            })

    # Overlays record only sibling nodes with significant area overlap; ordinary
    # parent-child containment is not an overlay.
    overlays: list[dict] = []
    for parent in nodes.values():
        child_ids = parent.get("child_ids") or []
        for index, back_id in enumerate(child_ids):
            for front_id in child_ids[index + 1:]:
                back = nodes.get(back_id)
                front = nodes.get(front_id)
                if not back or not front:
                    continue
                ratio = _intersection_ratio(back["bbox_canvas"], front["bbox_canvas"])
                if ratio >= 0.2:
                    overlays.append({
                        "back_node_id": back_id,
                        "front_node_id": front_id,
                        "overlap_ratio": round(ratio, 3),
                        "clip_node_id": parent["node_id"]
                        if any(parent.get("clip", {}).values()) else "",
                    })

    collections: dict[str, dict] = {}
    for node_id, annotation in annotations.items():
        group_id = str(annotation.get("repeat_group_id") or "")
        if not group_id:
            continue
        item = collections.setdefault(group_id, {
            "repeat_group_id": group_id,
            "node_ids": [],
            "repeat_count": annotation.get("repeat_count") or 0,
        })
        item["node_ids"].append(node_id)

    constraints["fixed_layers"] = fixed_layers
    constraints["overlays"] = overlays
    constraints["collections"] = list(collections.values())
    result["semantic_annotations"] = annotations
    if instance_tree:
        result["instance_annotations"] = {
            str(item.get("instance_id")): _json_copy(item)
            for item in instance_tree.get("instances", [])
            if isinstance(item, dict) and item.get("instance_id")
        }
    result["provenance"]["enriched_stage"] = "matching"

    actual_hash = source_facts_fingerprint(result["source_facts"])
    if actual_hash != expected_hash:
        raise ValueError("matching 修改了 PageIR source_facts")
    validate_page_ir(result, require_annotations=True)
    return result


def validate_page_ir(page_ir: dict, *, require_annotations: bool = False) -> None:
    """Fast structural validation. Raises ``ValueError`` on failure and never calls an LLM."""
    if not isinstance(page_ir, dict) or page_ir.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("PageIR schema_version 必须为 2.0")
    facts = page_ir.get("source_facts")
    if not isinstance(facts, dict):
        raise ValueError("PageIR 缺少 source_facts")
    viewport = facts.get("viewport") or {}
    if _number(viewport.get("width")) <= 0 or _number(viewport.get("height")) <= 0:
        raise ValueError("PageIR viewport 非法")
    nodes = facts.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        raise ValueError("PageIR source_facts.nodes 为空")
    root_id = facts.get("root_node_id")
    if root_id not in nodes:
        raise ValueError("PageIR root_node_id 不存在")
    for node_id, fact in nodes.items():
        if fact.get("node_id") != node_id:
            raise ValueError(f"PageIR 节点键值不一致: {node_id}")
        bbox = fact.get("bbox_canvas")
        if not isinstance(bbox, list) or len(bbox) != 4:
            raise ValueError(f"PageIR 节点 bbox 非法: {node_id}")
        parent_id = fact.get("parent_id")
        if parent_id and parent_id not in nodes:
            raise ValueError(f"PageIR 节点 parent 不存在: {node_id}")
        for child_id in fact.get("child_ids") or []:
            if child_id not in nodes:
                raise ValueError(f"PageIR 节点 child 不存在: {child_id}")
    expected = str((page_ir.get("provenance") or {}).get("source_facts_sha256") or "")
    if not expected or source_facts_fingerprint(facts) != expected:
        raise ValueError("PageIR source_facts 指纹不一致")
    if require_annotations and not isinstance(page_ir.get("semantic_annotations"), dict):
        raise ValueError("PageIR semantic_annotations 非法")
    for asset in facts.get("image_assets") or []:
        if not isinstance(asset, dict) or asset.get("node_id") not in nodes:
            raise ValueError("PageIR 图片资源引用了不存在的节点")
        if not asset.get("resource_name") or not asset.get("arkui_resource"):
            raise ValueError("PageIR 图片资源契约不完整")

    constraints = page_ir.get("generation_constraints") or {}
    for item in constraints.get("fixed_layers") or []:
        if not isinstance(item, dict) or item.get("node_id") not in nodes:
            raise ValueError("PageIR fixed_layer 引用了不存在的节点")
        if item.get("edge") not in {"top", "bottom"}:
            raise ValueError("PageIR fixed_layer edge 非法")
        if item.get("bbox_canvas") != nodes[item["node_id"]].get("bbox_canvas"):
            raise ValueError("PageIR fixed_layer bbox 与 source_facts 不一致")
    for item in constraints.get("overlays") or []:
        if not isinstance(item, dict):
            raise ValueError("PageIR overlay 非法")
        if item.get("back_node_id") not in nodes or item.get("front_node_id") not in nodes:
            raise ValueError("PageIR overlay 引用了不存在的节点")
        clip_id = item.get("clip_node_id")
        if clip_id and clip_id not in nodes:
            raise ValueError("PageIR overlay clip 节点不存在")
    for unit in constraints.get("units") or []:
        if not isinstance(unit, dict):
            continue
        source_id = str(unit.get("source_node_id") or "")
        if source_id and source_id not in nodes and not source_id.startswith("derived:"):
            raise ValueError(f"PageIR generation unit 来源节点不存在: {source_id}")


def is_page_ir_v2(value: Any) -> bool:
    return isinstance(value, dict) and value.get("schema_version") == SCHEMA_VERSION


def validate_generated_resource_coverage(page_ir: dict, code: str) -> list[str]:
    """Check that every required image in the parsing fact layer appears in the generated code."""
    if not is_page_ir_v2(page_ir):
        return []
    required = {
        str(asset.get("resource_name"))
        for asset in (page_ir.get("source_facts") or {}).get("image_assets", [])
        if isinstance(asset, dict) and asset.get("required") and asset.get("resource_name")
    }
    used = set(re.findall(
        r"\$r\(\s*['\"]app\.media\.([a-zA-Z0-9_]+)['\"]\s*\)", code or ""))
    return [f"PageIR required 图片未引用: {name}" for name in sorted(required - used)]


def bind_generation_page_ir(page_ir: dict, root: Any) -> dict:
    """Bind code units to a schema-2.0 PageIR; source_facts keeps its original fingerprint."""
    validate_page_ir(page_ir, require_annotations=False)
    expected_hash = page_ir["provenance"]["source_facts_sha256"]
    result = copy.deepcopy(page_ir)
    # The unit builder still produces the CodeBlockNode-to-unit-prompt summary. It
    # only yields generation constraints and is never a source of geometric fact;
    # the facts always come from the parsing source_facts.
    from Agent.generation.page_ir import build_page_ir as build_unit_contract
    unit_contract = build_unit_contract(root)
    constraints = result.setdefault("generation_constraints", {})
    constraints["adaptation"] = unit_contract.get("adaptation") or {}
    constraints["page_layout"] = unit_contract.get("page_layout") or {}
    constraints["units"] = unit_contract.get("units") or []
    constraints["coordinate_mapping"] = {
        "source": "source_facts.viewport/design_unit",
        "reference": "fit_width_preserve_aspect",
        "runtime": "ArkUI vp/fp",
    }
    # Top-level aliases mirror the constraints for readers that expect those keys.
    result["viewport_vp"] = unit_contract.get("viewport_vp") or {}
    result["adaptation"] = constraints["adaptation"]
    result["page_layout"] = constraints["page_layout"]
    result["units"] = constraints["units"]
    result["provenance"]["bound_stage"] = "generation"
    if source_facts_fingerprint(result["source_facts"]) != expected_hash:
        raise ValueError("generation 修改了 PageIR source_facts")
    validate_page_ir(result, require_annotations=False)
    return result
