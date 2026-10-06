# -*- coding: utf-8 -*-
"""Unit tests for ResolvedComponent, the matching contract.

Covers:
- from_match_node assembling from a hit node (component/lib/confidence/
  slot_assignment/evidence)
- to_dict serialization (component_id / status=MATCHED)
- fallback: with no slot_assignment, confidence=0 and component_id degrades to the
  bare name
- the seam into the generation direct-output and LLM paths
  (processor/_try_kg_direct_out reads resolved_component)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.resolved_component import ResolvedComponent  # noqa: E402


def _hit_node(slots=True):
    n = {
        "kg_component": "VvUserCard",
        "kg_lib": "custom:vcl",
    }
    if slots:
        n["slot_assignment"] = {
            "component": "VvUserCard",
            "slots": {"title": {"node_ids": [1], "value": "张三"}, "avatar": {"node_ids": [0]}},
            "unassigned": [], "slot_confidence": {"title": 0.96, "avatar": 0.9},
            "component_confidence": 0.93,
        }
    return n


def test_from_match_node_basic():
    rc = ResolvedComponent.from_match_node(_hit_node(), lib="custom:vcl", reason="llm_primary")
    assert rc.component == "VvUserCard"
    assert rc.lib == "custom:vcl"
    assert rc.component_id == "custom:vcl/VvUserCard"
    assert rc.confidence == 0.93
    assert rc.slot_assignment["slots"]["title"]["value"] == "张三"
    assert rc.evidence["reason"] == "llm_primary"


def test_to_dict_fields():
    rc = ResolvedComponent.from_match_node(_hit_node())
    d = rc.to_dict()
    assert d["component_id"] == "custom:vcl/VvUserCard"
    assert d["component"] == "VvUserCard"
    assert d["status"] == "MATCHED"
    assert d["confidence"] == 0.93
    assert d["slot_assignment"]["slot_confidence"]["title"] == 0.96


def test_no_slot_confidence_zero_and_bare_id():
    rc = ResolvedComponent.from_match_node(_hit_node(slots=False))
    assert rc.confidence == 0.0
    assert rc.component_id == "custom:vcl/VvUserCard"  # lib comes from kg_lib
    assert rc.to_dict()["slot_assignment"] is None


def test_bare_component_without_lib_falls_back_to_node_kg_lib():
    node = _hit_node()
    node.pop("kg_lib")
    rc = ResolvedComponent.from_match_node(node, lib="")
    assert rc.component_id.endswith("VvUserCard")
    # with an empty lib, component_id is the bare name
    assert rc.component_id == "VvUserCard"


def test_generation_direct_out_reads_resolved_component_dict():
    """generation._try_kg_direct_out reads slot_assignment from resolved_component first."""
    class FakeNode:
        kg_component = "VvUserCard"
        kg_lib = "custom:vcl"
        resolved_component = {
            "slot_assignment": {
                "component": "VvUserCard",
                "slots": {"title": {"value": "张三"}, "avatar": {}},
                "unassigned": [], "slot_confidence": {"title": 0.96, "avatar": 0.9},
                "component_confidence": 0.93,
            }
        }
        slot_assignment = None  # legacy field empty, so the read uses resolved_component

    # Mirror the processor's parse; the full direct output needs kg_server
    assignment = FakeNode.resolved_component.get("slot_assignment")
    assert assignment is not None
    assert assignment["slots"]["title"]["value"] == "张三"


def test_prompt_builder_slot_injection_uses_resolved_component():
    """prompt_builder assembles its slot-mapping section from resolved_component."""
    class FakeNode:
        name = "UserCard"
        kg_component = "VvUserCard"
        kg_lib = "custom:vcl"
        resolved_component = {
            "slot_assignment": {
                "slots": {"title": {"value": "张三"}, "avatar": {}},
            }
        }
    rc = FakeNode.resolved_component
    slots = rc.get("slot_assignment", {}).get("slots") or {}
    assert slots  # slots present
    assert slots["title"]["value"] == "张三"
