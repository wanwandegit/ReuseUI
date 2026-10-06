"""Turn deduplicated matching units into the node view the matcher consumes.

This layer does IR adaptation only: it prefers the canonical root of the original
``ui_tree``, and when a flat aggregated instance has no real common root it reuses
``project_instances`` to build a synthetic owner on a copy, keyed back by the
stable ``instance_id``. It calls no LLM, selects no component, and writes no
``kg_component``.
"""

from __future__ import annotations

import copy
from typing import Iterable

from Agent.matching.matching_unit_builder import (
    build_matching_units,
    deduplicate_matching_units,
)


_SEMANTIC_FIELDS = (
    "semantic_label",
    "semantic_role",
    "content_kind",
    "semantic_layout",
    "semantic_child_roles",
    "semantic_child_kinds",
    "semantic_evidence",
    "semantic_confidence",
)


def _iter_nodes(root: dict) -> Iterable[dict]:
    yield root
    for child in root.get("layers") or []:
        if isinstance(child, dict):
            yield from _iter_nodes(child)


def _guid(node: dict) -> str | None:
    return (node.get("_source") or {}).get("guid") or None


def _index(root: dict) -> dict[str, dict]:
    return {_guid(node): node for node in _iter_nodes(root) if _guid(node)}


def _semantic_tree(ui_node: dict, tagged_by_guid: dict[str, dict]) -> dict:
    """Copy the original component subtree and restore the semantic observations by GUID."""
    out = copy.deepcopy(ui_node)
    tagged = tagged_by_guid.get(_guid(ui_node) or "") or {}
    for field in _SEMANTIC_FIELDS:
        if field in tagged:
            out[field] = copy.deepcopy(tagged[field])
    out.pop("kg_component", None)
    out.pop("kg_lib", None)
    out.pop("instance_member", None)
    out.pop("instance_id", None)
    out["layers"] = [
        _semantic_tree(child, tagged_by_guid)
        for child in ui_node.get("layers") or []
        if isinstance(child, dict)
    ]
    return out


def reconstruct_unprojected_tagged_tree(ui_tree: dict, tagged_tree: dict) -> dict:
    """Put the semantic fields back at the original ui_tree levels by GUID, dropping the
    synthetic owner projection."""
    tagged_root = tagged_tree.get("tree") or tagged_tree
    rebuilt = _semantic_tree(ui_tree, _index(tagged_root))
    if tagged_root.get("semantic_label"):
        rebuilt["semantic_label"] = tagged_root["semantic_label"]
    rebuilt.pop("_instances_projected", None)
    return rebuilt


def build_matching_unit_nodes(ui_tree: dict, instance_tree: dict,
                              tagged_tree: dict) -> tuple[list[dict], dict]:
    """Build the matcher node list: root-unique and ready for the prompt."""
    raw_units, build_stats = build_matching_units(ui_tree, instance_tree, tagged_tree)
    units, dedup_stats = deduplicate_matching_units(raw_units)
    tagged_by_guid = _index(tagged_tree.get("tree") or tagged_tree)
    # Rebuild a semantic page that keeps the original parent-child relations.
    # project_instances may have moved tagged_tree members under an owner, but
    # local context must follow the ui_tree levels while the semantic fields are
    # still restored by GUID from tagged_tree.
    semantic_page = _semantic_tree(ui_tree, tagged_by_guid)
    semantic_by_guid = _index(semantic_page)

    # A rootless INSTANCE_SUBTREE is not a broken instance: flat pieces such as a
    # news card naturally have no single real layer root. Only these instances get
    # the existing projection on a copy to yield a prompt-ready owner; the original
    # tagged_tree stays untouched and the same subset is projected at write-back.
    synthetic_ids = {
        str(unit.get("instance_id"))
        for unit in units
        if unit.get("matchable") and unit.get("synthetic_root")
        and unit.get("instance_id")
    }
    synthetic_by_instance: dict[str, dict] = {}
    if synthetic_ids:
        from Agent.perception.instance_builder import project_instances
        projected = copy.deepcopy(tagged_tree.get("tree") or tagged_tree)
        subset_tree = {
            "instances": [
                copy.deepcopy(instance)
                for instance in (instance_tree or {}).get("instances") or []
                if str(instance.get("instance_id") or "") in synthetic_ids
            ]
        }
        for owner in project_instances(projected, subset_tree, preserve_text=True):
            instance_id = str(owner.get("instance_id") or "")
            if instance_id:
                synthetic_by_instance[instance_id] = owner

    nodes: list[dict] = []
    missing_roots: list[str] = []
    missing_synthetic: list[str] = []
    for unit in units:
        if not unit.get("matchable"):
            continue
        root_guid = str(unit.get("root_node_id") or "")
        instance_id = str(unit.get("instance_id") or "")
        root = (
            synthetic_by_instance.get(instance_id)
            if unit.get("synthetic_root")
            else semantic_by_guid.get(root_guid)
        )
        if root is None:
            if unit.get("synthetic_root"):
                missing_synthetic.append(instance_id)
            else:
                missing_roots.append(root_guid)
            continue
        node = copy.deepcopy(root)
        if not node.get("semantic_label") and unit.get("label"):
            node["semantic_label"] = unit["label"]
        node["_matching_unit"] = True
        node["matching_unit_id"] = unit.get("unit_id")
        if unit.get("synthetic_root"):
            node["_synthetic_matching_root"] = True
            node["synthetic_instance_id"] = instance_id
            node.pop("canonical_root_guid", None)
        else:
            node["canonical_root_guid"] = root_guid
        node["claimant_unit_ids"] = list(unit.get("claimant_unit_ids") or [])
        node["claimant_instance_ids"] = list(unit.get("claimant_instance_ids") or [])
        node["observed_text"] = list(unit.get("observed_text") or [])
        node["observed_roles"] = list(unit.get("observed_roles") or [])
        node["repeat_group_id"] = unit.get("repeat_group_id")
        # Local context must come from the original tree, not the flattened
        # synthetic page.
        context_node = semantic_by_guid.get(root_guid) if root_guid else None
        if context_node is not None:
            try:
                from Agent.matching.local_context import build_context_block
                node["_matching_unit_local_context"] = (
                    build_context_block(semantic_page, context_node) or "")
            except Exception:
                node["_matching_unit_local_context"] = ""
        nodes.append(node)

    # A doc-anchored area has no real GUID in ui_tree and is not an instance-tree
    # product; the processor has already placed it in the tagged_tree and given it
    # a stable anchor id. It joins the matcher as its own synthetic matching unit,
    # and its members stay in the area subtree for generation to absorb. Root
    # deduplication of the real units is unaffected.
    for anchor in _iter_nodes(tagged_tree.get("tree") or tagged_tree):
        anchor_id = str(anchor.get("_canonical_anchor_unit_id") or "")
        if not anchor_id:
            continue
        node = copy.deepcopy(anchor)
        node.pop("kg_component", None)
        node.pop("kg_lib", None)
        node["_matching_unit"] = True
        node["_synthetic_anchor_root"] = True
        node["synthetic_anchor_id"] = anchor_id
        node["matching_unit_id"] = anchor_id
        node.pop("canonical_root_guid", None)
        node.setdefault("claimant_unit_ids", [anchor_id])
        node.setdefault("claimant_instance_ids", [])
        node.setdefault("observed_text", [])
        node.setdefault("observed_roles", [])
        nodes.append(node)

    roots = [
        node.get("canonical_root_guid")
        or (str(node.get("synthetic_anchor_id"))
            if node.get("_synthetic_anchor_root")
            else f"instance:{node.get('synthetic_instance_id')}")
        for node in nodes
    ]
    stats = {
        "raw_units": len(raw_units),
        "canonical_units": len(units),
        "matchable_nodes": len(nodes),
        "unique_roots": len(set(roots)),
        "rootless_dropped": dedup_stats.get("unmatchable_rootless_units", 0),
        "synthetic_root_nodes": sum(
            bool(node.get("_synthetic_matching_root")) for node in nodes),
        "synthetic_anchor_nodes": sum(
            bool(node.get("_synthetic_anchor_root")) for node in nodes),
        "missing_ui_roots": missing_roots,
        "missing_synthetic_instances": missing_synthetic,
        "build": build_stats,
        "dedup": dedup_stats,
    }
    return nodes, stats


def build_matching_unit_shadow_tree(ui_tree: dict, instance_tree: dict,
                                    tagged_tree: dict) -> tuple[dict, dict]:
    """Wrap the canonical nodes as a standalone page for the matcher shadow pass."""
    nodes, stats = build_matching_unit_nodes(ui_tree, instance_tree, tagged_tree)
    shadow = {
        "name": f"{ui_tree.get('name', 'page')}__matching_unit_shadow",
        "_class": "group",
        "x": ui_tree.get("x", 0),
        "y": ui_tree.get("y", 0),
        "width": ui_tree.get("width", 0),
        "height": ui_tree.get("height", 0),
        "semantic_label": tagged_tree.get("semantic_label") or "[页面]",
        "_matching_unit_shadow": True,
        "layers": nodes,
    }
    return shadow, stats


def apply_matching_unit_results(tagged_tree: dict, unit_tree: dict,
                                instance_tree: dict | None = None) -> dict:
    """Write the matching-unit results and generation boundaries back to the original
    tree by canonical root_guid.

    Every canonical unit, matched to a library component or not, is marked on its
    original root as a ``_generation_unit``. Generation can then consume a uniform
    boundary: a matched unit generates a library-component call and an unmatched
    unit generates a custom block. Page structure, layers, and semantic
    observations stay as they are; a missing root is reported rather than guessed
    from a bbox.
    """
    tagged_root = tagged_tree.get("tree") or tagged_tree

    # The final tree projects only the instances of synthetic-root units. Real
    # canonical-root units keep their original levels, so an already-stable rooted
    # path is never rewrapped under an owner.
    synthetic_ids = {
        str(unit.get("synthetic_instance_id") or "")
        for unit in unit_tree.get("layers") or []
        if isinstance(unit, dict) and unit.get("_synthetic_matching_root")
        and unit.get("synthetic_instance_id")
    }
    owner_by_instance: dict[str, dict] = {}
    if synthetic_ids and instance_tree:
        from Agent.perception.instance_builder import project_instances
        subset_tree = {
            "instances": [
                copy.deepcopy(instance)
                for instance in (instance_tree or {}).get("instances") or []
                if str(instance.get("instance_id") or "") in synthetic_ids
            ]
        }
        for owner in project_instances(tagged_root, subset_tree, preserve_text=True):
            instance_id = str(owner.get("instance_id") or "")
            if instance_id:
                owner_by_instance[instance_id] = owner

    anchor_by_id = {
        str(node.get("_canonical_anchor_unit_id")): node
        for node in _iter_nodes(tagged_root)
        if node.get("_canonical_anchor_unit_id")
    }

    target_by_guid = _index(tagged_root)

    for node in _iter_nodes(tagged_root):
        node.pop("kg_component", None)
        node.pop("kg_lib", None)
        node.pop("slot_assignment", None)
        node.pop("resolved_component", None)
        node.pop("_generation_unit", None)
        node.pop("generation_unit_id", None)
        node.pop("generation_unit_kind", None)
        node.pop("matching_unit_id", None)
        node.pop("canonical_root_guid", None)

    copied_fields = (
        "kg_component", "kg_lib", "slot_assignment", "resolved_component",
    )
    applied = []
    annotated = []
    missing = []
    for unit in unit_tree.get("layers") or []:
        if not isinstance(unit, dict) or not unit.get("_matching_unit"):
            continue
        synthetic_instance_id = str(unit.get("synthetic_instance_id") or "")
        synthetic_anchor_id = str(unit.get("synthetic_anchor_id") or "")
        root_guid = unit.get("canonical_root_guid") or _guid(unit)
        target = (
            owner_by_instance.get(synthetic_instance_id)
            if unit.get("_synthetic_matching_root")
            else anchor_by_id.get(synthetic_anchor_id)
            if unit.get("_synthetic_anchor_root")
            else target_by_guid.get(str(root_guid)) if root_guid else None
        )
        if target is None:
            missing.append({
                "root_guid": root_guid,
                "instance_id": synthetic_instance_id or None,
                "anchor_id": synthetic_anchor_id or None,
                "component": unit.get("kg_component") or "",
                "unit_id": unit.get("matching_unit_id"),
            })
            continue

        unit_id = unit.get("matching_unit_id")
        target["_generation_unit"] = True
        target["generation_unit_id"] = unit_id
        target["matching_unit_id"] = unit_id
        if root_guid:
            target["canonical_root_guid"] = str(root_guid)
        elif synthetic_instance_id:
            target["synthetic_instance_id"] = synthetic_instance_id
        elif synthetic_anchor_id:
            target["synthetic_anchor_id"] = synthetic_anchor_id
        target["generation_unit_kind"] = (
            "library_component" if unit.get("kg_component") else "custom_block"
        )
        annotated.append({
            "root_guid": root_guid,
            "instance_id": synthetic_instance_id or None,
            "anchor_id": synthetic_anchor_id or None,
            "unit_id": unit_id,
            "kind": target["generation_unit_kind"],
        })

        if unit.get("kg_component"):
            for field in copied_fields:
                if field in unit:
                    target[field] = copy.deepcopy(unit[field])
            applied.append({
                "root_guid": root_guid,
                "instance_id": synthetic_instance_id or None,
                "anchor_id": synthetic_anchor_id or None,
                "component": unit.get("kg_component"),
                "unit_id": unit_id,
            })

    tagged_root["_generation_units_projected"] = True
    tagged_root["generation_unit_count"] = len(annotated)
    return {
        "annotated": len(annotated),
        "applied": len(applied),
        "missing": missing,
        "units": annotated,
        "matches": applied,
    }
