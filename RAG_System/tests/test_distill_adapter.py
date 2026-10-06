"""Unit tests for the distill_adapter distillation chain.

Coverage (spec steps 1 and 2):
- schema: JSON-fence parsing, structure cleanup, ValueError on invalid JSON
- validator: strict source anchoring (attribute/event/enum/interface/example
  drop logic plus the retry decision)
- slicer: mixed ArkTS slicing (Options interface, enum/interface/type
  declaration blocks, implementation-body truncation marker)
- docs_template plus graph_structure_to_csv contract: interfaces/enums as
  independent H2 to the TYPE branch (Type nodes with properties_json /
  enum_values_json), exercised against the parsing side
"""

import json
import sys
from pathlib import Path

import pytest

_RAG_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_RAG_ROOT), str(_RAG_ROOT / "data_pipeline")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from data_pipeline.adapters import docs_template as tmpl  # noqa: E402
from data_pipeline.adapters.distill import languages, schema, slicer, validator  # noqa: E402

# ── Fixed samples ──────────────────────────────────────────────

FILTERCHIP_SRC = """\
/**
 * MovieApp 自定义组件库 - FilterChipBar
 */
export interface FilterChip {
  label: string;
  selected?: boolean;
}
export interface FilterChipBarOptions {
  chips: FilterChip[];
  selectedIndex?: number;
  activeColor?: ResourceColor;
  onSelect?: (index: number) => void;
}
@Builder
export function FilterChipBar(options: FilterChipBarOptions) {
  Scroll() {
    ForEach(options.chips, (chip: FilterChip, index: number) => {
      Text(chip.label)
        .fontColor(chip.selected ? '#FFFFFF' : '#333333')
        .onClick(() => { options.onSelect?.(index) })
    })
  }
  .scrollable(ScrollDirection.Horizontal)
  .scrollBar(BarState.Off)
  .width('100%')
  .height(44)
}
"""


def _sample_comp() -> schema.ComponentDoc:
    return schema.ComponentDoc(
        name="FilterChipBar",
        kind="builder",
        description="横向分类筛选标签栏。",
        attributes=[
            schema.Attribute(name="chips", type="FilterChip[]", required=True, description="筛选标签列表"),
            schema.Attribute(name="selectedIndex", type="number", required=False),
            schema.Attribute(name="activeColor", type="ResourceColor", required=False),
            schema.Attribute(name="hallucinatedProp", type="string", required=False),  # not present in the source
        ],
        events=[schema.Event(name="onSelect", signature="(index: number) => void")],
        enums=[schema.ComponentEnum(name="NotExistEnum", values=[schema.EnumValue(value="A")])],  # not present in the source
        interfaces=[schema.ComponentInterface(name="FilterChip", fields=[
            schema.InterfaceField(name="label", type="string", required=True),
            schema.InterfaceField(name="selected", type="boolean", required=False),
        ])],
        example="FilterChipBar({ chips: [{label:'Action'}], onSelect: (i)=>{} })",
    )


# ── schema ─────────────────────────────────────────────────────────

def test_schema_parse_fenced_json():
    js = '```json\n{"components": [{"name": "FilterChipBar", "kind": "builder", ' \
         '"attributes": [{"name": "chips", "type": "FilterChip[]", "required": true}]}]}\n```'
    comps = schema.parse_component_doc_json(js)
    assert len(comps) == 1
    assert comps[0].name == "FilterChipBar"
    assert comps[0].attributes[0].required is True


def test_schema_parse_invalid_raises():
    with pytest.raises(ValueError):
        schema.parse_component_doc_json("not a json at all")
    with pytest.raises(ValueError):
        schema.parse_component_doc_json('{"components": []}')


def test_schema_kind_unknown_fallback():
    js = '{"components": [{"name": "X", "kind": "weird_kind"}]}'
    comps = schema.parse_component_doc_json(js)
    assert comps[0].kind == "unknown"


# ── validator ──────────────────────────────────────────────────────

def test_validator_anchors_and_drops():
    comp = _sample_comp()
    res = validator.validate_component(comp, FILTERCHIP_SRC, languages.get_profile("arkts"))
    assert res.component_anchored is True
    # hallucinatedProp does not anchor, so it is dropped
    assert "hallucinatedProp" in res.dropped_attributes
    assert "chips" in [a.name for a in comp.attributes]
    # NotExistEnum does not anchor, so it is dropped
    assert "NotExistEnum" in res.dropped_enums
    assert len(comp.enums) == 0
    # FilterChip and its fields are kept
    assert [i.name for i in comp.interfaces] == ["FilterChip"]
    assert [f.name for f in comp.interfaces[0].fields] == ["label", "selected"]
    # example is valid (referenced attributes are a subset of the validated set, brackets balanced)
    assert res.example_dropped is False
    assert comp.example != ""
    # drop ratio below the threshold means no retry
    assert res.retry_needed is False


def test_validator_component_not_anchored():
    comp = schema.ComponentDoc(name="GhostComponent", kind="builder")
    res = validator.validate_component(comp, FILTERCHIP_SRC, languages.get_profile("arkts"))
    assert res.component_anchored is False
    assert res.ok is False


def test_validator_drop_ratio_triggers_retry():
    comp = schema.ComponentDoc(name="FilterChipBar", kind="builder", attributes=[
        schema.Attribute(name="a", type="string"),
        schema.Attribute(name="b", type="string"),
        schema.Attribute(name="c", type="string"),
        schema.Attribute(name="ghost1", type="string"),
    ])
    # a/b/c do not appear in the source, so 3 of 4 fail to anchor = 0.75, over the 0.3 threshold
    res = validator.validate_component(comp, FILTERCHIP_SRC, languages.get_profile("arkts"))
    assert res.retry_needed is True


def test_validator_example_dropped_when_ref_outside():
    comp = _sample_comp()
    comp.example = "FilterChipBar({ chips: [], notAnAttr: 1 })"
    res = validator.validate_component(comp, FILTERCHIP_SRC, languages.get_profile("arkts"))
    assert res.example_dropped is True
    assert comp.example == ""


def test_validator_example_keeps_callback_param_decl():
    # In the callback parameter declaration `(index: number) => {}`, index is a
    # parameter, not an attribute reference, so it is not dropped
    comp = _sample_comp()
    comp.example = "FilterChipBar({ chips: [{ label: 'All' }], selectedIndex: 0, onSelect: (index: number) => {} })"
    res = validator.validate_component(comp, FILTERCHIP_SRC, languages.get_profile("arkts"))
    assert res.example_dropped is False
    assert comp.example != ""


# ── slicer ─────────────────────────────────────────────────────────

def test_validator_html_event_change_anchored():
    # _tok placeholder substitution: re.escape must not turn `{n}` into `\{n\}`, or replace fails
    html_src = """\
<script>
class XRating extends HTMLElement {
  connectedCallback() {
    this.addEventListener('click', (e) => {
      this.dispatchEvent(new CustomEvent('change', { detail: { value: this._value } }));
    });
  }
}
customElements.define('x-rating', XRating);
</script>
"""
    comp = schema.ComponentDoc(
        name="x-rating",
        kind="element",
        attributes=[schema.Attribute(name="value", type="string")],
        events=[schema.Event(name="change", signature="(event: CustomEvent) => void")],
        example="XRating({ value: '4', change: (event) => {} })",
    )
    res = validator.validate_component(comp, html_src, languages.get_profile("html"))
    assert res.component_anchored is True
    assert res.dropped_events == []          # change anchors through the `'change'` string literal
    assert res.example_dropped is False      # the change event is kept, so the example reference is valid


def test_slicer_arkts_mixed():
    text, degraded = slicer.slice_arkts(FILTERCHIP_SRC, budget=2000)
    assert degraded is False
    # component signature line
    assert "FilterChipBar" in text
    # Options interface block
    assert "FilterChipBarOptions" in text and "chips" in text
    # in-file interface declaration block
    assert "interface FilterChip {" in text or "export interface FilterChip" in text
    # implementation-body truncation: shrinking the budget produces the truncation marker
    small, deg2 = slicer.slice_arkts(FILTERCHIP_SRC, budget=2)
    assert slicer._IMPL_TRUNCATED_MARK in small


def test_file_ext_dts_priority():
    # Path("foo.d.ts").suffix == ".ts" (it splits on the last dot), so a bare
    # suffix misdetects the language. file_ext must test the full file name
    # first, so "foo.d.ts" yields ".d.ts".
    assert languages.file_ext(Path("foo.d.ts")) == ".d.ts"
    assert languages.file_ext(Path("foo.ts")) == ".ts"
    assert languages.file_ext(Path("foo.ets")) == ".ets"
    assert languages.file_ext(Path("foo.html")) == ".html"
    assert languages.detect_lang_for_file(Path("foo.d.ts")) == "dts"


def test_discover_files_dts_not_skipped():
    # _discover_files must detect the language from the full file name, not
    # p.suffix: ".d.ts" would be treated as ".ts" and then skipped, so --llm
    # distillation would find no component at all in a .d.ts library (both the
    # auto and the explicit lang=dts paths are affected).
    import shutil

    import data_pipeline.adapters.distill_adapter as da  # heavy dependency, imported lazily

    # Fixed workspace subdirectory: in this sandbox the pytest tmp_path fixture
    # and tempfile.mkdtemp are both unwritable (scandir on the platform temp or
    # dynamic directory is refused), while a fixed path can be written directly.
    root = Path(__file__).resolve().parent / "_dts_fix_probe"
    try:
        root.mkdir(exist_ok=True)
        (root / "attrs.d.ts").write_text(
            "export interface ButtonAttribute extends CommonAttribute {\n"
            "  type(value: ButtonType): ButtonAttribute;\n"
            "}\n",
            encoding="utf-8",
        )
        # Both auto and explicit dts modes must find the file, and lang must be dts
        for mode in ("auto", "dts"):
            files = da._discover_files(root, lang=mode)
            assert len(files) == 1
            assert files[0].lang == "dts"
            assert files[0].path.name == "attrs.d.ts"
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ── Contract: interfaces/enums H2 to TYPE branch ────

def _build_csv_for_md(tmp_path, md: str, name: str):
    """Render MD, build a minimal graph_structure.json, run build_csv and return tmp/out."""
    md_path = tmp_path / f"{name}.md"
    md_path.write_text(md, encoding="utf-8")
    structure = {"Component": [{
        "name": f"{name}.md", "rel_path": f"{name}.md",
        "filename": f"{name}.md", "path": str(md_path), "children": [],
    }]}
    sj = tmp_path / "graph_structure.json"
    sj.write_text(json.dumps(structure), encoding="utf-8")
    out = tmp_path / "structure_csv"
    from data_pipeline.graph_build.graph_structure_to_csv import build_csv
    build_csv(sj, out, tmp_path, namespace="custom:test")
    return out


def test_contract_interfaces_enums_to_type_branch(tmp_path):
    iface = schema.ComponentInterface(name="FilterChip", fields=[
        schema.InterfaceField(name="label", type="string", required=True, description="标签文本"),
        schema.InterfaceField(name="selected", type="boolean", required=False, default="false", description="是否选中"),
    ])
    en = schema.ComponentEnum(name="SortMode", values=[
        schema.EnumValue(value="asc", description="升序"),
        schema.EnumValue(value="desc", description="降序"),
    ])
    md = tmpl.component_md(
        name="FilterChipBar",
        description="筛选标签栏。",
        module="",
        attributes=[("chips", "FilterChip[]", True, "-", "筛选列表")],
        events=[("onSelect", "(index: number) => void")],
        kind="builder",
        interfaces=[iface],
        enums=[en],
        examples=["FilterChipBar({ chips: [{label:'A'}] })"],
    )
    # Independent H2 (PascalCase title); no "## 类型" (type) umbrella heading
    assert "## FilterChip" in md
    assert "## SortMode" in md
    assert "## 类型" not in md
    # Table header: "名称|类型|必填|默认|说明" (name|type|required|default|description)
    assert "| 名称 | 类型 | 必填 | 默认 | 说明 |" in md
    assert "| 值 | 说明 |" in md

    out = _build_csv_for_md(tmp_path, md, "FilterChipBar")
    types_csv = (out / "DocTypes.csv").read_text(encoding="utf-8")
    # Each interface/enum becomes its own Type node
    assert "FilterChip" in types_csv
    assert "SortMode" in types_csv
    # Field table to properties_json (PROPERTY); enum value table to enum_values_json (ENUM)
    assert '"label"' in types_csv and '"selected"' in types_csv
    assert '"asc"' in types_csv and '"desc"' in types_csv


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))