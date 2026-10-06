"""Tests for parent/child same-component dedup (_dedup_nested_same_component).

Data-driven pre-screening plus page_context injection raise matching recall, so a
container and an inner card belonging to the same library component can both be tagged
with that component. generation treats a kg node as a leaf and absorbs descendant
blocks; the code_tree "none plus kg re-promotion" rule then lifts the duplicate
descendant tags back up, so the same library component is emitted as two wrappers and
leaves orphan duplicate files. The rule this file guards: once an ancestor is tagged
with a component, any descendant tagged with the same component is removed.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.matching.processor import (  # noqa: E402
    _dedup_nested_same_component,
    _dedup_same_component_bbox,
)


def _kg_node(name: str, comp: str, lib: str = "custom:vcl", layers=None) -> dict:
    node = {"name": name, "kg_component": comp, "kg_lib": lib}
    if layers:
        node["layers"] = layers
    return node


def test_parent_child_same_component_child_removed():
    tree = _kg_node("矩形 1", "VvHealthTargetTimePicker", layers=[
        _kg_node("组合 1", "VvHealthTargetTimePicker", layers=[
            {"name": "目标设置", "text": "目标设置"},
        ]),
    ])
    removed = _dedup_nested_same_component(tree)
    assert removed == 1
    assert tree["kg_component"] == "VvHealthTargetTimePicker"  # ancestor kept
    assert "kg_component" not in tree["layers"][0]              # descendant removed


def test_nested_different_components_kept():
    tree = _kg_node("任务编辑弹窗", "VvHealthTaskEditor", layers=[
        _kg_node("图标按钮", "VvPieIconButton"),
    ])
    removed = _dedup_nested_same_component(tree)
    assert removed == 0
    assert tree["layers"][0]["kg_component"] == "VvPieIconButton"


def test_siblings_same_component_kept():
    tree = {"name": "页面", "layers": [
        _kg_node("卡片A", "VvNewsCard"),
        _kg_node("卡片B", "VvNewsCard"),
    ]}
    removed = _dedup_nested_same_component(tree)
    assert removed == 0
    assert tree["layers"][0]["kg_component"] == "VvNewsCard"
    assert tree["layers"][1]["kg_component"] == "VvNewsCard"


def test_grandchild_same_component_removed_too():
    tree = _kg_node("矩形 1", "VvHealthTargetTimePicker", layers=[
        _kg_node("组合 1", "VvHealthTaskEditor", layers=[
            _kg_node("深层", "VvHealthTargetTimePicker"),
        ]),
    ])
    removed = _dedup_nested_same_component(tree)
    assert removed == 1  # the deep node matches the ancestor and is removed; the middle node differs and stays
    assert tree["layers"][0]["kg_component"] == "VvHealthTaskEditor"
    assert "kg_component" not in tree["layers"][0]["layers"][0]


def _kg_node_with_bbox(name: str, comp: str, x: float, y: float, w: float, h: float,
                       owner: bool = False, lib: str = "custom:vcl") -> dict:
    return {
        "name": name, "kg_component": comp, "kg_lib": lib,
        "x": x, "y": y, "width": w, "height": h,
        **({"_instance_owner": True} if owner else {}),
        "layers": [],
    }


def test_bbox_dedup_keeps_larger_entity():
    # A whole-card node and an inner row node share the same component, so the larger
    # box is kept and the inner row is removed.
    tree = {"name": "页", "layers": [
        _kg_node_with_bbox("MusicPlayList", "VvMusicPlayList", 16, 153, 343, 220),
        _kg_node_with_bbox("实例_container_001", "VvMusicPlayList", 25, 162, 321, 26, owner=True),
    ]}
    removed = _dedup_same_component_bbox(tree)
    assert removed == 1
    kept = [n for n in tree["layers"] if n.get("kg_component")]
    assert len(kept) == 1 and kept[0]["name"] == "MusicPlayList"


def test_bbox_dedup_identical_sibling_boxes():
    # A container and an owner instance share the same bbox and the same component, so
    # only one is kept.
    tree = {"name": "页", "layers": [
        _kg_node_with_bbox("03_music_album 1", "VvMusicAlbumHeader", 17, 541, 343, 250),
        _kg_node_with_bbox("实例_region_002", "VvMusicAlbumHeader", 17, 541, 343, 250, owner=True),
    ]}
    removed = _dedup_same_component_bbox(tree)
    assert removed == 1
    kept = [n for n in tree["layers"] if n.get("kg_component")]
    assert len(kept) == 1


def test_bbox_dedup_different_components_kept():
    # Different components in the same area are both kept.
    tree = {"name": "页", "layers": [
        _kg_node_with_bbox("A", "VvMusicPlayList", 16, 153, 343, 220),
        _kg_node_with_bbox("B", "VvMusicAlbumHeader", 17, 541, 343, 250),
    ]}
    removed = _dedup_same_component_bbox(tree)
    assert removed == 0
