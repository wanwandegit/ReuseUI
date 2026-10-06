"""Pure-function tests for Identity Evidence Profile (offline; no model, network,
or gate dependency).

Covers six key cases (positive and negative samples backing the first decision
rule):
    WaterSwiper            -> rare_lexical=True, identity=strong (rare_lexical)
    CampusZoneCarousel     -> rare_lexical=True, identity=strong (rare_lexical)
    MineSettingItem (instance) -> identity=True cannot rest on a rare token alone
                              (default_exact + no structural -> weak)
    RecommendedVideoGrid   -> generic_lexical=True, rare_lexical=False
    CampusImageDialog      -> generic_lexical=True, rare_lexical=False
    default_exact + no structural/role -> stays weak (never silently turns strong)

The profile is an evidence layer: these tests do not exercise how the later
rescue and gating paths consume it.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.identity_profile import build_corpus, identity_evidence_profile


def _node(semantic_label: str, texts: str = "", role: str = "") -> dict:
    layers = [{"_class": "text", "text": t} for t in texts.split("|") if t]
    return {
        "name": "n", "semantic_label": semantic_label, "semantic_role": role,
        "layers": layers or [{"_class": "text", "text": ""}],
    }


def test_water_swiper_rare_lexical_strong():
    """WaterSwiper: rank1 plus a strong lexical carousel term -> rare_lexical_cluster=True."""
    node = _node("[轮播图](背景=渐变(粉橙→青绿); 底部含红白分页指示器)")
    p = identity_evidence_profile(node, "VvWaterSwiper")
    assert p["rare_lexical_cluster"] is True
    assert "rare_lexical" in p["identity_sources"]
    assert p["identity_strength"] == "strong"


def test_campus_zone_carousel_rare_lexical_strong():
    """CampusZoneCarousel: several independent rare semantic nouns (art/gallery/...) -> strong."""
    node = _node(
        "[实例](类型=container; 含名称; 含时间; 含文本 卡片组|按钮|Sports|卡片|Labs and innovation|Zone|Science|Gallery and studio)",
        "Sports|Labs and innovation|Zone|Science|Gallery and studio",
    )
    p = identity_evidence_profile(node, "VvCampusZoneCarousel")
    assert p["rare_lexical_cluster"] is True
    assert "rare_lexical" in p["identity_sources"]
    assert p["identity_strength"] == "strong"


def test_mine_setting_item_not_strong_via_rare_only():
    """MineSettingItem instance: default_exact ("推送通知" (push notification)) but no
    structural/role evidence -> weak, not strong.

    Counterexample: "推送通知" (push notification) is the component's default title
    (a content field), not the component's identity itself.
    """
    node = _node("[列表项](背景=白; 文字=深色; 横向排列)", "推送通知", role="list")
    p = identity_evidence_profile(node, "VvMineSettingItem")
    assert p["default_exact"] is True
    # identity=True cannot be decided from a rare token alone
    assert p["rare_lexical_cluster"] is False
    assert p["identity_strength"] == "weak"


def test_recommended_video_grid_generic_only():
    """RecommendedVideoGrid: a playlist card node with only a [card] label and no
    content text. Both card and grid are high-df generic words, so the result is
    generic_lexical with no rare token.

    Note: a node may carry the component's default sample content; those values
    are content fields and must not be treated as identity.
    """
    node = _node(
        "[卡片](背景=图片(夏日风景); 文字=白; 圆角) 角色=card 内容=container 布局=grid 子角色=card+image+other+text 结构=text+shape+shape+group"
    )
    p = identity_evidence_profile(node, "VvRecommendedVideoGrid")
    assert p["rare_lexical_cluster"] is False
    assert p["rare_token_stats"] == {}
    # there is at least one generic token (card or grid)
    assert p["generic_tokens"]


def test_campus_image_dialog_generic_only():
    """CampusImageDialog: the dialog terms are high-df generic words and do not form
    a rare lexical identity."""
    # A real instance node whose identity is the instance template, with
    # content_texts "1 / 3|×|›|‹" and no component-specific semantic noun, so it
    # yields no rare token and is purely generic.
    node = _node(
        "[实例](类型=container; 含名称; 含时间; 含文本 对话框|徽章|1 / 3|×|›|‹|底部|图片|底部) 结构=shape",
        "1 / 3|×|›|‹",
    )
    p = identity_evidence_profile(node, "VvCampusImageDialog")
    assert p["rare_lexical_cluster"] is False
    assert p["rare_token_stats"] == {}
    assert p["generic_tokens"]  # the dialog terms ("对话"/"对话框") are generic


def test_default_exact_no_structure_stays_weak():
    """default_exact plus no structural/role -> identity_strength=weak; it never
    silently becomes strong."""
    node = _node("[列表项](背景=白; 文字=深色; 横向排列)", "推送通知", role="search")
    p = identity_evidence_profile(node, "VvMineSettingItem")
    assert p["default_exact"] is True
    assert p["structural_match"] is False
    assert p["role_match"] is False
    assert p["identity_strength"] == "weak"


def test_rare_token_stats_and_clusters_present():
    """The output carries auditable fields (rare_token_stats / lexical_clusters and
    so on), not only booleans."""
    node = _node("[轮播图](背景=渐变(粉橙→青绿); 底部含红白分页指示器)")
    p = identity_evidence_profile(node, "VvWaterSwiper")
    assert set(p) >= {
        "component", "default_exact", "semantic_score", "strong_tokens",
        "generic_tokens", "rare_token_stats", "lexical_clusters",
        "cross_word", "variant_support", "rare_lexical_cluster",
        "structural_match", "role_match", "identity_sources", "identity_strength",
    }
    # the carousel terms ("轮播图"/"播图") belong in the rare stats
    assert "轮播图" in p["rare_token_stats"]
    assert p["lexical_clusters"][0]["support"] >= 2


# ── content-vs-identity classification (lexical_evidence_v2) ───────────

def _v2(comp, label, texts="", role=""):
    from Agent.matching.identity_profile import lexical_evidence_v2
    node = {"semantic_label": label, "semantic_role": role,
            "layers": [{"_class": "text", "text": t} for t in texts.split("|") if t] or [{"_class": "text", "text": ""}]}
    return lexical_evidence_v2(node, comp)


def test_v2_water_swiper_identity_lexical():
    v = _v2("VvWaterSwiper", "[轮播图](背景=渐变(粉橙→青绿); 底部含红白分页指示器)")
    assert v["identity_lexical_cluster_v2"] is True
    assert any(c == "IDENTITY_LEXICAL" for c in v["token_class"].values())
    # the identity-token source is clear
    assert "轮播图" in v["identity_tokens"]


def test_v2_campus_zone_instance_content_cluster():
    v = _v2(
        "VvCampusZoneCarousel",
        "[实例](类型=container; 含名称; 含时间; 含文本 卡片组|按钮|Sports|卡片|Labs and innovation|Zone|Science|Gallery and studio)",
        "Sports|Labs and innovation|Zone|Science|Gallery and studio",
    )
    assert v["identity_lexical_cluster_v2"] is True
    # the attribute data words (sports/gallery/zone and so on) are instance
    # content, not identity
    assert v["identity_tokens"] == []
    assert v["n_content_cluster"] >= 3


def test_v2_mine_setting_default_content_single_not_identity():
    v = _v2("VvMineSettingItem", "[列表项](背景=白; 文字=深色; 横向排列)", "推送通知")
    assert v["identity_lexical_cluster_v2"] is False
    assert v["token_class"].get("推送通知") == "DEFAULT_CONTENT"


def test_v2_recommended_video_grid_content_two_not_identity():
    v = _v2("VvRecommendedVideoGrid", "[卡片](背景=图片(夏日风景); 文字=白; 圆角)", "自然风光|纪录片")
    assert v["identity_lexical_cluster_v2"] is False
    assert v["n_content_cluster"] <= 2  # two content words do not form an instance cluster


def test_v2_campus_image_dialog_generic_not_identity():
    v = _v2("VvCampusImageDialog",
            "[实例](类型=container; 含名称; 含时间; 含文本 对话框|徽章|1 / 3|×|›|‹|底部|图片|底部)",
            "1 / 3|×|›|‹")
    assert v["identity_lexical_cluster_v2"] is False
    # the dialog term is generic (high df) and must not serve as a rare identity
    assert v["n_identity_lexical"] == 0


def test_v2_bottomtabs_identity_words_inside_content_block():
    """The identity words of BottomTabs (navigation bar / tab / tab label) must not
    be wrongly rejected even when they appear inside the "contains text" block."""
    v = _v2(
        "VvCommunityBottomTabs",
        "[实例](类型=container; 含名称; 含时间; 含文本 图标|导航项|我的|消息|标签|热点|首页|导航栏)",
    )
    assert v["identity_lexical_cluster_v2"] is True
    assert "导航栏" in v["identity_tokens"]
    assert "我的" not in v["identity_tokens"] or v["token_class"].get("我的") != "IDENTITY_LEXICAL"
