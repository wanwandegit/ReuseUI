"""Component identity / content separation, and the ComponentEvidence
observation contract.

Regression goal: subtree text does not take part in component-identity ranking
by default, so nodes with the same structure but different copy produce
identical candidate decisions. The identity signal (semantic_label plus
structured annotation) is independent of the content text.

Architectural invariant: with a screenshot title of "张三" (a person name),
"Apple", or "", matching must still point to the same structurally-correct
component.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.evidence import build_component_evidence  # noqa: E402
from Agent.matching.processor import (  # noqa: E402
    _build_component_match_prompt,
    _identity_query,
    _resolve_node_candidates,
)

_USER = ("VvUserCard", "用户信息卡片，展示用户头像、标题、描述、操作按钮。", "custom:vcl")
_PRODUCT = ("VvProductCard", "商品信息卡片，展示商品图、名称、价格、购买按钮。", "custom:vcl")
_ALL = [_USER, _PRODUCT]

# No "成员卡片" (member card) family token: the label prescreen matches nothing,
# so all candidates are kept and the decision is independent of the copy.
_DOCS_STABLE = {
    "VvUserCard": "用户信息卡片，展示用户头像、标题、描述、操作按钮。",
    "VvProductCard": "商品信息卡片，展示商品图、名称、价格、购买按钮。",
}
# Both docs carry the "成员卡片" discriminator phrase: the label drives a subset
# of size >= 2, which takes the bge-query path.
_DOCS_SUBSET = {
    "VvUserCard": "成员卡片，展示用户头像、标题、描述、操作按钮。",
    "VvProductCard": "成员卡片，展示商品图、名称、价格、购买按钮。",
}


def _member_card_node(title_text: str, subtitle_text: str = "高级会员") -> dict:
    return {
        "name": "成员卡片", "_class": "group", "y": 400.0, "width": 320, "height": 88,
        "semantic_label": "[成员卡片](背景=白; 横向排列)",
        "semantic_role": "card", "content_kind": "container",
        "semantic_layout": "horizontal",
        "semantic_child_roles": ["avatar", "title", "subtitle", "action"],
        "layers": [
            {"_class": "image", "name": "头像", "semantic_label": "[图片](圆形头像)"},
            {"_class": "text", "name": "姓名", "text": title_text},
            {"_class": "text", "name": "副标题", "text": subtitle_text},
            {"_class": "group", "name": "操作", "semantic_label": "[按钮](购买)"},
        ],
    }


# ── ComponentEvidence observation contract ─────────────────────────────

def test_evidence_builder_splits_identity_and_content():
    node = _member_card_node("张三", "高级会员")
    node["symbol_id"] = "sym-1"
    ev = build_component_evidence(node, node_id=3)
    assert ev.node_id == 3
    # The identity summary excludes content text; the content block is stored separately
    assert "张三" not in ev.identity.summary()
    assert "高级会员" not in ev.identity.summary()
    assert "张三" in ev.content.texts
    assert "高级会员" in ev.content.texts
    # The structural signature comes from the direct children's _class
    assert ev.identity.structure == ("image", "text", "text", "group")
    # Semantic role and layout stay on the identity side
    assert "角色=card" in ev.identity.summary()
    assert "布局=horizontal" in ev.identity.summary()
    assert ev.geometry.width == 320.0
    assert ev.symbol is not None and ev.symbol.symbol_id == "sym-1"


def test_evidence_symbol_without_id_is_none():
    ev = build_component_evidence({"y": 10.0, "layers": []})
    assert ev.symbol is None
    assert ev.identity.summary() == ""


def test_evidence_structure_kinds_include_unknown_class():
    ev = build_component_evidence({"layers": [{"_class": "text", "text": "a"},
                                              {"_class": "svg", "semantic_label": "[图标]"},
                                              {"_class": "whatever", "text": "x"}]})
    assert ev.identity.structure == ("text", "svg", "other")


# ── identity query excludes subtree text ───────────────────────────

def test_identity_query_contains_only_identity_signal():
    q = _identity_query("[成员卡片](背景=白; 横向排列)", "结构化标注=role=card")
    assert q == "[成员卡片](背景=白; 横向排列) 结构化标注=role=card"
    assert "张三" not in q


def test_candidates_stable_across_observed_texts():
    """Inputs "张三" (a person name), "iPhone 17", and empty text all yield
    identical candidate decisions (architectural invariant)."""
    texts = [("张三", "高级会员"), ("iPhone 17", "¥ 6999"), ("", "")]
    results = [
        _resolve_node_candidates(
            _member_card_node(title, sub), _ALL, _DOCS_STABLE, page_h=800)
        for title, sub in texts
    ]
    cands_sets = [{c[0] for c in cands} for cands, _ in results]
    queries = [query for _, query in results]
    assert all(cs == {"VvUserCard", "VvProductCard"} for cs in cands_sets)
    # The prescreen matches nothing, so candidates are full and the query is
    # empty (the node is not skipped), giving zero difference across the three copies.
    assert all(q == "" for q in queries)


def test_subset_query_excludes_subtree_texts():
    """The label-driven subset path of size >= 2: the query contains no content text."""
    cands, query = _resolve_node_candidates(
        _member_card_node("张三", "高级会员"), _ALL, _DOCS_SUBSET, page_h=800,
    )
    assert len(cands) == 2  # recall still keeps 2 candidates, the copy does not affect the set
    assert {c[0] for c in cands} == {"VvUserCard", "VvProductCard"}
    assert query
    assert "张三" not in query and "高级会员" not in query
    assert "成员卡片" in query  # the identity signal is still present


# ── prompt carries the identity/content split rule ───────────────

def _build_prompt() -> str:
    node = _member_card_node("张三", "高级会员")
    return _build_component_match_prompt(
        nodes=[node], cand_desc="\n".join(f"- [{c[2]}] {c[0]}: {c[1]}" for c in _ALL),
        task_prompt="【任务】输出 JSON。", indices=[0],
    )


def test_prompt_contains_identity_rules_block():
    prompt = _build_prompt()
    assert "匹配规则（身份与内容分离）" in prompt
    # The rule block states: copy neither lowers nor rejects a match, the default
    # value is a placeholder, decision priority, and weak positive evidence.
    assert "不降低匹配优先级" in prompt
    assert "占位示例" in prompt
    assert "弱加分证据" in prompt
    # The rule block sits inside the system-prompt skeleton, ahead of the candidate list
    assert prompt.index("匹配规则") < prompt.index("【候选组件列表】")


def test_prompt_still_exposes_subtree_texts_as_content():
    prompt = _build_prompt()
    assert "子树文本=[张三|高级会员]" in prompt


# ── structure roles, signatures, legacy isolation ──────

def test_structure_schema_mmp_contains_icon_and_progress():
    from Agent.matching.processor import _load_doc_slot_manifest
    from Agent.matching.slot_schema import structure_schema
    ss = structure_schema(_load_doc_slot_manifest(["vcl"]))
    roles = ss.get("VvMusicMiniPlayer")
    assert roles is not None
    # "playing" maps to icon; "progress" maps to progress
    assert "icon" in roles
    assert "progress" in roles


def test_structure_schema_conversation_has_no_control_roles():
    from Agent.matching.processor import _load_doc_slot_manifest
    from Agent.matching.slot_schema import structure_schema
    ss = structure_schema(_load_doc_slot_manifest(["vcl"]))
    # ConversationItem has no control-family role, the input-side protection that
    # keeps strong=[] at the identity-evidence gate
    assert not (ss.get("VvConversationItem") or set())


def _mk_node(name, layers, semantic_role=""):
    return {"name": name, "_class": "group", "layers": layers,
            "semantic_role": semantic_role or "", "content_kind": "",
            "semantic_label": ""}


def test_observed_structure_signature_player_and_songrow():
    from Agent.matching.processor import _observed_structure_signature
    player = _mk_node("player", [
        _mk_node("cover", [], "image"),
        _mk_node("t1", [], "text"),
        _mk_node("play", [], "button"),
        _mk_node("next", [], "icon"),
    ])
    songrow = _mk_node("songrow", [
        _mk_node("cover", [], "image"),
        _mk_node("t1", [], "text"),
        _mk_node("t2", [], "text"),
    ])
    p = _observed_structure_signature(player)
    s = _observed_structure_signature(songrow)
    assert p["primitive_counts"].get("button", 0) >= 1
    assert p["primitive_counts"].get("icon", 0) >= 1
    assert "button" not in s["primitive_counts"]
    assert "icon" not in s["primitive_counts"]
    assert s["primitive_counts"].get("image", 0) >= 1


def test_structure_roles_match_player_mmp_yes_songrow_no():
    from Agent.matching.processor import (
        _load_doc_slot_manifest, _observed_structure_signature,
        _structure_roles_match,
    )
    from Agent.matching.slot_schema import structure_schema
    ss = structure_schema(_load_doc_slot_manifest(["vcl"]))
    mmp = ss.get("VvMusicMiniPlayer") or set()
    player = _observed_structure_signature(_mk_node("player", [
        _mk_node("cover", [], "image"),
        _mk_node("play", [], "button"),
        _mk_node("next", [], "icon"),
        _mk_node("t", [], "text"),
    ]))
    songrow = _observed_structure_signature(_mk_node("songrow", [
        _mk_node("cover", [], "image"),
        _mk_node("t1", [], "text"),
        _mk_node("t2", [], "text"),
    ]))
    assert _structure_roles_match(player, mmp) is True
    assert _structure_roles_match(songrow, mmp) is False


def test_legacy_isolation_comp_schema_and_schema_match_unchanged():
    from Agent.matching.processor import (
        _load_doc_component_schema, _load_doc_slot_manifest,
        _schema_match_score,
    )
    from Agent.matching.slot_schema import structure_schema
    # structure_schema must be computed first (it exercises the structure-schema
    # path), then the legacy schema is checked to be unchanged
    _ = structure_schema(_load_doc_slot_manifest(["vcl"]))
    schema = _load_doc_component_schema(["vcl"])
    mmp = schema.get("VvMusicMiniPlayer") or {}
    # The structure-schema path must not change the legacy 4-kind classification
    assert mmp.get("cover") == "image"
    assert mmp.get("title") == "text"
    assert mmp.get("artist") == "text"
    assert mmp.get("playing") == "other"
    assert mmp.get("progress") == "number"
    assert mmp.get("onplaypause") == "other"
    # _schema_match_score still scores basic nodes as text/image/number
    node = {"semantic_label": "[卡片]", "layers": [
        _mk_node("t", [], "text"), _mk_node("img", [], "image"),
    ]}
    s = _schema_match_score(node, "VvNewsCard", schema)
    assert isinstance(s, float) and s >= 0.0
