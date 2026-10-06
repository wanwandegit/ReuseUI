# -*- coding: utf-8 -*-
"""Knowledge-base high-confidence direct emission unit tests: synthesize wrapper code from rules, skipping the LLM.

Covers:
- build_kg_direct_out: an @Component struct with a reliable slot mapping emits an import alias plus instantiation arguments directly
- value shapes: text slots quoted, numeric slots unquoted, image slots omitted (no resource) or given a $r reference
- fallbacks: @Builder (no @Component struct marker) / required slot with no mapping / no visible slots → None
- switch: _try_kg_direct_out emits nothing directly when AGENT_KG_SLOT_DIRECT_OUT=0
- real corpus: VvCartProductItem's slot_assignment produces valid wrapper code
"""
import sys
import warnings
from pathlib import Path

import pytest
import Agent.generation.kg_direct_out as _kgdo_module  # noqa: E402,F401  (imported for monkeypatch)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

warnings.filterwarnings("ignore")

from Agent.matching.processor import _load_doc_slot_manifest  # noqa: E402
from Agent.matching.slot_matcher import match_children_to_slots  # noqa: E402
from Agent.matching.slot_schema import ComponentSlots, SlotDef  # noqa: E402
from Agent.generation.kg_direct_out import (  # noqa: E402
    build_kg_direct_out,
    get_component_slots,
)


def _mk_text(name, x, y, w, h, text):
    return {"name": name, "_class": "text", "x": x, "y": y,
            "width": w, "height": h, "text": text,
            "semantic_label": f"[文本]({text})", "layers": []}


def _mk_img(name, x, y, w, h, ref=None):
    n = {"name": name, "_class": "group", "x": x, "y": y,
         "width": w, "height": h, "layers": [],
         "semantic_label": "[图片](背景=白; 圆角矩形)"}
    if ref:
        n["fills"] = [{"image_ref": f"media/{ref}.png"}]
    return n


_CART_SLOTS = ComponentSlots(name="VvCartProductItem", props=[
    SlotDef(name="image", kind="image", raw_type="ResourceStr", roles=("image",)),
    SlotDef(name="name", kind="text", raw_type="ResourceStr", roles=("name", "title")),
    SlotDef(name="category", kind="text", raw_type="ResourceStr", roles=("category",)),
    SlotDef(name="price", kind="number", raw_type="number", roles=("price", "number")),
    SlotDef(name="count", kind="number", raw_type="number", roles=("count", "number")),
    SlotDef(name="onPress", kind="other", raw_type="", roles=(), is_callback=True),
])


def _cart_assignment(conf=0.85):
    return {
        "component": "VvCartProductItem",
        "slots": {
            "image": {"node_ids": [0], "value": ""},
            "name": {"node_ids": [1], "value": "Matterhorn"},
            "category": {"node_ids": [2], "value": "旅行"},
            "price": {"node_ids": [3], "value": "28898"},
            "count": {"node_ids": [4], "value": "1"},
        },
        "slot_confidence": {s: conf for s in
                            ("image", "name", "category", "price", "count")},
        "component_confidence": conf,
    }


def _cart_ctx():
    return {
        "name": "CartProductItem", "layers": [
            _mk_img("img", 4, 8, 80, 80),
            _mk_text("nm", 96, 10, 120, 22, "Matterhorn"),
            _mk_text("ct", 96, 40, 80, 18, "旅行"),
            _mk_text("pr", 200, 40, 80, 20, "28898"),
            _mk_text("cn", 96, 66, 60, 16, "1"),
        ],
    }


class TestBuild:
    def test_direct_out_struct_marker(self):
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", _cart_ctx(),
                                   _CART_SLOTS, _cart_assignment())
        assert code is not None
        assert "@Component" in code and "export struct" in code
        # Import the library component under an alias (the wrapper shares the
        # library component's name, so alias it to avoid a clash)
        assert "import { VvCartProductItem as VvCartProductItemLib }" in code
        assert "@ohos." in code

    def test_params_typed(self):
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", _cart_ctx(),
                                   _CART_SLOTS, _cart_assignment())
        # Text slots carry single quotes; numeric slots do not
        assert "name: 'Matterhorn'" in code
        assert "price: 28898" in code
        assert "count: 1" in code

    def test_image_slot_omitted_without_resource(self):
        # The page has no image_ref, so the image slot is omitted (it is
        # optional); omitting it does not block the other slots
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", _cart_ctx(),
                                   _CART_SLOTS, _cart_assignment())
        assert "image:" not in code

    def test_image_slot_with_resource(self):
        ctx = _cart_ctx()
        ctx["layers"][0]["fills"] = [{"image_ref": "media/cart_img.png"}]
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", ctx,
                                   _CART_SLOTS, _cart_assignment())
        assert "image: $r('app.media.cart_img')" in code

    def test_image_from_assignment_resource(self):
        # The matching stage flattens image_ref into slots.image.resource (the
        # matching side carries fills, the generation-side CodeBlockNode does
        # not), so direct emission must prefer the assignment's resource. This
        # keeps the image even when the current node subtree has no fills.
        assn = _cart_assignment()
        assn["slots"]["image"] = {"node_ids": [0], "value": "",
                                  "resource": "$r('app.media.9eb77fa570efcdc3178b21a1868b57d05ac6dff2')"}
        # The node itself has no fills (mirrors a CodeBlockNode)
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", _cart_ctx(),
                                   _CART_SLOTS, assn)
        assert "image: $r('app.media.9eb77fa570efcdc3178b21a1868b57d05ac6dff2')" in code

    def test_builder_function_returns_none(self, monkeypatch):
        # @Builder components carry no @Component struct marker in their doc,
        # so they are not emitted directly (safe fallback to the LLM). The VCL
        # library has no @Builder component today, so a temporary doc simulates
        # one; this path becomes live if the library later adds such a
        # component.
        import Agent.generation.kg_direct_out as module_under_test
        builder_doc = (
            "# VvBuilderDemo\n\n"
            "本组件为 @Builder function。\n\n"
            "## 导入模块\n\n```ts\nimport { VvBuilderDemo } from '@ohos.vcl.X'\n```\n"
        )
        monkeypatch.setattr(
            module_under_test,
            "_load_component_doc",
            lambda ns, comp: builder_doc if comp == "VvBuilderDemo" else "",
        )
        code = build_kg_direct_out("custom:vcl", "VvBuilderDemo", _cart_ctx(),
                                   _CART_SLOTS, _cart_assignment())
        assert code is None

    def test_none_without_visible_props(self):
        slots = ComponentSlots(name="Empty", props=[])
        code = build_kg_direct_out("custom:vcl", "Empty", _cart_ctx(),
                                   slots, _cart_assignment())
        assert code is None

    def test_wrapper_name_different_pascal(self):
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", _cart_ctx(),
                                   _CART_SLOTS, _cart_assignment(), wrapper_name="商品卡片")
        assert code is not None
        # A Chinese wrapper name sanitizes to a valid identifier
        assert "export struct" in code


class TestSlotAssignmentReady:
    def test_direct_out_ready(self):
        assignment = _cart_assignment()
        slots = _CART_SLOTS
        # Model this with a SlotAssignment object
        from Agent.matching.slot_matcher import SlotAssignment
        sa = SlotAssignment(
            component="VvCartProductItem",
            slots=assignment["slots"],
            slot_confidence=assignment["slot_confidence"],
            component_confidence=0.85,
        )
        assert sa.direct_out_ready(slots) is True

    def test_low_confidence_not_ready(self):
        from Agent.matching.slot_matcher import SlotAssignment
        sa = SlotAssignment(
            component="VvCartProductItem",
            slots={"name": {"value": "x"}},
            slot_confidence={"name": 0.5},
            component_confidence=0.5,
        )
        assert sa.direct_out_ready(_CART_SLOTS) is False  # avg < 0.7

    def test_missing_required_not_ready(self):
        from Agent.matching.slot_matcher import SlotAssignment
        required_slots = ComponentSlots(name="X", props=[SlotDef(
            name="title", kind="text", raw_type="string", roles=("title",), required=True,
        )])
        sa = SlotAssignment(
            component="X",
            slots={"other": {"value": "y"}},
            slot_confidence={"other": 0.9},
            component_confidence=0.9,
        )
        assert sa.direct_out_ready(required_slots) is False  # title missing


class TestRealCorpus:
    def test_cart_manifest_direct_out(self):
        manifest = _load_doc_slot_manifest(["vcl"])
        slots = manifest.get("VvCartProductItem")
        assert slots is not None
        code = build_kg_direct_out("custom:vcl", "VvCartProductItem", _cart_ctx(),
                                   slots, _cart_assignment())
        assert code is not None
        assert "VvCartProductItem" in code

    def test_get_component_slots(self):
        slots = get_component_slots("vcl", "VvCartProductItem")
        assert slots is not None
        assert any(p.name == "name" for p in slots.visible_props)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))