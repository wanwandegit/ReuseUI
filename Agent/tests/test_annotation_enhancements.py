"""Offline tests for the structural enrichment of the annotation layer."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.annotation_enhancer import (  # noqa: E402
    enrich_semantic_annotations, normalize_tab_item_roles, _is_tab_container,
)


def _text(name: str, x: float, y: float, value: str) -> dict:
    return {
        "name": name, "_class": "text", "x": x, "y": y,
        "width": 80, "height": 18, "text": value,
        "semantic_label": f"[文本]({value})", "layers": [],
    }


def _card(name: str, y: float) -> dict:
    return {
        "name": name, "_class": "group", "x": 12, "y": y,
        "width": 300, "height": 72,
        "semantic_label": "[卡片](背景=白; 纵向排列)",
        "layers": [_text(f"{name}-title", 20, y + 10, name)],
    }


def test_enrichment_adds_generic_roles_and_structure_evidence():
    tree = {
        "name": "page", "_class": "group", "x": 0, "y": 0,
        "width": 360, "height": 800, "semantic_label": "[页面]",
        "layers": [{
            "name": "form", "_class": "group", "x": 10, "y": 20,
            "width": 320, "height": 100,
            "semantic_label": "[表单](背景=白; 纵向排列)",
            "layers": [_text("user", 20, 30, "账号")],
        }],
    }

    enrich_semantic_annotations(tree)
    form = tree["layers"][0]
    text = form["layers"][0]

    assert tree["semantic_role"] == "page"
    assert form["semantic_role"] == "form"
    assert form["content_kind"] == "container"
    assert form["semantic_layout"] == ""
    assert "child_structure" in form["semantic_evidence"]
    assert text["semantic_role"] == "text"
    assert text["content_kind"] == "text"
    assert text["semantic_confidence"] == 0.98
    assert text["annotation_node_id"] == "root.0.0"


def test_enrichment_marks_only_clear_repeated_container_siblings():
    tree = {
        "name": "page", "_class": "group", "width": 360, "height": 800,
        "semantic_label": "[页面]", "layers": [_card("a", 20),
                                                    _card("b", 110),
                                                    _card("c", 200)],
    }
    enrich_semantic_annotations(tree)
    cards = tree["layers"]

    assert {c["repeat_group_id"] for c in cards} == {"root:repeat"}
    assert [c["repeat_index"] for c in cards] == [0, 1, 2]
    assert {c["repeat_count"] for c in cards} == {3}
    assert all("repeat_structure" in c["semantic_evidence"] for c in cards)


def test_enrichment_does_not_repeat_overlapping_or_decorative_nodes():
    tree = {
        "name": "page", "_class": "group", "width": 360, "height": 800,
        "semantic_label": "[页面]", "layers": [
            {**_card("a", 20), "x": 10},
            {**_card("b", 25), "x": 10},
            {**_card("c", 30), "x": 10},
            {"name": "bg", "_class": "shapePath", "x": 0, "y": 0,
             "width": 100, "height": 100, "semantic_label": "[装饰线]",
             "layers": []},
        ],
    }
    enrich_semantic_annotations(tree)

    assert all("repeat_group_id" not in c for c in tree["layers"][:3])
    assert tree["layers"][3]["content_kind"] == "decorative"
    assert "decorative_class" in tree["layers"][3]["semantic_evidence"]


# ── tab container canonicalization ────────────────────────────────────────

def _tab_item(name: str, label: str, text: str = "") -> dict:
    return {
        "name": name, "_class": "group", "x": 10, "y": 10,
        "width": 60, "height": 40, "text": text,
        "semantic_label": label, "layers": [],
    }


def _tab_bar() -> dict:
    return {
        "name": "tab-background", "_class": "group", "x": 0, "y": 800,
        "width": 375, "height": 70,
        "semantic_label": "[导航栏](背景=白; 文字/图标=蓝/灰; 横向排列)",
        "layers": [
            _tab_item("mine-tab", "[导航项](背景=白; 文字=深色; 纵向排列)"),
            _tab_item("message-tab", "[选项卡](背景=白; 文字=深色; 纵向排列: 圆形图)"),
            _tab_item("hot-tab", "[标签](背景=透明; 文字=蓝; 纵向排列)"),
            _tab_item("home-tab", "[导航项](背景=透明; 文字=灰色; 纵向排列)"),
        ],
    }


def test_normalize_tab_item_roles_converts_tab_context_to_tab_item():
    """In a tab-container context "导航项" (nav item), "选项卡" (tab) and "标签" (tag)
    normalize to semantic_role=tab_item; semantic_label is left untouched (not
    disguised as an icon)."""
    tree = {"name": "page", "semantic_label": "[页面]", "layers": [_tab_bar()]}
    normalize_tab_item_roles(tree)
    bar = tree["layers"][0]
    roles = [c["semantic_role"] for c in bar["layers"]]
    assert roles == ["tab_item", "tab_item", "tab_item", "tab_item"]
    # the label is not rewritten
    assert bar["layers"][0]["semantic_label"].startswith("[导航项]")
    assert bar["layers"][3]["semantic_label"].startswith("[导航项]")


def test_normalize_tab_item_roles_guards_ordinary_tag():
    """A plain "标签" (tag) label outside a tab-container context is not rewritten to tab_item."""
    tree = {
        "name": "page", "semantic_label": "[页面]",
        "layers": [{
            "name": "article", "_class": "group",
            "semantic_label": "[卡片](背景=白; 纵向排列)",
            "layers": [_tab_item("tag", "[标签](新品)")],
        }],
    }
    normalize_tab_item_roles(tree)
    # Outside a tab context normalize writes no semantic_role, so it can never become tab_item
    assert tree["layers"][0]["layers"][0].get("semantic_role") != "tab_item"


def test_normalize_is_idempotent_and_does_not_touch_non_tab_roles():
    tree = {"name": "page", "semantic_label": "[页面]", "layers": [_tab_bar()]}
    normalize_tab_item_roles(tree)
    second = [c["semantic_role"] for c in tree["layers"][0]["layers"]]
    normalize_tab_item_roles(tree)
    assert [c["semantic_role"] for c in tree["layers"][0]["layers"]] == second
    # A non-tab container is untouched: no role written, no sibling rewritten
    tree2 = {"name": "page", "semantic_label": "[页面]",
             "layers": [{"name": "card", "semantic_label": "[卡片]",
                         "layers": [_tab_item("t", "[标签](内容)")]}]}
    normalize_tab_item_roles(tree2)
    assert tree2["layers"][0]["layers"][0].get("semantic_role") != "tab_item"


def test_e3_end_to_end_bottomtabs_structure_strong():
    """End to end: after enrichment (including tab normalization) the BottomTabs structure
    signature matches and the identity-evidence gate reports strong."""
    from Agent.matching.processor import (
        _observed_structure_signature, _structure_roles_match,
        _identity_evidence_strength, _load_lib_doc_texts,
    )
    from Agent.matching.slot_schema import structure_schema, build_slot_manifest
    docs = _load_lib_doc_texts(["vcl"])
    ss = structure_schema(build_slot_manifest(["vcl"]))
    tree = {"name": "实例_container_007",
            "semantic_label": "[实例](类型=container; 含文本 首页|消息|热点|我的)",
            "layers": [_tab_bar(),
                       _tab_item("r1", "[实例](类型=article; 变体=text_title_content)",
                                 "消息|热点"),
                       _tab_item("r2", "[实例](类型=article; 变体=text_title_content)",
                                 "我的|首页")]}
    enrich_semantic_annotations(tree)
    sig = _observed_structure_signature(tree)
    assert "icon" in sig.get("primitive_counts", {}), sig
    assert _structure_roles_match(sig, ss.get("VvCommunityBottomTabs") or set())
    ev = _identity_evidence_strength(tree, "VvCommunityBottomTabs", [], docs)
    assert ev["strong"], ev
