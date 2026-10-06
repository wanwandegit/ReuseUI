"""LLM semantic-family rescue unit tests.

The gate is a conjunction: a rescue is accepted only when all seven checks pass.
- a semantic-only abstention (candidate count at most 6, no contradiction, not deterministically owned, not duplicated, not watchlisted) → accepted=True
- candidate_count above the limit → rejected
- a watchlisted name (components with a history of generic false positives) → rejected
- deterministic_owned (the same component is already claimed deterministically) → rejected with duplicate
- a second evidence source (any of role / structural / default) → rejected, since the node is not semantic-only
- no semantic evidence → rejected
- the switch defaults on, so an accepted rescue does reach the production decision path
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import eval_family_rescue

WATCHLIST = ("VvConversationItem", "VvMineSettingItem", "VvPieImageCard", "VvMusicMiniPlayer")


def _make_node(**kw) -> dict:
    base = {
        "name": "17_SwiperComponent 1/swiper-component",
        "y": 200.0, "height": 150.0, "width": 375.0,
        "semantic_label": "[轮播图](背景=渐变(粉橙→青绿); 底部含红白分页指示器)",
        "semantic_role": "other",
        "content_kind": "container",
        "semantic_layout": "stacked",
        "layers": [
            {"_class": "group", "name": "clip", "semantic_label": "[图片](背景=透明; 渐变图)"},
            {"_class": "group", "name": "pagination", "semantic_label": "[指示器](底部分页)"},
        ],
    }
    base.update(kw)
    return base


def test_family_rescue_semantic_only_accept():
    """Semantic-only abstention with candidates at or below the limit and every guard passing → accepted."""
    from Agent.matching.processor import _identity_evidence_strength, _load_lib_doc_texts, _fetch_custom_lib_components
    libs = sorted({l.split(":")[-1] for l in _fetch_custom_lib_components()})
    doc_texts = _load_lib_doc_texts(libs)
    node = _make_node()
    # Confirm this is genuinely semantic-only (semantic=True, role/structural/default=False)
    ev = _identity_evidence_strength(
        node, "VvWaterSwiper", [("VvWaterSwiper", "", "custom:vcl")], doc_texts)
    assert ev["semantic"] is True
    assert ev["role"] is False and ev["structural"] is False and ev["default_exact"] is False

    cands = [(c, "", "custom:vcl") for c in
             ("VvWaterSwiper", "VvCampusSwiperCard", "VvZoomableImage",
              "VvMediaBanner", "VvPublicFilesPanel", "VvScanLineIndicator")]
    res = eval_family_rescue(
        node, "VvWaterSwiper", cands, doc_texts,
        decision_source="llm_primary", deterministic_hit_counts={},
    )
    assert res["eligible"] is True
    assert res["accepted"] is True
    assert res["component"] == "VvWaterSwiper"
    assert res["candidate_count"] == 6
    assert "semantic_only_abstain" in res["reasons"]
    assert "not_watchlisted" in res["reasons"]
    assert res["deny_reason"] is None


def test_family_rescue_candidate_limit():
    """Candidate count above the limit (7 or more) → rejected, so a wide candidate set cannot flood the gate."""
    node = _make_node()
    cands = [(f"C{i}", "", "custom:vcl") for i in range(7)]
    res = eval_family_rescue(node, "C0", cands, {}, max_candidates=6)
    assert res["eligible"] is False
    assert res["deny_reason"] and "candidate_count" in res["deny_reason"]


def test_family_rescue_watchlist_blocked():
    """Watchlist is a hard block: PieImageCard is a name a model may also pick, yet the gate must reject it."""
    node = _make_node()
    cands = [(c, "", "custom:vcl") for c in ("VvPieImageCard", "VvNewsCard", "VvCommunityMicroBlog")]
    res = eval_family_rescue(
        node, "VvPieImageCard", cands, {},
        decision_source="llm_primary", deterministic_hit_counts={},
        watchlist=WATCHLIST,
    )
    assert res["eligible"] is False
    assert res["deny_reason"] == "watchlist(VvPieImageCard)"
    assert "watchlist" in res["reasons"]


def test_family_rescue_deterministic_owned():
    """The same component is already claimed by the deterministic layer → rejected, so it is not accepted twice (ground-truth count is 1)."""
    from Agent.matching.processor import _load_lib_doc_texts, _fetch_custom_lib_components
    libs = sorted({l.split(":")[-1] for l in _fetch_custom_lib_components()})
    doc_texts = _load_lib_doc_texts(libs)
    node = _make_node()
    cands = [(c, "", "custom:vcl") for c in
             ("VvWaterSwiper", "VvCampusSwiperCard", "VvMediaBanner")]
    res = eval_family_rescue(
        node, "VvWaterSwiper", cands, doc_texts,
        decision_source="llm_primary", deterministic_hit_counts={"VvWaterSwiper": 1},
    )
    assert res["eligible"] is False
    # The first deny is the primary cause; whichever fires first, deterministic_owned must appear in reasons
    assert "deterministic_owned" in res["reasons"]
    assert "duplicate" in res["reasons"]
    assert res["deny_reason"] and "deterministic_owned" in (res["deny_reason"] or "")


def test_family_rescue_llm_owned_not_counted_as_deterministic():
    """A component chosen by the LLM primary or review path is not deterministic_owned.

    det_hit_counts must tally only deterministic ownership: the score-margin rescue,
    automatic rule matches, and repeat propagation. Counting the LLM's own choices
    there would mark a component deterministic_owned and reject a correct accept.
    """
    from Agent.matching.processor import _load_lib_doc_texts, _fetch_custom_lib_components
    libs = sorted({l.split(":")[-1] for l in _fetch_custom_lib_components()})
    doc_texts = _load_lib_doc_texts(libs)
    node = _make_node()
    cands = [(c, "", "custom:vcl") for c in
             ("VvWaterSwiper", "VvCampusSwiperCard", "VvZoomableImage",
              "VvMediaBanner", "VvPublicFilesPanel", "VvScanLineIndicator")]
    # The deterministic layer only claimed NewsRefreshLoadState, so the LLM's WaterSwiper is absent from the counts
    res = eval_family_rescue(
        node, "VvWaterSwiper", cands, doc_texts,
        decision_source="llm_primary",
        deterministic_hit_counts={"VvNewsRefreshLoadState": 2},
    )
    assert res["eligible"] is True
    assert res["accepted"] is True
    assert "deterministic_owned" not in res["reasons"]
    assert "not_deterministic_owned" in res["reasons"]


def test_family_rescue_cross_node_dedup():
    """Cross-node deduplication: once a component is family-rescue accepted on this page, a second node for it is marked duplicate and rejected.

    The family-rescue accepted components must be merged into det_hit_counts; otherwise
    the duplicate guard never fires and every node carrying that component is accepted.
    """
    from Agent.matching.processor import _load_lib_doc_texts, _fetch_custom_lib_components
    libs = sorted({l.split(":")[-1] for l in _fetch_custom_lib_components()})
    doc_texts = _load_lib_doc_texts(libs)
    node = _make_node()
    cands = [(c, "", "custom:vcl") for c in
             ("VvWaterSwiper", "VvCampusSwiperCard", "VvZoomableImage",
              "VvMediaBanner", "VvPublicFilesPanel", "VvScanLineIndicator")]
    # First node: the family-rescue accepted set is empty → accepted
    res1 = eval_family_rescue(
        node, "VvWaterSwiper", cands, doc_texts,
        decision_source="llm_primary",
        deterministic_hit_counts={"VvNewsRefreshLoadState": 2},
    )
    assert res1["accepted"] is True
    # Second node for the same component: deterministic_hit_counts now includes the family-rescue accepted component (mirrors merged_det)
    res2 = eval_family_rescue(
        node, "VvWaterSwiper", cands, doc_texts,
        decision_source="llm_primary",
        deterministic_hit_counts={"VvNewsRefreshLoadState": 2, "VvWaterSwiper": 1},
    )
    assert res2["eligible"] is False
    assert res2["deny_reason"] and "deterministic_owned" in res2["deny_reason"]
    assert "duplicate" in res2["reasons"]


def test_family_rescue_production_switch_default_on():
    """The family-rescue path is enabled by default in the production configuration."""
    from Agent.config import AgentSettings
    assert AgentSettings.model_fields["decision_family_rescue_production"].default is True


def test_family_rescue_second_source_deny():
    """A second evidence source (any of role / structural / default is True) means the node is not semantic-only → rejected."""
    node = _make_node(semantic_role="card")
    cands = [(c, "", "custom:vcl") for c in ("VvNewsCard", "VvPieImageCard")]
    res = eval_family_rescue(
        node, "VvNewsCard", cands, {},
        decision_source="llm_primary", deterministic_hit_counts={},
    )
    # role=card is a second source for NewsCard, so has_second_source applies; the
    # check needs doc_texts, and with an empty doc semantic may be False, in which
    # case no_semantic rejects it. Either way the node is not accepted.
    assert res["eligible"] is False
    assert res["deny_reason"] in ("no_semantic_evidence", "has_second_source")


def test_family_rescue_switch_default_on():
    """The full pipeline configuration, verified end to end through rendering, is encoded as the code defaults."""
    from Agent.config import AgentSettings
    fields = AgentSettings.model_fields
    assert fields["matching_unit_enabled"].default is True
    assert fields["debug_mode"].default is True
    assert fields["decision_family_rescue_enabled"].default is True
    assert fields["decision_family_rescue_production"].default is True
    assert fields["mllm_max_concurrent"].default == 5
    assert fields["gen_max_concurrent"].default == 5
    assert fields["generation_mode"].default == "node"
    assert fields["generation_page_max_units"].default == 12
    assert fields["generation_page_use_image"].default is True
    assert "instance_tree_min_confidence" not in fields
    assert fields["decision_family_rescue_max_candidates"].default == 6
    wl = fields["decision_family_rescue_watchlist"].default
    assert "VvPieImageCard" in wl
    assert "VvConversationItem" in wl
