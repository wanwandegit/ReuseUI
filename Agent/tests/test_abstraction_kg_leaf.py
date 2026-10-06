# -*- coding: utf-8 -*-
"""Unit tests for the knowledge-graph leaf short-circuit in tree abstraction.

Covers: for a kg node (a library component already recognized by matching), _process
demotes the whole subtree to none and marks the node itself as a block using the library
component name, without recursing into children or calling the LLM. generation's
_build_code_node already does _demote_kg_children with children=[], so any blocks built
for a kg node's descendants would never be referenced, only wasting LLM calls.

A stub generator drives TreeAbstracter.run without any LLM to verify:
- a kg node becomes a block with code_block_name set to the library component name
- the entire kg subtree becomes none (absorbed later by _collect_children, no orphan blocks)
- the post-processing steps (_merge_nested_same_name/_collapse_passthrough_blocks) do not
  mishandle the demoted subtree
- non-kg nodes still go through the LLM (the stub decides block or none)
"""
import sys
import warnings
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
warnings.filterwarnings("ignore")

from Agent.generation.abstraction import TreeAbstracter  # noqa: E402


class _StubGen:
    """Stub generator that returns a preset code_block_type and never calls the LLM."""

    def __init__(self, default="block"):
        self.default = default
        self.calls = 0

    async def generate(self, system, prompt, node_name=""):
        self.calls += 1
        return '{"code_block_type": "%s", "code_block_name": "StubBlock"}' % self.default


def _mk(group_label="[页面](背景=白)"):
    return {
        "name": "Page", "_class": "group",
        "semantic_label": group_label, "width": 375, "height": 812,
        "layers": [
            {
                "name": "实例_region_002", "_class": "group",
                "semantic_label": "[商品卡片](背景=白)",
                "kg_component": "VvCartProductItem", "kg_lib": "custom:vcl",
                "layers": [
                    {"name": "CardBackground", "_class": "shapePath",
                     "semantic_label": "[背景]", "layers": []},
                    {"name": "ProductInfo", "_class": "group",
                     "semantic_label": "[文本组]", "layers": [
                         {"name": "ProductName", "_class": "text",
                          "semantic_label": "[文本](Matterhorn)", "text": "Matterhorn", "layers": []},
                     ]},
                    {"name": "ProductImage", "_class": "group",
                     "semantic_label": "[图片]", "layers": []},
                ],
            },
        ],
    }


def _find_kg(tree):
    out = []
    def walk(n, parent=None):
        if n.get("kg_component"):
            out.append(n)
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                walk(c)
    walk(tree)
    return out if out else None


class TestKgLeaf:
    def _run(self, gen, tree=None):
        import asyncio
        return asyncio.run(TreeAbstracter(gen, max_concurrent=2).run(tree or _mk()))

    def test_kg_node_is_block_with_component_name(self):
        gen = _StubGen()
        tree = self._run(gen)
        kg = _find_kg(tree)
        assert kg is not None
        node = kg[0]
        assert node["code_block_type"] == "block"
        assert node["code_block_name"] == "VvCartProductItem"
        # Only the page root (non-kg) triggers one LLM call; the kg node short-circuits
        # itself and calls nothing further. If the kg node did go through the LLM, the
        # stub would return the StubBlock name, so asserting the library component name
        # is evidence of the short-circuit.
        assert gen.calls == 1

    def test_kg_subtree_all_none(self):
        gen = _StubGen()
        tree = self._run(gen)
        kg = _find_kg(tree)[0]
        subtree_types = []

        def walk(n):
            for c in n.get("layers", []) or []:
                if isinstance(c, dict):
                    subtree_types.append(c.get("code_block_type"))
                    walk(c)
        walk(kg)
        assert subtree_types and all(t == "none" for t in subtree_types)

    def test_non_kg_still_uses_llm(self):
        gen = _StubGen(default="none")
        tree = self._run(gen)
        # the page root (non-kg) goes through the LLM
        assert gen.calls >= 1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))