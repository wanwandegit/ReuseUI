"""General component-matching improvements: high-confidence acceptance,
structural signatures, and repeated-group detection."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import (  # noqa: E402
    _has_strong_component_evidence,
    _high_confidence_component,
    _is_weak_atomic_node,
    _llm_match_supported,
    _propose_repeat_matches,
    _propose_repeated_regions,
    _resolve_node_candidates,
)


def _text(name, x, y, text):
    return {
        "name": name, "_class": "text", "x": x, "y": y,
        "width": 60, "height": 18, "text": text,
        "semantic_label": f"[文本]({text})", "layers": [],
    }


def _card(name, y, text):
    return {
        "name": name, "_class": "group", "x": 10, "y": y,
        "width": 300, "height": 80,
        "semantic_label": "[卡片](背景=白; 纵向排列)",
        "layers": [_text(f"{name}-title", 20, y + 10, text)],
    }


def test_unique_text_anchor_is_auto_accepted():
    node = {
        "name": "form", "y": 200, "width": 320, "height": 80,
        "semantic_label": "[表单容器](背景=白; 纵向)",
        "layers": [_text("user", 10, 210, "账号"),
                   _text("password", 10, 240, "密码")],
    }
    comp = ("GenericForm", "账号密码表单容器", "custom:test")
    # The production corpus holds about 117 components. In a single-component
    # corpus, idf drops the weight of a rare token to 0.5, so the short anchor
    # "账号|密码" (account|password) never clears the idf threshold and the real
    # branch stays unreachable. Adding enough distractor components lifts the idf
    # weight of "账号"/"密码" (df=1) back toward 1, which reproduces that branch.
    distractors = [
        (f"Distractor{i}", f"通用组件{i}，展示标题和内容。", "custom:test")
        for i in range(10)
    ]
    docs = {"GenericForm": "账号密码表单容器"}
    docs.update({d[0]: d[1] for d in distractors})
    result = _high_confidence_component(
        node, [comp], [comp] + distractors, docs, {},
        query="[表单容器] 子树文本=[账号|密码]",
    )
    assert result is not None
    assert result[0] == "GenericForm"
    assert result[1] == "unique_text_anchor"


def test_struct_signature_prefers_matching_value_shape():
    node = {
        "name": "region", "_struct_region": True,
        "semantic_label": "[值组](时间)", "layers": [
            {"_class": "group", "semantic_label": "[文本组]", "layers": [],
             "text": "AM|07:00"},
            {"_class": "group", "semantic_label": "[文本组]", "layers": [],
             "text": "AM|07:30"},
            _text("label", 0, 0, "Time"),
        ],
    }
    target = ("GenericTimePicker", "时间标签和两个时间值", "custom:test")
    other = ("GenericChat", "消息和发送者", "custom:test")
    schema = {
        "GenericTimePicker": {"title": "text", "hour": "number", "minute": "number"},
        "GenericChat": {"avatar": "image", "message": "text", "sender": "text"},
    }
    result = _high_confidence_component(
        node, [target, other], [target, other],
        {"GenericTimePicker": "时间标签和两个时间值",
         "GenericChat": "消息和发送者"}, schema,
        query="[值组](时间) 子树文本=[AM|07:00|AM|07:30|Time]",
    )
    # Without independent evidence (neither an identity-domain term nor a
    # subtree-text anchor names the component), a structural signature alone must
    # not auto-accept; that decision goes to the LLM. This case therefore returns
    # None.
    assert result is None, f"无独立证据时不应仅凭结构签名 auto-accept，实得 {result}"


def test_repeated_non_leaf_nodes_become_separate_regions():
    tree = {
        "name": "page", "_class": "group", "layers": [
            _card("card1", 20, "A"),
            _card("card2", 120, "B"),
            _card("card3", 220, "C"),
        ],
    }
    regions = _propose_repeated_regions(tree)
    assert len(regions) == 3
    assert all(r.get("_repeated_region") for r in regions)
    assert all(len(r.get("layers", [])) == 1 for r in regions)
    assert len(tree["layers"]) == 3


def test_structured_annotation_is_included_in_candidate_query():
    node = {
        "semantic_label": "[form panel]",
        "semantic_role": "form", "content_kind": "container",
        "semantic_layout": "vertical", "semantic_child_roles": ["input", "button"],
        "layers": [],
    }
    comps = [("GenericForm", "form panel input submit", "custom:test"),
             ("GenericCard", "form panel card container", "custom:test")]
    candidates, query = _resolve_node_candidates(
        node, comps, {"GenericForm": "form panel input submit", "GenericCard": "form panel card container"}, 800,
    )
    assert {c[0] for c in candidates} == {"GenericForm", "GenericCard"}
    assert "role=form" in query
    assert "children=input+button" in query


def test_repeat_anchor_match_propagates_only_to_compatible_instances():
    nodes = []
    for i, y in enumerate((10, 100, 190)):
        nodes.append({
            "name": f"card-{i}", "x": 10, "y": y, "width": 300, "height": 72,
            "semantic_role": "card", "content_kind": "container",
            "semantic_layout": "vertical", "semantic_child_roles": ["text"],
            "semantic_confidence": 0.8, "repeat_group_id": "root:repeat",
        })
    comp = ("GenericCard", "卡片", "custom:test")
    propagated = _propose_repeat_matches(
        nodes, [(0, "GenericCard")], {1: [comp], 2: [comp]}, {},
    )
    assert propagated == [(1, "GenericCard"), (2, "GenericCard")]


def test_wide_candidate_set_trusts_llm_to_protect_recall():
    node = {"semantic_label": "[form panel]", "layers": []}
    candidates = [
        ("WeakChoice", "generic", "custom:test"),
        ("StrongChoice", "form panel target setting dialog", "custom:test"),
        ("OtherChoice", "generic", "custom:test"),
        ("FourthChoice", "generic", "custom:test"),
    ]
    assert _llm_match_supported(node, "WeakChoice", candidates, {}) is True


def test_narrow_candidate_set_can_reject_unsupported_llm_choice():
    node = {"semantic_label": "[form panel]", "layers": []}
    candidates = [
        ("WeakChoice", "generic", "custom:test"),
        ("StrongChoice", "form panel target setting dialog", "custom:test"),
        ("OtherChoice", "generic", "custom:test"),
    ]
    assert _llm_match_supported(node, "WeakChoice", candidates, {}) is False


def test_icon_only_navigation_is_rejected_by_generic_guard():
    node = {
        "semantic_role": "navigation", "semantic_child_roles": ["icon", "other"],
        "height": 20, "layers": [],
    }
    candidates = [("Bottom", "底部导航栏", "custom:test")]
    assert _llm_match_supported(node, "Bottom", candidates, {}) is False


def test_bottom_tabbar_does_not_accept_top_bar_component():
    node = {
        "semantic_role": "tabbar", "y": 708, "height": 74, "layers": [],
    }
    candidates = [("Top", "顶部标签栏", "custom:test")]
    assert _llm_match_supported(
        node, "Top", candidates, {"Top": "顶部标签栏"}, page_h=872
    ) is False


def test_tiny_generic_atomic_container_is_not_a_component_candidate():
    node = {
        "semantic_role": "other", "content_kind": "container",
        "width": 18, "height": 20, "layers": [],
    }
    assert _is_weak_atomic_node(node) is True


def test_overlapping_visual_nodes_do_not_form_repeated_regions():
    tree = {
        "name": "page", "_class": "group", "layers": [
            _card("card1", 20, "A"),
            _card("card2", 25, "B"),
            _card("card3", 30, "C"),
        ],
    }
    assert _propose_repeated_regions(tree) == []


# ── _instance_owner propagation guard ───────────────────────────────

def _owner_node(name: str, y: float, *, role: str = "card") -> dict:
    """Build a target carrying the _instance_owner mark (same-group instance owner)."""
    return {
        "name": name, "_class": "group", "x": 10, "y": y,
        "width": 300, "height": 72,
        "semantic_role": role, "content_kind": "container",
        "semantic_layout": "vertical", "semantic_child_roles": ["text"],
        "semantic_confidence": 0.85, "repeat_group_id": "root:repeat",
        "_instance_owner": True,
    }


def test_instance_owner_candidate_missing_anchor_component_no_propagate():
    """C: the anchor is VvMusicMiniPlayer; the target's only candidates are
    VvConversationItem/VvNewsCard, so no propagation happens even under
    _instance_owner."""
    anchor = _owner_node("anchor", 10)
    target = _owner_node("target", 100)
    nodes = [anchor, target, _owner_node("third", 190)]
    comp = ("VvMusicMiniPlayer", "迷你播放器卡片", "custom:vcl")
    candidates = {
        1: [("VvConversationItem", "会话列表项", "custom:vcl"),
            ("VvNewsCard", "新闻卡片", "custom:vcl")],
        2: [("VvConversationItem", "会话列表项", "custom:vcl")],
    }
    out = _propose_repeat_matches(nodes, [(0, "VvMusicMiniPlayer")], candidates, {})
    assert out == []


def test_instance_owner_incompatible_no_propagate():
    """D: the target's candidates include the anchor component but are
    structurally incompatible (different semantic_layout), so no propagation
    happens."""
    anchor = _owner_node("anchor", 10, role="card")
    target = _owner_node("target", 100)
    target["semantic_layout"] = "horizontal"   # incompatible with the anchor's vertical
    target["semantic_child_roles"] = ["icon"]  # incompatible with the anchor's text
    nodes = [anchor, target, _owner_node("third", 190, role="card")]
    comp = ("VvMusicMiniPlayer", "迷你播放器卡片", "custom:vcl")
    candidates = {
        1: [comp, ("VvConversationItem", "会话列表项", "custom:vcl")],
        2: [comp],
    }
    out = _propose_repeat_matches(nodes, [(0, "VvMusicMiniPlayer")], candidates, {})
    # An incompatible target must never propagate
    assert (1, "VvMusicMiniPlayer") not in out
    # The compatible third node propagates normally
    assert (2, "VvMusicMiniPlayer") in out


def test_instance_owner_compatible_propagate():
    """Positive case: an _instance_owner target whose candidates include the
    anchor component and are structurally compatible, so propagation is allowed."""
    anchor = _owner_node("anchor", 10)
    target = _owner_node("target", 100)
    third = _owner_node("third", 190)
    nodes = [anchor, target, third]
    comp = ("VvMusicMiniPlayer", "迷你播放器卡片", "custom:vcl")
    candidates = {
        1: [comp, ("VvConversationItem", "会话列表项", "custom:vcl")],
        2: [comp],
    }
    out = _propose_repeat_matches(nodes, [(0, "VvMusicMiniPlayer")], candidates, {})
    assert out == [(1, "VvMusicMiniPlayer"), (2, "VvMusicMiniPlayer")]



# ── identity-evidence gate: strong evidence acceptance ────────────

def _real_docs() -> dict[str, str]:
    from Agent.matching.processor import _load_lib_doc_texts
    return _load_lib_doc_texts(["vcl"])


def test_generic_hard_negative_songrow_abstains():
    """SongRow against ConversationItem: with the real 117-component corpus
    strong=[] (the "列表项"/"表项" (list-item / table-entry) tokens have df=4 and
    land at MEDIUM) plus a generic structure, so the result is abstain
    (_has_strong_component_evidence=False)."""
    docs = _real_docs()
    node = {
        "name": "实例_container_001",
        "semantic_label": "[实例](类型=container; 含名称; 含时间; 含文本 列表项|Blue Hour|图片|Edit profile|Youngblood)",
        "layers": [_text("t1", 20, 10, "Blue Hour"), _text("t2", 20, 30, "Edit profile")],
    }
    candidates = [(c, "", "custom:vcl") for c in docs if c in ("VvConversationItem", "VvCommunityHotListItem", "VvDynamicRecordList", "VvNewsCard")]
    assert not _has_strong_component_evidence(node, "VvConversationItem", candidates, docs)


def test_strong_lexical_positive_miniplayer_matched():
    """MusicMiniPlayer: with the real 117-component corpus strong=[daily,music]
    plus a control structure, so the result is matched.

    Identity evidence: DOC_DEFAULT_EXACT_MATCH for "Daily Music" AND
    STRUCTURAL_MATCH on button/icon yields STRONG.
    """
    docs = _real_docs()
    play_btn = {"name": "player-play", "_class": "group",
                "semantic_role": "button", "content_kind": "button",
                "semantic_label": "[按钮](暂停图标)", "layers": []}
    next_btn = {"name": "player-next", "_class": "group",
                "semantic_role": "icon", "content_kind": "icon",
                "semantic_label": "[图标](下一首)", "layers": []}
    node = {
        "name": "实例_container_010",
        "semantic_label": "[实例](类型=container; 含名称; 含时间; 含文本 图标|Daily Music|图像)",
        "layers": [_text("artist", 20, 10, "Daily Music"),
                   play_btn, next_btn,
                   {"name": "cover", "_class": "group",
                    "semantic_role": "image", "content_kind": "image",
                    "semantic_label": "[图片](封面)", "layers": []}],
    }
    candidates = [(c, "", "custom:vcl") for c in docs if c in ("VvMusicMiniPlayer", "VvConversationItem", "VvMusicControlArea")]
    assert _has_strong_component_evidence(node, "VvMusicMiniPlayer", candidates, docs)


def test_abstained_component_not_kg_matched():
    """Abstain: on the real corpus, SongRow gives ConversationItem no strong
    evidence, so a match is not allowed."""
    docs = _real_docs()
    assert not _has_strong_component_evidence(
        {"name": "row", "semantic_label": "[实例](类型=container; 含名称; 含时间; 含文本 列表项|图像|Calvin Harris, Dua Lipa|Kimberly Evans)", "layers": []},
        "VvConversationItem",
        [(c, "", "custom:vcl") for c in docs if c in ("VvConversationItem", "VvCommunityHotListItem", "VvDynamicRecordList")],
        docs,
    )


def test_strong_rule_positive_bypasses_lexical_gate():
    """An already-determined strong rule (non-empty rule_reason) matches even when
    strong lexical evidence is empty.

    `_rule_strong` must bind to one specific component (a {comp: reason} dict,
    written by `_mark_rule_strong` when a whitelisted rule fires in production).
    The gate releases only that component; other candidates get no free ride from
    the whitelist and still go through ordinary evidence scoring.
    """
    node = {
        "name": "dialog",
        "semantic_label": "[弹窗](背景=黑; 全屏; 图片预览)",
        "layers": [],
        "_rule_strong": {"VvCampusImageDialog": "dialog_fullscreen_preview"},
    }
    cands = [("VvCampusImageDialog", "图片预览对话框", "custom:vcl"),
             ("VvMediaBanner", "横幅组件", "custom:vcl")]
    docs = {"VvCampusImageDialog": "图片预览对话框，显示当前图片并提供前后切换与关闭操作",
            "VvMediaBanner": "横幅组件"}
    # Bound component: released
    assert _has_strong_component_evidence(node, "VvCampusImageDialog", cands, docs)
    # Unbound component: no free ride (ordinary evidence, empty strong lexical gives False)
    assert not _has_strong_component_evidence(node, "VvMediaBanner", cands, docs)


def test_strong_rule_dict_comp_binding_not_ridden():
    """When _rule_strong binds one component but the LLM lands on another, that
    other candidate must go through ordinary evidence (no strong pass-through)."""
    from Agent.matching.processor import _has_strong_component_evidence as gate
    node = {
        "name": "dialog",
        "semantic_label": "[弹窗](背景=黑; 全屏; 图片预览)",
        "layers": [],
        "_rule_strong": {"VvCampusImageDialog": "dialog_fullscreen_preview"},
    }
    cands = [("VvCampusImageDialog", "图片预览对话框", "custom:vcl"),
             ("VvScanPickerDialog", "图片选择引导", "custom:vcl")]
    docs = {"VvCampusImageDialog": "图片预览对话框，显示当前图片并提供前后切换与关闭操作",
            "VvScanPickerDialog": "图片选择引导对话框"}
    assert gate(node, "VvCampusImageDialog", cands, docs)
    assert not gate(node, "VvScanPickerDialog", cands, docs)
