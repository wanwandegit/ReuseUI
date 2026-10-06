# -*- coding: utf-8 -*-
"""Unit tests for anchored-region synthesis from doc default-value text.

Coverage:
- _load_doc_default_texts: extracting default values from a doc-spec attribute table (noise
  defaults filtered)
- _is_anchor_text: qualifying a default-value text
- _find_text_anchors: verbatim anchor search in the tree (triggered only by at least 2 matched
  attributes)
- _propose_anchored_regions: merging same-parent vertical fragments into a region (a brand-header
  scene)
- guards: a single anchor does not trigger / non-siblings are not merged / side-by-side is not
  merged / too large a gap is not merged / a non-compact bbox is not merged / too large a region
  share is not merged
"""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import (
    _find_text_anchors,
    _is_anchor_text,
    _load_doc_default_texts,
    _propose_anchored_regions,
    _unique_default_text_bundle_candidate,
)


# ---------------------------------------------------------------------------
# _is_anchor_text: default-value qualification
# ---------------------------------------------------------------------------
class TestAnchorText:
    def test_cjk_two_chars_ok(self):
        assert _is_anchor_text("登录界面")

    def test_cjk_one_char_rejected(self):
        # a one-character default value has no discriminating power
        assert not _is_anchor_text("号")

    def test_ascii_three_chars_ok(self):
        assert _is_anchor_text("Matterhorn")

    def test_ascii_short_rejected(self):
        assert not _is_anchor_text("AB")

    def test_placeholders_rejected(self):
        assert not _is_anchor_text("-")
        assert not _is_anchor_text("''")
        assert not _is_anchor_text(" ")

    def test_numeric_rejected(self):
        assert not _is_anchor_text("8")
        assert not _is_anchor_text("07:30")

    def test_quoted_stripped_by_caller(self):
        # _load_doc_default_texts strips the quotes, so here the text inside the quotes is judged directly
        assert _is_anchor_text("登录界面")


# ---------------------------------------------------------------------------
# _load_doc_default_texts: doc parsing (the real vcl library)
# ---------------------------------------------------------------------------
class TestLoadDocDefaults:
    def test_vcl_lib_has_brand_header_defaults(self):
        defaults = _load_doc_default_texts(["vcl"])
        # the title/subtitle defaults of VvLoginBrandHeader anchor verbatim
        entries = defaults.get("VvLoginBrandHeader", [])
        props = {p for p, _v in entries}
        assert "title" in props
        assert "subtitle" in props
        vals = {v for _p, v in entries}
        assert "登录界面" in vals
        assert "登录账号以使用更多服务" in vals

    def test_no_placeholder_defaults(self):
        # the logo default is '', which must not enter the anchor (empty text has no discriminating power)
        defaults = _load_doc_default_texts(["vcl"])
        entries = defaults.get("VvLoginBrandHeader", [])
        vals = {v for _p, v in entries}
        assert "" not in vals

    def test_constructor_array_default_forms_bundle_without_changing_corpus(self):
        defaults = _load_doc_default_texts(["vcl"])
        node = _mk_group("bottom-tabs", 0, 700, 375, 66, [
            _mk_text(label, index * 80, 720, 60, 20, label)
            for index, label in enumerate(("首页", "热点", "消息", "我的"))
        ])
        candidates = [
            ("VvCommunityBottomTabs", "", "custom:vcl"),
            ("VvNewsTabBar", "", "custom:vcl"),
        ]
        result = _unique_default_text_bundle_candidate(node, candidates, defaults)
        assert result is not None and result[0] == "VvCommunityBottomTabs"
        assert set(result[1]) == {"首页", "热点", "消息", "我的"}


class TestUniqueDefaultTextBundle:
    def test_login_fields_uniquely_identify_form_panel(self):
        node = _mk_group("input-panel", 20, 170, 320, 80, [
            _mk_text("account", 30, 180, 100, 20, "账号"),
            _mk_text("password", 30, 220, 100, 20, "密码"),
        ])
        candidates = [
            ("VvLoginFormPanel", "", "custom:vcl"),
            ("VvNewsCard", "", "custom:vcl"),
        ]
        result = _unique_default_text_bundle_candidate(node, candidates)
        assert result is not None and result[0] == "VvLoginFormPanel"
        assert set(result[1]) >= {"账号", "密码"}

    def test_single_default_text_is_not_a_bundle(self):
        node = _mk_group("input-panel", 20, 170, 320, 80, [
            _mk_text("account", 30, 180, 100, 20, "账号"),
        ])
        candidates = [("VvLoginFormPanel", "", "custom:vcl")]
        assert _unique_default_text_bundle_candidate(node, candidates) is None


# ---------------------------------------------------------------------------
# _find_text_anchors: anchor search in the tree
# ---------------------------------------------------------------------------
def _mk_text(name, x, y, w, h, text):
    return {
        "name": name, "_class": "text", "x": x, "y": y,
        "width": w, "height": h, "text": text,
        "semantic_label": f"[文本]({text})", "layers": [],
    }


def _mk_group(name, x, y, w, h, layers):
    return {
        "name": name, "_class": "group", "x": x, "y": y,
        "width": w, "height": h, "layers": layers,
    }


_DOC_DEFAULTS = {
    "VvLoginBrandHeader": [
        ("title", "登录界面"),
        ("subtitle", "登录账号以使用更多服务"),
    ],
}


class TestFindAnchors:
    def test_text_leaf_anchored(self):
        tree = _mk_group("页面", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 132, 146, 95, 14, "登录账号以使用更多服务"),
        ])
        found = _find_text_anchors(tree, _DOC_DEFAULTS)
        assert "VvLoginBrandHeader" in found
        assert len(found["VvLoginBrandHeader"]) == 2

    def test_single_anchor_not_enough(self):
        # only 1 attribute matched, so do not trigger (a single anchor may be a coincidence)
        tree = _mk_group("页面", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("其它", 10, 10, 50, 20, "其它"),
        ])
        found = _find_text_anchors(tree, _DOC_DEFAULTS)
        assert "VvLoginBrandHeader" not in found

    def test_non_text_node_not_anchored(self):
        # a non-text leaf (a group and similar) is not anchored even when a text field exists
        group = _mk_group("登录界面", 151, 120, 57, 22, [])
        group["text"] = "登录界面"
        group["_class"] = "group"
        tree = _mk_group("页面", 0, 0, 375, 812, [group])
        found = _find_text_anchors(tree, _DOC_DEFAULTS)
        assert "VvLoginBrandHeader" not in found


# ---------------------------------------------------------------------------
# _propose_anchored_regions: region synthesis and guards
# ---------------------------------------------------------------------------
class TestProposeRegions:
    def test_header_three_parts_merged(self):
        # brand header: logo + title + subtitle, same-parent vertical stack (measured geometry)
        logo = _mk_group("logo", 156, 61, 46, 51, [])
        logo["semantic_label"] = "[图标](背景=透明; 灰色点阵图案)"
        bg = _mk_group("Background", 0, 0, 375, 812, [
            logo,
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 132, 146, 95, 14, "登录账号以使用更多服务"),
        ])
        bg["semantic_label"] = "[页面](背景=白)"
        tree = _mk_group("页面根", 0, 0, 375, 812, [bg])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert len(regions) == 1
        region = regions[0]
        # bbox = the union of the three parts, [132,61,95,100] (ground truth)
        assert region["x"] == pytest.approx(132.0, abs=1)
        assert region["y"] == pytest.approx(61.0, abs=1)
        assert region["width"] == pytest.approx(95.0, abs=1)
        assert region["height"] == pytest.approx(100.0, abs=1)
        # members are moved into the region
        assert len(region["layers"]) == 3
        # the original parent no longer holds the members directly
        assert len(bg["layers"]) == 1 and bg["layers"][0] is region
        assert region["_anchored_component"] == "VvLoginBrandHeader"
        assert region["_canonical_anchor_unit_id"] == "anchor:VvLoginBrandHeader"

    def test_fully_instance_covered_anchor_is_not_duplicated(self):
        title = _mk_text("登录界面", 151, 120, 57, 22, "登录界面")
        subtitle = _mk_text(
            "登录账号以使用更多服务", 132, 146, 95, 14,
            "登录账号以使用更多服务",
        )
        title["_source"] = {"guid": "title-guid"}
        subtitle["_source"] = {"guid": "subtitle-guid"}
        bg = _mk_group("Background", 0, 0, 375, 812, [title, subtitle])
        tree = _mk_group("页面根", 0, 0, 375, 812, [bg])
        regions = _propose_anchored_regions(
            tree, _DOC_DEFAULTS,
            covered_member_ids={"title-guid", "subtitle-guid"},
        )
        assert regions == []
        assert bg["layers"] == [title, subtitle]

    def test_single_anchor_no_region(self):
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("其它", 10, 400, 50, 20, "其它"),
        ])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert regions == []

    def test_non_sibling_not_merged(self):
        # anchors under different parents, so do not merge
        inner = _mk_group("内层", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
        ])
        tree = _mk_group("Background", 0, 0, 375, 812, [
            inner,
            _mk_text("登录账号以使用更多服务", 132, 146, 95, 14, "登录账号以使用更多服务"),
        ])
        tree["semantic_label"] = "[页面]"
        # the title is under inner and the subtitle under Background, so there is no common child container
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert regions == []

    def test_side_by_side_not_merged(self):
        # side-by-side (no x overlap), so not a vertical fragment
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_text("登录界面", 10, 120, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 200, 120, 95, 14, "登录账号以使用更多服务"),
        ])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert regions == []

    def test_large_gap_not_merged(self):
        # a 400px vertical gap, so do not merge
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 132, 520, 95, 14, "登录账号以使用更多服务"),
        ])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert regions == []

    def test_full_page_column_not_merged(self):
        # too large a region share (a full-page column), so do not merge (prevents a page-level false merge)
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 10, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 132, 700, 95, 14, "登录账号以使用更多服务"),
        ])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert regions == []

    def test_no_anchor_lib_empty(self):
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 132, 146, 95, 14, "登录账号以使用更多服务"),
        ])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, {})
        assert regions == []

    def test_region_semantic_label_contains_texts(self):
        bg = _mk_group("Background", 0, 0, 375, 812, [
            _mk_text("登录界面", 151, 120, 57, 22, "登录界面"),
            _mk_text("登录账号以使用更多服务", 132, 146, 95, 14, "登录账号以使用更多服务"),
        ])
        bg["semantic_label"] = "[页面](背景=白)"
        tree = _mk_group("页面根", 0, 0, 375, 812, [bg])
        tree["semantic_label"] = "[页面]"
        regions = _propose_anchored_regions(tree, _DOC_DEFAULTS)
        assert len(regions) == 1
        label = regions[0].get("semantic_label", "")
        assert "登录界面" in label
        assert "登录账号以使用更多服务" in label
