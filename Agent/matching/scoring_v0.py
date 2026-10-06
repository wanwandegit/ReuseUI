"""Candidate Scoring: multi-signal weighted total (standalone pure functions, off the production path).

Candidate entry (scoring) and the final decision (identity-evidence gate) are kept
strictly separate:

  117 components -> hard eligibility -> multi-signal score
    -> diversity Top-K -> model decision -> identity-evidence gate

S(c|n) = S_semantic + S_text + S_default + S_structure + S_role + S_layout - S_negative

Initial weights:
  default_exact    30   observed text matches a doc default verbatim
  semantic/text    25   ordinary semantic match, scaled by IDF information density
  structure        20   component composition (soft score, not every part required)
  role             15   semantic role such as navigation/button/list
  layout/geometry  10   orientation, size, position, and so on (low weight)
  negative        -30   explicit conflict (an absence is not a conflict, worth only -5)

Candidate entry applies three thresholds plus high-value retention:
  S>=45 strong / 25<=S<45 normal / 10<=S<25 weak / S<10 discard
  when default_exact holds, keep = True, so the candidate is not discarded even
  below the score threshold

Top-K uses diversity: Top overall + Top default + Top structure + Top role + Top
semantic, then a union with duplicates removed, so a single total score cannot
squeeze MusicMiniPlayer out in favor of several ConversationItem entries.

Design constraints, aligned with the surrounding architecture:
  - This module performs pure computation and ranking only, with no call side
    effects.
  - It reuses the existing processor signals (_load_doc_default_texts /
    _schema_match_score / _doc_candidate_scores / _collect_node_texts_raw /
    structure_schema and so on) and introduces no new data source.
  - The production path does not call this module by default, except when the
    agent explicitly enables replay or an A/B run; setting
    AGENT_MATCH_SCORING_V0=1 can wire it in later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

# Initial weights (fixed module constants, easy to tune for debug and replay)
W_DEFAULT = 30.0
W_SEMANTIC = 25.0
W_STRUCTURE = 20.0
W_ROLE = 15.0
W_LAYOUT = 10.0
W_NEGATIVE = 30.0  # Absolute value of the negative weight; an absence costs only a small -5

# Classification thresholds
THRESHOLD_STRONG = 45.0
THRESHOLD_NORMAL = 25.0
THRESHOLD_WEAK = 10.0

# Absence penalty: the component doc expects it but the node does not show it
# (an absence is not a contradiction)
NEG_ABSENCE = 5.0
# Explicit-conflict penalty
NEG_CONTRADICTION = 30.0

# Classification labels
STRONG, NORMAL, WEAK, DISCARD = "strong", "normal", "weak", "discard"


@dataclass
class EvidenceScores:
    """Multi-signal score breakdown for one component against one node."""

    default_exact: bool = False
    default_score: float = 0.0
    semantic_score: float = 0.0
    text_score: float = 0.0
    structure_score: float = 0.0
    role_score: float = 0.0
    layout_score: float = 0.0
    negative_score: float = 0.0  # Total negative score; positive means how much was deducted, subtracted in total
    contradictions: list[str] = field(default_factory=list)
    absences: list[str] = field(default_factory=list)
    strong_evidence: list[str] = field(default_factory=list)
    medium_evidence: list[str] = field(default_factory=list)
    weak_evidence: list[str] = field(default_factory=list)

    def total(self) -> float:
        return round(
            self.default_score
            + self.semantic_score
            + self.text_score
            + self.structure_score
            + self.role_score
            + self.layout_score
            - self.negative_score,
            2,
        )

    def class_name(self) -> str:
        s = self.total()
        if s >= THRESHOLD_STRONG:
            return STRONG
        if s >= THRESHOLD_NORMAL:
            return NORMAL
        if s >= THRESHOLD_WEAK:
            return WEAK
        return DISCARD

    def keep_override(self) -> bool:
        """High-value single-evidence retention: default_exact is the strongest identity evidence."""
        return bool(self.default_exact)

    def to_dict(self) -> dict[str, object]:
        return {
            "default_exact": self.default_exact,
            "default_score": round(self.default_score, 3),
            "semantic_score": round(self.semantic_score, 3),
            "text_score": round(self.text_score, 3),
            "structure_score": round(self.structure_score, 3),
            "role_score": round(self.role_score, 3),
            "layout_score": round(self.layout_score, 3),
            "negative_score": round(self.negative_score, 3),
            "total": self.total(),
            "class": self.class_name(),
            "contradictions": self.contradictions,
            "absences": self.absences,
            "strong_evidence": self.strong_evidence,
            "medium_evidence": self.medium_evidence,
            "weak_evidence": self.weak_evidence,
        }


# ── Signal computation ───────────────────────────────────────────
# Loaded once at module level and shared within the process. compute_evidence_scores
# runs for every node and every candidate; re-reading all 117 doc specs on each call
# would be prohibitively slow. Lazy initialization plus lru_cache means the first build
# populates the cache and every later call hits it directly.

import functools as _functools
from Agent.matching.processor import (
    _active_lib_names,
    _load_doc_default_texts,
    _load_doc_component_schema,
    _load_lib_doc_texts,
)

@_functools.lru_cache(maxsize=1)
def _cached_doc_texts() -> dict:
    return _load_lib_doc_texts(_active_lib_names())

@_functools.lru_cache(maxsize=1)
def _cached_schema() -> dict:
    return _load_doc_component_schema(_active_lib_names())

@_functools.lru_cache(maxsize=1)
def _cached_defaults() -> dict:
    return _load_doc_default_texts(_active_lib_names())

@_functools.lru_cache(maxsize=1)
def _cached_comps() -> list:
    from Agent.matching import processor as m
    return [(n, d, l) for l, cs in m._fetch_custom_lib_components().items() for n, d in cs]


def _doc_default_texts():
    return _cached_defaults()


def _comp_schema():
    return _cached_schema()


def compute_evidence_scores(
    node: dict,
    comp: str,
    ctx: dict | None = None,
) -> EvidenceScores:
    """Score component comp against node node on all signals (pure, no side effects).

    The optional ctx caches already-loaded data (comps/doc_texts/schema/defaults)
    to avoid repeated disk reads. Production callers should pass a shared ctx;
    tests may omit it, and the data is then loaded lazily.
    """
    from Agent.matching import processor as m

    ctx = ctx or {}
    comps = ctx.get("comps") or _cached_comps()
    doc_texts = ctx.get("doc_texts") or _cached_doc_texts()
    schema = ctx.get("schema") or _cached_schema()
    defaults = ctx.get("defaults") or _cached_defaults()

    ev = EvidenceScores()
    texts_raw = m._collect_node_texts_raw(node)
    nt_low = texts_raw.lower()

    # 1) default_exact (30): the observed subtree text matches a doc default verbatim
    defs = [d for _, d in defaults.get(comp, []) if d and len(d.strip()) >= 2]
    ev.default_exact = any(d.strip().lower() in nt_low for d in defs)
    if ev.default_exact:
        ev.default_score = W_DEFAULT
        ev.strong_evidence.append("DOC_DEFAULT_EXACT_MATCH")

    # 2) semantic/text (25): reuse the weighted_score of _doc_candidate_scores as the
    #    semantic base score, normalized by IDF information density.
    cand_info = m._doc_candidate_scores(node, [(comp, "", "")], doc_texts).get(comp, {})
    wscore = float(cand_info.get("weighted_score", 0) or 0)
    # weighted_score has an unstable range, with outliers far above the norm, so
    # saturate it into [0,1] with an exponential curve and scale by IDF information
    # density: the rarer a strong/medium evidence token, the more it is worth.
    import math
    sem_raw = 1.0 - math.exp(-wscore / 6.0)
    ev_info = cand_info.get("evidence") or {}
    n_strong = len(ev_info.get("strong") or [])
    n_medium = len(ev_info.get("medium") or [])
    info_density = min(1.0, 0.35 + 0.25 * n_strong + 0.1 * n_medium)
    ev.semantic_score = round(W_SEMANTIC * sem_raw * info_density, 3)
    if n_strong:
        ev.strong_evidence.append("SEMANTIC_MATCH")
    elif n_medium:
        ev.medium_evidence.append("SEMANTIC_MATCH")

    # 3) structure (20, soft): reuse the augmented _schema_match_score (kind recall x count x extra)
    st = m._schema_match_score(node, comp, schema)
    ev.structure_score = round(W_STRUCTURE * st, 3)
    if st >= 0.85:
        ev.strong_evidence.append("STRUCTURAL_MATCH")
    elif st >= 0.5:
        ev.medium_evidence.append("STRUCTURAL_MATCH")
    elif st > 0:
        ev.weak_evidence.append("STRUCTURAL_MATCH")

    # 4) role (15): semantic_role against the role expected by the doc/schema, reusing
    #    the structure_schema control domain. This is a lightweight match: the
    #    intersection of role and the words of the doc summary.
    role = (node.get("semantic_role") or "").strip().lower()
    comp_doc = ((doc_texts or {}).get(comp) or "").lower()
    role_keywords = {
        "navigation": ("导航", "标签栏", "顶部", "底部", "标题栏"),
        "tabbar": ("标签栏", "tab", "分类", "筛选"),
        "dialog": ("弹窗", "对话框", "dialog", "提醒"),
        "search": ("搜索", "检索", "search"),
        "player": ("播放", "播放器", "音频", "媒体"),
        "form": ("表单", "登录", "输入"),
        "list": ("列表", "list", "列表项"),
        "card": ("卡片", "card"),
        "titlebar": ("标题", "标题栏", "排行榜"),
        "picker": ("选择", "picker", "时间选择", "日期"),
        "image": ("图片", "图像", "相册", "预览"),
        "button": ("按钮", "button"),
        "icon": ("图标", "icon"),
        "input": ("输入", "输入框", "textfield"),
        "container": ("容器", "容器", "组件"),
    }
    role_hits = role_keywords.get(role, ())
    if role_hits and any(k in comp_doc for k in role_hits):
        ev.role_score = W_ROLE
        ev.strong_evidence.append("ROLE_MATCH")
    # An explicitly unrelated role scores nothing: a non-empty role with no overlap
    # with the doc gets 0 rather than a vague half score. An unknown role, one absent
    # from role_keywords, is likewise not rewarded, so only known roles count.

    # 5) layout/geometry (10): horizontal/vertical/size and so on, at low weight so it cannot dominate
    layout = (node.get("semantic_layout") or "").strip().lower()
    layout_score = 0.0
    if layout == "horizontal" and ("横向" in comp_doc or "horizontal" in comp_doc):
        layout_score = 7.0
    elif layout == "vertical" and ("纵向" in comp_doc or "vertical" in comp_doc):
        layout_score = 6.0
    elif layout == "grid" and ("网格" in comp_doc or "grid" in comp_doc):
        layout_score = 5.0
    elif layout:
        layout_score = 2.0 if ("列表" in comp_doc or "卡片" in comp_doc or "item" in comp_doc.lower()) else 0.0
    ev.layout_score = round(min(layout_score, W_LAYOUT), 2)

    # 6) negative (-30 / -5): explicit conflict versus mere absence.
    #    Explicit conflict: the role is known and has no semantic overlap with the
    #    component doc at all, for example text_input against MusicMiniPlayer.
    if role and role_hits and not any(k in comp_doc for k in role_hits):
        ev.contradictions.append("ROLE_CONTRADICTION")
        ev.negative_score += NEG_CONTRADICTION
    #    Mere absence: the component doc expects controls such as progress or
    #    input that the node does not show
    expected_controls = _expected_control_roles(comp)
    obs_controls = _observed_control_roles(node)
    for ctrl in expected_controls:
        if ctrl not in obs_controls:
            ev.absences.append(f"MISSING_{ctrl.upper()}")
            ev.negative_score += NEG_ABSENCE
    # Cap the negative score at -W_NEGATIVE
    ev.negative_score = min(ev.negative_score, W_NEGATIVE)

    return ev


def _expected_control_roles(comp: str) -> set[str]:
    """Control roles the component doc expects, reusing structure_schema."""
    from Agent.matching.slot_schema import structure_schema, build_slot_manifest
    try:
        return set(structure_schema(build_slot_manifest(_active_lib_names())).get(comp) or set())
    except Exception:
        return set()


def _observed_control_roles(node: dict) -> set[str]:
    """Control roles observed on the node, reusing _observed_structure_signature."""
    from Agent.matching.processor import _observed_structure_signature
    sig = _observed_structure_signature(node)
    counts = sig.get("primitive_counts") or {}
    return {k for k in ("button", "icon", "progress", "input") if counts.get(k, 0) > 0}


# ── diversity Top-K ─────────────────────────────────────────────────────────

def _rank_by(evs: dict[str, EvidenceScores], key: Callable[[EvidenceScores], float],
              reverse: bool = True) -> list[str]:
    return sorted(evs, key=lambda c: (key(evs[c]), c.lower()), reverse=reverse)


def diversity_top_k(
    evs: dict[str, EvidenceScores],
    k: int = 10,
    overall: int = 6,
    default: int = 2,
    structure: int = 2,
    role: int = 2,
    semantic: int = 2,
) -> list[str]:
    """Take each evidence dimension's own Top N, then union and dedupe.

    - overall: top N by total score
    - default: top N by default_score (default_exact always included)
    - structure: top N by structure_score
    - role: top N by role_score
    - semantic: top N by semantic_score plus text_score
    Returns the deduplicated component names, keeping a stable order that
    prioritizes the overall score.
    """
    if not evs:
        return []
    names = sorted(evs, key=lambda c: (-evs[c].total(), c.lower()))
    sel: list[str] = []

    def add(top_n: list[str]) -> None:
        for c in top_n:
            if c not in sel:
                sel.append(c)

    def _rank_tie_by(key):
        # Break ties within a dimension by total score, so several components that
        # share the same dimension score cannot crowd out the real one
        return sorted(evs, key=lambda c: (-key(evs[c]), -evs[c].total(), c.lower()))

    add(names[:overall])
    add(_rank_tie_by(lambda e: e.default_score)[:default])
    add(_rank_tie_by(lambda e: e.structure_score)[:structure])
    add(_rank_tie_by(lambda e: e.role_score)[:role])
    add(_rank_tie_by(lambda e: e.semantic_score + e.text_score)[:semantic])
    # High-value retention: keep a default_exact candidate even when it misses the overall Top N
    for c in names:
        if evs[c].keep_override() and c not in sel:
            sel.append(c)
    return [c for c in sel if c in set(names)][:k]


def threshold_class(score: float) -> str:
    if score >= THRESHOLD_STRONG:
        return STRONG
    if score >= THRESHOLD_NORMAL:
        return NORMAL
    if score >= THRESHOLD_WEAK:
        return WEAK
    return DISCARD


def score_candidates(
    node: dict,
    comps: list[tuple[str, str, str]],
    ctx: dict | None = None,
) -> dict[str, EvidenceScores]:
    """Score a batch of candidate components (pure function)."""
    return {c[0]: compute_evidence_scores(node, c[0], ctx) for c in comps}


# ── Replay entry points ───────────────────────────────────────────────

def build_ctx() -> dict:
    """Build the shared data context: loaded once for a full replay."""
    from Agent.matching import processor as m
    cl = m._fetch_custom_lib_components()
    comps = [(n, d, l) for l, cs in cl.items() for n, d in cs]
    lib_names = sorted({l.split(":")[-1] for l in cl if l})
    return {
        "comps": comps,
        "doc_texts": m._load_lib_doc_texts(lib_names),
        "schema": m._load_doc_component_schema(lib_names),
        "defaults": m._load_doc_default_texts(lib_names),
    }


__all__ = [
    "EvidenceScores", "compute_evidence_scores", "score_candidates",
    "diversity_top_k", "threshold_class", "build_ctx",
    "W_DEFAULT", "W_SEMANTIC", "W_STRUCTURE", "W_ROLE", "W_LAYOUT", "W_NEGATIVE",
    "STRONG", "NORMAL", "WEAK", "DISCARD",
]
