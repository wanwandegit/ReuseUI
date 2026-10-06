"""Tests for component-match prompt construction (_build_component_match_prompt).

A page-level semantic recognized by full-page annotation (page_context), such as a
"目标设置时间选择弹窗" (target-setting time-selection dialog), is not visible to the
component-matching LLM when a local annotation reduces it to a dialog or list node. The
builder therefore injects a "【页面上下文】" (page context) section into the prompt, so the
matching stage keeps the page-level semantics.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.matching.processor import _build_component_match_prompt  # noqa: E402

_NODES = [
    {
        "name": "矩形 1", "_class": "shapePath", "width": 359, "height": 192,
        "semantic_label": "[弹窗](背景=白; 圆角矩形; 纵向布局)",
        "layers": [{"_class": "text", "text": "目标设置"}],
    },
    {
        "name": "SearchBar", "_class": "group", "width": 300, "height": 44,
        "semantic_label": "[搜索框](背景=白; 圆角; 横向排列)",
        "layers": [],
    },
]
_CAND_DESC = (
    "- [custom:vcl] VvHealthTargetTimePicker: 健康目标时间选择弹窗\n"
    "- [custom:vcl] VvCommunitySearchBar: 社区搜索栏"
)
_TASK = "\n\n【后缀规则】"


def _build(**kwargs) -> str:
    defaults = dict(
        nodes=_NODES, cand_desc=_CAND_DESC, task_prompt=_TASK, indices=[0, 1],
    )
    defaults.update(kwargs)
    return _build_component_match_prompt(**defaults)


def test_page_context_injected_when_provided():
    prompt = _build(page_context="[页面](背景=浅灰; 纵向布局含居中目标设置时间选择弹窗)")
    assert "【页面上下文】" in prompt
    assert "时间选择弹窗" in prompt
    # Section position: after the candidate list and before the node list.
    assert prompt.index("【页面上下文】") < prompt.index("【设计稿节点】")


def test_no_page_context_section_when_empty():
    prompt = _build()
    assert "【页面上下文】" not in prompt


def test_candidate_line_attached_only_for_small_subsets():
    cands = {
        0: [
            ("VvHealthTargetTimePicker", "健康目标时间选择弹窗", "custom:vcl"),
            ("VvStepGoalDialog", "步数目标设置弹窗", "custom:vcl"),
        ],
        1: None,
    }
    prompt = _build(node_candidates=cands)
    lines = prompt.split("\n")
    idx0 = next(i for i, l in enumerate(lines) if "节点0:" in l)
    idx1 = next(i for i, l in enumerate(lines) if "节点1:" in l)
    # Node 0's whole block (including the "【候选】" (candidate) line after the newline)
    # carries the candidate component name; node 1 has no such line.
    node0_block = "\n".join(lines[idx0:idx1])
    assert "【候选】" in node0_block
    assert "VvHealthTargetTimePicker" in node0_block
    assert "【候选】" not in lines[idx1]


def test_single_candidate_gets_unique_hit_hint_not_force():
    """A single-candidate subset gets a "【唯一预筛命中】" (only pre-screening hit) soft
    hint, which may be declined, instead of the "【候选】" (candidate) forced line."""
    cands = {
        0: [("VvCommunityBottomTabs", "底部导航栏", "custom:vcl")],
        1: None,
    }
    prompt = _build(node_candidates=cands)
    lines = prompt.split("\n")
    idx0 = next(i for i, l in enumerate(lines) if "节点0:" in l)
    idx1 = next(i for i, l in enumerate(lines) if "节点1:" in l)
    node0_block = "\n".join(lines[idx0:idx1])
    assert "【唯一预筛命中】" in node0_block
    assert "底部导航栏" in node0_block
    assert "【候选】" not in node0_block
    assert "【候选】" not in lines[idx1]


def test_structure_blocks_order():
    prompt = _build(page_context="ctx")
    assert prompt.index("【候选组件列表】") < prompt.index("【页面上下文】") < prompt.index("【设计稿节点】") < prompt.index("【任务】")


def test_structured_annotation_metadata_is_visible_to_matcher():
    nodes = [dict(_NODES[0], semantic_role="dialog", content_kind="container",
                  semantic_layout="vertical", semantic_child_roles=["text"],
                  semantic_evidence=["child_structure", "geometry"])]
    prompt = _build(nodes=nodes, indices=[0])
    assert "【结构化标注】角色=dialog" in prompt
    assert "布局=vertical" in prompt
    assert "证据=child_structure,geometry" in prompt
