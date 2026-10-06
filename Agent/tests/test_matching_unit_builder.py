"""Deterministic contract tests for MatchingUnit Stage 1 (no LLM, no network)."""

from Agent.matching.matching_unit_builder import (
    build_matching_units,
    deduplicate_matching_units,
)


def _node(guid, name, *, cls="group", bbox=(0, 0, 10, 10), layers=None, label=None):
    node = {
        "_source": {"guid": guid},
        "name": name,
        "_class": cls,
        "x": bbox[0],
        "y": bbox[1],
        "width": bbox[2],
        "height": bbox[3],
        "layers": list(layers or []),
    }
    if label:
        node["semantic_label"] = label
    return node


def _tagged(root):
    """The test tree shares object identity and GUIDs with ui_tree, and adds semantic_label."""
    return root


def test_primary_root_and_bbox_are_preserved():
    component = _node("component", "component", bbox=(12, 24, 80, 40))
    page = _node("page", "page", bbox=(0, 0, 120, 200), layers=[component])
    instances = {
        "instances": [{
            "instance_id": "inst_1",
            "kind": "container",
            "bbox": [12, 24, 80, 40],
            "primary_member_node_ids": ["component"],
            "supporting_member_node_ids": [],
        }]
    }

    units, stats = build_matching_units(page, instances, _tagged(page))
    unit = next(u for u in units if u["unit_id"] == "inst_1")
    assert unit["root_node_id"] == "component"
    assert unit["canonical_root"] == {
        "node_id": "component", "source": "primary0", "confidence": 0.95,
    }
    assert unit["bbox"] == [12.0, 24.0, 80.0, 40.0]
    assert stats["competing_roots"] == []


def test_background_primary_hoists_to_component_parent():
    background = _node("background", "card-background", cls="rectangle", bbox=(10, 20, 80, 40))
    component = _node("component", "card", bbox=(10, 20, 80, 40), layers=[background])
    page = _node("page", "page", bbox=(0, 0, 120, 200), layers=[component])
    instances = {
        "instances": [{
            "instance_id": "inst_1",
            "kind": "card",
            "bbox": [10, 20, 80, 40],
            "primary_member_node_ids": ["background"],
            "supporting_member_node_ids": [],
        }]
    }

    units, _stats = build_matching_units(page, instances, _tagged(page))
    unit = next(u for u in units if u["unit_id"] == "inst_1")
    assert unit["root_node_id"] == "component"
    assert unit["canonical_root"]["source"] == "hoist:1"
    assert unit["bbox"] == [10.0, 20.0, 80.0, 40.0]


def test_competing_roots_are_explicitly_reported():
    component = _node("component", "component", bbox=(12, 24, 80, 40))
    page = _node("page", "page", bbox=(0, 0, 120, 200), layers=[component])
    instances = {
        "instances": [
            {"instance_id": "inst_a", "primary_member_node_ids": ["component"], "supporting_member_node_ids": []},
            {"instance_id": "inst_b", "primary_member_node_ids": ["component"], "supporting_member_node_ids": []},
        ]
    }

    _units, stats = build_matching_units(page, instances, _tagged(page))
    assert stats["competing_roots"] == [{
        "root_guid": "component", "units": ["inst_a", "inst_b"],
    }]
    assert stats["root_claimants"] == [{
        "root_guid": "component",
        "unit_ids": ["inst_a", "inst_b"],
        "kinds": ["INSTANCE_SUBTREE"],
    }]


def test_raw_child_inside_instance_is_reported_as_nested_claimant():
    raw_child = _node("raw-child", "semantic-child", bbox=(20, 30, 60, 20), label="[卡片]")
    component = _node("component", "component", bbox=(12, 24, 80, 40), layers=[raw_child])
    page = _node("page", "page", bbox=(0, 0, 120, 200), layers=[component])
    instances = {
        "instances": [{
            "instance_id": "inst_1",
            "primary_member_node_ids": ["component"],
            "supporting_member_node_ids": [],
        }]
    }

    _units, stats = build_matching_units(page, instances, _tagged(page))
    assert stats["nested_raw_inside_instance"] == [{
        "raw_unit": "raw_raw-chil",
        "inside": "inst_1",
        "root_guid": "raw-child",
    }]


def test_dedup_same_root_prefers_instance_and_merges_evidence_without_mutation():
    units = [
        {
            "unit_id": "raw_root", "kind": "RAW_NODE", "instance_id": None,
            "root_node_id": "root", "bbox": [0, 0, 10, 10],
            "canonical_root": {"source": "raw", "confidence": 0.9},
            "node_ids": ["root", "a"], "subtree_nodes": ["root", "a"],
            "primary": [], "supporting": [], "observed_text": ["A"],
            "observed_roles": ["text"], "observed_structure": {"group": 1, "text": 1},
            "label": "[卡片]",
        },
        {
            "unit_id": "container_1", "kind": "INSTANCE_SUBTREE", "instance_id": "container_1",
            "root_node_id": "root", "bbox": [0, 0, 10, 10],
            "canonical_root": {"source": "hoist:1", "confidence": 0.8},
            "node_ids": ["root", "b"], "subtree_nodes": ["root", "b"],
            "primary": ["b"], "supporting": [], "observed_text": ["B", "A"],
            "observed_roles": ["button"], "observed_structure": {"group": 1, "text": 2},
            "label": "",
        },
    ]
    original_first_text = list(units[0]["observed_text"])
    merged, stats = deduplicate_matching_units(units)
    assert len(merged) == 1
    unit = merged[0]
    assert unit["unit_id"] == "container_1"
    assert unit["claimant_unit_ids"] == ["container_1", "raw_root"]
    assert unit["claimant_instance_ids"] == ["container_1"]
    assert unit["observed_text"] == ["B", "A"]
    assert unit["observed_structure"] == {"group": 1, "text": 2}
    assert unit["label"] == "[卡片]"
    assert stats["removed_duplicate_claimants"] == 1
    assert units[0]["observed_text"] == original_first_text


def test_dedup_rootless_instance_unit_is_kept_as_synthetic_matchable():
    units = [{
        "unit_id": "cross", "kind": "INSTANCE_SUBTREE", "instance_id": "cross",
        "root_node_id": None, "bbox": [0, 0, 10, 10],
        "canonical_root": {"source": "cross-component", "confidence": 0},
    }]
    merged, stats = deduplicate_matching_units(units)
    assert merged[0]["unit_id"] == "cross"
    assert merged[0]["matchable"] is True
    assert merged[0]["synthetic_root"] is True
    assert stats["rootless_units"] == 1
    assert stats["synthetic_rootless_units"] == 1
    assert stats["unmatchable_rootless_units"] == 0
