# -*- coding: utf-8 -*-
"""Label + value structural-signature matching-unit synthesis (`_propose_struct_regions`, layer 2) unit tests.

Covers:
- a Time label with two same-row time values (AM 07:00 / 07:30) → a matching unit is synthesized
- a single value does not trigger it (Date + 4 August 2021 is an ordinary field row)
- values above the label do not trigger it (the opposite direction from a Tags radio group)
- fewer than 2 value members do not trigger it
- a non-text label does not trigger it (for example "[文本组]" (text group))
- the matching unit bbox is the union of the label and its values
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import (
    _extract_node_text,
    _is_value_node,
    _propose_struct_regions,
)


def _mk_text(name, x, y, w, h, text):
    return {
        "name": name, "_class": "text", "x": x, "y": y,
        "width": w, "height": h, "text": text,
        "semantic_label": f"[文本]({text})", "layers": [],
    }


def _mk_group(name, x, y, w, h, layers, label=None):
    return {
        "name": name, "_class": "group", "x": x, "y": y,
        "width": w, "height": h,
        "semantic_label": label or "[文本组](背景=白; 文字=深色; 横向排列)",
        "layers": layers,
    }


def _mk_page(name, x, y, w, h, layers):
    n = _mk_group(name, x, y, w, h, layers, label="[页面](背景=白)")
    return n


# ---------------------------------------------------------------------------
# Time label plus two same-row time values
# ---------------------------------------------------------------------------
def _mk_time_picker_page():
    time_label = _mk_text("Time", 30, 308, 32, 16, "Time")
    g62 = _mk_group("Group 62", 62, 340, 83, 18.75, [
        _mk_text("AM", 120, 340, 25, 18.75, "AM"),
        _mk_text("07:00", 62, 340, 41, 18.75, "07:00"),
    ])
    g63 = _mk_group("Group 63", 227, 340, 83, 18.75, [
        _mk_text("AM", 285, 340, 25, 18.75, "AM"),
        _mk_text("07:30", 227, 340, 41, 18.75, "07:30"),
    ])
    bg = _mk_page("Rectangle 635", 0, 0, 375, 812, [
        time_label, g62, g63,
        _mk_text("Date", 30, 214, 30, 16, "Date"),
        _mk_text("4 August 2021", 30, 246, 105, 18.75, "4 August 2021"),
    ])
    return bg


class TestStructRegions:
    def test_time_picker_merged(self):
        tree = _mk_time_picker_page()
        regions = _propose_struct_regions(tree)
        assert len(regions) == 1
        region = regions[0]
        # bbox = Time ∪ Group62 ∪ Group63
        assert region["x"] == pytest.approx(30, abs=1)
        assert region["y"] == pytest.approx(308, abs=1)
        assert region["width"] == pytest.approx(280, abs=1)  # 30..310
        assert region["height"] == pytest.approx(51, abs=1)  # 308..358.75
        # Members: Time plus the two value groups
        names = sorted(c["name"] for c in region["layers"])
        assert names == ["Group 62", "Group 63", "Time"]
        assert region.get("_struct_region") is True
        assert "Time" in region["semantic_label"]

    def test_single_value_not_merged(self):
        # Date with a single value, 4 August 2021 → fewer than 2 value members, so it does not trigger
        tree = _mk_page("Rectangle 635", 0, 0, 375, 812, [
            _mk_text("Date", 30, 214, 30, 16, "Date"),
            _mk_text("4 August 2021", 30, 246, 105, 18.75, "4 August 2021"),
            _mk_text("其它", 300, 300, 50, 20, "其它"),
        ])
        regions = _propose_struct_regions(tree)
        assert regions == []

    def test_values_above_label_not_merged(self):
        # Values above the label (the opposite direction from a Tags radio group) → does not trigger
        tree = _mk_page("Rectangle 635", 0, 0, 375, 812, [
            _mk_text("Personal", 52, 524, 64, 18.75, "Personal"),
            _mk_text("Private", 163, 524, 51, 18.75, "Private"),
            _mk_text("Secret", 263, 524, 47, 18.75, "Secret"),
            _mk_text("Tags", 27, 571, 32, 16, "Tags"),
        ])
        regions = _propose_struct_regions(tree)
        assert regions == []

    def test_no_values_not_merged(self):
        tree = _mk_page("Rectangle 635", 0, 0, 375, 812, [
            _mk_text("Time", 30, 308, 32, 16, "Time"),
            _mk_text("其它A", 300, 400, 50, 20, "其它A"),
            _mk_text("其它B", 300, 430, 50, 20, "其它B"),
        ])
        regions = _propose_struct_regions(tree)
        assert regions == []

    def test_value_node_judgment(self):
        # A "[文本组]" (text group) container is a value member
        assert _is_value_node(_mk_group("G", 0, 0, 50, 20, []))
        # When the label is generalized to "[容器]" (container), the direct children still provide formatted-value evidence
        generic_value_group = _mk_group(
            "GenericValue", 0, 0, 83, 18.75,
            [_mk_text("AM", 0, 0, 25, 18.75, "AM"),
             _mk_text("07:30", 25, 0, 41, 18.75, "07:30")],
            label="[容器](背景=灰; 横向排列)",
        )
        assert _is_value_node(generic_value_group)
        # A formatted value (colon / letter / unit) is a value member
        assert _is_value_node(_mk_text("T", 0, 0, 50, 20, "07:00"))
        assert _is_value_node(_mk_text("T", 0, 0, 50, 20, "4 August 2021"))
        assert _is_value_node(_mk_text("T", 0, 0, 50, 20, "12.5万"))
        # A pure number (a data-row value) is not a value member (a step-count card with 15 / 5 / 23)
        assert not _is_value_node(_mk_text("T", 0, 0, 50, 20, "15"))
        assert not _is_value_node(_mk_text("T", 0, 0, 50, 20, "23"))
        assert not _is_value_node(_mk_text("T", 0, 0, 50, 20, "2021"))
        # A plain-text label is not a value member
        assert not _is_value_node(_mk_text("T", 0, 0, 50, 20, "Time"))
        # A node that is neither a container nor text is not a value member
        assert not _is_value_node({"name": "x", "_class": "shapePath", "x": 0, "y": 0, "width": 1, "height": 1})

    def test_extract_node_text(self):
        assert _extract_node_text(_mk_text("T", 0, 0, 10, 10, "登录界面")) == "登录界面"
        # A "[文本]" (text) label with no text field
        n = _mk_text("T", 0, 0, 10, 10, "")
        n["semantic_label"] = "[文本](登录界面)"
        assert _extract_node_text(n) == "登录界面"

    def test_data_row_pure_numbers_not_merged(self):
        # A step-count card: a Today Daily title with pure-number values 15 / 5 / 23 below it (a data row)
        # → pure numbers are not value members → nothing is synthesized
        tree = _mk_page("Rectangle", 0, 0, 375, 812, [
            _mk_text("Today Daily", 42, 184, 96, 20, "Today Daily"),
            _mk_text("15", 76, 247, 33, 42, "15"),
            _mk_text("5", 189, 247, 21, 42, "5"),
            _mk_text("23", 288, 247, 39, 42, "23"),
        ])
        regions = _propose_struct_regions(tree)
        assert regions == []

    def test_region_semantic_label_has_label_and_values(self):
        tree = _mk_time_picker_page()
        regions = _propose_struct_regions(tree)
        assert len(regions) == 1
        label = regions[0]["semantic_label"]
        # The label text is kept and a value format cue (time) is injected,
        # avoiding generic words like "标签" (label) and "区域" (a generic term for the unit)
        assert "Time" in label
        assert "时间" in label
        assert "标签" not in label
        assert "区域" not in label
