"""Unit tests for arkts_adapter: fixed ArkTS input, asserting the doc-spec
standard Markdown structure."""

import sys
from pathlib import Path

import pytest

# Make data_pipeline importable (tests/ and data_pipeline/ are siblings
# inside RAG_System/)
_RAG_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_RAG_ROOT), str(_RAG_ROOT / "data_pipeline")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from data_pipeline.adapters import arkts_adapter as adapter  # noqa: E402
from data_pipeline.adapters import docs_template as tmpl  # noqa: E402


# @Builder factory-function style (chip)
CHIP_STYLE = """\
import { X } from '@ohos.xxx';
export enum ChipSize {
  NORMAL = "NORMAL",
  SMALL = "SMALL"
}
interface ChipOptions {
  label: LabelOptions;
  enabled?: boolean;
  onClose?: () => void;
  onClicked?: () => void;
}
@Builder
export function Chip(options: ChipOptions) {
  ChipComponent({ chipSize: options.size });
}
@Component
export struct ChipComponent { /* impl */ }
"""

# struct + Options style (counter/segmentbutton)
STRUCT_STYLE = """\
export class CounterOptions {
  public type: 'normal' | 'up' | 'down'
  public duration: number = 0
  public onStart?: () => void
}
@Component
export struct CounterComponent {
  @Prop options: CounterOptions
}
"""


def _write(tmp_path, content, filename="chip.ets"):
    src = tmp_path / "chip" / "source"
    src.mkdir(parents=True)
    f = src / filename
    f.write_text(content, encoding="utf-8")
    return tmp_path


def test_builder_function_style(tmp_path):
    lib = _write(tmp_path, CHIP_STYLE)
    comps = adapter._discover_components(lib)
    assert len(comps) == 1
    name, doc = comps[0]
    assert name == "Chip"
    attr_names = [a[0] for a in doc["attributes"]]
    assert "label" in attr_names and "enabled" in attr_names
    ev_names = [e[0] for e in doc["events"]]
    assert "onClose" in ev_names and "onClicked" in ev_names


def test_struct_style(tmp_path):
    lib = _write(tmp_path, STRUCT_STYLE, filename="counter.ets")
    comps = adapter._discover_components(lib)
    assert len(comps) == 1
    name, doc = comps[0]
    assert name == "Counter"
    attrs = {a[0]: a for a in doc["attributes"]}
    assert attrs["duration"][1] == "number"   # type
    assert attrs["duration"][3] == "0"        # default value
    evs = [e[0] for e in doc["events"]]
    assert "onStart" in evs


def test_version_variant_prefers_non_versioned(tmp_path):
    lib = _write(tmp_path, CHIP_STYLE, filename="chip.ets")
    (lib / "chip" / "source" / "chip_v16.ets").write_text(CHIP_STYLE, encoding="utf-8")
    comps = adapter._discover_components(lib)
    assert len(comps) == 1  # only one Chip survives deduplication


def test_component_md_is_doc_spec_standard():
    md = tmpl.component_md(
        name="Chip",
        description="测试组件。",
        module="import { Chip } from '@ohos.arkui.advanced.Chip'",
        attributes=[("size", "ChipSize | SizeOptions", False, "-", "尺寸")],
        events=[("onClose", "callback: () => void")],
        types=[("ChipSize", [("NORMAL", ""), ("SMALL", "")])],
        examples=["Chip({ label: { text: 'x' } })"],
    )
    assert md.startswith("# Chip\n")
    assert "## 导入模块" in md and "## 属性" in md and "## 事件" in md and "## 类型" in md and "## 示例" in md
    # Attributes and events follow the official layout: one H3 subsection each,
    # which becomes a separate Attribute/Event node
    assert "### size" in md and "size(value: ChipSize | SizeOptions)" in md
    assert "| 参数名 | 类型 | 必填 | 说明 |" in md
    assert "### onClose" in md and "onClose(callback: () => void)" in md
    assert "| 值 | 说明 |" in md


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
