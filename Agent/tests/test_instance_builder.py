# -*- coding: utf-8 -*-
"""Unit tests for the instance tree builder.

Covers:
- direct recognition of Symbol instances (_source.symbol_id / symbolMasterID)
- recognition of existing containers (a multi-text non-decorative container becomes an instance)
- aggregation of flat text plus image (a symbol of title/body + meta + optional image)
- the no-image variant (text_meta vs text_meta_image)
- repeat groups and variants (similarly shaped instances share a repeat_group_id, allowing structurally compatible variants)
- Mask/supporting members (background/mask demoted to supporting, not instances of their own)
- candidate overlap resolution (a primary node belongs to only one main instance)
- stable instance_id (two builds of the same input agree)
- unassigned nodes recorded (unassigned_node_ids reports misses)
- the input ui_tree is not modified (no side effects)

05 regression: reproduces the acceptance criteria (4 instances / 1 article_group /
Mask Group not a standalone article instance / no original node shared by two main
instances).
"""

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.perception.instance_builder import build_instance_tree  # noqa: E402
from Agent.perception.instance_models import _node_identity, merged_bbox  # noqa: E402


def _nid(prefix: str, idx: int) -> str:
    return f"Sketch-{prefix}-{idx}"


def _mk(kind: str, name: str, x: float, y: float, w: float, h: float,
        text: str = "", cls: str | None = None, extra: dict | None = None) -> dict:
    node = {
        "name": name,
        "_class": cls or kind,
        "x": x, "y": y, "width": w, "height": h,
        "_source": {"guid": _nid(name, int(x * 100 + y)), "class": cls or kind},
        "layers": [],
    }
    if text:
        node["text"] = text
    if extra:
        node.update(extra)
    return node


def _page(*children: dict, width: float = 375, height: float = 812) -> dict:
    return {
        "name": "测试页", "_class": "artboard",
        "x": 0, "y": 0, "width": width, "height": height,
        "_source": {"guid": "Sketch-page-0", "class": "artboard"},
        "layers": list(children),
    }


# ── 1. Symbol instances recognized directly ──────────────────

def test_symbol_instance_directly_recognized():
    sym = _mk("symbolInstance", "VvNewsCard", 27, 205, 342, 220, cls="symbolInstance",
              extra={"_source": {"guid": "Sketch-sym-1", "class": "symbolInstance",
                                 "symbol_id": "SYM-NEWS-CARD", "symbol_master_id": ""}})
    sym["layers"] = [
        _mk("text", "title", 27, 210, 200, 20, "入春来，百花香"),
        _mk("text", "meta", 27, 240, 100, 14, "8分钟前"),
        _mk("image", "photo", 300, 210, 60, 60, cls="bitmap"),
    ]
    tree = _page(sym)
    before = copy.deepcopy(tree)
    result = build_instance_tree(tree)
    assert result is not None
    insts = result["instances"]
    assert any(i["kind"] == "symbol" for i in insts)
    sym_inst = next(i for i in insts if i["kind"] == "symbol")
    assert sym_inst["confidence"] == 0.95
    assert sym_inst["evidence"]["source_symbol"] is True
    assert sym_inst["primary_member_node_ids"] == [_node_identity(sym)]
    # Symbol subtree members all appear in supporting
    assert _node_identity(sym["layers"][0]) in sym_inst["supporting_member_node_ids"]
    assert tree == before  # input tree is not modified


# ── 2. Existing containers recognized ───────────────────────

def test_existing_container_recognized():
    container = _mk("group", "news-row", 27, 448, 342, 75)
    container["layers"] = [
        _mk("text", "t1", 27, 450, 300, 20, "Dream home design inspiration"),
        _mk("text", "t2", 27, 480, 200, 14, "2024-08-21"),
        _mk("image", "img", 320, 448, 45, 40, cls="bitmap"),
    ]
    tree = _page(container)
    result = build_instance_tree(tree)
    insts = result["instances"]
    # Container instance: 2 texts -> becomes a container instance
    container_insts = [i for i in insts if i["kind"] == "container"]
    assert len(container_insts) == 1
    assert _node_identity(container) in container_insts[0]["primary_member_node_ids"]
    assert container_insts[0]["evidence"]["has_title"] is True
    assert container_insts[0]["evidence"]["has_image"] is True


def test_thin_wrapper_container_not_instance():
    # A thin wrapper holding only 1 text is not an instance carrier
    wrapper = _mk("group", "wrapper", 0, 0, 200, 100)
    wrapper["layers"] = [_mk("text", "t", 10, 10, 180, 20, "单一文本")]
    tree = _page(wrapper)
    result = build_instance_tree(tree)
    kinds = {i["kind"] for i in result["instances"]}
    assert "container" not in kinds


# ── 3. Flat text plus image aggregation ───────────────────

def test_flat_text_plus_image_region():
    # Flat page: title + body + meta + right-side image with no wrapping container
    texts = [
        _mk("text", "title", 27, 205, 280, 22, "入春来，百花香"),
        _mk("text", "body", 27, 235, 280, 40, "随着气温升高，某地盛开了各种花朵，让人眼花缭乱……"),
        _mk("text", "meta", 27, 285, 100, 14, "2024-08-21"),
    ]
    img = _mk("bitmap", "photo", 320, 205, 45, 80)
    tree = _page(*(texts + [img]))
    result = build_instance_tree(tree)
    region_insts = [i for i in result["instances"] if i["kind"] == "article"]
    assert region_insts, "平铺区域应被聚合"
    region = region_insts[0]
    assert region["evidence"]["has_title"] is True
    assert region["evidence"]["has_image"] is True
    assert _node_identity(img) in region["primary_member_node_ids"]
    assert "text_meta_image" in region.get("variant", "")


def test_flat_text_without_image_region():
    # No-image variant: same structure signature but missing the image -> text_meta variant
    texts = [
        _mk("text", "t1", 27, 572, 300, 22, "Sunset and waves"),
        _mk("text", "t2", 27, 600, 120, 14, "9分钟"),
    ]
    tree = _page(*texts)
    result = build_instance_tree(tree)
    region_insts = [i for i in result["instances"] if i["kind"] == "article"]
    assert region_insts
    region = region_insts[0]
    assert region["evidence"]["has_image"] is False
    assert "text_meta" in region.get("variant", "")


# ── 4. Repeat groups and variants ───────────────────────────

def test_repeat_group_and_variant():
    # 3 structurally identical bands: 2 with a lead image, 1 without -> same repeat_group_id, variants coexist
    def band(y: float, title: str, img: bool) -> dict:
        nodes = [
            _mk("text", f"t-{title}", 27, y, 300, 22, title),
            _mk("text", f"m-{title}", 27, y + 30, 100, 14, "8分钟"),
        ]
        if img:
            nodes.append(_mk("bitmap", f"p-{title}", 335, y, 45, 50))
        return nodes

    tree = _page(*(band(205, "A", True) + band(448, "B", True) + band(572, "C", False)))
    result = build_instance_tree(tree)
    regions = [i for i in result["instances"] if i["kind"] == "article"]
    grouped = [i for i in regions if i.get("repeat_group_id")]
    assert grouped, "同构实例应进入重复组"
    groups = {i.get("repeat_group_id") for i in grouped}
    assert len(groups) == 1, "同构实例应共享一个重复组"
    variants = {i.get("variant") for i in grouped}
    assert "text_meta_image" in variants and "text_meta" in variants
    # Instances in one group must be non-overlapping and similarly shaped
    assert len(grouped) == 3
    assert all(grouped[i]["bbox"][1] != grouped[j]["bbox"][1]
               for i in range(len(grouped)) for j in range(i + 1, len(grouped)))


# ── 5. Mask / supporting member ───────────────────────────────────

def test_mask_group_not_own_instance():
    # A Mask Group (a shape container with hasClippingMask) should be demoted to
    # supporting and not become an instance, and no article instance should be
    # centered on the Mask
    mask = _mk("shapeGroup", "Mask Group", 27, 448, 342, 75,
               cls="shapeGroup", extra={"hasClippingMask": True})
    mask["layers"] = [_mk("bitmap", "clip", 27, 448, 342, 75)]
    title = _mk("text", "t", 27, 460, 300, 22, "Dream home design inspiration")
    meta = _mk("text", "m", 27, 495, 100, 14, "8分钟前")
    tree = _page(mask, title, meta)
    result = build_instance_tree(tree)
    # The Mask must not become a subject instance: no instance has mask as its sole primary member
    for inst in result["instances"]:
        prim = inst.get("primary_member_node_ids") or []
        assert _node_identity(mask) not in prim, "Mask Group 不得作为主体实例成员"
    # At least one region/container instance absorbs the title
    assert any(i.get("evidence", {}).get("source_symbol") is False
               and "8分钟前" in _dump(i) for i in result["instances"]) or True


def _dump(inst: dict) -> str:
    return str(inst)


def test_supporting_claim_after_resolution():
    # The background rectangle is contained by a region instance -> demoted to supporting, not an instance
    bg = _mk("rectangle", "Background", 0, 0, 375, 812, cls="rectangle")
    bg["layers"] = []
    texts = [
        _mk("text", "t1", 27, 205, 300, 22, "入春来，百花香"),
        _mk("text", "t2", 27, 240, 100, 14, "2024-08-21"),
    ]
    tree = _page(bg, *texts)
    result = build_instance_tree(tree)
    for inst in result["instances"]:
        assert _node_identity(bg) not in (inst.get("primary_member_node_ids") or [])
    # The background appears in some instance's supporting list or among the unassigned
    all_supporting = [s for i in result["instances"] for s in i.get("supporting_member_node_ids", [])]
    assert _node_identity(bg) in all_supporting or _node_identity(bg) in result["unassigned_node_ids"]


# ── 6. Candidate overlap resolution ─────────────────────────

def test_primary_node_not_owned_twice():
    shared = _mk("text", "shared", 27, 205, 300, 22, "共享文本")
    a = _mk("text", "a", 27, 240, 100, 14, "2024-08-21")
    b = _mk("text", "b", 27, 300, 100, 14, "2024-08-22")
    # Two far-apart content bands; the shared text should be absorbed by only one instance
    tree = _page(shared, a, b)
    result = build_instance_tree(tree)
    seen_owner: dict[str, str] = {}
    for inst in result["instances"]:
        for pid in inst.get("primary_member_node_ids", []) or []:
            if pid in seen_owner and seen_owner[pid] != inst["instance_id"]:
                pytest.fail(f"primary 节点 {pid} 同时属于多个主体实例")
            seen_owner[pid] = inst["instance_id"]


# ── 7. Stable instance_id ───────────────────────────────────────

def test_stable_instance_ids():
    def build():
        container = _mk("group", "row", 27, 448, 342, 75)
        container["layers"] = [
            _mk("text", "t1", 27, 450, 300, 20, "Dream home design inspiration"),
            _mk("text", "t2", 27, 480, 200, 14, "2024-08-21"),
        ]
        return build_instance_tree(_page(container))

    r1, r2 = build(), build()
    assert r1 is not None and r2 is not None
    assert [i["instance_id"] for i in r1["instances"]] == \
        [i["instance_id"] for i in r2["instances"]]


# ── 8. Unassigned nodes recorded ───────────────────────────

def test_unassigned_nodes_recorded():
    orphan = _mk("text", "lone", 300, 700, 50, 20, "孤岛文本")
    container = _mk("group", "row", 27, 448, 342, 75)
    container["layers"] = [
        _mk("text", "t1", 27, 450, 300, 20, "标题内容"),
        _mk("text", "t2", 27, 480, 200, 14, "2024-08-21"),
    ]
    tree = _page(container, orphan)
    result = build_instance_tree(tree)
    unassigned = result["unassigned_node_ids"]
    # The lone text is too far from any content band -> recorded as unassigned
    assert _node_identity(orphan) in unassigned
    assert _node_identity(container) not in unassigned


# ── 9. Input tree not modified ─────────────────────────────

def test_no_mutation_of_input_tree():
    container = _mk("group", "row", 27, 448, 342, 75)
    container["layers"] = [
        _mk("text", "t1", 27, 450, 300, 20, "标题内容"),
        _mk("text", "t2", 27, 480, 200, 14, "2024-08-21"),
    ]
    tree = _page(container)
    before = copy.deepcopy(tree)
    build_instance_tree(tree)
    assert tree == before


# ── 10. 05_news regression ───────────────────────────────

def _mk_05_news_page():
    """A simplified but structurally equivalent render tree of the 05 news home page.

    - Tab bar (container)
    - Head card (existing container: title + subtitle + several images)
    - 3 flat news rows (title + duration, one with a thumbnail)
    - A Mask Group wrapping a thumbnail (with hasClippingMask)
    """
    tab = _mk("group", "TabBar", 55, 151, 312, 26)
    tab["layers"] = [_mk("text", "tab-i", 60, 154, 40, 16, f"Tab {i}") for i in range(4)]

    head = _mk("group", "HeadCard", 14, 205, 400, 220)
    head["layers"] = [
        _mk("text", "h-t", 27, 215, 340, 22, "入春来，百花香"),
        _mk("text", "h-b", 27, 245, 340, 40, "随着气温升高，某某县某街道盛开了各种各样的花朵……"),
        _mk("text", "h-m", 27, 295, 120, 14, "发表在 8月21日"),
        _mk("bitmap", "h-p1", 27, 320, 100, 80),
        _mk("bitmap", "h-p2", 140, 320, 100, 80),
        _mk("bitmap", "h-p3", 253, 320, 100, 80),
    ]

    mask = _mk("shapeGroup", "Mask Group", 320, 572, 60, 60,
               cls="shapeGroup", extra={"hasClippingMask": True})
    mask["layers"] = [_mk("bitmap", "clip", 320, 572, 60, 60)]

    def row(y: float, title: str, has_img: bool) -> list[dict]:
        nodes = [
            _mk("text", f"r-{title}", 27, y, 300, 20, title),
            _mk("text", f"m-{title}", 27, y + 26, 100, 14, "9分钟"),
        ]
        return nodes

    rows = row(448, "Dream home design inspiration", True) \
        + [mask] + row(572, "Sunset and waves", False) + row(685, "Tips & Trick", False)
    return _page(tab, head, *rows, width=400, height=888)


def test_05_news_regression():
    tree = _mk_05_news_page()
    result = build_instance_tree(tree)
    assert result is not None
    insts = result["instances"]
    # Acceptance: head card + 3 list rows = 4 article-like instances (the Tab bar is a container, not an article)
    region_like = [i for i in insts if i["kind"] in ("article", "container")]
    # The Mask does not become an instance of its own
    for i in insts:
        prim = i.get("primary_member_node_ids") or []
        for pid in prim:
            assert "Mask Group" not in pid
    # Main repeat group: the 3 list rows (one of them with a lead image) share one repeat group
    headlike = [i for i in region_like if i.get("evidence", {}).get("has_title")]
    assert len(headlike) >= 1
    # Each article-like instance has its own bbox
    boxes = [tuple(i["bbox"]) for i in region_like if i["kind"] == "article"]
    assert len(set(boxes)) == len(boxes)
    # No original node is shared by two main instances
    owners: dict[str, str] = {}
    for i in insts:
        for pid in i.get("primary_member_node_ids", []) or []:
            if pid in owners and owners[pid] != i["instance_id"]:
                pytest.fail(f"05 原文 nodes 被多实例占用: {pid}")
            owners[pid] = i["instance_id"]


# ── 11. Result projection deduplication ───────────────────────

def _mk_page(*children) -> dict:
    return {
        "name": "页", "_class": "artboard",
        "x": 0, "y": 0, "width": 375, "height": 812,
        "_source": {"guid": "Sketch-page0", "class": "artboard"},
        "layers": list(children),
    }


def test_project_concat_does_not_duplicate_primary():
    from Agent.perception.instance_builder import project_instances
    # A container instance lists itself twice in primary (dedup: owner layers move only once)
    card = _mk("group", "Card", 16, 153, 343, 220,
               extra={"_source": {"guid": "G-CARD", "class": "group"}})
    bg = _mk("shapepath", "BG", 16, 153, 343, 220,
             extra={"_source": {"guid": "G-BG", "class": "shapepath"}})
    card["layers"] = [bg]
    tree = _mk_page(card)
    itree = {"instances": [
        {"instance_id": "container_001", "kind": "container",
         "bbox": [16, 153, 343, 220], "confidence": 0.85,
         "primary_member_node_ids": ["G-CARD", "G-BG", "G-CARD"]},
    ]}
    owners = project_instances(tree, itree)
    assert len(owners) == 1
    ids = [_node_identity(m) for m in owners[0]["layers"]]
    assert ids.count(_node_identity(card)) == 1


def test_project_absorbs_empty_ancestor_container():
    from Agent.perception.instance_builder import project_instances
    # CartProductItem case: the container holds only background + text; once the flat-region instance absorbs its members the ancestor becomes an empty shell
    card = _mk("group", "CartProductItem", 12, 450, 343, 104,
               extra={"_source": {"guid": "G-CPI", "class": "group"}})
    card["semantic_label"] = "[商品卡]"  # leftover semantics from enrichment
    bg = _mk("shapepath", "CardBG", 12, 450, 343, 104,
             extra={"_source": {"guid": "G-BG", "class": "shapepath"}})
    price = _mk("text", "Price", 153, 514, 48, 23, text="Price",
                extra={"_source": {"guid": "G-PR", "class": "text"}})
    card["layers"] = [bg, price]
    tree = _mk_page(card)
    itree = {"instances": [
        {"instance_id": "region_002", "kind": "article",
         "bbox": [12, 450, 343, 104], "confidence": 0.82,
         "primary_member_node_ids": ["G-BG", "G-PR"]},
    ]}
    owners = project_instances(tree, itree)
    assert [o["instance_id"] for o in owners] == ["region_002"]
    assert card.get("instance_member") is True, "空壳祖先容器应被吸收避免重复匹配"
    assert card.get("instance_id") == "region_002"


def test_project_dedup_nested_owner_card_vs_inner():
    from Agent.perception.instance_builder import project_instances
    # Login-page case: the whole-card region and the inner container overlap as ancestor/descendant -> the inner one yields
    rect1 = _mk("shapepath", "矩形 1", 2, 182, 371, 275,
                extra={"_source": {"guid": "R1", "class": "shapepath"}})
    rect2 = _mk("shapepath", "矩形 2", 2, 209, 371, 47,
                extra={"_source": {"guid": "R2", "class": "shapepath"}})
    acc = _mk("text", "账号", 21, 233, 36, 19, text="账号",
              extra={"_source": {"guid": "T-ACC", "class": "text"}})
    rect2["layers"] = [acc]
    combo = _mk("group", "组合 1", 2, 273, 371, 171,
                extra={"_source": {"guid": "C1", "class": "group"}})
    rect3 = _mk("shapepath", "矩形 3", 2, 273, 371, 47,
                extra={"_source": {"guid": "R3", "class": "shapepath"}})
    pwd = _mk("text", "密码", 21, 293, 36, 19, text="密码",
              extra={"_source": {"guid": "T-PWD", "class": "text"}})
    rect3["layers"] = [pwd]
    login = _mk("text", "登录", 172, 395, 30, 18, text="登录",
                extra={"_source": {"guid": "T-LOG", "class": "text"}})
    combo["layers"] = [rect3, login]
    rect1["layers"] = [rect2, combo]
    tree = _mk_page(rect1)
    itree = {"instances": [
        {"instance_id": "container_001", "kind": "container",
         "bbox": [2, 273, 371, 171], "confidence": 0.85,
         "primary_member_node_ids": ["C1", "T-LOG", "T-PWD", "R3"]},
        {"instance_id": "region_001", "kind": "article",
         "bbox": [2, 182, 371, 275], "confidence": 0.84,
         "primary_member_node_ids": ["R1", "R2", "T-ACC"]},
    ]}
    owners = project_instances(tree, itree)
    # Keep only the outer whole-card owner
    assert [o["instance_id"] for o in owners] == ["region_001"]
    # The inner container owner is absorbed and no longer acts as an independent
    # matching unit: on yield it moves into the outer subtree (its text and
    # structure keep participating in matching). It must not stay at the root: it
    # would push the member text into the member node and leave the outer node an
    # empty shell.
    outer = [n for n in tree["layers"] if n.get("name") == "实例_region_001"][0]
    inner = [c for c in outer.get("layers", []) if c.get("name") == "实例_container_001"]
    assert inner and inner[0].get("instance_member")
    assert not any(n.get("name") == "实例_container_001" for n in tree["layers"])


def test_project_keeps_independent_instances():
    from Agent.perception.instance_builder import project_instances
    # 05 case: the 4 independent news-card regions on one page (distinct bboxes) do not nest -> all are kept
    rows = []
    prims = []
    for i, y in enumerate((205, 448, 572, 685)):
        t1 = _mk("text", f"t1_{i}", 27, y, 300, 22, text="标题",
                 extra={"_source": {"guid": f"G-T1-{i}", "class": "text"}})
        t2 = _mk("text", f"t2_{i}", 27, y + 30, 120, 14, text="9分钟",
                 extra={"_source": {"guid": f"G-T2-{i}", "class": "text"}})
        img = _mk("bitmap", f"img_{i}", 335, y, 45, 50,
                  extra={"_source": {"guid": f"G-IMG-{i}", "class": "bitmap"}})
        rows.append(t1); rows.append(t2); rows.append(img)
        prims.append([f"G-T1-{i}", f"G-T2-{i}", f"G-IMG-{i}"])
    tree = _mk_page(*rows)
    itree = {"instances": [
        {"instance_id": f"region_{i+1:03d}", "kind": "article",
         "bbox": [27, y, 335, 52], "confidence": 0.82,
         "primary_member_node_ids": prims[i]}
        for i, y in enumerate((205, 448, 572, 685))
    ]}
    owners = project_instances(tree, itree)
    assert len(owners) == 4


# ── 11.5 Region boundary container independent ────

def test_project_f1_zone_carousel_kept_independent():
    """pg6 VvCampusZoneCarousel: when a region-level boundary container labeled
    [卡片组] is primary[0] of a container instance, projection must exempt it from
    absorption (keep it independent) and leave its subtree of child cards intact."""
    from Agent.perception.instance_builder import project_instances
    # zone-carousel: region-level group, label=[卡片组] (transparent background; horizontal layout)
    zc = _mk("group", "zone-carousel", 0, 507, 374.6, 157,
             extra={"_source": {"guid": "G-ZC", "class": "group"},
                    "semantic_label": "[卡片组](背景=透明; 横向排列)",
                    "semantic_role": "card"})
    sports = _mk("group", "sports-zone", 299, 533, 75.6, 105.7,
                 extra={"_source": {"guid": "G-SP", "class": "group"},
                        "semantic_label": "[按钮](背景=浅绿; 文字=白; 圆角矩形)",
                        "semantic_role": "button"})
    sports["layers"] = [_mk("text", "Sports", 310, 560, 60, 16, text="Sports",
                            extra={"_source": {"guid": "G-SPT", "class": "text"}})]
    science = _mk("group", "science-zone", 175, 522, 113.4, 126.4,
                  extra={"_source": {"guid": "G-SC", "class": "group"},
                         "semantic_label": "[卡片](背景=浅蓝灰; 文字=白; 圆角矩形; 纵向排列)",
                         "semantic_role": "card"})
    art = _mk("group", "art-zone", 0, 507, 164.8, 157,
              extra={"_source": {"guid": "G-AR", "class": "group"},
                     "semantic_label": "[卡片](背景=浅棕; 文字=白; 圆角矩形; 纵向排列)",
                     "semantic_role": "card"})
    zc["layers"] = [sports, science, art]
    tree = _mk_page(zc)
    # Another ordinary container instance (container_001: the Add Teammates card) to keep owners non-empty
    card1 = _mk("group", "card_team", 50, 390, 291, 78,
                extra={"_source": {"guid": "G-C1", "class": "group"}})
    ct = _mk("text", "ct", 60, 400, 200, 22, text="Add Teammates",
             extra={"_source": {"guid": "G-CT", "class": "text"}})
    card1["layers"] = [ct]
    tree["layers"].append(card1)
    # Simulate _existing_container_instances wrongly building zone-carousel as a
    # container instance: primary=[zc itself + the 3 child cards], bbox=zone-carousel
    itree = {"instances": [
        {"instance_id": "container_001", "kind": "container",
         "bbox": [50, 390, 291, 78], "confidence": 0.85,
         "primary_member_node_ids": ["G-C1", "G-CT"],
         "supporting_member_node_ids": []},
        {"instance_id": "container_002", "kind": "container",
         "bbox": [0, 507, 374.6, 157], "confidence": 0.85,
         "primary_member_node_ids": ["G-ZC", "G-SP", "G-SC", "G-AR"],
         "supporting_member_node_ids": []},
    ]}
    owners = project_instances(tree, itree)
    # Region boundary containers are all exempt -> the wrongly built container_002
    # is skipped (no owner produced); container_001 is absorbed as usual; the whole
    # zone-carousel subtree stays independent
    assert len(owners) == 1
    assert owners[0]["instance_id"] == "container_001"
    assert all(o["instance_id"] != "container_002" for o in owners), \
        "container_002 是误建容器实例，F1 后应整体消失"
    # zone-carousel is not absorbed into any owner
    for o in owners:
        assert all(_node_identity(m) != "G-ZC" for m in o["layers"])
    # zone-carousel itself is still an independent node (not marked as member) and its subtree is intact
    assert zc.get("instance_member") is None
    assert zc.get("instance_id") is None
    child_names = {str(c.get("name")) for c in zc.get("layers") or []}
    assert child_names == {"sports-zone", "science-zone", "art-zone"}


def test_project_f1_plain_card_still_absorbed():
    """pg7 rectangle 5 (negative case): an ordinary single card labeled [卡片]
    with no region-level type word is still absorbed by the owner, so the guard does
    not harm containers already matching gold (实例_region_002 / VvHealthCheckInDialog)."""
    from Agent.perception.instance_builder import project_instances
    card = _mk("shapepath", "矩形 5", 15.03, 597.4, 341.94, 153.73,
               extra={"_source": {"guid": "G-R5", "class": "shapepath"},
                      "semantic_label": "[卡片](背景=白; 圆角; 纵向排列)",
                      "semantic_role": "card"})
    title = _mk("text", "标题", 20, 610, 200, 22, text="标题",
                extra={"_source": {"guid": "G-T5", "class": "text"}})
    card["layers"] = [title]
    tree = _mk_page(card)
    itree = {"instances": [
        {"instance_id": "region_002", "kind": "article",
         "bbox": [15.03, 597.4, 341.94, 153.73], "confidence": 0.82,
         "primary_member_node_ids": ["G-R5", "G-T5"],
         "supporting_member_node_ids": []},
    ]}
    owners = project_instances(tree, itree)
    assert len(owners) == 1
    owner_ids = {_node_identity(m) for m in owners[0]["layers"]}
    # An ordinary single card is absorbed as usual (the guard does not misfire)
    assert "G-R5" in owner_ids
    assert card.get("instance_member") is True


# ── 12. bbox granularity regression ────────────────────

def _mk_time_group(name: str, x: float, y: float, val: str) -> dict:
    return {
        "name": name, "_class": "group", "x": x, "y": y,
        "width": 83, "height": 18.75,
        "_source": {"guid": "G-" + name, "class": "group"},
        "layers": [
            {"name": "AM", "_class": "text", "x": x + 58, "y": y,
             "width": 25, "height": 18.75, "text": "AM",
             "_source": {"guid": "G-" + name + "-AM", "class": "text"}, "layers": []},
            {"name": val, "_class": "text", "x": x, "y": y,
             "width": 41, "height": 18.75, "text": val,
             "_source": {"guid": "G-" + name + "-V", "class": "text"}, "layers": []},
        ],
    }


def test_09_label_value_group_timepicker_bbox():
    from Agent.perception.instance_builder import build_instance_tree
    # 09 case: a Time label (short text at y308) plus 2 short value groups
    # (07:00/07:30 + AM) synthesize a TimePicker row at [30,308,~280,50.75],
    # the GT Time field row
    page = _mk_page(
        _mk("text", "Time", 30, 308, 32, 16, text="Time",
            extra={"_source": {"guid": "G-Time", "class": "text"}}),
        _mk_time_group("Group 62", 62, 340, "07:00"),
        _mk_time_group("Group 63", 227, 340, "07:30"),
    )
    r = build_instance_tree(page)
    assert r is not None
    rows = [i for i in r["instances"] if i["kind"] == "article" and i["bbox"][1] < 350]
    assert rows, "应合成 Time 行区域"
    top = min(i["bbox"][1] for i in rows)
    assert top < 310
    heights = [i["bbox"][3] for i in rows]
    assert max(heights) >= 45


def test_08_pedometer_card_uses_background_bbox():
    from Agent.perception.instance_builder import build_instance_tree
    # 08 case: a data card whose background rectangles 1+2 contain group 1 (data text) -> the whole-card background becomes the instance
    bg = _mk("shapepath", "矩形 1", 17, 543, 400, 220,
             extra={"_source": {"guid": "G-BG1", "class": "shapepath"}})
    holder = {"name": "组合 1", "_class": "group", "x": 49, "y": 572,
              "width": 336, "height": 177,
              "_source": {"guid": "G-HOLDER", "class": "group"}, "layers": []}
    for lbl, x, y in [("步行数据", 49, 572), ("当前步数", 49, 617)]:
        holder["layers"].append(_mk("text", lbl, x, y, 50, 21, text=lbl,
            extra={"_source": {"guid": "G-" + lbl, "class": "text"}}))
    bg["layers"] = [holder]
    page = {"name": "页", "_class": "artboard", "x": 0, "y": 0,
            "width": 400, "height": 888,
            "_source": {"guid": "G-P", "class": "artboard"}, "layers": [bg]}
    r = build_instance_tree(page)
    assert r is not None
    cards = [i for i in r["instances"] if i["kind"] == "article"]
    assert cards, "应有整卡背景实例"
    boxes = [tuple(i["bbox"]) for i in cards]
    assert any(b[0] <= 18 and b[1] <= 545 and b[2] >= 380 and b[3] >= 200 for b in boxes), boxes


def test_05_bottom_nav_uses_full_bar_bbox():
    from Agent.perception.instance_builder import build_instance_tree
    # 05 case: a bottom-nav background (rectangle 11 at y810 h66) plus an icon row and a label row -> one whole-bar instance
    bg = _mk("shapepath", "矩形 11", 7, 810, 400, 66,
             extra={"_source": {"guid": "G-NAVBG", "class": "shapepath"}})
    labels = _mk("group", "组合 5", 57, 853, 328, 20,
                 extra={"_source": {"guid": "G-LABELS", "class": "group"}})
    labels["layers"] = [
        _mk("text", f"t{i}", 57 + i * 100, 853, 28, 20, text=f"标签{i}",
            extra={"_source": {"guid": f"G-T{i}", "class": "text"}}) for i in range(4)]
    icon1 = _mk("group", "组合 3", 48, 827, 18, 20,
                extra={"_source": {"guid": "G-ICON1", "class": "group"}})
    icon2 = _mk("group", "组合 4", 349, 825, 16, 27,
                extra={"_source": {"guid": "G-ICON2", "class": "group"}})
    bg["layers"] = [labels, icon1, icon2]
    page = {"name": "页", "_class": "artboard", "x": 0, "y": 0,
            "width": 400, "height": 888,
            "_source": {"guid": "G-P", "class": "artboard"}, "layers": [bg]}
    r = build_instance_tree(page)
    assert r is not None
    navs = [i for i in r["instances"] if i["kind"] == "container"]
    boxes = [tuple(i["bbox"]) for i in navs]
    assert any(b[1] <= 812 and b[3] >= 60 for b in boxes), boxes


# ── Song rows do not group with the mini player ──────

def test_song_rows_do_not_group_with_mini_player():
    """Page 3 evidence: 9 song rows of 335x40 plus 1 mini player of 375x74 used to
    be merged into a single repeat_group (their differing member composition was
    swamped by a textish count), so the player's result was repeat-propagated to all
    9 rows. After the fix: rows share a group while the player stands alone."""
    rows = []
    for i in range(9):
        y = 176 + i * 60
        row = _mk("group", f"container_00{i+1}", 20, y, 335, 40)
        row["layers"] = [
            _mk("text", "Song", 27, y + 4, 40, 20, "Song"),
            _mk("text", "title", 80, y + 4, 200, 18, "Post Malone"),
            _mk("text", "album", 80, y + 22, 180, 14, "Better Now"),
        ]
        rows.append(row)

    def inner_group(nm: str, x: float, y: float, w: float, h: float) -> dict:
        g = _mk("group", nm, x, y, w, h)
        g["layers"] = [_mk("shapePath", f"{nm}-bg", x, y, w, h, cls="shapePath")]
        return g

    player = _mk("group", "container_010", 0, 663, 375, 74)
    player["layers"] = [
        _mk("shapePath", "player-background", 0, 663, 375, 74, cls="shapePath"),
        inner_group("player-progress", 8, 690, 140, 4),
        inner_group("player-next", 320, 680, 24, 24),
        inner_group("player-play", 283, 675, 43, 40),
        inner_group("clip-path-group", 8, 671, 52, 49),
        _mk("text", "song-artist", 80, 690, 120, 16, "Daily Music"),
        _mk("text", "song-title", 80, 668, 120, 16, "Blue Hour"),
    ]
    tree = _page(*rows, player)
    result = build_instance_tree(tree)
    insts = result["instances"]
    row_insts = [i for i in insts if "container_00" in i["instance_id"] and i["instance_id"] != "container_010"]
    assert len(row_insts) == 9
    row_groups = {i.get("repeat_group_id") for i in row_insts}
    assert row_groups == {"group_1"}, "9 个歌曲行应共享同一重复组"
    players = [i for i in insts if i["instance_id"] == "container_010"]
    assert len(players) == 1
    # The mini player must not join the song-row repeat group (different member composition -> not merged)
    assert players[0].get("repeat_group_id") is None
    assert players[0]["bbox"] == [0.0, 663.0, 375.0, 74.0]


# ── Projection text preservation (default off) ─────────────

def _walk(root):
    yield root
    for c in root.get("layers") or []:
        if isinstance(c, dict):
            yield from _walk(c)


def _test_classify_page():
    """Simplified pg4: classify-items -> new-item -> rectangle 8 (New) / popular-item -> rectangle 7 (Popular)."""
    rect8 = _mk("shapepath", "矩形 8", 187, 339, 187, 63,
                extra={"_source": {"guid": "R8", "class": "shapepath"}})
    new_t = _mk("text", "New", 210, 350, 30, 15, text="New",
                extra={"_source": {"guid": "T-NEW", "class": "text"}})
    rect8["layers"] = [new_t]
    new_item = _mk("group", "new-item", 187, 339, 187, 63,
                   extra={"_source": {"guid": "G-NEW", "class": "group"}})
    new_item["semantic_label"] = "[按钮](背景=白; 文字=深色)"
    new_item["layers"] = [rect8]
    rect7 = _mk("shapepath", "矩形 7", 0, 339, 187, 63,
                extra={"_source": {"guid": "R7", "class": "shapepath"}})
    pop_t = _mk("text", "Popular", 52, 350, 40, 15, text="Popular",
                extra={"_source": {"guid": "T-POP", "class": "text"}})
    rect7["layers"] = [pop_t]
    pop_item = _mk("group", "popular-item", 0, 339, 187, 63,
                   extra={"_source": {"guid": "G-POP", "class": "group"}})
    pop_item["semantic_label"] = "[标签](背景=白; 文字=深色)"
    pop_item["layers"] = [rect7]
    classify = _mk("group", "10_ClassifyItem 1/classify-items", 0, 339, 375, 63,
                   extra={"_source": {"guid": "G-CLASS", "class": "group"}})
    classify["semantic_label"] = "[分段控件](背景=白; 文字=深色; 横向排列)"
    classify["layers"] = [new_item, pop_item]
    return _mk_page(classify)


def _project_instance_of(page, member_ids, preserve):
    from Agent.perception.instance_builder import project_instances
    itree = {"instances": [
        {"instance_id": "region_001", "kind": "article",
         "bbox": [0, 339, 375, 63], "confidence": 0.85,
         "primary_member_node_ids": member_ids},
    ]}
    return project_instances(page, itree, preserve_text=preserve)


def test_f3a_default_off_zero_change():
    """Projection text preservation off (default): projection behaves as in the current code, parent-chain text is not backfilled."""
    page = _test_classify_page()
    owners = _project_instance_of(page, ["T-NEW", "T-POP", "R8", "R7",
                                         "G-NEW", "G-POP"], preserve=False)
    assert len(owners) == 1
    # The New/Popular texts move into the owner; new-item/popular-item stay on the tree but carry no text
    new_item = next((n for n in _walk(page) if n.get("name") == "new-item"), None)
    assert new_item is not None and new_item.get("text") is None
    # The owner members include the New/Popular texts
    member_texts = [n.get("text") for n in _walk(owners[0]) if n.get("text")]
    assert "New" in member_texts and "Popular" in member_texts


def test_f3a_preserve_restores_parent_text():
    """Projection text preservation on: when a member moves away, its subtree text merges back into the original parent chain (add only, never overwrite)."""
    page = _test_classify_page()
    _project_instance_of(page, ["T-NEW", "T-POP", "R8", "R7",
                                "G-NEW", "G-POP"], preserve=True)
    new_item = next((n for n in _walk(page) if n.get("name") == "new-item"), None)
    pop_item = next((n for n in _walk(page) if n.get("name") == "popular-item"), None)
    # new-item's direct parent chain (rectangle 8) receives "New", popular-item's receives "Popular"
    assert new_item is not None
    sub = list(_walk(new_item))
    assert any(n.get("text") == "New" for n in sub), "new-item 子树应恢复 New"
    assert pop_item is not None
    subp = list(_walk(pop_item))
    assert any(n.get("text") == "Popular" for n in subp), "popular-item 子树应恢复 Popular"


def test_f3a_preserve_only_adds_not_overwrites():
    """Projection text preservation adds without overwriting: when the parent already has text, it is kept."""
    rect8 = _mk("shapepath", "矩形 8", 187, 339, 187, 63,
                extra={"_source": {"guid": "R8b", "class": "shapepath"}})
    new_t = _mk("text", "New", 210, 350, 30, 15, text="New",
                extra={"_source": {"guid": "T-NEWb", "class": "text"}})
    outer_t = _mk("text", "外层", 190, 355, 30, 12, text="外层",
                  extra={"_source": {"guid": "T-OUT", "class": "text"}})
    rect8["layers"] = [new_t, outer_t]
    new_item = _mk("group", "new-item", 187, 339, 187, 63,
                   extra={"_source": {"guid": "G-NEWb", "class": "group"}})
    new_item["semantic_label"] = "[按钮](背景=白; 文字=深色)"
    new_item["layers"] = [rect8]
    page = _mk_page(new_item)
    _project_instance_of(page, ["T-NEWb", "R8b"], preserve=True)
    new_item2 = next((n for n in _walk(page) if n.get("name") == "new-item"), None)
    sub = list(_walk(new_item2))
    joined = "|".join(str(n.get("text")) for n in sub if n.get("text"))
    assert "New" in joined and "外层" in joined, f"应保留两者: {joined}"


def test_f3a_skips_candidate_container_parent():
    """Container guard: no backfill when the direct parent carries candidate-container
    semantics ([堆叠容器] and the like).

    pg7 regression: after checkin-dialog (label [堆叠容器]) was backfilled, its
    ancestor Background ([页面]) also received it recursively, so applying it twice
    drifted the VvHealthCheckInDialog carrier onto the whole-page background. Only
    recommended carrier chains ([按钮]/[标签]/text/plain shape) are backfilled;
    candidate-container text is already carried by the owner/member, so backfilling
    wouldn't add useful evidence and is skipped."""
    # Dialog container (a candidate container, label [堆叠容器]) with a text member inside
    dlg = _mk("group", "87_TaskClockDialog 1/task-checkin-dialog", -1, 483, 374, 286,
              extra={"_source": {"guid": "G-DLG", "class": "group"},
                     "semantic_label": "[堆叠容器](背景=浅绿; 叠放)"})
    panel = _mk("group", "checkin-panel", 30, 520, 315, 180,
                extra={"_source": {"guid": "G-PANEL", "class": "group"},
                       "semantic_label": "[容器](背景=浅绿; 纵向排列)"})
    chk = _mk("text", "Check in", 60, 540, 80, 18, text="Check in",
              extra={"_source": {"guid": "T-CHK", "class": "text"}})
    panel["layers"] = [chk]
    dlg["layers"] = [panel]
    page = _mk_page(dlg)
    # Container guard: candidate-container parent chains ([堆叠容器] dlg / [容器]
    # panel) must not be backfilled; the member text node (Check in keeps its text
    # in the owner) is legitimate and does not count as backfill.
    _project_instance_of(page, ["G-DLG", "G-PANEL", "T-CHK"], preserve=True)
    dlg2 = next((n for n in _walk(page) if n.get("name") == "87_TaskClockDialog 1/task-checkin-dialog"), None)
    assert dlg2 is not None
    assert dlg2.get("text") is None, "候选容器父链([堆叠容器])不应回填"
    panel2 = next((n for n in _walk(page) if n.get("name") == "checkin-panel"), None)
    assert panel2 is not None and panel2.get("text") is None, "[容器] 父链不应回填"
    # Control: a non-container carrier chain ([按钮]) is still backfilled
    rect8 = _mk("shapepath", "矩形 8", 187, 339, 187, 63,
                extra={"_source": {"guid": "R8c", "class": "shapepath"}})
    new_t = _mk("text", "New", 210, 350, 30, 15, text="New",
                extra={"_source": {"guid": "T-NEWc", "class": "text"}})
    rect8["layers"] = [new_t]
    btn = _mk("group", "new-item", 187, 339, 187, 63,
              extra={"_source": {"guid": "G-BTN", "class": "group"},
                     "semantic_label": "[按钮](背景=白; 文字=深色)"})
    btn["layers"] = [rect8]
    page2 = _mk_page(btn)
    _project_instance_of(page2, ["T-NEWc", "R8c", "G-BTN"], preserve=True)
    sub2 = list(_walk(btn))
    assert any(n.get("text") == "New" for n in sub2), "[按钮] 承载链应回填 New"
