"""Design-parsing stage tests: design structure parsing (fully local, no LLM or network dependency)

Covers:
- Node dual coordinate systems: abs/rel conversion, recursive update, bounds
  shrinking (protected nodes do not shrink)
- visual-visibility decisions (whether fills/borders and similar styles are enabled)
- artboard-name matching in _select_interface / _normalize (three tiers of
  matching after separator normalization)
- adjuster static utilities: compute_new_x / _overlap_area / _contains /
  _sketch_color_to_hex / _parse_sketch_point / _sketch_gradient_to_arkui /
  normalize_text_for_rendering / _is_valid_container / _has_mask_child
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.perception.adjuster import SketchStructureAdjuster  # noqa: E402
from Agent.perception.node import Node  # noqa: E402
from Agent.perception.processor import _normalize, _select_interface  # noqa: E402


def _node(data, parent=None, parent_abs=(0, 0), original_layer=None):
    return Node(data, parent=parent, parent_abs_coords=parent_abs,
                original_layer=original_layer)


# ── Artboard name matching ─────────────────────────────

def test_normalize_strips_separators_and_case():
    assert _normalize("iPhone 13 / 13 Pro - 1") == "iphone1313pro1"
    assert _normalize("iPhone_13_13 Pro") == "iphone1313pro"


def _ifaces():
    return [
        ("iPhone 13 / 13 Pro - 1", {"id": "a"}),
        ("Settings", {"id": "b"}),
    ]


def test_select_interface_empty_image_takes_first():
    name, data = _select_interface(_ifaces(), "")
    assert name == "iPhone 13 / 13 Pro - 1"
    assert data == {"id": "a"}


def test_select_interface_exact_match_beats_first():
    name, data = _select_interface(_ifaces(), "/tmp/Settings.png")
    assert name == "Settings"
    assert data == {"id": "b"}


def test_select_interface_contains_match_normalized():
    # after normalization the image stem "settings_final" is a substring of the artboard "Settings"
    name, _ = _select_interface(_ifaces(), "/tmp/settings_final.png")
    assert name == "Settings"


def test_select_interface_no_match_falls_back_first():
    name, data = _select_interface(_ifaces(), "/tmp/Login.png")
    assert name == "iPhone 13 / 13 Pro - 1"
    assert data == {"id": "a"}


# ── Node coordinate system ───────────────────────────────

def test_node_abs_derived_from_parent_rel():
    root = _node({"name": "page", "rel_x": 0, "rel_y": 0, "width": 375, "height": 812})
    child = _node({"name": "bar", "rel_x": 10, "rel_y": 20, "width": 100, "height": 40},
                  parent=root)
    assert (child.abs_x, child.abs_y) == (10, 20)
    assert child.right == 110
    assert child.bottom == 60


def test_update_absolute_from_relative_recurses():
    root = _node({"name": "p", "width": 100, "height": 100})
    c = _node({"name": "c", "rel_x": 5, "rel_y": 6, "width": 10, "height": 10}, parent=root)
    gc = _node({"name": "gc", "rel_x": 1, "rel_y": 2, "width": 3, "height": 4}, parent=c)
    root.children.append(c)
    c.children.append(gc)
    root.rel_x, root.rel_y = 10, 10
    root.update_absolute_from_relative()
    assert (root.abs_x, root.abs_y) == (10, 10)
    assert (c.abs_x, c.abs_y) == (15, 16)
    assert (gc.abs_x, gc.abs_y) == (16, 18)


def test_update_relative_from_absolute_reparents():
    root = _node({"name": "p", "width": 100, "height": 100})
    c = _node({"name": "c", "rel_x": 0, "rel_y": 0, "width": 10, "height": 10}, parent=root)
    c.abs_x, c.abs_y = 30, 40
    c.update_relative_from_absolute()
    assert (c.rel_x, c.rel_y) == (30, 40)


def test_update_bounds_from_children_shrinks_and_flags():
    p = _node({"name": "p", "rel_x": 0, "rel_y": 0, "width": 500, "height": 500})
    c1 = _node({"name": "c1", "rel_x": 10, "rel_y": 20, "width": 50, "height": 30}, parent=p)
    c2 = _node({"name": "c2", "rel_x": 100, "rel_y": 80, "width": 40, "height": 60}, parent=p)
    p.children = [c1, c2]
    changed = p.update_bounds_from_children()
    assert changed
    assert (p.abs_x, p.abs_y) == (10, 20)
    assert p.width == 130
    assert p.height == 120
    assert p.right == 140
    assert p.bottom == 140
    # with no parent, rel is synced to abs
    assert (p.rel_x, p.rel_y) == (10, 20)


def test_update_bounds_protected_node_unchanged():
    layer = {"_class": "artboard", "style": {"fills": [{"isEnabled": True}]}}
    p = _node({"name": "p", "rel_x": 0, "rel_y": 0, "width": 500, "height": 500},
              original_layer=layer)
    c = _node({"name": "c", "rel_x": 1, "rel_y": 1, "width": 10, "height": 10}, parent=p)
    p.children = [c]
    assert p.update_bounds_from_children() is False
    assert p.width == 500


def test_update_bounds_no_children_no_change():
    p = _node({"name": "p", "width": 100, "height": 100})
    assert p.update_bounds_from_children() is False


# ── Visual visibility ──────────────────────────────────

def test_visual_visibility_no_style_false():
    assert Node._check_visual_visibility({"_class": "group"}) is False
    assert Node._check_visual_visibility(None) is False


def test_visual_visibility_enabled_fill_true():
    layer = {"_class": "rectangle", "style": {"fills": [{"isEnabled": True}]}}
    assert Node._check_visual_visibility(layer) is True


def test_visual_visibility_all_disabled_false():
    layer = {"_class": "rectangle", "style": {
        "fills": [{"isEnabled": False}],
        "borders": [{"isEnabled": False}],
    }}
    assert Node._check_visual_visibility(layer) is False


def test_visual_visibility_enabled_shadow_true():
    layer = {"_class": "group", "style": {
        "fills": [],
        "shadows": [{"isEnabled": True}],
    }}
    assert Node._check_visual_visibility(layer) is True


# ── adjuster static utilities ───────────────────────────

def test_compute_new_x_alignments():
    f = SketchStructureAdjuster.compute_new_x
    assert f(0, 100, 60, 0) == 0    # left-aligned
    assert f(0, 100, 60, 1) == 40   # right-aligned
    assert f(0, 100, 60, 2) == 20   # centered
    assert f(0, 100, 60, 3) == 0    # justify, approximated as left-aligned


def test_overlap_area_intersection_and_none():
    a = _node({"name": "a", "rel_x": 0, "rel_y": 0, "width": 10, "height": 10})
    b = _node({"name": "b", "rel_x": 5, "rel_y": 5, "width": 10, "height": 10})
    assert SketchStructureAdjuster._overlap_area(a, b) == 25.0
    c = _node({"name": "c", "rel_x": 20, "rel_y": 20, "width": 10, "height": 10})
    assert SketchStructureAdjuster._overlap_area(a, c) == 0.0


def test_contains_with_epsilon():
    parent = _node({"name": "p", "rel_x": 0, "rel_y": 0, "width": 100, "height": 100})
    inside = _node({"name": "i", "rel_x": 10, "rel_y": 10, "width": 80, "height": 80})
    assert SketchStructureAdjuster._contains(parent, inside)
    outside = _node({"name": "o", "rel_x": 150, "rel_y": 150, "width": 10, "height": 10})
    assert not SketchStructureAdjuster._contains(parent, outside)


def test_valid_container_excludes_leaf_types():
    for cls in ["text", "slice", "hotspot", "image", "bitmap", "symbolInstance"]:
        n = _node({"name": cls, "width": 10, "height": 10},
                  original_layer={"_class": cls})
        assert not SketchStructureAdjuster._is_valid_container(n), cls
    g = _node({"name": "g", "width": 10, "height": 10},
              original_layer={"_class": "group"})
    assert SketchStructureAdjuster._is_valid_container(g)


def test_has_mask_child():
    masked = _node({"name": "m", "width": 10, "height": 10},
                   original_layer={"_class": "rectangle", "hasClippingMask": True})
    parent = _node({"name": "p", "width": 10, "height": 10})
    parent.children = [masked]
    assert SketchStructureAdjuster._has_mask_child(parent)
    parent.children = []
    assert not SketchStructureAdjuster._has_mask_child(parent)


def test_normalize_text_for_rendering_cjk_placeholder():
    adjuster = SketchStructureAdjuster("dummy.sketch")
    try:
        out = adjuster.normalize_text_for_rendering("目标 12:30")
        assert out == "\u3000\u3000 12:30"
        assert adjuster.is_english_character("a")
        assert not adjuster.is_english_character("目")
    finally:
        adjuster.cleanup()


# ── Sketch colors/gradients ─────────────────────────────

def test_sketch_color_to_hex_rgb_and_argb():
    f = SketchStructureAdjuster._sketch_color_to_hex
    assert f({"red": 1.0, "green": 0.0, "blue": 0.0, "alpha": 1.0}) == "#FF0000"
    # ArkUI uses #AARRGGBB (alpha first), unlike CSS #RRGGBBAA
    assert f({"red": 1.0, "green": 0.0, "blue": 0.0, "alpha": 0.5}) == "#80FF0000"


def test_parse_sketch_point_list_and_string():
    f = SketchStructureAdjuster._parse_sketch_point
    assert f([0.5, 0.25]) == [0.5, 0.25]
    assert f("{0.500000, 0.000000}") == [0.5, 0.0]
    assert f(None) == [0.0, 0.0]


def test_sketch_gradient_to_arkui():
    f = SketchStructureAdjuster._sketch_gradient_to_arkui
    grad = {
        "from": "{0, 0.5}", "to": "{0, 1}",
        "stops": [
            {"color": {"red": 1.0, "green": 0.0, "blue": 0.0, "alpha": 1.0}, "position": 0},
            {"color": {"red": 0.0, "green": 0.0, "blue": 1.0, "alpha": 1.0}, "position": 1},
        ],
    }
    out = f(grad)
    assert out["colors"] == ["#FF0000", "#0000FF"]
    assert "angle" in out


def test_sketch_gradient_empty_stops_no_colors_key():
    out = SketchStructureAdjuster._sketch_gradient_to_arkui({"from": [0, 0], "to": [0, 1]})
    assert "angle" in out
    assert "colors" not in out
