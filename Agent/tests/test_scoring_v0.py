"""Pure-function tests for candidate scoring v0 (offline, no LLM or network).

Covers:
- the six evidence signals (default_exact / semantic / structure / role / layout /
  negative)
- total-score threshold classes (strong / normal / weak / discard)
- diversity Top-K (a multi-dimension union that keeps tied candidates from
  drowning each other out)
- keep_override (retain a high-value default_exact)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.scoring_v0 import (
    compute_evidence_scores,
    diversity_top_k,
    threshold_class,
    EvidenceScores,
    W_DEFAULT, W_SEMANTIC, W_STRUCTURE, W_ROLE, W_LAYOUT, W_NEGATIVE,
    STRONG, NORMAL, WEAK, DISCARD,
)


def _node(text="Daily Music", role="player", layout="horizontal", layers=None):
    return {
        "name": "player", "y": 100.0, "width": 320, "height": 64,
        "semantic_label": "[播放器](背景=黑; 横向排列)",
        "semantic_role": role,
        "semantic_layout": layout,
        "layers": layers or [
            {"_class": "image", "name": "cover"},
            {"_class": "text", "text": "Daily Music"},
            {"_class": "text", "text": "Blue Hour"},
        ],
    }


def _mini_ctx():
    # A small hand-built context: doc defaults, schema and description for the music mini-player
    return {
        "comps": [("VvMusicMiniPlayer", "迷你播放器，横向布局，含封面、标题、歌手。", "custom:vcl")],
        "doc_texts": {"VvMusicMiniPlayer": "迷你播放器，横向布局，含封面、标题、歌手。"},
        "schema": {"VvMusicMiniPlayer": {"cover": "image", "title": "text", "artist": "text", "playing": "other"}},
        "defaults": {"VvMusicMiniPlayer": [("title", "Blue Hour"), ("artist", "Daily Music")]},
    }


def test_default_exact_scores_full_30():
    ev = compute_evidence_scores(_node(), "VvMusicMiniPlayer", _mini_ctx())
    assert ev.default_exact is True
    assert ev.default_score == W_DEFAULT
    assert "DOC_DEFAULT_EXACT_MATCH" in ev.strong_evidence


def test_default_not_exact_no_default_score():
    node = _node(text="Hello World")
    node["layers"] = [{"_class": "text", "text": "Hello World"},
                      {"_class": "text", "text": "Custom Body"}]
    ctx = _mini_ctx()
    ev = compute_evidence_scores(node, "VvMusicMiniPlayer", ctx)
    assert ev.default_exact is False
    assert ev.default_score == 0.0


def test_structure_soft_score_not_hard_filter():
    # Missing icon/progress still scores positive (soft) but low
    ev = compute_evidence_scores(_node(), "VvMusicMiniPlayer", _mini_ctx())
    assert ev.structure_score > 0
    assert ev.structure_score <= W_STRUCTURE


def test_role_match_gives_full_or_partial():
    node = _node(role="player")
    ev = compute_evidence_scores(node, "VvMusicMiniPlayer", _mini_ctx())
    assert ev.role_score >= W_ROLE * 0.5
    # A clearly unrelated role such as search must not score full
    ev2 = compute_evidence_scores(_node(role="search"), "VvMusicMiniPlayer", _mini_ctx())
    assert ev2.role_score == 0.0


def test_layout_match_low_weight():
    ev = compute_evidence_scores(_node(layout="horizontal", role="other"), "VvMusicMiniPlayer", _mini_ctx())
    assert ev.layout_score <= W_LAYOUT
    assert ev.layout_score > 0  # horizontal matches the doc's horizontal description


def test_negative_absence_small_contradiction_large():
    node = _node(role="search")  # clear conflict: node role=search but the doc lists no search
    ev = compute_evidence_scores(node, "VvMusicMiniPlayer", _mini_ctx())
    # missing progress/icon and the like add absences (-5 each), capped
    assert ev.negative_score > 0
    assert "MISSING_" in " ".join(ev.absences) or ev.contradictions


def test_total_and_threshold_classes():
    ev = EvidenceScores()
    ev.default_score = 0; ev.semantic_score = 0; ev.text_score = 0
    ev.structure_score = 0; ev.role_score = 0; ev.layout_score = 0
    assert threshold_class(50) == STRONG
    assert threshold_class(30) == NORMAL
    assert threshold_class(15) == WEAK
    assert threshold_class(5) == DISCARD


def test_keep_override_only_default_exact():
    ev = EvidenceScores(default_exact=True)
    assert ev.keep_override() is True
    ev2 = EvidenceScores(default_exact=False)
    assert ev2.keep_override() is False


def test_diversity_top_k_union_and_recall():
    # a default_exact hit on the mini player is guaranteed to enter diversity
    node = _node()
    ctx = _mini_ctx()
    ev = compute_evidence_scores(node, "VvMusicMiniPlayer", ctx)
    evs = {"VvMusicMiniPlayer": ev,
           "VvConversationItem": EvidenceScores(semantic_score=1.0, structure_score=17.0),
           "VvNewsCard": EvidenceScores(structure_score=18.0)}
    dk = diversity_top_k(evs, k=3)
    assert "VvMusicMiniPlayer" in dk


def test_diversity_tie_break_prefers_higher_total():
    # 8 components tied on role vs 1 with a higher total: tie-break should pick the higher total
    evs = {}
    for i in range(8):
        evs[f"VvRole{i}"] = EvidenceScores(role_score=15.0, layout_score=2.0, semantic_score=1.0)
    evs["VvTarget"] = EvidenceScores(role_score=15.0, layout_score=0.0, semantic_score=6.45, structure_score=4.0)
    dk = diversity_top_k(evs, k=3, overall=1, role=2, semantic=2, structure=1, default=0)
    assert "VvTarget" in dk
