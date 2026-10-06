"""Tests for data-driven pre-screening (_prescreen_candidates / _query_tokens / _load_lib_doc_texts).

Regression scenario: reading a time-picker dialog as an image splits it into a "list"
node plus atomic texts, but a hardcoded keyword table has no "list" entry, so
pre-screening finds nothing, all 90 candidates are tried, and VvHealthTargetTimePicker
is never recalled. Data-driven pre-screening instead scores substring hits of the
subtree text (such as the dialog title "目标设置") against the component documents, so
the exact component enters the candidate set.

Pre-screening depends only on component documents and node content, never on a
component-name keyword table.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.matching.processor import (  # noqa: E402
    _prescreen_candidates,
    _query_tokens,
    _load_lib_doc_texts,
    _collect_node_texts_raw,
    _idf_weight,
    _prescreen_data_driven,
)

# Synthetic candidates shaped like a real knowledge-graph summary (name/description/lib triple)
_SYNTH_COMPS = [
    ("VvHealthTargetTimePicker", "健康目标时间选择弹窗，用于设置小时和分钟并确认", "custom:vcl"),
    ("VvHealthTaskEditor", "健康任务编辑器", "custom:vcl"),
    ("VvCommunitySearchBar", "社区搜索栏", "custom:vcl"),
    ("VvNewsCard", "新闻卡片：展示标签、标题、正文摘要、图片、来源信息", "custom:vcl"),
]

_SYNTH_DOCS = {
    "VvHealthTargetTimePicker": (
        "# VvHealthTargetTimePicker\n健康目标时间选择弹窗，用于设置小时和分钟并确认。\n"
        "### title\ntitle(value: ResourceStr) 标题文本\n| value | ResourceStr | 否 | 目标设置 |\n"
        "## 示例\n```ts\nVvHealthTargetTimePicker({ title: '目标设置', selectedHour: 8, selectedMinute: 0 })\n```"
    ),
    "VvHealthTaskEditor": "# VvHealthTaskEditor\n健康任务编辑器，用于编辑任务标题与描述。\n",
    "VvCommunitySearchBar": "# VvCommunitySearchBar\n社区搜索栏，带搜索图标和占位文字。\n",
    "VvNewsCard": "# VvNewsCard\n新闻卡片：展示标签、标题、正文摘要、图片、来源信息。\n",
}


# ── _query_tokens ──────────────────────────────────────────────────────────

def test_query_tokens_extracts_cjk_ngrams_and_ascii_words():
    toks = _query_tokens("[列表](背景=白; 纵向排列)", "目标设置|确定|取消|07|59")
    # "目标设置": its 2-grams, 3-grams, and the full span
    assert "目标设置" in toks
    assert "目标" in toks and "设置" in toks
    # Wheel digits (2 characters) are noise and are dropped
    assert "07" not in toks and "59" not in toks


def test_query_tokens_filters_generic_visual_words():
    toks = _query_tokens("[卡片](背景=白; 文字=深色; 横向排列)", "")
    assert "背景" not in toks and "文字" not in toks
    assert "横向" not in toks and "排列" not in toks
    assert "卡片" in toks  # type words are kept


def test_query_tokens_ascii_word_min_length():
    toks = _query_tokens("[文本组](…)", "AM|07:30")
    assert "AM" not in toks           # 2 characters dropped
    assert "07:30" not in toks        # digit-initial text does not match (ASCII words must start with a letter); wheel digits are noise
    # Real content words from the design (3+ characters) are kept
    toks2 = _query_tokens("[文本](…)", "Creating this month's work plan")
    assert "creating" in toks2


# ── _prescreen_candidates ───────────────────────────────────────────────────

def test_prescreen_subtree_text_hits_doc_example():
    """Main case: subtree text "目标设置" hits a document example default value, so the component enters the candidate set"""
    hits = _prescreen_candidates(
        "[列表](背景=白; 纵向排列)",
        _SYNTH_COMPS,
        _SYNTH_DOCS,
        "目标设置|确定|取消|07|59|08|00|09|01",
    )
    names = [c[0] for c in hits]
    assert names[0] == "VvHealthTargetTimePicker", f"最高分应为时间选择器，实得 {names}"


def test_prescreen_weak_single_hit_below_threshold():
    """A single short token hit ("设置", 2 chars) is below threshold: empty result, caller falls back to all candidates"""
    hits = _prescreen_candidates(
        "[容器](背景=白; 横向排列)",
        _SYNTH_COMPS,
        _SYNTH_DOCS,
        "设置|Work|Urgent|Home|Office",
    )
    assert hits == []


def test_prescreen_does_not_use_component_name_keyword_table():
    """With no data-driven hit, no hard filter by component-name keywords is applied."""
    hits = _prescreen_candidates("[搜索框](背景=白; 放大镜)", _SYNTH_COMPS, _SYNTH_DOCS, "")
    assert hits == []


def test_prescreen_empty_when_no_strategy_hits():
    """No hit in either layer yields []: the caller falls back to all candidates, so no node is skipped"""
    hits = _prescreen_candidates("[容器](背景=白; 横向排列)", _SYNTH_COMPS, _SYNTH_DOCS, "Work|Urgent|Home")
    assert hits == []


def test_prescreen_no_docs_no_texts_has_no_hardcoded_fallback():
    """Without doc_texts/texts, the hardcoded component-name keywords are not enabled."""
    hits = _prescreen_candidates("[搜索]", _SYNTH_COMPS)
    assert hits == []
    assert _prescreen_candidates("[容器]", _SYNTH_COMPS) == []


# ── _load_lib_doc_texts (real document directory, offline) ───────

def test_load_lib_doc_texts_real_docs():
    """Real document directory: component name and file stem correspond one-to-one, Readme skipped"""
    index = _load_lib_doc_texts(["vcl"])
    assert index, "真实 doc 目录应能加载出索引"
    assert "VvHealthTargetTimePicker" in index
    assert "目标设置" in index["VvHealthTargetTimePicker"]
    assert all(not k.lower().startswith("readme") for k in index)
    # All registered components are indexed, one-to-one except Readme
    assert len(index) >= 100


def test_prescreen_real_docs_09_dialog_case():
    """Real index plus a dialog-container design produce VvHealthTargetTimePicker in the candidate set"""
    index = _load_lib_doc_texts(["vcl"])
    comps = [
        ("VvHealthTargetTimePicker", "健康目标时间选择弹窗，用于设置小时和分钟并确认。", "custom:vcl"),
        ("VvHealthTaskEditor", "健康任务编辑器", "custom:vcl"),
        ("VvGenderChoiceDialog", "性别选择对话框", "custom:vcl"),
        ("VvNewsCard", "新闻卡片：展示标签、标题、正文摘要、图片、来源信息", "custom:vcl"),
    ]
    hits = _prescreen_candidates(
        "[列表](背景=白; 纵向排列)",
        comps,
        index,
        "目标设置|确定|取消|07|59|08|00|09|01",
    )
    assert any(c[0] == "VvHealthTargetTimePicker" for c in hits)


# ── Single-character tokens and the cluster threshold ──────

def test_query_tokens_keeps_single_cjk_chars():
    """Single-character CJK runs are kept (they carry the discriminative weekday/date signal)."""
    toks = _query_tokens("[实例](含文本 状态指示器组)", "日|六|五|四|三|二|一|2026年8月")
    for ch in "一二三四五六日年月":
        assert ch in toks, f"单字 {ch} 应被保留"

    # Single characters that are visual stopwords (white, rounded, ...) are still excluded
    toks2 = _query_tokens("[容器](背景=白; 文字=深色; 圆角)", "白|圆")
    assert "白" not in toks2 and "圆" not in toks2


def test_prescreen_single_char_cluster_hits_doc():
    """Three or more single characters clustering on one document make it a candidate (the week-calendar case)."""
    comps = [("VvWeekCalendar", "周历组件，展示一周日期和星期标签", "custom:vcl")]
    docs = {
        "VvWeekCalendar": (
            "# VvWeekCalendar\n周历组件，展示一周日期和进度标记。\n"
            "### weekLabels\nweekLabels(value: string[]) 星期标签列表\n"
            "| value | string[] | 否 | ['一', '二', '三', '四', '五', '六', '日'] |"
        ),
    }
    # Nine single characters cluster into a hit, so it becomes a candidate
    hits = _prescreen_candidates(
        "[实例](含文本 状态指示器组)", comps, docs, "○|✓|日|六|五|四|三|二|一|2026年8月"
    )
    assert any(c[0] == "VvWeekCalendar" for c in hits), hits


def test_prescreen_single_char_scattered_does_not_hit():
    """One or two isolated single-character hits do not form a cluster, so no candidate is produced (avoids spurious collisions)."""
    comps = [("VvWeekCalendar", "周历组件，展示一周日期和星期标签", "custom:vcl")]
    docs = {
        "VvWeekCalendar": (
            "# VvWeekCalendar\n周历组件，展示一周日期和进度标记。\n"
            "### weekLabels\nweekLabels(value: string[]) 星期标签列表\n"
            "| value | string[] | 否 | ['一', '二', '三', '四', '五', '六', '日'] |"
        ),
    }
    # Only two isolated single characters (no 2-gram hit), fewer than 3, so empty
    hits = _prescreen_candidates("[容器](含文本)", comps, docs, "一|日")
    assert hits == []


# ── IDF weighting (suppresses generic-word noise) ───────────────

def test_idf_weight_rare_outweighs_common():
    """A rare token (low df) outweighs a common one (high df), is always positive, and never exceeds 1."""
    assert _idf_weight(1, 117) > _idf_weight(10, 117) > _idf_weight(47, 117) > _idf_weight(100, 117)
    assert 0 < _idf_weight(1, 117) <= 1.0
    # df==N stays positive after smoothing (keeps a single-document corpus from collapsing to 0)
    assert _idf_weight(117, 117) > 0


def test_prescreen_idf_suppresses_generic_word_noise():
    """A generic word ("标题") appears in most components, while a rare discriminative
    word ("目标设置") appears only in the true component:

    When the design text contains both, the generic word no longer flattens the scores
    into alphabetical noise: the true component ranks first, and components whose text
    holds only the generic word drop below threshold and stay out of the candidate set.
    """
    docs = {f"VvGenericCard{i}": (
        f"# VvGenericCard{i}\n通用卡片组件，展示标题和内容。\n"
        "| value | ResourceStr | 否 | 标题 |\n"
    ) for i in range(8)}
    docs["VvTargetPicker"] = (
        "# VvTargetPicker\n目标设置弹窗。\n"
        "| value | ResourceStr | 否 | 目标设置 |\n展示标题和内容"
    )
    comps = [(n, "", "custom:vcl") for n in sorted(docs)]
    hits = _prescreen_candidates("[容器](背景=白)", comps, docs, "标题|目标|设置")
    assert hits, "目标设置的判别词应命中"
    assert hits[0][0] == "VvTargetPicker", f"真组件应排第一，实得 {[c[0] for c in hits]}"
    # A generic card carrying only the generic word "标题" should not enter the candidate set (idf pushes it below threshold)
    assert all("GenericCard" not in c[0] for c in hits), [c[0] for c in hits]


def test_prescreen_generic_only_text_produces_no_mass_hits():
    """A purely generic query (words whose df spans the whole corpus) does not produce a mass of equally-scored candidates."""
    docs = {f"VvCard{i}": (
        f"# VvCard{i}\n卡片组件，展示标题和内容。\n"
        "| value | ResourceStr | 否 | 标题 |\n"
    ) for i in range(12)}
    comps = [(n, "", "custom:vcl") for n in sorted(docs)]
    hits = _prescreen_candidates("[容器]", comps, docs, "标题|内容|确定|取消")
    assert hits == [], hits


# ── _collect_node_texts_raw ─────────────────────────────────────────────────

def test_collect_node_texts_raw():
    node = {
        "text": "根",
        "layers": [
            {"text": "目标设置"},
            {"text": "确定"},
            {"text": "   ", "layers": [{"text": "取消"}]},
        ],
    }
    assert _collect_node_texts_raw(node) == "根|目标设置|确定|取消"



# ── Token strength is independent of the candidate pool ────

def test_token_strength_invariant_across_candidate_pool():
    """The same token must have the same strength at pool sizes 10/20/50/117
    (global df is fixed; the candidate pool only decides hit and rank, not specificity)."""
    import Agent.matching.processor as _proc
    from Agent.matching.processor import (
        _doc_candidate_scores, _refresh_global_idf, _load_lib_doc_texts,
    )
    docs = _load_lib_doc_texts(["vcl"])
    _refresh_global_idf(docs)
    all_comps = [(name, "", "custom:vcl") for name in docs]
    node = {
        "semantic_label": "[实例](类型=container; 含名称; 含时间; 含文本 列表项|图像|Calvin Harris, Dua Lipa|Kimberly Evans)",
        "layers": [],
    }
    strengths = {}
    for k in (10, 20, 50, 117):
        pool = all_comps[:k]
        scores = _doc_candidate_scores(node, pool, docs)
        # "列表项" is the only discriminative word in the query and should hit VvConversationItem and the like
        conv = next((c[0] for c in pool if c[0] == "VvConversationItem"), None)
        if not conv:
            continue
        ev = scores.get(conv, {}).get("evidence", {})
        # The token itself is not exposed directly in the evidence structure, but the
        # strong/medium labels use the global calibration. Whether "列表项" counts toward
        # a candidate's medium/strong level serves as a proxy: at pool>=10
        # VvConversationItem is always a candidate and hits at least one token.
        strengths[k] = (ev.get("strong"), ev.get("medium"), ev.get("weak"))
    # VvConversationItem's evidence-strength classification must match across pools
    uniq = {tuple(tuple(x) if isinstance(x, list) else x for x in s) for s in strengths.values() if s}
    assert len(uniq) == 1, f"token strength 随候选池变化: {strengths}"
    assert "列表项" in (_proc._GLOBAL_DF or {}), "global_df 应包含『列表项』"
    assert _proc._GLOBAL_N_DOCS == len(docs), "global corpus 应等于全量组件语料"


def test_recursive_evidence_contains_subtree_text():
    """The recursive subtree text of the owner node must reach the evidence
    (the projection of a matching unit must not swallow real subtree content)."""
    from Agent.matching.processor import (
        _collect_node_texts_raw, _query_tokens,
    )
    owner = {
        "name": "实例_container_010",
        "semantic_label": "[实例](类型=container; 含名称; 含时间; 含文本 图标|Daily Music|图像)",
        "layers": [
            {
                "name": "player-background", "text": "",
                "layers": [{"name": "song-artist", "text": "Daily Music", "layers": []}],
            }
        ],
    }
    raw = _collect_node_texts_raw(owner)
    assert "Daily Music" in raw, "递归子树文本必须保留"
    toks = _query_tokens(owner.get("semantic_label") or "", raw)
    assert "daily" in toks, "daily 必须从递归子树进入 evidence token"
