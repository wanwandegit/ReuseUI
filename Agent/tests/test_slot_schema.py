# -*- coding: utf-8 -*-
"""Tests for SlotManifest: deriving a slot-semantics manifest from a doc spec.

Covers:
- _parse_component_file: kind/raw_type/is_list/roles/required/default/description are
  extracted from the doc-spec parameter tables; on* callbacks are recognized and the
  table boundary is respected (a prop with no table does not swallow the next prop)
- _infer_roles: three-tier priority exact/suffix/contains, where subtitle is not
  swallowed by the title substring
- build_slot_manifest / comp_schema: derived from the same source as the older
  _load_doc_component_schema, the only difference being that an on* callback whose value
  carries a type is corrected to other
- the real vcl corpus: a camelCase prop (buildingImage) matches the image keyword, and
  callbacks are not counted as visible members
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from Agent.matching.processor import (  # noqa: E402
    _load_doc_component_schema,
    _load_doc_slot_manifest,
)
from Agent.matching.slot_schema import (  # noqa: E402
    _infer_roles,
    _parse_component_file,
    _prop_kind,
    build_slot_manifest,
)

_FIXTURE = """# VvTestCard

测试卡片组件：头像、标题、副标题、价格和数量。

## 属性

### avatar

avatar(value: ResourceStr)

用户头像图片

**参数：**

| 参数名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| value | ResourceStr | 是 | - |

### title

title(value: ResourceStr)

标题文字

**参数：**

| 参数名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| value | ResourceStr | 否 | 张三 |

### images

images(value: ResourceStr[])

图片列表

**参数：**

| 参数名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| value | ResourceStr[] | 否 | [] |

### onPress

onPress(() => void)

## 示例

```ts
VvTestCard({ avatar: '', title: '张三', images: [], onPress: () => {} })
```
"""


def _parse(text: str, comp: str = "VvTestCard"):
    p = Path(__file__).resolve().parent / f"{comp}.md"
    p.write_text(text, encoding="utf-8")
    try:
        return _parse_component_file(p)
    finally:
        p.unlink(missing_ok=True)


class TestParseComponent:
    def test_kind_and_raw_type(self):
        cs = _parse(_FIXTURE)
        assert cs is not None and cs.name == "VvTestCard"
        av = cs.get("avatar")
        assert av.kind == "image" and av.raw_type == "ResourceStr"
        ti = cs.get("title")
        assert ti.kind == "text" and ti.raw_type == "ResourceStr"
        im = cs.get("images")
        assert im.kind == "image" and im.raw_type == "ResourceStr[]" and im.is_list

    def test_required_and_default(self):
        cs = _parse(_FIXTURE)
        assert cs.get("avatar").required is True
        assert cs.get("avatar").default == ""          # the dash becomes empty
        assert cs.get("title").required is False
        assert cs.get("title").default == "张三"         # quotes stripped
        assert cs.get("images").default == "[]"

    def test_description_and_summary(self):
        cs = _parse(_FIXTURE)
        assert cs.summary.startswith("测试卡片组件")
        assert cs.get("avatar").description == "用户头像图片"
        assert cs.get("title").description == "标题文字"

    def test_callback_is_invisible_and_no_roles(self):
        cs = _parse(_FIXTURE)
        on = cs.get("onPress")
        assert on is not None
        assert on.is_callback and on.kind == "other"
        assert on.roles == () and on.visible is False
        assert [p.name for p in cs.visible_props] == ["avatar", "title", "images"]

    def test_nonevents_without_table_do_not_leak_default(self):
        # The on* event block is followed by the next prop's parameter table, so the
        # default must not be captured by the on* entry.
        text = _FIXTURE.replace("## 示例", "### onConfirm\n\nonConfirm(() => void)\n\n## 示例")
        text = text.replace(
            "\\n```ts\\nVvTestCard", "\\n```ts\\nVvTestCard"
        )
        cs = _parse(text)
        on = cs.get("onConfirm")
        assert on is not None and on.is_callback
        for p in cs.props:
            if p.name == "onConfirm":
                assert p.default == ""

    def test_events_in_separate_section_still_captured(self):
        text = _FIXTURE + "\n## 事件\n\n### onSelect\n\nonSelect((index: number) => void)\n"
        cs = _parse(text)
        on = cs.get("onSelect")
        assert on is not None and on.is_callback and on.kind == "other"


class TestInferRoles:
    def test_exact_priority(self):
        assert _infer_roles("title", "text", False, "") == ("title",)
        assert _infer_roles("name", "text", False, "") == ("name", "title")
        assert _infer_roles("avatar", "image", False, "") == ("avatar", "image")

    def test_subtitle_not_swallowed_by_title_substring(self):
        roles = _infer_roles("subtitle", "text", False, "")
        assert roles[0] == "subtitle"
        assert "title" not in roles

    def test_suffix_rule(self):
        assert _infer_roles("confirmText", "text", False, "")[0] == "text"
        # Description refinement appends button without overwriting the existing text role.
        roles = _infer_roles("confirmText", "text", False, "确定按钮文案")
        assert roles[0] == "text"
        assert "button" in roles

    def test_camel_case_keyword_matches(self):
        # A camelCase prop is judged as image: buildingImage matches image after lowercasing.
        assert _prop_kind("buildingImage", "ResourceStr") == "image"

    def test_description_enrichment_appends(self):
        assert "price" in _infer_roles("text", "text", False, "商品价格")
        assert "title" not in _infer_roles("text", "text", False, "商品价格")

    def test_list_appends_roles(self):
        assert "list" in _infer_roles("labels", "text", True, "")

    def test_callback_always_other(self):
        assert _prop_kind("onPress", "") == "other"
        assert _prop_kind("onChange", "number") == "other"


class TestRealVCLLoader:
    def test_manifest_covers_all_components(self):
        manifest = _load_doc_slot_manifest(["vcl"])
        assert len(manifest.components) >= 100

    def test_comp_schema_backward_compat(self):
        schema = _load_doc_component_schema(["vcl"])
        # Matches the invariant of the older TestSchemaLoad
        bh = schema.get("VvLoginBrandHeader", {})
        assert bh.get("logo") == "image" and bh.get("title") == "text"
        tp = schema.get("VvHealthTargetTimePicker", {})
        assert tp.get("title") == "text"
        assert tp.get("selectedhour") == "number"

    def test_camel_keyword_in_real_corpus(self):
        manifest = _load_doc_slot_manifest(["vcl"])
        bi = manifest.get("VvCampusBuildingInfo").get("buildingImage")
        assert bi.kind == "image"

    def test_callbacks_removed_from_visible(self):
        manifest = _load_doc_slot_manifest(["vcl"])
        for cs in manifest.components.values():
            for p in cs.props:
                assert p.name.startswith("on") == p.is_callback
                if p.is_callback:
                    assert p.visible is False and p.kind == "other"

    def test_defaults_and_roles_on_real_card(self):
        manifest = _load_doc_slot_manifest(["vcl"])
        card = manifest.get("VvCartProductItem")
        assert card.get("name").default == "Matterhorn"
        assert card.get("price").default == "28898"
        assert card.get("price").kind == "number"
        assert "price" in card.get("price").roles
        assert card.get("count").kind == "number"

    def test_two_loader_outputs_same_source(self):
        # _load_doc_component_schema and manifest.comp_schema() are derived from the same source
        schema = _load_doc_component_schema(["vcl"])
        manifest = build_slot_manifest(["vcl"])
        assert schema == manifest.comp_schema()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))