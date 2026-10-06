"""Instance-tree data types: a visual-instance abstraction layered over the raw
layer tree.

The instance layer is the intermediate representation bridging parsing and
matching (see INSTANCE_TREE_IMPLEMENTATION.md):

- An instance is "one reusable visual unit on the page", built from several raw
  layers (its member nodes).
- The instance tree is a reconstructible, derived result (its source of truth is
  ui_tree). When instance generation fails, matching must fall back to node-level
  matching rather than abort the pipeline.
- component is always empty at instance-generation time and is filled in later by
  matching (for example VvNewsCard).

Data conventions:
- Every node references a raw ui_tree node through *_member_node_ids, using that
  node's _source.guid (or a stable hash); it holds no copy of the original node,
  so the raw tree is never modified.
- bbox is always [x, y, width, height] in design-canvas pixels, sharing the
  coordinate system of tagged_tree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class InstanceState:
    """Full instance-tree state, as stored in SpatialState.instance_tree.

    Attributes:
        page: page name (defaults to ui_tree.name)
        source_tree: source tree filename (defaults to ui_tree.json)
        instances: list of instance nodes (see InstanceNode)
        relations: cross-instance relations (overlap / contains / supports /
            same_repeat_group)
        unassigned_node_ids: raw node ids absorbed by no instance, useful for
            locating missed units
    """

    page: str = ""
    source_tree: str = "ui_tree.json"
    instances: list[dict] = field(default_factory=list)
    relations: list[dict] = field(default_factory=list)
    unassigned_node_ids: list[str] = field(default_factory=list)


def instance_tree(
    page: str = "",
    source_tree: str = "ui_tree.json",
    instances: Optional[list[dict]] = None,
    relations: Optional[list[dict]] = None,
    unassigned_node_ids: Optional[list[str]] = None,
) -> dict:
    """Build the top-level instance_tree.json structure."""
    return {
        "schema_version": 1,
        "page": page,
        "source_tree": source_tree,
        "instances": instances or [],
        "relations": relations or [],
        "unassigned_node_ids": unassigned_node_ids or [],
    }


def merged_bbox(nodes: list[dict]) -> list[float]:
    """Union bbox of the member nodes as [x, y, width, height]; [0,0,0,0] for an
    empty list.

    Every node must carry x/y/width/height in the tagged_tree / ui_tree
    coordinate system.
    """
    if not nodes:
        return [0.0, 0.0, 0.0, 0.0]
    xs0 = min(float(n.get("x") or 0) for n in nodes)
    ys0 = min(float(n.get("y") or 0) for n in nodes)
    xs1 = max(float(n.get("x") or 0) + float(n.get("width") or 0) for n in nodes)
    ys1 = max(float(n.get("y") or 0) + float(n.get("height") or 0) for n in nodes)
    return [round(xs0, 2), round(ys0, 2), round(xs1 - xs0, 2), round(ys1 - ys0, 2)]


def make_instance(
    instance_id: str,
    kind: str,
    members: list[dict],
    *,
    bbox: Optional[list[float]] = None,
    primary_member_node_ids: Optional[list[str]] = None,
    supporting_member_node_ids: Optional[list[str]] = None,
    parent_id: Optional[str] = None,
    repeat_group_id: Optional[str] = None,
    repeat_index: Optional[int] = None,
    variant: str = "",
    confidence: float = 0.75,
    evidence: Optional[dict] = None,
    semantic: Optional[dict] = None,
    component: Optional[dict] = None,
    extra: Optional[dict] = None,
) -> dict:
    """Build an instance node.

    When bbox is omitted it is derived as the union of the members; when
    primary_member_node_ids is omitted every member becomes primary, which is the
    ordinary instance shape without a separate supporting set.
    """
    box = bbox or merged_bbox(members)
    prim = primary_member_node_ids
    if prim is None:
        prim = [_node_identity(n) for n in members]
    supp = supporting_member_node_ids or []
    node: dict[str, Any] = {
        "instance_id": instance_id,
        "kind": kind,
        "parent_id": parent_id,
        "bbox": box,
        "bbox_mode": "member_union" if bbox is None else "explicit",
        "primary_member_node_ids": prim,
        "supporting_member_node_ids": supp,
        "repeat_group_id": repeat_group_id,
        "repeat_index": repeat_index,
        "variant": variant,
        "confidence": round(float(confidence), 2),
        "evidence": dict(evidence or {}),
        "semantic": dict(semantic or {}),
        "component": dict(component or {}),
    }
    for k, v in (extra or {}).items():
        node[k] = v
    return node


def _node_identity(node: dict) -> str:
    """Prefer _source.guid (the Sketch do_objectID kept by parsing); fall back to a stable hash."""
    src = node.get("_source") or {}
    guid = src.get("guid") or ""
    if guid:
        return guid
    if node.get("_node_id"):
        return str(node["_node_id"])
    import hashlib
    stable = json_safe_str(node.get("name") or "") + "|" + json_safe_str(node.get("text") or "")
    return hashlib.md5(stable.encode("utf-8")).hexdigest()[:12]


def json_safe_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        import json
        try:
            return json.dumps(v, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            return ""
    return str(v)