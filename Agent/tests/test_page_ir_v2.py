from __future__ import annotations

import copy

import pytest

from Agent.generation.models import CodeBlockNode
from Agent.page_ir import (
    bind_generation_page_ir,
    build_source_page_ir,
    enrich_page_ir,
    source_facts_fingerprint,
    validate_page_ir,
    validate_generated_resource_coverage,
)


def _ui_tree() -> dict:
    return {
        "name": "Home",
        "_class": "artboard",
        "x": 0,
        "y": 0,
        "width": 375,
        "height": 812,
        "_source": {"guid": "page"},
        "layers": [
            {
                "name": "Hero",
                "_class": "group",
                "x": 12,
                "y": 40,
                "width": 351,
                "height": 200,
                "_source": {"guid": "hero", "parent_guid": "page"},
                "fills": [{"image_ref": "hero.png"}],
                "layers": [],
            },
            {
                "name": "Bottom Tabs",
                "_class": "group",
                "x": 0,
                "y": 742,
                "width": 375,
                "height": 70,
                "_source": {"guid": "tabs", "parent_guid": "page"},
                "layers": [],
            },
            {
                "name": "Status Bar",
                "_class": "group",
                "x": 0,
                "y": 0,
                "width": 375,
                "height": 24,
                "_source": {"guid": "status", "parent_guid": "page"},
                "layers": [],
            },
        ],
    }


def test_page_ir_v2_source_facts_are_stable_and_matching_only_enriches():
    tree = _ui_tree()
    source = build_source_page_ir(tree, page_name="Home")
    before = copy.deepcopy(source["source_facts"])
    before_hash = source_facts_fingerprint(before)

    tagged = copy.deepcopy(tree)
    tagged["layers"][0]["semantic_label"] = "[头图卡片]"
    tagged["layers"][1]["semantic_label"] = "[底部导航栏]"
    tagged["layers"][1]["kg_component"] = "VvCommunityBottomTabs"
    tagged["layers"][2]["semantic_label"] = "[状态栏]"
    enriched = enrich_page_ir(source, tagged)

    assert enriched["schema_version"] == "2.0"
    assert enriched["source_facts"] == before
    assert enriched["provenance"]["source_facts_sha256"] == before_hash
    assert enriched["source_facts"]["image_assets"][0]["arkui_resource"] == (
        "$r('app.media.hero')"
    )
    fixed = {item["node_id"]: item["edge"]
             for item in enriched["generation_constraints"]["fixed_layers"]}
    assert fixed == {"sketch:tabs": "bottom", "sketch:status": "top"}


def test_page_ir_v2_detects_source_fact_mutation():
    page_ir = build_source_page_ir(_ui_tree())
    page_ir["source_facts"]["viewport"]["width"] = 999
    with pytest.raises(ValueError, match="指纹"):
        validate_page_ir(page_ir)


def test_page_ir_v2_resource_gate_uses_perception_facts():
    page_ir = build_source_page_ir(_ui_tree())
    assert validate_generated_resource_coverage(page_ir, "Image('placeholder')") == [
        "PageIR required 图片未引用: hero"
    ]
    assert validate_generated_resource_coverage(
        page_ir, "Image($r('app.media.hero'))"
    ) == []


def _code_tree() -> CodeBlockNode:
    page = CodeBlockNode(
        name="Home",
        code_block_type="page",
        file_path="entry/src/main/ets/pages/Home.ets",
        source_node_id="sketch:page",
        visual_props={"x": 0, "y": 0, "width": 375, "height": 812},
    )
    page.children = [
        CodeBlockNode(
            name="Hero",
            code_block_type="block",
            file_path="",
            source_node_id="sketch:hero",
            visual_props={"x": 12, "y": 40, "width": 351, "height": 200},
        ),
        CodeBlockNode(
            name="BottomTabs",
            code_block_type="block",
            file_path="",
            source_node_id="sketch:tabs",
            kg_component="VvCommunityBottomTabs",
            visual_props={"x": 0, "y": 742, "width": 375, "height": 70},
        ),
        CodeBlockNode(
            name="StatusBar",
            code_block_type="block",
            file_path="",
            source_node_id="sketch:status",
            visual_props={"x": 0, "y": 0, "width": 375, "height": 24},
        ),
    ]
    return page


def test_generation_binding_is_shadow_only_and_keeps_code_tree_layout():
    tree = _ui_tree()
    source = build_source_page_ir(tree)
    tagged = copy.deepcopy(tree)
    tagged["layers"][1]["semantic_label"] = "[底部导航栏]"
    tagged["layers"][1]["kg_component"] = "VvCommunityBottomTabs"
    tagged["layers"][2]["semantic_label"] = "[状态栏]"
    matched = enrich_page_ir(source, tagged)
    code_tree = _code_tree()
    before_facts = copy.deepcopy(matched["source_facts"])
    bound = bind_generation_page_ir(matched, code_tree)

    assert bound["source_facts"] == before_facts
    assert len(bound["generation_constraints"]["units"]) == 3
    assert [unit["source_node_id"] for unit in bound["units"]] == [
        "sketch:hero", "sketch:tabs", "sketch:status",
    ]
    # The fixed verdict of PageIR lives in the audit file only and is never
    # written back to CodeBlockNode.
    assert all(child.fixed_layer == "" for child in code_tree.children)
