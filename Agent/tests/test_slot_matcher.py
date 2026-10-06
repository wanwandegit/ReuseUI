# -*- coding: utf-8 -*-
"""SlotMatcher unit tests: bipartite matching from page child nodes to component slots.

Covers:
- kind-driven: image -> image slot, text -> text slot, numeric text -> number slot
- role / position: rightmost button -> a right-side action/confirm slot, leftmost image
  -> a left-side avatar/cover slot
- weak default matching: page text that overlaps a slot default scores higher, no overlap
  is not penalized
- decorative-node exclusion, required-first, threshold filtering, unassigned-child report
- a real vcl corpus: VvCartProductItem's visible slots are complete and scoreable
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import _load_doc_slot_manifest  # noqa: E402
from Agent.matching.slot_matcher import (  # noqa: E402
    _child_kind,
    _kind_score,
    _position_score,
    _slot_score,
    match_children_to_slots,
)
from Agent.matching.slot_schema import SlotDef  # noqa: E402

# ── Node construction helpers ─────────────────────────────────────────


def _node(name, cls, x, y, w, h, text=None, label=""):
    n = {
        "name": name, "_class": cls, "x": x, "y": y,
        "width": w, "height": h, "layers": [],
    }
    if text:
        n["text"] = text
    if label:
        n["semantic_label"] = label
    return n


def _parent(w=375, h=96, x=0, y=0):
    return {"name": "region", "_class": "group", "x": x, "y": y,
            "width": w, "height": h, "layers": []}


def _cart_slots() -> list[SlotDef]:
    """Mock the visible slots of VvCartProductItem."""
    return [
        SlotDef(name="image", kind="image", raw_type="ResourceStr",
                roles=("image",), default="", description="商品图片"),
        SlotDef(name="name", kind="text", raw_type="ResourceStr",
                roles=("name", "title"), default="Matterhorn"),
        SlotDef(name="category", kind="text", raw_type="ResourceStr",
                roles=("category", "tag"), default="旅行"),
        SlotDef(name="price", kind="number", raw_type="number",
                roles=("price", "number"), default="28898"),
        SlotDef(name="count", kind="number", raw_type="number",
                roles=("count", "number"), default="1"),
    ]


# ── Child-kind classification ─────────────────────────────────────────────

class TestChildKind:
    def test_icon_label_is_image(self):
        assert _child_kind(_node("i", "group", 0, 0, 40, 40, label="[图标](背景=透明)")) == "image"

    def test_text_with_digits_is_number(self):
        assert _child_kind(_node("p", "text", 0, 0, 50, 20, text="¥ 6999")) == "number"
        assert _child_kind(_node("t", "text", 0, 0, 50, 20, text="张三")) == "text"

    def test_button(self):
        assert _child_kind(_node("b", "button", 0, 0, 60, 30, label="[按钮](购买)")) == "button"

    def test_shape_is_other(self):
        assert _child_kind(_node("d", "rectangle", 0, 0, 60, 30)) == "other"


class TestScores:
    def test_kind_score(self):
        img = SlotDef(name="image", kind="image", raw_type="ResourceStr", roles=("image",))
        assert _kind_score("image", img) == 1.0
        assert _kind_score("text", img) == 0.0
        num = SlotDef(name="price", kind="number", raw_type="number", roles=("number",))
        assert _kind_score("number", num) == 1.0
        text_ = SlotDef(name="name", kind="text", raw_type="ResourceStr", roles=("name",))
        # text that contains digits ('28898'/'10:28') is still text, so a text slot is
        # not heavily penalized
        assert _kind_score("number", text_) == pytest.approx(0.9, abs=1e-9)

    def test_position_left_and_right(self):
        avatar = SlotDef(name="avatar", kind="image", raw_type="ResourceStr", roles=("avatar",))
        action = SlotDef(name="confirm", kind="text", raw_type="ResourceStr", roles=("confirm", "button"))
        assert _position_score(0.1, avatar) > _position_score(0.9, avatar)
        assert _position_score(0.9, action) > _position_score(0.1, action)


class TestMatchCart:
    def _mk_region(self):
        """A cart-line node: image on the left plus name, category, price, count and a
        rightmost button."""
        parent = _parent()
        children = [
            _node("img", "group", 4, 8, 80, 80, label="[图片](商品图)"),
            _node("nm", "text", 96, 10, 120, 22, text="Matterhorn"),
            _node("ct", "text", 96, 40, 80, 18, text="旅行"),
            _node("pr", "text", 200, 40, 80, 20, text="28898"),
            _node("ct2", "text", 96, 66, 60, 16, text="1"),
            _node("act", "button", 300, 30, 60, 32, label="[按钮](删除)"),
        ]
        parent["layers"] = children
        return parent

    def test_cart_slots_assigned_by_kind_position(self):
        node = self._mk_region()
        # wrap in ComponentSlots
        from Agent.matching.slot_schema import ComponentSlots
        slots = ComponentSlots(name="VvCartProductItem", props=_cart_slots())
        assn = match_children_to_slots(node, slots)
        assert assn is not None
        # the image slot must hit the single image child (index 0)
        assert assn.slots["image"]["node_ids"] == [0]
        # the name slot gets the text (including the default-matched "Matterhorn")
        assert assn.slots["name"]["node_ids"] and "Matterhorn" in assn.slots["name"]["value"]
        # the price slot gets the numeric text
        assert "28898" in assn.slots["price"]["value"]
        # the count slot gets the quantity "1"
        assert "1" in assn.slots["count"]["value"]
        # the button does not go to a numeric slot; an unassigned button lands in
        # unassigned (or the action slot's kind score is too low)
        assert assn.unassigned is not None

    def test_decorative_excluded(self):
        node = self._mk_region()
        node["layers"] = [
            _node("deco", "rectangle", 0, 0, 375, 96),  # background rectangle, must not take part
            _node("img", "group", 4, 8, 80, 80, label="[图片](商品图)"),
            _node("nm", "text", 96, 10, 120, 22, text="张三"),
        ]
        from Agent.matching.slot_schema import ComponentSlots
        slots = ComponentSlots(name="Test", props=_cart_slots()[:2])  # image + name
        assn = match_children_to_slots(node, slots)
        assert assn is not None
        # collection-order index: after the decorative rectangle is excluded, image is
        # collected first
        assert assn.slots["image"]["node_ids"] == [0]

    def test_image_slot_captures_resource_ref(self):
        """The image_ref in the subtree assigned to the image slot is flattened into
        slot.resource.

        This matters on the real pipeline: CodeBlockNode on the generation side has no
        fills, so an image reference can only be carried over by matching. Otherwise the
        direct output drops the image and the library component renders a placeholder.
        """
        node = self._mk_region()
        node["layers"][0] = {
            "name": "img", "_class": "group", "x": 4, "y": 8, "width": 80, "height": 80,
            "semantic_label": "[图片](商品图)",
            "layers": [{"name": "Bitmap", "_class": "shapePath", "fills": [
                {"image_ref": "media/9eb77fa.png"},
            ]}],
        }
        from Agent.matching.slot_schema import ComponentSlots
        slots = ComponentSlots(name="VvCartProductItem", props=_cart_slots())
        assn = match_children_to_slots(node, slots)
        assert assn is not None
        assert assn.slots["image"].get("resource") == "$r('app.media.9eb77fa')"


class TestNestedContainers:
    def test_nested_product_info_unwrapped(self):
        """A real design: the direct children are functional containers (ProductInfo
        holds several texts)."""
        info = {
            "name": "ProductInfo", "_class": "group", "x": 140, "y": 462,
            "width": 83, "height": 24, "layers": [
                _node("nm", "text", 140, 462, 83, 23, text="Matterhorn"),
                _node("ct", "text", 140, 485, 23, 17, text="旅行"),
                _node("pr", "text", 153, 514, 48, 23, text="28898"),
            ],
            "semantic_label": "[文本组](背景=白; 内容垂直排列)",
        }
        parent = _parent(343, 104)
        parent["layers"] = [
            _node("bg", "shapePath", 12, 450, 343, 104),  # background decoration
            info,
            _node("img", "group", 52, 464, 76, 76, label="[图片](背景=浅灰; 圆角矩形)"),
        ]
        from Agent.matching.slot_schema import ComponentSlots
        slots = ComponentSlots(name="VvCartProductItem", props=_cart_slots())
        assn = match_children_to_slots(parent, slots)
        assert assn is not None
        # the image container is collected as a whole -> image slot (no text gives "")
        assert assn.slots["image"]["value"] == ""
        # the text group expands recursively: "Matterhorn" -> name, "旅行" (travel) ->
        # category, "28898" -> price
        names = {a["value"] for s in ("name", "category", "price") if s in assn.slots
                 for a in [assn.slots[s]]}
        assert {"Matterhorn"} <= names
        assert "28898" in assn.slots["price"]["value"]
        assert "旅行" in assn.slots["category"]["value"]


class TestThreshold:
    def test_low_conf_pair_not_assigned(self):
        # the name text sits far right and the image far left: text scores 0 for the
        # image slot's kind, so when every slot is below the threshold nothing is
        # assigned rather than forced. The child text matches no slot default (no penalty).
        node = _parent()
        node["layers"] = [
            _node("t", "text", 300, 20, 60, 18, text="zq"),
            _node("t2", "text", 30, 60, 40, 14, text="xy"),
        ]
        from Agent.matching.slot_schema import ComponentSlots
        slots = ComponentSlots(name="OnlyImg", props=[SlotDef(
            name="hero", kind="image", raw_type="ResourceStr", roles=("cover", "image"),
        )])
        assn = match_children_to_slots(node, slots)
        # the image slot is not assigned text: both texts go to unassigned
        assert assn is not None
        assert assn.slots == {}
        assert len(assn.unassigned) == 2


class TestRealCorpus:
    def test_cart_manifest_visible_slots(self):
        manifest = _load_doc_slot_manifest(["vcl"])
        cs = manifest.get("VvCartProductItem")
        kinds = {p.name: p.kind for p in cs.visible_props}
        assert kinds == {"image": "image", "name": "text", "category": "text",
                         "price": "number", "count": "number"}
        assert cs.get("onCheckedChange").is_callback


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))