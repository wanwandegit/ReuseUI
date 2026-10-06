"""Identity Evidence Profile: a pure-function evidence layer (first version, replayable offline).

Architecture boundary (important):
    - This module answers one question only: "node + component + corpus -> identity profile";
    - it does **not depend on or call the production gates** (the rescue paths, the
      identity-evidence gate or the pairwise rescue);
    - the production gates consume this profile, not the other way around.

Design motivation:
    The strong judgement of the identity-evidence gate relied entirely on the combination of
    evidence sources (default-text + structural/role, semantic + structural/role), which meant:
        - WaterSwiper rank1 + strong carousel text -> still abstained (a single semantic source
          does not count as strong);
        - CampusZoneCarousel score=52 strong=8 -> still abstained;
    but "strong token ≠ strong identity": the "推送通知" (push notification) of MineSettingItem
    is a page-content default value (it hits default-text) and is not the component identity
    itself. The first version therefore splits the evidence into two layers:

    Lexical evidence layer (classification only, no identity conclusion):
        strong_tokens / generic_tokens / rare_tokens / rare_token_stats
        df<=2 && owner_count<=2  -> RARE_LEXICAL_EVIDENCE
        df>=3 or owner_count>2   -> GENERIC_LEXICAL_EVIDENCE

    Identity profile layer (combining several sources):
        default-text | rare_lexical_cluster | structural | role
        conservative first-version combination for a strong identity:
            (default-text AND (structural OR role))
            OR rare_lexical_cluster
        rare_lexical_cluster additionally requires component-cluster consistency:
            cross-word support >= 3 (several independent rare semantic words, such as
            art/gallery/... of CampusZoneCarousel)
            or single-word variant support >= 2 (n-gram variants of the same maximal term,
            such as 轮播图/播图 of WaterSwiper)
            and it must not hit default-text (so that a content default value is not mistaken
            for an identity cluster)

    Unit-test coverage (6 key cases) is in Agent/tests/test_identity_profile.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from Agent.matching.processor import (
    _active_lib_names,
    _collect_node_texts_raw,
    _doc_candidate_scores,
    _load_doc_component_schema,
    _load_doc_default_texts,
    _load_lib_doc_texts,
    _query_tokens,
    _QUERY_META_WORDS,
    _GENERIC_VISUAL_WORDS,
    _schema_match_score,
)

# ── Constants (frozen; tunable via offline replay)──────────
_GENERIC_VISUAL_WORDS = _GENERIC_VISUAL_WORDS
# Semantic stop-word / template-character set (individual characters inside n-gram
# combinations, not component semantics)
_SEM_STOP = {
    "和", "的", "与", "或", "及", "以", "为", "时", "部", "项", "置",
    "中", "区", "卡", "片", "组", "栏", "格", "题", "标", "按", "钮",
}
# Component-name / file-name / numeric prefixes (not component semantic nouns)
_IGNORE_PREFIX = (
    "vv", "app.", "media/", "common/", "console.", "h", "afc", "b38", "d4a",
    "current", "on", "images", "switch", "toggle",
)


# ── Data access / corpus (module-level lazy cache)───────────────
@dataclass
class Corpus:
    doc_texts: dict[str, str]
    defaults: dict[str, list]
    schema: dict[str, dict]
    gdf: dict[str, int]          # token -> global document frequency
    by_comp: dict[str, set]      # component -> token set of that component's doc (with 2/3-grams)

    def token_owners(self, tok: str) -> list[str]:
        return sorted(c for c, ts in self.by_comp.items() if tok in ts)


def build_corpus() -> Corpus:
    lib_names = _active_lib_names()
    doc_texts = _load_lib_doc_texts(lib_names)
    defaults = _load_doc_default_texts(lib_names)
    schema = _load_doc_component_schema(lib_names)
    gdf: dict[str, int] = {}
    by_comp: dict[str, set] = {}
    for name, doc in doc_texts.items():
        ts = {t for t in _query_tokens("", doc) if t not in _QUERY_META_WORDS}
        by_comp[name] = ts
        for t in ts:
            gdf[t] = gdf.get(t, 0) + 1
    return Corpus(doc_texts=doc_texts, defaults=defaults, schema=schema,
                  gdf=gdf, by_comp=by_comp)


_corpus_cache: Optional[Corpus] = None


def get_corpus() -> Corpus:
    global _corpus_cache
    if _corpus_cache is None:
        _corpus_cache = build_corpus()
    return _corpus_cache


# ── Lexical evidence layer ─────────────────────────────────────────────────

def _is_semantic_token(tok: str) -> bool:
    """Whether a token can serve as a "component semantic noun" (filters out file names /
    component names / single characters / character combinations)."""
    t = tok.lower()
    if len(t) < 2:
        return False
    if t.startswith(_IGNORE_PREFIX):
        return False
    if t in _GENERIC_VISUAL_WORDS or t in _SEM_STOP:
        return False
    # CJK made up entirely of stop / template characters -> not counted
    if re.fullmatch(r"[\u4e00-\u9fff]+", t):
        if all(ch in _SEM_STOP for ch in t):
            return False
    return True


def _maximal_terms(tokens: list[str]) -> list[str]:
    """Collapse n-grams that are substrings of one another into maximal terms (keep the
    longest, drop redundant variants)."""
    kept: list[str] = []
    for t in sorted(tokens, key=len, reverse=True):
        if not any(t in k for k in kept):
            kept.append(t)
    return kept


def lexical_evidence(
    node: dict,
    comp: str,
    corpus: Optional[Corpus] = None,
) -> dict:
    """Lexical evidence layer: classification of a component candidate (rare/generic),
    no identity conclusion."""
    corpus = corpus or get_corpus()
    score = _doc_candidate_scores(node, [(comp, "", "")], corpus.doc_texts).get(comp, {})
    ev = score.get("evidence") or {}
    strong_raw = [t for t in (ev.get("strong") or []) if _is_semantic_token(t)]
    medium_raw = [t for t in (ev.get("medium") or []) if _is_semantic_token(t)]
    weak_raw = [t for t in (ev.get("weak") or []) if _is_semantic_token(t)]

    gdf = corpus.gdf
    rare = [t for t in strong_raw if gdf.get(t, 99) <= 2]
    generic = [t for t in (strong_raw + medium_raw)
               if gdf.get(t, 99) >= 3 or len(corpus.token_owners(t)) > 2]
    rare_stats = {
        t: {
            "df": gdf.get(t, 99),
            "owner_count": len(corpus.token_owners(t)),
            "owners": corpus.token_owners(t)[:6],
        }
        for t in rare
    }
    maximal = _maximal_terms(rare)
    clusters = []
    variant_support = 0
    for m in maximal:
        members = [t for t in rare if t in m]
        clusters.append({"tokens": members, "support": len(members)})
        variant_support = max(variant_support, len(members))
    cross_word = len(maximal)

    return {
        "strong_tokens": strong_raw[:16],
        "medium_tokens": medium_raw[:12],
        "weak_tokens": weak_raw[:12],
        "rare_tokens": rare,
        "rare_token_stats": rare_stats,
        "generic_tokens": generic[:16],
        "maximal_terms": maximal,
        "lexical_clusters": clusters,
        "cross_word": cross_word,
        "variant_support": variant_support,
        # Component-cluster consistency (also the core criterion for rare_lexical)
        "rare_lexical_cluster": bool(rare) and (
            cross_word >= 3 or variant_support >= 2),
    }


# ── default-text / structural / role single sources ───────────────────────

def _default_exact(node: dict, comp: str, corpus: Corpus) -> bool:
    defs = [d for _, d in corpus.defaults.get(comp, []) if d and len(d.strip()) >= 2]
    texts = _collect_node_texts_raw(node) or ""
    return any(d.strip().lower() in texts.lower() for d in defs)


def _structural(node: dict, comp: str, corpus: Corpus) -> tuple[bool, float]:
    st = _schema_match_score(node, comp, corpus.schema)
    return st >= 0.85, st


def _role(node: dict, comp: str, corpus: Corpus) -> bool:
    role = (node.get("semantic_role") or "").strip().lower()
    comp_doc = (corpus.doc_texts.get(comp) or "").lower()
    role_keywords = {
        "navigation": ("导航", "标签栏", "顶部", "底部", "标题栏", "navigation"),
        "tabbar": ("标签栏", "tab", "分类", "筛选"),
        "dialog": ("弹窗", "对话框", "dialog", "提醒"),
        "search": ("搜索", "检索", "search"),
        "player": ("播放", "播放器", "音频", "媒体", "player"),
        "form": ("表单", "登录", "输入", "form"),
        "list": ("列表", "list", "列表项"),
        "card": ("卡片", "card"),
        "titlebar": ("标题", "标题栏", "排行榜", "title"),
        "picker": ("选择", "picker", "时间选择", "日期"),
        "image": ("图片", "图像", "image", "相册", "预览"),
    }
    hits = role_keywords.get(role, ())
    return bool(hits and any(k in comp_doc for k in hits))


# ── Identity profile main entry point ────────────────────────────────────

def identity_evidence_profile(
    node: dict,
    comp: str,
    corpus: Optional[Corpus] = None,
) -> dict:
    """First-version identity profile. Returns a fully auditable dict (not just True/False)."""
    corpus = corpus or get_corpus()
    lx = lexical_evidence(node, comp, corpus)
    de = _default_exact(node, comp, corpus)
    st, st_score = _structural(node, comp, corpus)
    rl = _role(node, comp, corpus)

    # The identity version of rare_lexical_cluster (additionally requires that default-text
    # is not hit, so a content default value is not mistaken for an identity cluster:
    # the MineSettingItem "推送通知" counterexample)
    rare_cluster = lx["rare_lexical_cluster"] and not de

    sources = []
    if de:
        sources.append("default_exact")
    if rare_cluster:
        sources.append("rare_lexical")
    if st:
        sources.append("structural")
    if rl:
        sources.append("role")

    # strength (conservative first version):
    strong = (de and (st or rl)) or rare_cluster
    strength = "strong" if strong else ("weak" if sources else "none")

    return {
        "component": comp,
        "default_exact": de,
        "semantic_score": round(float(
            ((_doc_candidate_scores(node, [(comp, "", "")], corpus.doc_texts)
              .get(comp, {})).get("weighted_score") or 0)), 3),
        "strong_tokens": lx["strong_tokens"],
        "medium_tokens": lx["medium_tokens"],
        "weak_tokens": lx["weak_tokens"],
        "generic_tokens": lx["generic_tokens"],
        "rare_token_stats": lx["rare_token_stats"],
        "lexical_clusters": lx["lexical_clusters"],
        "cross_word": lx["cross_word"],
        "variant_support": lx["variant_support"],
        "rare_lexical_cluster": rare_cluster,
        # Whether the lexical layer found rare evidence (without the default-text exclusion)
        "lexical_rare_evidence": lx["rare_lexical_cluster"],
        "structural_match": st,
        "structure_score": round(st_score, 3),
        "role_match": rl,
        "identity_sources": sources,
        "identity_strength": strength,
    }




# ── content-vs-identity lexical classification (offline)────────
# Goal: distinguish whether a rare token is a "component identity word" or a
# "component content word".
# The method relies on the doc structure:
#   - example call body / default-value strings (values inside quotes)
#     -> DEFAULT_CONTENT / INSTANCE_CONTENT
#   - type/attribute-describing tokens left after content is stripped from the doc (and neither
#     attribute names nor code tokens) -> IDENTITY_LEXICAL
#   - the rest (high df or unclassifiable) -> GENERIC
# This layer only produces a classification dict, consumed by offline replay and future
# review nomination; it does not change v1's rare_lexical_cluster / identity_strength
# fields (v1 stays frozen).

import re as _re

_CODE_TOKENS = {
    "boolean", "number", "void", "from", "import", "struct", "value", "true", "false",
    "component", "new", "index", "resourcestr", "selectedindex", "currentindex",
    "images", "radius", "autoplay", "imageheight", "onselect", "onclose", "onchange",
    "onpress", "ontoggle", "togglemode", "switchenabled", "icontext", "title", "cards",
    "zones", "text", "height", "width", "color", "size",
}




def _extract_call_body(doc: str, name: str):
    """Extract an example call body `vvcomp({ ... })` (matched by the outermost
    parenthesis, supporting nested () / {} and () => {})."""
    base_i = doc.find(name + "(")
    if base_i < 0:
        return None
    depth = 0
    for k in range(base_i, min(len(doc), base_i + 15_000)):
        ch = doc[k]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return doc[base_i:k + 1]
    return None


def _identity_signal_text(node: dict) -> str:
    """Strip the "含文本" (contains-text) content block from a node's identity signal
    (semantic_label / identity summary).

    The instance/matching-unit templates of the parsing stage embed a "含文本 <content
    block>" marker into the identity summary; these are page content, not component
    identity (for example, in the summary of 实例_region_002 the "播放器栏" (player bar) of
    `含文本 播放器栏|Kanye West|All Mine|图标` wrongly hits the VvMusicMiniPlayer document).
    After stripping, only the pure identity signal (type label / layout / role) remains.
    """
    label = str(node.get("semantic_label") or "")
    if not label and node.get("identity"):
        # Also handles the case where an already-assembled identity summary is passed
        label = str(node.get("identity"))
    # Remove the `含文本 <content up to ')'>` block (the content block is |-separated
    # and runs to the nearest closing parenthesis)
    cleaned = _re.sub(r"含文本[^)]*", "", label)
    return cleaned.strip()




def _content_values_from_doc(doc: str, comp: str = "") -> set[str]:
    """Collect the string literals inside the example call body of a doc (content / example data).

    Only strings inside the braces of `vvcomp({ ... })` are taken, so that the empty-string
    default values ('') or the attribute-row text of the attribute table are not mistaken for
    content. comp names the component used to locate the call body; when omitted, it falls
    back to any global `identifier({ ... })` call body (covers components without a vv prefix).
    """
    out = set()
    bodies = []
    if comp:
        for name in (comp.lower(), comp.lower().replace("vv", ""), "v" + comp.lower()):
            b = _extract_call_body(doc, name)
            if b:
                bodies.append(b)
    if not bodies:
        stripped = _identity_text_strip(doc)
        for m in _re.finditer(r"vv[a-z]\w*\(({[^}]*})\)", stripped):
            bodies.append(m.group(0))
        for m in _re.finditer(r"[a-z]\w*\(({[^}]*})\)", stripped):
            bodies.append(m.group(0))
    seen = set()
    for body in bodies:
        for m in _re.findall(r"['\"]([^'\"]{1,100})['\"]", body):
            if m.lower().startswith(("@ohos", "app.media", "common/", "$r")):
                continue
            if m not in seen:
                seen.add(m)
                out.add(m.lower())
    return out


def _identity_text_strip(doc: str) -> str:
    s = _re.sub(r"[\'\"][^\'\"]*[\'\"]", " ", doc)
    s = _re.sub(r"@ohos\.[^ ]+", " ", s)
    return s


def _doc_identity_tokens(doc: str) -> set[str]:
    stripped = _identity_text_strip(doc)
    toks = set(_query_tokens("", stripped))
    return {
        t for t in toks
        if t not in _QUERY_META_WORDS and t not in _GENERIC_VISUAL_WORDS
        and len(t) >= 2
        and not t.lower().startswith(("vv", "app.", "common/", "console.", "@ohos"))
        and t.lower() not in _CODE_TOKENS
    }


_v2_cache: Optional[dict] = None  # rebuilt on demand at runtime


def _vcache() -> dict[str, dict]:
    global _v2_cache
    if _v2_cache is None:
        corpus = get_corpus()
        out = {}
        for comp, doc in corpus.doc_texts.items():
            cvals = _content_values_from_doc(doc, comp)
            out[comp] = {"content": cvals, "identity": _doc_identity_tokens(doc)}
        _v2_cache = out
    return _v2_cache


def lexical_evidence_v2(
    node: dict,
    comp: str,
    corpus: Optional[Corpus] = None,
) -> dict:
    """Content-vs-identity classification of strong/medium tokens (does not change v1 fields).

    Classification uses "whether each token hits the identity-word set / content-value set of
    the comp document" and does **not** hard-strip the "含文本" block: inside that block,
    "导航栏 / 标签 / 页签" (nav bar, label, tab) are identity words of BottomTabs while
    "我的 / 首页 / 热点 / 消息" (mine, home, trending, messages) are its content values, so
    a word must be judged by itself rather than by the block it came from.

    Returns:
        token_class: {token: "IDENTITY_LEXICAL"|"DEFAULT_CONTENT"|"INSTANCE_CONTENT"|"GENERIC"}
        identity_tokens / content_tokens / generic_tokens_v2
    """
    corpus = corpus or get_corpus()
    cc = _vcache().get(comp, {"content": set(), "identity": set()})
    lx = lexical_evidence(node, comp, corpus)
    strong_tokens = lx["strong_tokens"]
    medium_tokens = lx["medium_tokens"]
    content = cc["content"]
    idents = cc["identity"]
    token_class: dict[str, str] = {}
    for t in strong_tokens + medium_tokens:
        tl = t.lower()
        if any(tl in v or v in tl for v in content):
            token_class[t] = "DEFAULT_CONTENT" if len(content) <= 6 else "INSTANCE_CONTENT"
        elif tl in idents or any(tl in iv or iv in tl for iv in idents):
            token_class[t] = "IDENTITY_LEXICAL"
        else:
            token_class[t] = "GENERIC"
    identity_tokens = [t for t, c in token_class.items() if c == "IDENTITY_LEXICAL"]
    content_tokens = [t for t, c in token_class.items() if c in ("DEFAULT_CONTENT", "INSTANCE_CONTENT")]
    generic_tokens_v2 = [t for t, c in token_class.items() if c == "GENERIC"]
    # content cluster: multi-word instance content clusters (count of MAXIMAL terms):
    # Campus 8 vs Mine 1 vs VideoGrid 2
    content_maximal = _maximal_terms(content_tokens)
    # IDENTITY_LEXICAL additionally requires rarity (df<=2 or owner<=2) to exclude
    # generic words such as "对话框" (dialog)
    gdf = corpus.gdf
    rare_identity = [t for t in identity_tokens if gdf.get(t, 99) <= 2]
    n_identity_lexical = len(_maximal_terms(rare_identity))
    n_content_cluster = len(content_maximal)
    # multi-word INSTANCE_CONTENT (>=3) or a rare IDENTITY_LEXICAL cluster (>=1 with at
    # least 2 variants)
    identity_lexical_cluster_v2 = (
        (n_identity_lexical >= 1 and len(rare_identity) >= 2)
        or (n_content_cluster >= 3)
    )
    return {
        "token_class": token_class,
        "identity_tokens": identity_tokens,
        "content_tokens": content_tokens,
        "generic_tokens_v2": generic_tokens_v2,
        "identity_lexical_cluster_v2": identity_lexical_cluster_v2,
        "n_identity_lexical": n_identity_lexical,
        "rare_identity_tokens": rare_identity,
        "n_content_cluster": n_content_cluster,
    }


# For convenience of tests / scripts
__all__ = [
    "build_corpus", "get_corpus", "identity_evidence_profile",
    "lexical_evidence", "lexical_evidence_v2", "Corpus",
    "lexical_evidence",
]