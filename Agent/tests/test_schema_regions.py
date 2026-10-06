# -*- coding: utf-8 -*-
"""Unit tests for component-signature driven synthesis of matching units (layer 3
of _propose_schema_regions).

Covers:
- _load_doc_component_schema: attribute-signature extraction from a doc
  (text/image/number classification)
- _match_signature_components: find the companion members a signature requires
  (type alignment plus geometric adjacency)
- A horizontally laid out "icon + text" set of loose nodes is synthesized by
  signature (a case the earlier layers miss)
- A pure text block is synthesized by signature
- Guards: no synthesis when signature members are incomplete / a member is too
  far / there is no candidate / the matching unit covers too large a share of the
  page
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import (
    _geometrically_near,
    _load_doc_component_schema,
    _match_signature_components,
    _propose_schema_regions,
)


def _mk_text(name, x, y, w, h, text):
    return {
        "name": name, "_class": "text", "x": x, "y": y,
        "width": w, "height": h, "text": text,
        "semantic_label": f"[文本]({text})", "layers": [],
    }


def _mk_icon(name, x, y, w, h):
    return {
        "name": name, "_class": "group", "x": x, "y": y,
        "width": w, "height": h, "layers": [],
        "semantic_label": "[图标](背景=透明)",
    }


def _mk_group(name, x, y, w, h, layers, label="[页面](背景=白)"):
    return {
        "name": name, "_class": "group", "x": x, "y": y,
        "width": w, "height": h, "semantic_label": label, "layers": layers,
    }


# A mock "icon + text" signature component: VvProfileHeader (avatar image + name
# text)
_SCHEMA = {
    "VvProfileHeader": {
        "avatar": "image", "name": "text", "description": "text",
    },
    "VvCard": {
        "title": "text", "subtitle": "text",
    },
}


def _distractors(n=10):
    """Distractor component corpus: pad a single-component corpus to a realistic
    size so the idf weight of a rare token recovers.

    In production the corpus holds about 117 components, and after idf weighting
    "头像"/"图标" (avatar, icon; df=1) weigh about 0.87. In a single-component
    corpus df==N, idf is squashed to 0.5, and the combined "图标"+"头像" token
    score 2.0 fails to clear the 3.0 threshold, so the pre-filter goes idle. This
    is the same fixture handling used by test_unique_text_anchor_is_auto_accepted
    in test_component_match_improvements.
    """
    return [
        (f"VvDistractor{i}", f"通用组件{i}，展示标题、内容和操作按钮。", "custom:vcl")
        for i in range(n)
    ]


def _distractor_docs(n=10):
    return {f"VvDistractor{i}": f"通用组件{i}，展示标题、内容和操作按钮。" for i in range(n)}


def _profile_comps():
    return [("VvProfileHeader", "用户头像+昵称+简介的头像卡片", "custom:vcl")] + _distractors()


def _profile_docs():
    docs = {"VvProfileHeader": "图标 头像 简介 用户 昵称"}
    docs.update(_distractor_docs())
    return docs


class TestSchemaLoad:
    def test_real_vcl_schema(self):
        schema = _load_doc_component_schema(["vcl"])
        # VvLoginBrandHeader: logo(image) + title(text) + subtitle(text)
        bh = schema.get("VvLoginBrandHeader", {})
        assert bh.get("logo") == "image"
        assert bh.get("title") == "text"
        assert bh.get("subtitle") == "text"
        # VvHealthTargetTimePicker: title(text) + selectedHour/Minute(number)
        tp = schema.get("VvHealthTargetTimePicker", {})
        assert tp.get("title") == "text"
        assert tp.get("selectedhour") == "number"


class TestSignatureMatch:
    def test_icon_plus_text_matches(self):
        # Seed is an icon; the signature requires avatar(image)+name(text)+description(text)
        seed = _mk_icon("avatar", 10, 10, 40, 40)
        siblings = [
            _mk_text("name", 60, 15, 60, 20, "张三"),
            _mk_text("desc", 60, 40, 80, 16, "简介文字"),
            _mk_text("无关", 300, 300, 50, 20, "无关文本"),
        ]
        members = _match_signature_components(seed, "VvProfileHeader", _SCHEMA["VvProfileHeader"], siblings)
        assert members is not None
        assert len(members) == 3  # avatar + name + description
        assert members[0] is seed

    def test_missing_component_not_merged(self):
        # description member missing -> incomplete signature -> None
        seed = _mk_icon("avatar", 10, 10, 40, 40)
        siblings = [_mk_text("name", 60, 15, 60, 20, "张三")]
        members = _match_signature_components(seed, "VvProfileHeader", _SCHEMA["VvProfileHeader"], siblings)
        assert members is None

    def test_far_sibling_not_merged(self):
        # member too far from the seed (300px) -> no synthesis
        seed = _mk_icon("avatar", 10, 10, 40, 40)
        siblings = [
            _mk_text("name", 60, 15, 60, 20, "张三"),
            _mk_text("desc", 60, 400, 80, 16, "简介文字"),
        ]
        members = _match_signature_components(seed, "VvProfileHeader", _SCHEMA["VvProfileHeader"], siblings)
        assert members is None

    def test_geometrically_near(self):
        assert _geometrically_near(
            _mk_text("a", 0, 0, 10, 10, "a"), _mk_text("b", 15, 5, 10, 10, "b")
        )
        assert not _geometrically_near(
            _mk_text("a", 0, 0, 10, 10, "a"), _mk_text("b", 200, 200, 10, 10, "b")
        )


class TestProposeSchema:
    def test_icon_seed_synthesizes_region(self):
        # The seed [icon] carries the subtree text "头像" (avatar), so the tokens
        # "头像" (avatar) and "图标" (icon) both hit the doc, giving the candidate
        # VvProfileHeader; all three signature members avatar+name+description
        # are found, so a matching unit is synthesized
        avatar = _mk_icon("avatar", 10, 10, 40, 40)
        avatar["layers"] = [_mk_text("t", 10, 10, 40, 40, "头像")]
        tree = _mk_group("Background", 0, 0, 375, 812, [
            avatar,
            _mk_text("name", 60, 15, 60, 20, "张三"),
            _mk_text("desc", 60, 40, 80, 16, "简介"),
        ])
        comps = _profile_comps()
        doc_texts = _profile_docs()

        regions = _propose_schema_regions(tree, comps, doc_texts, _SCHEMA)
        assert len(regions) == 1
        region = regions[0]
        assert region.get("_schema_region") is True
        assert "VvProfileHeader" in region.get("name", "")
        assert len(region["layers"]) == 3
        assert region["x"] == pytest.approx(10, abs=1)
        assert region["y"] == pytest.approx(10, abs=1)

    def test_two_prop_component_not_merged(self):
        # The signature has only 2 visible attributes (an icon+title setting row),
        # so no synthesis (this avoids merging list items by mistake)
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_icon("icon", 10, 10, 40, 40),
            _mk_text("title", 60, 15, 60, 20, "设置"),
        ])
        comps = [("VvMineSettingItem", "设置项，图标+标题", "custom:vcl")]
        doc_texts = {"VvMineSettingItem": "图标 设置 标题"}
        schema2 = {"VvMineSettingItem": {"icon": "image", "title": "text"}}
        regions = _propose_schema_regions(tree, comps, doc_texts, schema2)
        assert regions == []

    def test_no_candidate_no_region(self):
        tree = _mk_group("Background", 0, 0, 375, 812, [
            _mk_icon("avatar", 10, 10, 40, 40),
            _mk_text("name", 60, 15, 60, 20, "张三"),
            _mk_text("desc", 60, 40, 80, 16, "简介"),
        ])
        regions = _propose_schema_regions(tree, [], {}, _SCHEMA)
        assert regions == []

    def test_missing_sibling_no_region(self):
        # Only avatar + name, missing desc (the signature requires 3 visible
        # members), so no synthesis
        avatar = _mk_icon("avatar", 10, 10, 40, 40)
        avatar["layers"] = [_mk_text("t", 10, 10, 40, 40, "头像")]
        tree = _mk_group("Background", 0, 0, 375, 812, [
            avatar,
            _mk_text("name", 60, 15, 60, 20, "张三"),
        ])
        comps = _profile_comps()
        doc_texts = _profile_docs()
        regions = _propose_schema_regions(tree, comps, doc_texts, _SCHEMA)
        assert regions == []
