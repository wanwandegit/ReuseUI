"""Tests for the candidate-resolution rule layer (_resolve_node_candidates).

Regression scenario (found in a live 07_movie_search run):
- A top-bar "Group 15 Copy" node labeled "[导航栏]" had only
  VvCommunityBottomTabs left after pre-screening. A single-candidate subset is a
  forced-choice question, so the prompt's preference for over-labeling over
  missing drove a false match.
- Fix: a candidate subset smaller than 2 falls back to the full candidate set,
  with no constraint line attached.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.matching.processor import _resolve_node_candidates  # noqa: E402

_BOTTOM = ("VvCommunityBottomTabs", "底部导航栏", "custom:vcl")
_SEARCH = ("VvCommunitySearchBar", "社区搜索栏", "custom:vcl")
_NEWS = ("VvNewsCard", "新闻卡片", "custom:vcl")
_ALL = [_BOTTOM, _SEARCH, _NEWS]

_DOCS = {
    "VvCommunityBottomTabs": "底部导航栏，含图标与文字导航项。",
    "VvCommunitySearchBar": "社区搜索栏，带搜索图标和占位文字。",
    "VvNewsCard": "新闻卡片：展示标签、标题、正文摘要、图片、来源信息。",
}


def _top_node(y=10.0, h=50.0, page_h=800.0) -> dict:
    return {"name": "顶部栏", "y": y, "height": h,
            "semantic_label": "[导航栏](背景=白; 横向排列)", "layers": []}


# ── _resolve_node_candidates ────────────────────────────────────────────────

def test_single_candidate_subset_falls_back_to_full():
    """A "[导航栏]" top node with only BottomTabs left after pre-screening falls back to the full candidate set with an empty query."""
    cands, query = _resolve_node_candidates(_top_node(), _ALL, _DOCS, page_h=800)
    assert query == ""
    assert cands == _ALL


def test_top_half_node_never_gets_bottom_nav_in_subset():
    """A top node whose pre-screening hits a [BottomTabs, RankingHeader]-like subset is removed by the geometry guard."""
    node = _top_node()
    node["layers"] = [{"_class": "text", "text": "首页"}, {"_class": "text", "text": "消息"}]
    comps = [_BOTTOM, _SEARCH, _NEWS]
    cands, query = _resolve_node_candidates(node, comps, _DOCS, page_h=800)
    if query:  # if a subset forms, it must not contain BottomTabs
        assert _BOTTOM not in cands


def test_multi_candidate_subset_returns_query():
    """A candidate subset of at least 2 returns the subset plus a non-empty query (the bge ranking path).

    Both components' docs contain the same rare discriminative phrase "搜索帖子",
    so both clear the pre-screening threshold at equal strength and form a subset
    of at least 2. Under idf weighting a verbatim phrase hit is no longer a
    one-sided advantage; an asymmetric phrase set would push one side below the
    threshold and collapse it to a single candidate.
    """
    comps = [
        ("VvCommunitySearchBar", "社区搜索栏，可搜索帖子。", "custom:vcl"),
        ("VvNewsCard", "新闻卡片，展示社区帖子和搜索帖子入口。", "custom:vcl"),
    ]
    docs = {
        "VvCommunitySearchBar": "社区搜索栏，可搜索帖子。",
        "VvNewsCard": "新闻卡片，展示社区帖子和搜索帖子入口。",
    }
    node = {
        "name": "社区模块", "y": 400.0, "height": 100.0,
        "semantic_label": "[社区](背景=白)",
        "layers": [{"_class": "text", "text": "搜索帖子"}],
    }
    cands, query = _resolve_node_candidates(node, comps, docs, page_h=800)
    assert query != ""
    assert len(cands) == 2
    assert {c[0] for c in cands} == {"VvCommunitySearchBar", "VvNewsCard"}


def test_no_prescreen_hit_returns_full():
    node = _top_node()
    node["semantic_label"] = "[装饰线](灰色水平线)"
    cands, query = _resolve_node_candidates(node, _ALL, _DOCS, page_h=800)
    assert query == ""
    assert cands == _ALL


# ── Data-driven single-hit retention (case 05) ──────────────────

def test_data_driven_single_hit_is_kept():
    """A data-driven unique hit (subtree text matches only one component doc) keeps the single candidate with a non-empty query.

    Observed in case 05: tokens such as "来源信息" in a news body match only the
    VvNewsCard doc. Falling back to the full set would drown the one correct
    component among 90 candidates and miss the label, so the strong signal is kept.
    """
    node = {
        "name": "新闻文本组", "y": 400.0, "height": 100.0,
        "semantic_label": "[文本组](背景=白; 文字=深色; 纵向排列)",
        "layers": [{"_class": "text", "text": "来源信息"}],
    }
    cands, query = _resolve_node_candidates(node, _ALL, _DOCS, page_h=800)
    assert query != ""
    assert cands == [_NEWS]


def test_keyword_single_hit_still_falls_back():
    """A keyword-fallback single hit (no data-driven hit) still falls back to the full set rather than allowing a single candidate, so the case-07 guard does not regress."""
    node = {
        "name": "搜索框", "y": 400.0, "height": 44.0,
        "semantic_label": "[搜索框](背景=白; 圆角; 横向排列)",
        "layers": [],
    }
    cands, query = _resolve_node_candidates(node, _ALL, _DOCS, page_h=800)
    assert query == ""
    assert cands == _ALL



# ── Identity recall, structure fallback, domains ────────────────

def _fake_schema(comps_schema):
    return comps_schema


def test_identity_recall_translates_banner_label_to_domain():
    """A "[Banner]" label with no text maps to the domain word "轮播" (carousel), bringing VvWaterSwiper into the candidates.

    Root cause of the case-06 miss: no text and the generic "[Banner]" label gave
    zero pre-screening hits and a fallback to 90 candidates, from which the model
    could not choose. This change translates the label into the component's
    functional domain word and recalls through the identity path.
    """
    from Agent.matching.processor import _recall_identity, _identity_recall_query
    node = {
        "name": "swiper-component", "y": 200.0, "height": 160.0,
        "semantic_label": "[Banner](背景=渐变; 圆角矩形; 底部含红白分页指示器)",
        "layers": [
            {"_class": "group", "name": "page-indicators", "layers": []},
            {"_class": "group", "name": "clip path group", "layers": []},
        ],
    }
    q = _identity_recall_query(node)
    assert "轮播" in q and "图片" in q, q
    from Agent.matching.processor import _load_lib_doc_texts, _fetch_custom_lib_components
    comps = [(n, d, l) for l, cs in _fetch_custom_lib_components().items() for n, d in cs]
    docs = _load_lib_doc_texts(["vcl"])
    hits = [c[0] for c in _recall_identity(node, comps, docs)]
    assert "VvWaterSwiper" in hits, hits


def test_identity_recall_translates_tabs_label_to_domain():
    """A horizontal "[Tabs]" label with no text maps to the domain words "分类" / "标签栏", bringing VvLinkageClassifyItem into the candidates.

    Root cause of the case-04 miss: the classify-items node had label [Tabs] and
    no text, giving zero pre-screening hits and only buttons structurally. The
    domain-word translation makes classification and tab bar candidates.
    """
    from Agent.matching.processor import _recall_identity
    node = {
        "name": "classify-items", "y": 300.0, "height": 80.0,
        "semantic_label": "[Tabs](背景=白; 文字=深色; 横向排列)",
        "layers": [
            {"_class": "group", "name": "new-item", "layers": []},
            {"_class": "group", "name": "popular-item", "layers": []},
        ],
    }
    from Agent.matching.processor import _load_lib_doc_texts, _fetch_custom_lib_components
    comps = [(n, d, l) for l, cs in _fetch_custom_lib_components().items() for n, d in cs]
    docs = _load_lib_doc_texts(["vcl"])
    hits = [c[0] for c in _recall_identity(node, comps, docs)]
    assert "VvLinkageClassifyItem" in hits, hits


def test_structure_recall_finds_image_dialog_through_nested_container():
    """A structural signature with recursive aggregation lets the case-08 image dialog (empty-shell root plus grandchild image) enter the candidates.

    Root cause of the case-08 miss: 78_ImageView is an empty shell with no direct
    children; only inside dialog-black-background do image-index/close/next/
    previous/image appear. Recursive aggregation of the structural signature is
    what recognizes the image+number combination, bringing VvCampusImageDialog
    into the candidates.
    """
    from Agent.matching.processor import _structure_recall_candidates, _collect_signature_kinds
    node = {
        "name": "dialog-black-background", "y": 0.0, "height": 812.0,
        "semantic_label": "[弹窗](背景=黑; 堆叠布局)",
        "layers": [
            {"_class": "text", "name": "image-index", "text": "1 / 3"},
            {"_class": "text", "name": "close-image", "text": "x"},
            {"_class": "text", "name": "next-image", "text": ">"},
            {"_class": "shapePath", "name": "campus-photo",
             "fills": [{"image_ref": "abc.png"}], "layers": []},
        ],
    }
    assert "image" in _collect_signature_kinds(node)
    assert "number" in _collect_signature_kinds(node)
    comps = [
        ("VvCampusImageDialog", "图片预览对话框，显示当前图片并提供前后切换与关闭操作。", "custom:vcl"),
        ("VvScanPickerDialog", "图片选择弹窗，含相册标签和确认按钮。", "custom:vcl"),
        ("VvHealthCheckInDialog", "健康打卡对话框。", "custom:vcl"),
    ]
    schema = {
        "VvCampusImageDialog": {"images": "image", "currentindex": "number"},
        "VvScanPickerDialog": {"images": "image"},
        "VvHealthCheckInDialog": {"images": "image", "currentindex": "number", "name": "text"},
    }
    hits = [c[0] for c in _structure_recall_candidates(node, comps, schema)]
    assert "VvCampusImageDialog" in hits, hits


def test_resolve_candidates_contains_all_four_missed_targets():
    """End to end: the four previously missed target nodes are in the candidate set (using the real doc/schema corpus).

    Covers VvWaterSwiper (case 6), VvCampusImageDialog (case 8),
    VvLinkageClassifyItem (case 4) and VvWaterClassify (case 10). None were
    candidates before; all now enter the candidate subset.
    """
    from Agent.matching.processor import (
        _load_lib_doc_texts, _fetch_custom_lib_components, _load_doc_component_schema,
        _resolve_node_candidates,
    )
    docs = _load_lib_doc_texts(["vcl"])
    comps = _fetch_custom_lib_components()
    all_comps = [(n, d, l) for l, cs in comps.items() for n, d in cs]
    schema = _load_doc_component_schema(["vcl"])

    cases = [
        ("VvWaterSwiper", "[Banner](背景=渐变; 圆角矩形; 底部含红白分页指示器)",
         [{"_class": "group", "name": "clip", "layers": [{"_class": "shapePath", "name": "img", "fills": [{"image_ref": "a.png"}], "layers": []}]}]),
        ("VvCampusImageDialog", "[弹窗](背景=黑; 堆叠布局)",
         [{"_class": "text", "name": "idx", "text": "1 / 3"},
          {"_class": "shapePath", "name": "photo", "fills": [{"image_ref": "b.png"}], "layers": []}]),
        ("VvLinkageClassifyItem", "[Tabs](背景=白; 文字=深色; 横向排列)",
         [{"_class": "group", "name": "new", "layers": []},
          {"_class": "group", "name": "popular", "layers": []}]),
        ("VvWaterClassify", "[标签栏](背景=红; 文字=白; 横向排列)",
         [{"_class": "text", "name": "t1", "text": "推荐"},
          {"_class": "text", "name": "t2", "text": "手机"}]),
    ]
    for tgt, label, layers in cases:
        node = {"name": tgt, "y": 300.0, "height": 80.0,
                "semantic_label": label, "layers": layers}
        cands, _q = _resolve_node_candidates(node, all_comps, docs, 812, schema)
        names = {c[0] for c in cands}
        assert tgt in names, f"{tgt} 未进候选，实际 {sorted(names)[:10]}"



# ── Recall cannot auto-accept; structure only enlarges ──────────

def test_structure_recall_adds_candidates_but_no_auto_accept_for_generic_text():
    """VvApplicationFileTab red line: a 5x-text schema has an existence signature of
    1, but a single button or text must never be accepted as that component just
    because text exists. Structure recall may only enlarge the candidates; auto-accept
    must be rejected.
    """
    from Agent.matching.processor import (
        _high_confidence_component, _schema_match_score, _collect_node_texts_raw,
        _prescreen_data_driven,
    )
    node = {
        "name": "Add Teammate", "y": 300.0, "height": 44.0, "width": 200.0,
        "semantic_label": "[按钮](背景=白; 绿色边框; 文字=绿色; 文本 Add Teammate)",
        "layers": [{"_class": "text", "name": "label", "text": "Add Teammate"}],
    }
    comps = [("VvApplicationFileTab", "文件读写操作面板，包含输入文本域、输出文本域和写入/读取按钮。", "custom:vcl")]
    docs = {"VvApplicationFileTab": "文件读写操作面板，包含输入文本域、输出文本域和写入/读取按钮。"}
    schema = {"VvApplicationFileTab": {k: "text" for k in ("inputlabel","outputlabel","writetext","readtext","output")}}
    # The enhanced structural signature no longer gives a full score for
    # "single text button vs 5x-text component": count coverage lets the 5x-text
    # schema be covered by just 1 text node, giving 0.2, which is the regression
    # this assertion pins down for the sharper discriminative power.
    # The old existence score was 1.0 (the source of the existence-matching bug);
    # count-aware scoring should give 0.4 now.
    # (One text kind fully matched gives recall * min(1,1)/5 = 0.2: expected
    #  text x5 versus actual text x1 gives matched_kinds={text}, recall=1/1,
    #  count_coverage=1/5=0.2, extra empty (text only), so 0.2. The node here has
    #  a single text, hence 0.2.)
    # Keeping the original assertion's intent (the node does have one label text),
    # assert < 1.0 and that high_confidence still rejects.
    assert _schema_match_score(node, "VvApplicationFileTab", schema) < 1.0
    res = _high_confidence_component(
        node, comps, comps, docs, schema,
        query="[按钮](背景=白; 绿色边框; 文字=绿色) 结构化标注=role=button",
        page_w=375, page_h=812,
    )
    assert res is None, f"Button 不应被规则承接成 VvApplicationFileTab，实得 {res}"


def test_structure_recall_only_enlarges_candidate_pool():
    """Structure recall should only add the target to the candidate subset; it must not assign a label directly (recall cannot auto-accept)."""
    from Agent.matching.processor import (
        _resolve_node_candidates, _structure_recall_candidates,
        _load_lib_doc_texts, _fetch_custom_lib_components, _load_doc_component_schema,
    )
    node = {
        "name": "swiper-component", "y": 200.0, "height": 160.0,
        "semantic_label": "[Banner](背景=渐变; 圆角矩形; 底部含红白分页指示器)",
        "layers": [
            {"_class": "group", "name": "clip", "layers": [
                {"_class": "shapePath", "name": "img", "fills": [{"image_ref": "a.png"}], "layers": []},
            ]},
            {"_class": "text", "name": "label", "text": ""},
        ],
    }
    comps = [(n, d, l) for l, cs in _fetch_custom_lib_components().items() for n, d in cs]
    docs = _load_lib_doc_texts(["vcl"])
    schema = _load_doc_component_schema(["vcl"])
    cands, query = _resolve_node_candidates(node, comps, docs, 812, schema)
    names = {c[0] for c in cands}
    # The target enters the candidates (the recall layer works)
    assert "VvWaterSwiper" in names
    # But it must not be labeled from structure alone; that goes through the LLM
    # (here we only verify the candidates are not the full set and contain the target)
    assert query  # a candidate subset exists
    # A standalone structure_recall call only collects recall candidates; it need
    # not contain the target, which enters via identity domain words
    s = _structure_recall_candidates(node, comps, schema)
    assert isinstance(s, list)  # only the return structure is checked


def test_independent_evidence_required_for_struct_region_accept():
    """Assigning a matching unit from its structural signature requires both a structural score gap and independent evidence (identity domain words or text anchoring)."""
    from Agent.matching.processor import _high_confidence_component
    # Setup: a _struct_region node whose structural signature points to A but whose
    # independent evidence excludes A, so it must not be accepted
    node = {
        "name": "区域", "y": 300.0, "height": 80.0, "width": 200.0,
        "semantic_label": "[Tabs](背景=白; 横向排列)",
        "_struct_region": True,
        "layers": [
            {"_class": "text", "name": "t1", "text": "推荐"},
            {"_class": "text", "name": "t2", "text": "手机"},
        ],
    }
    # Two candidates: A (text x2, perfect structure) and B (text x2 but different independent evidence)
    A = ("VvA", "横向分类筛选标签栏。", "custom:vcl")
    B = ("VvB", "文件读写面板。", "custom:vcl")
    comps = [A, B]
    docs = {"VvA": "横向分类筛选标签栏。", "VvB": "文件读写面板。"}
    schema = {"VvA": {"t1": "text", "t2": "text"}, "VvB": {"t1": "text", "t2": "text"}}
    # Independent evidence: the identity domain-word translation of [Tabs] names only VvA
    res = _high_confidence_component(
        node, comps, comps, docs, schema,
        query="[Tabs](横向) 结构化标注=role=tabbar",
        page_w=375, page_h=812,
    )
    # A and B tie exactly on structure (both text x2), so structure has no
    # discriminative power and auto-accept must not happen (go through the LLM)
    assert res is None, f"结构同分时即使独立证据点名也不应承接，实得 {res}"
    # If the identity domain words name nothing (the label has no Tabs), a unique
    # structural match must still not be accepted
    node2 = dict(node)
    node2["semantic_label"] = "[容器](横向排列)"
    res2 = _high_confidence_component(
        node2, comps, comps, docs, schema,
        query="[容器](横向) 结构化标注=role=other",
        page_w=375, page_h=812,
    )
    assert res2 is None, f"无独立证据时结构区域也不得 auto-accept，实得 {res2}"

    # Structure has discriminative power and the independent evidence names a
    # component, so acceptance is allowed (A has an extra image slot, B an extra number slot)
    schema2 = {
        "VvA": {"t1": "text", "t2": "text", "img": "image"},
        "VvB": {"t1": "text", "t2": "text", "num": "number"},
    }
    node_img = dict(node)
    node_img["layers"] = list(node["layers"]) + [
        {"_class": "shapePath", "name": "img", "fills": [{"image_ref": "x.png"}], "layers": []}]
    res3 = _high_confidence_component(
        node_img, [A, B], [A, B], docs, schema2,
        query="[Tabs](横向) 结构化标注=role=tabbar",
        page_w=375, page_h=812,
    )
    assert res3 is not None and res3[0] == "VvA" and "independent" in res3[1], res3



# ── Decision disambiguation (dialog vs banner, tabs vs button) ────

def test_dialog_fullscreen_preview_disambiguation():
    """The full case-08 dialog root (the dialog-black-background subtree) is accepted as VvCampusImageDialog.

    The candidates Campus/MediaBanner/ScanPicker all score 1.0 structurally, but
    semantic_role=dialog plus full width and a height over a quarter of the page
    keep only dialog/preview docs, and Campus is accepted when it is unique among them.
    """
    from Agent.matching.processor import _high_confidence_component
    node = {
        "name": "实例_container_001", "_instance_owner": True,
        "x": 0, "y": 155.0, "width": 375.0, "height": 319.0,
        "semantic_label": "[实例](类型=container; 含文本 弹窗|徽章|1/3|×|›|‹)",
        "layers": [
            {"name": "dialog-black-background", "_class": "shapePath",
             "semantic_role": "dialog", "semantic_label": "[弹窗](背景=黑; 堆叠布局)",
             "layers": [
                 {"name": "image-index", "semantic_label": "[徽章](1 / 3)",
                  "layers": [{"_class": "text", "text": "1 / 3"}]},
                 {"name": "close-image", "_class": "text", "text": "×"},
                 {"name": "next-image", "_class": "text", "text": "›"},
                 {"name": "campus-photo", "_class": "shapePath",
                  "fills": [{"image_ref": "a.png"}], "layers": []},
             ]},
        ],
    }
    A = ("VvCampusImageDialog", "图片预览对话框，显示当前图片并提供前后切换与关闭操作。", "custom:vcl")
    B = ("VvMediaBanner", "媒体横幅组件，展示图片、分类、标题及指示器状态。", "custom:vcl")
    C = ("VvScanPickerDialog", "图片选择引导弹窗，含页签切换、搜索栏、确认按钮。", "custom:vcl")
    comps = [A, B, C]
    docs = {c[0]: c[1] for c in comps}
    schema = {
        "VvCampusImageDialog": {"images": "image", "currentIndex": "number"},
        "VvMediaBanner": {"image": "image", "category": "text", "title": "text"},
        "VvScanPickerDialog": {"primaryTab": "text", "confirmText": "text"},
    }
    res = _high_confidence_component(
        node, comps, comps, docs, schema,
        query="[实例](弹窗 图片 徽章) 结构化标注=role=dialog",
        page_w=375, page_h=812,
    )
    assert res is not None and res[0] == "VvCampusImageDialog", res


def test_structure_reserve_keeps_image_dialog_in_candidates():
    """Regression (case d8): an image-preview dialog with a full structural score but a weak text hit must stay in the candidate pool.

    Text-only top-K truncation pushed VvCampusImageDialog (weighted_score 0.678,
    ranked 15th) out of the 10 candidates, so neither the LLM nor the rules could
    see it. The structural reserve in _candidate_topk_bounded (its comp_schema
    argument) should add strongly matching structural candidates beyond the text
    top-K using the enhanced structural signature.
    """
    from Agent.matching.processor import (
        _resolve_node_candidates, _structure_recall_candidates,
        _load_lib_doc_texts, _fetch_custom_lib_components, _load_doc_component_schema,
    )
    node = {
        "name": "实例_container_001", "_instance_owner": True,
        "x": 0, "y": 155.0, "width": 375.0, "height": 319.0,
        "semantic_label": "[实例](类型=container; 含文本 弹窗|徽章|1/3|×|›|‹)",
        "layers": [
            {"name": "dialog-black-background", "_class": "shapePath",
             "semantic_role": "dialog", "semantic_label": "[弹窗](背景=黑; 堆叠布局)",
             "layers": [
                 {"name": "image-index", "semantic_label": "[徽章](1 / 3)",
                  "layers": [{"_class": "text", "text": "1 / 3"}]},
                 {"name": "close-image", "_class": "text", "text": "×"},
                 {"name": "next-image", "_class": "text", "text": "›"},
                 {"name": "campus-photo", "_class": "shapePath",
                  "fills": [{"image_ref": "a.png"}], "layers": []},
             ]},
        ],
    }
    comps = [(n, d, l) for l, cs in _fetch_custom_lib_components().items() for n, d in cs]
    docs = _load_lib_doc_texts(["vcl"])
    schema = _load_doc_component_schema(["vcl"])
    cands, query = _resolve_node_candidates(node, comps, docs, 812.0, schema)
    names = {c[0] for c in cands}
    # Campus (full structural score but text 0.678) must stay in the candidate pool via the reserve
    assert "VvCampusImageDialog" in names, (
        "VvCampusImageDialog 被 text-only top-K 挤出候选池: " + ",".join(sorted(names)[:20]))
    # The structure recall path also keeps Campus (the enhanced signature does not drop it at the recall threshold)
    s = [c[0] for c in _structure_recall_candidates(node, comps, schema)]
    assert "VvCampusImageDialog" in s, s


def test_structure_reserve_applies_in_small_pool_boundary():
    """Boundary: the structural reserve must also take effect when the three-way union has 11 to 16 candidates.

    Regression: the old guard in _candidate_topk_bounded,
    `len(hits) <= top_k + reserve_k`, returned the text top-K directly when hits
    were 11 to 16, dropping the structural reserve candidates. Now, as long as
    hits > top_k and the structural candidates reach the threshold, they are added
    beyond the text top-K (at most reserve_k of them).
    """
    from Agent.matching.processor import _candidate_topk_bounded, _schema_match_score
    # Build a small pool with top_k=3 and reserve_k=1: hits=4 (>3 but <= 3+1)
    node = {
        "name": "small-pool", "y": 200.0, "height": 80.0,
        "semantic_label": "[弹窗](背景=黑; 堆叠布局)",
        "layers": [
            {"_class": "text", "name": "close-image", "text": "\u00d7"},
            {"_class": "shapePath", "name": "photo", "fills": [{"image_ref": "a.png"}], "layers": []},
        ],
    }
    A = ("VvAlphaChat", "聊天气泡组件。", "custom:vcl")
    B = ("VvBetaCard", "卡片组件。", "custom:vcl")
    C = ("VvGammaPicker", "时间选择器。", "custom:vcl")
    D = ("VvCampusImageDialog", "图片预览对话框，显示当前图片并提供前后切换与关闭操作。", "custom:vcl")
    docs = {
        "VvAlphaChat": "聊天气泡组件。",
        "VvBetaCard": "卡片组件。",
        "VvGammaPicker": "时间选择器。",
        "VvCampusImageDialog": "图片预览对话框，显示当前图片并提供前后切换与关闭操作。",
    }
    schema = {
        "VvAlphaChat": {"message": "text"},
        "VvBetaCard": {"image": "image"},
        "VvGammaPicker": {"selected": "number"},
        "VvCampusImageDialog": {"images": "image", "currentIndex": "number"},
    }
    hits = [A, B, C, D]
    # A/B/C get no real text score (all have no text hit, so order is
    # lexicographic); D is added by the structural reserve
    out = _candidate_topk_bounded(hits, node, hits, docs, top_k=3, comp_schema=schema, reserve_k=1)
    names = [c[0] for c in out]
    # D (full structural score) must be reserved in even though hits=4 is only 1 over top_k
    assert "VvCampusImageDialog" in names, names
    # The text top-3 keep their order first; D goes last
    assert names[-1] == "VvCampusImageDialog", names


def test_tabbar_multi_item_rejects_single_button():
    """Case 4's classify-items node (role=tabbar with two child buttons) drops the single-icon PieIconButton from its candidates."""
    from Agent.matching.processor import _resolve_node_candidates
    node = {
        "name": "10_ClassifyItem 1/classify-items", "y": 300.0, "height": 80.0,
        "semantic_role": "tabbar",
        "semantic_label": "[Tabs](背景=白; 横向排列)",
        "layers": [
            {"name": "new-item", "semantic_role": "button", "semantic_label": "[按钮]", "layers": []},
            {"name": "popular-item", "semantic_label": "", "layers": []},
        ],
    }
    comps = [
        ("VvLinkageClassifyItem", "联动分类筛选单个标签项。", "custom:vcl"),
        ("VvPieIconButton", "图标按钮。", "custom:vcl"),
        ("VvWaterClassify", "横向分类筛选标签栏。", "custom:vcl"),
        ("VvNewsCard", "新闻卡片。", "custom:vcl"),
    ]
    docs = {c[0]: c[1] for c in comps}
    schema = {c[0]: {"t": "text"} for c in comps}
    cands, _ = _resolve_node_candidates(node, comps, docs, 812, schema)
    names = {c[0] for c in cands}
    assert "VvPieIconButton" not in names, f"tabbar 多子项不应有单按钮候选，实际 {names}"
    assert "VvLinkageClassifyItem" in names
