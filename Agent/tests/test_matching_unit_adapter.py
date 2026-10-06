"""Contract tests for the MatchingUnit to matcher-node adapter."""

from Agent.matching.matching_unit_adapter import (
    apply_matching_unit_results,
    build_matching_unit_nodes,
    build_matching_unit_shadow_tree,
    reconstruct_unprojected_tagged_tree,
)
from Agent.matching.processor import (
    _canonical_source_name_candidate,
    _collect_component_match_nodes,
    _filter_canonical_candidate_contradictions,
    _has_strong_component_evidence,
    _high_confidence_component,
    _is_decorative_icon,
    _parse_component_matches,
    _propose_repeat_matches,
    _resolve_canonical_nested_conflicts,
)


def _node(guid, name, *, cls="group", bbox=(0, 0, 10, 10), layers=None, **extra):
    return {
        "_source": {"guid": guid}, "name": name, "_class": cls,
        "x": bbox[0], "y": bbox[1], "width": bbox[2], "height": bbox[3],
        "layers": list(layers or []), **extra,
    }


def test_adapter_outputs_one_node_per_root_and_preserves_semantics_and_text():
    text = _node("text", "title", cls="text", bbox=(5, 5, 30, 10), text="Daily Music")
    bg = _node("bg", "card-background", cls="rectangle", bbox=(0, 0, 80, 40))
    component = _node("root", "mini-player", bbox=(0, 0, 80, 40), layers=[bg, text])
    page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[component])
    tagged_text = _node("text", "title", cls="text", bbox=(5, 5, 30, 10),
                        text="Daily Music", semantic_label="[文本](Daily Music)")
    tagged_bg = _node("bg", "card-background", cls="rectangle", bbox=(0, 0, 80, 40),
                      semantic_label="[背景]")
    tagged_component = _node("root", "mini-player", bbox=(0, 0, 80, 40),
                             layers=[tagged_bg, tagged_text], semantic_label="[播放器]")
    tagged_page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[tagged_component])
    instances = {"instances": [
        {"instance_id": "a", "primary_member_node_ids": ["bg"], "supporting_member_node_ids": []},
        {"instance_id": "b", "primary_member_node_ids": ["bg"], "supporting_member_node_ids": []},
    ]}

    nodes, stats = build_matching_unit_nodes(page, instances, tagged_page)
    assert stats["unique_roots"] == stats["matchable_nodes"]
    root_nodes = [node for node in nodes if node["canonical_root_guid"] == "root"]
    assert len(root_nodes) == 1
    unit_node = root_nodes[0]
    assert unit_node["semantic_label"] == "[播放器]"
    assert unit_node["layers"][1]["semantic_label"] == "[文本](Daily Music)"
    assert unit_node["layers"][1]["text"] == "Daily Music"
    assert unit_node["claimant_instance_ids"] == ["a", "b"]
    assert "kg_component" not in unit_node


def test_adapter_projects_cross_component_instance_as_synthetic_unit():
    left = _node("left", "left", bbox=(0, 0, 10, 10))
    right = _node("right", "right", bbox=(80, 0, 10, 10))
    page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[left, right])
    instances = {"instances": [{
        "instance_id": "cross",
        "primary_member_node_ids": ["left", "right"],
        "supporting_member_node_ids": [],
    }]}
    nodes, stats = build_matching_unit_nodes(page, instances, page)
    synthetic = next(node for node in nodes if node.get("matching_unit_id") == "cross")
    assert synthetic["_synthetic_matching_root"] is True
    assert synthetic["synthetic_instance_id"] == "cross"
    assert synthetic["_instance_owner"] is True
    assert {child["_source"]["guid"] for child in synthetic["layers"]} == {
        "left", "right",
    }
    assert stats["rootless_dropped"] == 0
    assert stats["synthetic_root_nodes"] == 1


def test_adapter_includes_and_applies_canonical_doc_anchor_unit():
    title = _node("title", "title", cls="text", bbox=(10, 20, 40, 10),
                  text="登录界面", semantic_label="[文本](登录界面)")
    subtitle = _node("subtitle", "subtitle", cls="text", bbox=(10, 35, 80, 10),
                     text="登录账号以使用更多服务",
                     semantic_label="[文本](登录账号以使用更多服务)")
    page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[title, subtitle])
    anchor = {
        "name": "锚定区域_VvLoginBrandHeader", "_class": "group",
        "x": 10, "y": 20, "width": 80, "height": 25,
        "semantic_label": "[区域](由doc锚定: VvLoginBrandHeader)",
        "layers": [title, subtitle], "_anchored_region": True,
        "_anchored_component": "VvLoginBrandHeader",
        "_canonical_anchor_unit_id": "anchor:VvLoginBrandHeader",
    }
    tagged_page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[anchor])

    nodes, stats = build_matching_unit_nodes(page, {"instances": []}, tagged_page)
    unit = next(node for node in nodes if node.get("_synthetic_anchor_root"))
    assert unit["synthetic_anchor_id"] == "anchor:VvLoginBrandHeader"
    assert stats["synthetic_anchor_nodes"] == 1

    unit["kg_component"] = "VvLoginBrandHeader"
    unit["kg_lib"] = "custom:vcl"
    shadow = {"layers": [unit]}
    result = apply_matching_unit_results(tagged_page, shadow, {"instances": []})
    assert result["applied"] == 1
    assert anchor["kg_component"] == "VvLoginBrandHeader"
    assert anchor["generation_unit_id"] == "anchor:VvLoginBrandHeader"
    assert result["matches"][0]["anchor_id"] == "anchor:VvLoginBrandHeader"


def test_canonical_doc_anchor_is_deterministically_accepted():
    node = {
        "name": "锚定区域_VvLoginBrandHeader", "_class": "group",
        "width": 95, "height": 100, "_matching_unit": True,
        "_anchored_component": "VvLoginBrandHeader",
        "layers": [],
    }
    candidates = [
        ("VvLoginBrandHeader", "登录品牌头部", "custom:vcl"),
        ("VvLoginFormPanel", "登录表单", "custom:vcl"),
    ]
    result = _high_confidence_component(
        node, candidates, candidates, {}, {}, query="品牌头部",
        page_w=375, page_h=812,
    )
    assert result == ("VvLoginBrandHeader", "canonical_doc_anchor", 1.0)


def test_canonical_matcher_collects_only_unit_roots_not_evidence_descendants():
    nested = _node("nested", "nested", semantic_label="[卡片]")
    unit = _node("unit", "unit", layers=[nested], semantic_label="[容器]",
                 _matching_unit=True)
    ordinary = _node("ordinary", "ordinary", semantic_label="[容器]")
    page = _node("page", "page", layers=[unit, ordinary], semantic_label="[页面]")
    assert _collect_component_match_nodes(page, canonical_unit_mode=True) == [unit]
    assert _collect_component_match_nodes(page, canonical_unit_mode=False) == [
        unit, nested, ordinary,
    ]


def test_canonical_source_name_identity_requires_unique_multiword_match():
    node = {"name": "10_ClassifyItem 1/classify-items", "_matching_unit": True}
    candidates = [
        ("VvLinkageClassifyItem", "", "custom:vcl"),
        ("VvWaterClassify", "", "custom:vcl"),
        ("VvPieIconButton", "", "custom:vcl"),
    ]
    assert _canonical_source_name_candidate(node, candidates) == "VvLinkageClassifyItem"
    assert _canonical_source_name_candidate({"name": node["name"]}, candidates) is None


def test_canonical_source_name_identity_rejects_generic_search_bar_name():
    node = {"name": "SearchBar", "_matching_unit": True}
    candidates = [
        ("VvCommunitySearchBar", "", "custom:vcl"),
        ("VvWaterSearch", "", "custom:vcl"),
    ]
    assert _canonical_source_name_candidate(node, candidates) is None


def test_component_match_parser_ignores_brackets_in_trailing_explanation():
    raw = '''```json
[
  {"node": 2, "component": ""},
  {"node": 6, "component": "VvCartCheckout"}
]
```
说明：数量步进器形如 [-] 1 [+]，不属于候选组件。'''
    assert _parse_component_matches(raw) == [
        {"node": 2, "component": ""},
        {"node": 6, "component": "VvCartCheckout"},
    ]


def test_component_match_parser_normalizes_string_node_index():
    raw = '[{"node": "6", "component": "VvCartCheckout"}] trailing [note]'
    assert _parse_component_matches(raw) == [
        {"node": 6, "component": "VvCartCheckout"},
    ]


def test_canonical_no_text_filters_multi_text_card_candidates():
    node = {"name": "swiper", "_matching_unit": True, "layers": []}
    candidates = [
        ("VvWaterSwiper", "", "custom:vcl"),
        ("VvCampusSwiperCard", "", "custom:vcl"),
        ("VvMediaBanner", "", "custom:vcl"),
        ("VvScanLineIndicator", "", "custom:vcl"),
    ]
    kept = _filter_canonical_candidate_contradictions(node, candidates)
    names = {candidate[0] for candidate in kept}
    assert "VvWaterSwiper" in names
    assert "VvScanLineIndicator" in names
    assert "VvCampusSwiperCard" not in names
    assert "VvMediaBanner" not in names


def test_canonical_multi_icon_group_rejects_single_icon_button_candidate():
    first = _node("i1", "facebook", semantic_role="icon")
    second = _node("i2", "google", semantic_role="icon")
    node = _node(
        "group", "social-buttons", layers=[first, second],
        semantic_label="[按钮组](横向排列)", semantic_role="button",
        semantic_layout="horizontal", _matching_unit=True,
    )
    candidates = [
        ("VvPieIconButton", "图标加文字的按钮", "custom:vcl"),
        ("VvPublicFilesPanel", "文件面板", "custom:vcl"),
    ]
    kept = _filter_canonical_candidate_contradictions(node, candidates)
    assert {candidate[0] for candidate in kept} == {"VvPublicFilesPanel"}


def test_search_rule_prefers_exact_default_then_icon_text_variant():
    community = _node(
        "community", "SearchBar", bbox=(0, 0, 300, 50),
        semantic_role="search", _matching_unit=True,
        layers=[_node("t1", "text", cls="text", text="搜索社区内容")],
    )
    product = _node(
        "product", "SearchBar", bbox=(0, 0, 300, 50),
        semantic_role="search", _matching_unit=True,
        layers=[_node("t2", "text", cls="text", text="Search products")],
    )
    candidates = [
        ("VvWaterSearch", "水搜索条，显示图标和搜索文字", "custom:vcl"),
        ("VvCommunitySearchBar", "社区搜索栏，点击搜索触发回调", "custom:vcl"),
        ("VvCommunityHotTitle", "社区热门标题栏，支持搜索入口", "custom:vcl"),
    ]
    exact = _high_confidence_component(
        community, candidates, candidates, {}, {}, query="搜索框",
        page_w=375, page_h=812,
    )
    translated = _high_confidence_component(
        product, candidates, candidates, {}, {}, query="搜索框",
        page_w=375, page_h=812,
    )
    assert exact[:2] == ("VvCommunitySearchBar", "unique_search_default_text")
    assert translated[:2] == ("VvWaterSearch", "search_icon_text_signature")


def test_strong_image_card_anchor_propagates_to_three_text_variants():
    anchor = {
        "name": "hero", "_instance_owner": True, "instance_kind": "article",
        "variant": "image_title_content_meta", "x": 10, "y": 100,
        "width": 400, "height": 220, "semantic_confidence": 0.84,
        "_rule_strong": {"VvNewsCard": "unique_default_text_bundle"},
    }
    targets = [
        {
            "name": f"row-{index}", "_instance_owner": True,
            "instance_kind": "article", "variant": "text_title_content",
            "x": 20, "y": y, "width": 340, "height": 80,
            "semantic_confidence": 0.82,
        }
        for index, y in enumerate((345, 455, 565), start=1)
    ]
    propagated = _propose_repeat_matches(
        [anchor, *targets], [(0, "VvNewsCard"), (1, "VvMasonryGrid")],
        {index: [] for index in range(4)}, {},
    )
    assert propagated == [
        (1, "VvNewsCard"), (2, "VvNewsCard"), (3, "VvNewsCard"),
    ]
    assert all(
        target["_rule_strong"]["VvNewsCard"] == "canonical_variant_family_anchor"
        for target in targets
    )


def test_text_card_anchor_does_not_trigger_cross_variant_family_propagation():
    anchor = {
        "_instance_owner": True, "instance_kind": "article",
        "variant": "text_title_content", "x": 10, "y": 100,
        "width": 360, "height": 200,
        "_rule_strong": {"VvPedometer": "unique_default_text_bundle"},
    }
    targets = [
        {"_instance_owner": True, "instance_kind": "article",
         "variant": "text_title", "x": 20, "y": 330 + index * 50,
         "width": 320, "height": 30}
        for index in range(3)
    ]
    assert _propose_repeat_matches(
        [anchor, *targets], [(0, "VvPedometer")],
        {index: [] for index in range(4)}, {},
    ) == []


def test_canonical_nested_conflict_keeps_stronger_outer_but_preserves_sibling():
    inner_evidence = _node("inner", "inner")
    outer = _node("outer", "outer", layers=[inner_evidence],
                  canonical_root_guid="outer", matching_unit_id="u_outer",
                  kg_component="VvCard", kg_lib="custom:vcl")
    inner = _node("inner", "inner", canonical_root_guid="inner",
                  matching_unit_id="u_inner", kg_component="VvCard", kg_lib="custom:vcl")
    sibling = _node("sibling", "sibling", bbox=(30, 0, 10, 10),
                    canonical_root_guid="sibling",
                    matching_unit_id="u_sibling", kg_component="VvCard", kg_lib="custom:vcl")
    records = [
        {"index": 0, "final_reason": "canonical_source_name_identity", "final_match": "VvCard"},
        {"index": 1, "final_reason": "family_rescue", "final_match": "VvCard"},
        {"index": 2, "final_reason": "llm_primary", "final_match": "VvCard"},
    ]
    removed = _resolve_canonical_nested_conflicts([outer, inner, sibling], records)
    assert removed == 1
    assert outer["kg_component"] == "VvCard"
    assert "kg_component" not in inner
    assert sibling["kg_component"] == "VvCard"
    assert records[1]["final_match"] == ""


def test_canonical_nested_conflict_prefers_repeated_children_over_wrapper():
    first_evidence = _node("first", "first", bbox=(0, 0, 30, 10))
    second_evidence = _node("second", "second", bbox=(50, 0, 30, 10))
    wrapper = _node(
        "wrapper", "PieChatBubbleInstances", layers=[first_evidence, second_evidence],
        bbox=(0, 0, 100, 30),
        canonical_root_guid="wrapper", matching_unit_id="u_wrapper",
        kg_component="VvPieChatBubble", kg_lib="custom:vcl",
    )
    first = _node(
        "first", "IncomingPieChatBubble", bbox=(0, 0, 30, 10),
        canonical_root_guid="first",
        matching_unit_id="u_first", repeat_group_id="bubble_group",
        kg_component="VvPieChatBubble", kg_lib="custom:vcl",
    )
    second = _node(
        "second", "OutgoingPieChatBubble", bbox=(50, 0, 30, 10),
        canonical_root_guid="second",
        matching_unit_id="u_second", repeat_group_id="bubble_group",
        kg_component="VvPieChatBubble", kg_lib="custom:vcl",
    )
    records = [
        {"index": 0, "final_reason": "canonical_source_name_identity", "final_match": "VvPieChatBubble"},
        {"index": 1, "final_reason": "canonical_source_name_identity", "final_match": "VvPieChatBubble"},
        {"index": 2, "final_reason": "canonical_source_name_identity", "final_match": "VvPieChatBubble"},
    ]
    removed = _resolve_canonical_nested_conflicts([wrapper, first, second], records)
    assert removed == 1
    assert "kg_component" not in wrapper
    assert first["kg_component"] == "VvPieChatBubble"
    assert second["kg_component"] == "VvPieChatBubble"
    assert records[0]["final_reason"] == "canonical_repeat_children:kept_group=bubble_group"


def test_canonical_bbox_containment_keeps_complete_strong_outer_unit():
    outer = _node(
        "outer", "full-panel", bbox=(0, 100, 360, 220),
        matching_unit_id="outer", kg_component="VvForm", kg_lib="custom:vcl",
    )
    inner = _node(
        "inner", "inner-panel", bbox=(20, 130, 320, 160),
        matching_unit_id="inner", kg_component="VvForm", kg_lib="custom:vcl",
    )
    records = [
        {"index": 0, "final_reason": "v2_deterministic_rescue", "final_match": "VvForm"},
        {"index": 1, "final_reason": "v2_deterministic_rescue", "final_match": "VvForm"},
    ]
    assert _resolve_canonical_nested_conflicts([outer, inner], records) == 1
    assert outer["kg_component"] == "VvForm"
    assert "kg_component" not in inner
    assert records[1]["final_reason"] == "canonical_bbox_containment"


def test_canonical_search_containment_keeps_precise_search_root():
    outer = _node(
        "outer", "header-owner", bbox=(0, 0, 375, 210),
        matching_unit_id="outer", kg_component="VvCommunitySearchBar",
        kg_lib="custom:vcl", instance_kind="article",
    )
    inner = _node(
        "inner", "search", bbox=(6, 150, 363, 42),
        matching_unit_id="inner", kg_component="VvCommunitySearchBar",
        kg_lib="custom:vcl", semantic_role="search",
    )
    records = [
        {"index": 0, "final_reason": "v2_deterministic_rescue",
         "final_match": "VvCommunitySearchBar"},
        {"index": 1, "final_reason": "v2_deterministic_rescue",
         "final_match": "VvCommunitySearchBar"},
    ]
    assert _resolve_canonical_nested_conflicts([outer, inner], records) == 1
    assert "kg_component" not in outer
    assert inner["kg_component"] == "VvCommunitySearchBar"


def test_canonical_watchlist_requires_bound_source_or_rule_evidence():
    node = {
        "_matching_unit": True,
        "_matching_unit_watchlist": ("VvMusicMiniPlayer",),
    }
    candidates = [("VvMusicMiniPlayer", "", "custom:vcl")]
    assert not _has_strong_component_evidence(
        node, "VvMusicMiniPlayer", candidates, {})
    node["_rule_strong"] = {
        "VvMusicMiniPlayer": "canonical_source_name_identity",
    }
    assert _has_strong_component_evidence(
        node, "VvMusicMiniPlayer", candidates, {})


def test_canonical_small_icon_group_with_only_shape_children_is_decorative():
    shape = _node("shape", "path", cls="shapePath")
    icon = _node("icon", "checkmark", bbox=(0, 0, 32, 32), layers=[shape],
                 semantic_label="[图标](对勾)", _matching_unit=True)
    assert _is_decorative_icon(icon)
    icon["layers"].append(_node("text", "label", cls="text", text="OK"))
    assert not _is_decorative_icon(icon)


def test_apply_unit_results_writes_only_canonical_original_root():
    child = _node("child", "child", kg_component="stale")
    root = _node("root", "root", layers=[child])
    page = _node("page", "page", layers=[root])
    unit_root = _node(
        "root", "root-copy", canonical_root_guid="root", matching_unit_id="u1",
        _matching_unit=True,
        kg_component="VvPanel", kg_lib="custom:vcl",
        slot_assignment={"component": "VvPanel"},
    )
    report = apply_matching_unit_results(page, {"layers": [unit_root]})
    assert report["annotated"] == 1
    assert report["applied"] == 1 and report["missing"] == []
    assert root["kg_component"] == "VvPanel"
    assert root["canonical_root_guid"] == "root"
    assert root["_generation_unit"] is True
    assert root["generation_unit_kind"] == "library_component"
    assert page["_generation_units_projected"] is True
    assert "kg_component" not in child
    assert root["layers"] == [child]


def test_apply_unit_results_never_falls_back_to_bbox_for_missing_root():
    page = _node("page", "page")
    unit = _node("missing", "copy", canonical_root_guid="missing",
                 _matching_unit=True, kg_component="VvPanel")
    report = apply_matching_unit_results(page, {"layers": [unit]})
    assert report["applied"] == 0
    assert report["missing"][0]["root_guid"] == "missing"


def test_apply_synthetic_unit_projects_only_its_instance_owner():
    left = _node("left", "left", bbox=(0, 10, 10, 10), semantic_label="[文本]")
    right = _node("right", "right", bbox=(80, 10, 10, 10), semantic_label="[文本]")
    page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[left, right])
    instances = {"instances": [{
        "instance_id": "cross", "kind": "article", "bbox": [0, 10, 90, 10],
        "primary_member_node_ids": ["left", "right"],
        "supporting_member_node_ids": [],
    }]}
    unit_tree, _stats = build_matching_unit_shadow_tree(page, instances, page)
    unit = next(node for node in unit_tree["layers"]
                if node.get("synthetic_instance_id") == "cross")
    unit["kg_component"] = "VvPanel"
    unit["kg_lib"] = "custom:vcl"

    report = apply_matching_unit_results(page, unit_tree, instances)
    owner = next(node for node in page["layers"] if node.get("_instance_owner"))
    assert report["applied"] == 1 and report["missing"] == []
    assert owner["instance_id"] == "cross"
    assert owner["kg_component"] == "VvPanel"
    assert owner["generation_unit_kind"] == "library_component"
    assert {child["_source"]["guid"] for child in owner["layers"]} == {
        "left", "right",
    }


def test_apply_unit_results_marks_unmatched_unit_as_custom_generation_block():
    root = _node("root", "custom-card")
    page = _node("page", "page", layers=[root])
    unit = _node(
        "root", "custom-card-copy", _matching_unit=True,
        canonical_root_guid="root", matching_unit_id="unit_custom",
    )
    report = apply_matching_unit_results(page, {"layers": [unit]})
    assert report["annotated"] == 1
    assert report["applied"] == 0
    assert root["_generation_unit"] is True
    assert root["generation_unit_id"] == "unit_custom"
    assert root["generation_unit_kind"] == "custom_block"
    assert "kg_component" not in root


def test_unit_input_is_projection_independent_when_semantics_share_guids():
    text = _node("text", "text", cls="text", text="Hello", semantic_label="[文本]")
    component = _node("root", "card", layers=[text], semantic_label="[卡片]")
    ui_page = _node("page", "page", bbox=(0, 0, 100, 100), layers=[component])
    projected_text = _node("text", "text", cls="text", text="Hello", semantic_label="[文本]")
    projected_root = _node("root", "card", layers=[], semantic_label="[卡片]")
    owner = _node(None, "实例_i1", layers=[projected_text], _instance_owner=True,
                  instance_id="i1", semantic_label="[实例]")
    projected = _node("page", "page", bbox=(0, 0, 100, 100),
                      layers=[projected_root, owner], semantic_label="[页面]")
    instances = {"instances": [{
        "instance_id": "i1", "primary_member_node_ids": ["root"],
        "supporting_member_node_ids": [],
    }]}
    unprojected = reconstruct_unprojected_tagged_tree(ui_page, projected)
    on_tree, _ = build_matching_unit_shadow_tree(ui_page, instances, projected)
    off_tree, _ = build_matching_unit_shadow_tree(ui_page, instances, unprojected)
    assert on_tree == off_tree
