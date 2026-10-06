"""Offline regression covering MatchingUnit-driven generation granularity."""

from __future__ import annotations

import asyncio

from Agent.generation.abstraction import TreeAbstracter
from Agent.generation.code_tree import CodeTreeBuilder
from Agent.generation.prompt_builder import _build_unified_prompt


class _NoopGenerator:
    def __init__(self):
        self.calls = 0

    async def generate(self, system, prompt, node_name=""):
        self.calls += 1
        return '{"code_block_type":"block","code_block_name":"Unexpected"}'


def _node(name: str, *, layers=None, **kwargs) -> dict:
    node = {
        "name": name,
        "_class": kwargs.pop("_class", "group"),
        "x": kwargs.pop("x", 0),
        "y": kwargs.pop("y", 0),
        "width": kwargs.pop("width", 100),
        "height": kwargs.pop("height", 100),
        "layers": list(layers or []),
    }
    node.update(kwargs)
    return node


def _run(tree: dict):
    generator = _NoopGenerator()
    abstracted = asyncio.run(TreeAbstracter(generator, max_concurrent=2).run(tree))
    return generator, abstracted, CodeTreeBuilder().build(abstracted)


def test_generation_units_replace_per_node_abstraction_and_keep_nesting():
    nested_leaf = _node("NestedText", _class="text", text="Nested")
    nested = _node(
        "NestedCard", layers=[nested_leaf], _generation_unit=True,
        generation_unit_id="unit_nested", generation_unit_kind="custom_block",
        semantic_label="[嵌套卡片]",
    )
    ordinary = _node("OrdinaryGroup", layers=[_node("Title", _class="text", text="Hello")])
    outer = _node(
        "OuterCard", layers=[ordinary, nested], _generation_unit=True,
        generation_unit_id="unit_outer", generation_unit_kind="custom_block",
        semantic_label="[外层卡片]",
    )
    wrapper = _node("Wrapper", layers=[outer])
    page = _node(
        "Page", layers=[wrapper], semantic_label="[页面]",
        _generation_units_projected=True, generation_unit_count=2,
    )

    generator, abstracted, code_tree = _run(page)

    assert generator.calls == 0, "Unit 模式不应再调用逐节点 abstraction LLM"
    abs_outer = abstracted["layers"][0]["layers"][0]
    assert abstracted["code_block_type"] == "none"
    assert abstracted["layers"][0]["code_block_type"] == "none"
    assert abs_outer["code_block_type"] == "block"
    assert abs_outer["layers"][0]["code_block_type"] == "none"
    assert abs_outer["layers"][1]["code_block_type"] == "block"

    assert [child.generation_unit_id for child in code_tree.children] == ["unit_outer"]
    assert [child.generation_unit_id for child in code_tree.children[0].children] == ["unit_nested"]


def test_repeated_same_name_generation_units_are_not_deduplicated():
    units = [
        _node(
            "NewsCard", _generation_unit=True, generation_unit_id=f"unit_{i}",
            generation_unit_kind="custom_block", semantic_label="[新闻卡片]",
        )
        for i in range(2)
    ]
    page = _node(
        "Page", layers=units, _generation_units_projected=True,
        generation_unit_count=2, semantic_label="[页面]",
    )
    generator, abstracted, code_tree = _run(page)
    assert generator.calls == 0
    assert [node["code_block_type"] for node in abstracted["layers"]] == ["block", "block"]
    assert [child.generation_unit_id for child in code_tree.children] == ["unit_0", "unit_1"]


def test_library_generation_unit_absorbs_internal_and_nested_units():
    nested = _node(
        "Nested", _generation_unit=True, generation_unit_id="nested",
        generation_unit_kind="custom_block",
    )
    library = _node(
        "LibraryCard", layers=[_node("Text", _class="text", text="A"), nested],
        _generation_unit=True, generation_unit_id="library",
        generation_unit_kind="library_component",
        kg_component="VvCard", kg_lib="custom:vcl",
    )
    page = _node(
        "Page", layers=[library], _generation_units_projected=True,
        generation_unit_count=2, semantic_label="[页面]",
    )
    generator, abstracted, code_tree = _run(page)
    assert generator.calls == 0
    abs_library = abstracted["layers"][0]
    assert abs_library["code_block_type"] == "block"
    assert all(child["code_block_type"] == "none" for child in abs_library["layers"])
    assert len(code_tree.children) == 1
    assert code_tree.children[0].kg_component == "VvCard"
    assert code_tree.children[0].children == []


def test_generation_unit_prompt_declares_instance_boundary_without_slot_contract():
    """With slot assignment and pass-through removed, CodeBlockNode.slot_assignment
    is no longer injected into the prompt: slot semantics are left to the
    generation LLM reading the component API docs, not to a matching contract."""
    unit = _node(
        "ProfileCard", _generation_unit=True, generation_unit_id="profile_1",
        generation_unit_kind="library_component", kg_component="VvProfileCard",
        kg_lib="custom:vcl", slot_assignment={
            "slots": {"title": {"value": "Alice"}},
            "slot_confidence": {"title": 0.9},
        },
    )
    page = _node(
        "Page", layers=[unit], _generation_units_projected=True,
        generation_unit_count=1, semantic_label="[页面]",
    )
    _generator, _abstracted, code_tree = _run(page)
    prompt = _build_unified_prompt(code_tree.children[0])
    assert "canonical MatchingUnit `profile_1`" in prompt
    # The slot-contract section is gone: slot_assignment content must not leak into the prompt.
    assert "slot_assignment" not in prompt
    assert "title: 'Alice'" not in prompt


def test_page_prompt_recovers_nested_unowned_title_without_component_internals():
    title = _node(
        "Add Teammates", _class="text", text="Add Teammates",
        x=60, y=100, width=156, height=24,
        semantic_label="[文本](Add Teammates)", semantic_role="text",
    )
    background = _node("Background", layers=[title], x=0, y=0, width=375, height=812)
    internal = _node(
        "Internal label", _class="text", text="Must stay encapsulated",
        semantic_label="[文本](Must stay encapsulated)", semantic_role="text",
    )
    unit = _node(
        "Card", layers=[internal], _generation_unit=True,
        generation_unit_id="card_1", generation_unit_kind="custom_block",
    )
    page = _node(
        "Page", layers=[background, unit], width=375, height=812,
        _generation_units_projected=True, generation_unit_count=1,
        semantic_label="[页面]",
    )
    _generator, _abstracted, code_tree = _run(page)
    code_tree.children[0].generated_code = "@Component export struct Card { build() {} }"

    prompt = _build_unified_prompt(code_tree)

    assert "文本: Add Teammates" in prompt
    assert "Must stay encapsulated" not in prompt
