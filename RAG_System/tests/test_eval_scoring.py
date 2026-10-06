"""Scoring-primitive tests for custom component-library evaluation; they cover
generated-layer API fidelity, import, and call-form scoring.

eval_custom_lib is the core of the three-layer "extract, register, generate"
evaluation for custom component libraries. Its scoring primitives depend on no
model and no network, so they run as offline unit tests:
- extract_usage: usage extraction from generated code (import / call arguments /
  chained methods / a function declaration is not mistaken for instantiation)
- score_api_fidelity: the main penalty for hallucinated properties (source
  anchoring plus the ArkUI universal-property whitelist)
- score_import / expected_import_module: import-module correctness (lenient
  tail-segment matching)
- score_call_form: a chained call to a @Builder is a form error
- parse_doc_api / score_doc_vs_source: doc-spec Markdown extraction quality
"""

import sys
from pathlib import Path

import pytest

_RAG_ROOT = Path(__file__).resolve().parent.parent
if str(_RAG_ROOT) not in sys.path:
    sys.path.insert(0, str(_RAG_ROOT))

from eval_custom_lib import scoring  # noqa: E402


def _api(kind="component", attributes=None, required=None, file_stem="VvCard"):
    api = scoring.ComponentAPI(name="VvCard", kind=kind, file_stem=file_stem)
    api.attributes = set(attributes or ["title", "imageUrl"])
    api.required = set(required or [])
    api.events = set()
    return api


# ── usage extraction from generated code ───────────

def test_extract_usage_import_and_call_keys():
    code = (
        "import { VvCard } from '@ohos.vcl.VvCard';\n"
        "VvCard({ title: 'hello', imageUrl: 'a.png' }).onClick(() => {})\n"
    )
    u = scoring.extract_usage(code, "VvCard")
    assert u.has_import
    assert u.import_module == "@ohos.vcl.VvCard"
    assert u.instantiated
    assert u.call_object_keys == {"title", "imageUrl"}
    assert u.chained_methods == {"onClick"}
    assert u.builder_chained


def test_extract_usage_skips_function_declaration():
    code = "@Builder export function VvCard(opts: CardOpts) {\n  Text('x')\n}\n"
    u = scoring.extract_usage(code, "VvCard")
    assert not u.instantiated


def test_extract_usage_nested_paren_and_arrow_args():
    code = "VvCard({ onOk: () => { this.close() }, title: 'x' })\n"
    u = scoring.extract_usage(code, "VvCard")
    assert u.instantiated
    assert u.call_object_keys == {"onOk", "title"}


def test_extract_usage_no_usage():
    u = scoring.extract_usage("Text('nothing')\n", "VvCard")
    assert not u.instantiated
    assert not u.has_import


# ── balanced parentheses ──────────────────────────────

def test_balanced_paren_nested_and_string():
    code = "VvCard({ a: ')' , b: (1 + (2)) })"
    open_idx = code.index("(")
    close = scoring._balanced_paren(code, open_idx)
    assert code[close] == ")"
    assert close == len(code) - 1


def test_balanced_paren_truncated_fallback():
    code = "VvCard({ a: 1"
    close = scoring._balanced_paren(code, code.index("("))
    assert close == len(code) - 1


# ── API fidelity scoring ─────────────────────────────

def test_score_api_fidelity_all_anchored():
    u = scoring.ComponentUsage()
    u.call_object_keys = {"title", "imageUrl"}
    s = scoring.score_api_fidelity(u, _api(), source="")
    assert s.correct == {"title", "imageUrl"}
    assert not s.hallucinated
    assert s.score == 1.0


def test_score_api_fidelity_hallucinated_and_universal():
    u = scoring.ComponentUsage()
    u.call_object_keys = {"title", "fancyProp", "width"}
    s = scoring.score_api_fidelity(u, _api(), source="")
    assert "fancyProp" in s.hallucinated
    assert "width" in s.correct     # an ArkUI universal property is not a hallucination
    assert "title" in s.correct
    # 2/3 correct, 1/3 hallucinated -> (2/3) * (1 - 1/3)
    assert s.score == pytest.approx(4 / 9)


def test_score_api_fidelity_missing_required():
    u = scoring.ComponentUsage()
    u.call_object_keys = {"title"}
    api = _api(required=["imageUrl"])
    s = scoring.score_api_fidelity(u, api, source="")
    # a missing required property is only reported, not penalized in the score
    assert s.missing_required == {"imageUrl"}
    assert s.score == 1.0


def test_score_api_fidelity_not_found_zero():
    u = scoring.ComponentUsage()
    u.call_object_keys = {"title"}
    api = scoring.ComponentAPI(name="Ghost", kind="unknown", found=False)
    assert scoring.score_api_fidelity(u, api, source="").score == 0.0


def test_score_api_fidelity_source_anchor_saves_attr():
    u = scoring.ComponentUsage()
    u.call_object_keys = {"inlineField"}
    src = "inlineField: string = 'x'"
    s = scoring.score_api_fidelity(u, _api(), source=src)
    assert "inlineField" in s.correct
    assert not s.hallucinated


# ── import scoring ────────────────────────────────────

def test_score_import_correct_module():
    u = scoring.ComponentUsage()
    u.has_import = True
    u.import_module = "@ohos.testlib_xyz.VvCard"
    api = _api()
    s = scoring.score_import(u, "custom:testlib_xyz", api)
    assert s.correct
    assert s.expected_module == "@ohos.testlib_xyz.VvCard"


def test_score_import_missing():
    u = scoring.ComponentUsage()
    s = scoring.score_import(u, "custom:testlib_xyz", _api())
    assert not s.correct
    assert "缺失" in s.reason


def test_score_import_stem_variant_tolerated():
    u = scoring.ComponentUsage()
    u.has_import = True
    u.import_module = "../components/VvCard"
    s = scoring.score_import(u, "custom:testlib_xyz", _api())
    assert s.correct  # tail segment VvCard matches


def test_score_import_wrong_module():
    u = scoring.ComponentUsage()
    u.has_import = True
    u.import_module = "@ohos.testlib_xyz.OtherCard"
    s = scoring.score_import(u, "custom:testlib_xyz", _api())
    assert not s.correct
    assert "模块不符" in s.reason


# ── call-form scoring ───────────────────────────────

def test_score_call_form_builder_chained_invalid():
    u = scoring.ComponentUsage()
    u.instantiated = True
    u.builder_chained = True
    api = _api(kind="builder")
    s = scoring.score_call_form(u, api)
    assert not s.correct
    assert "Builder" in s.reason


def test_score_call_form_builder_plain_ok():
    u = scoring.ComponentUsage()
    u.instantiated = True
    assert scoring.score_call_form(u, _api(kind="builder")).correct


def test_score_call_form_component_ok():
    u = scoring.ComponentUsage()
    u.instantiated = True
    u.builder_chained = True   # a @Component struct may be chained
    assert scoring.score_call_form(u, _api(kind="component")).correct


def test_score_call_form_not_instantiated():
    u = scoring.ComponentUsage()
    s = scoring.score_call_form(u, _api())
    assert not s.correct
    assert "未出现" in s.reason


# ── doc-spec parsing / extraction-layer scoring ─────

def test_parse_doc_api_extracts_attrs_events_kind(tmp_path):
    md = tmp_path / "VvCard.md"
    md.write_text(
        "# VvCard\n\n"
        "卡片组件。\n\n"
        "## 组件类型\n\n@Builder function VvCard(options: CardOptions)\n\n"
        "## 属性\n\n### title\n\n卡片标题。\n\n### imageUrl\n\n图片地址。\n\n"
        "## 事件\n\n### onClick\n\n点击回调。\n",
        encoding="utf-8",
    )
    attrs, events, kind = scoring.parse_doc_api(md)
    assert attrs == {"title", "imageUrl"}
    assert events == {"onClick"}
    assert kind == "builder"


def test_parse_doc_api_missing_file(tmp_path):
    attrs, events, kind = scoring.parse_doc_api(tmp_path / "nope.md")
    assert attrs == set()
    assert events == set()
    assert kind == "unknown"


def test_parse_doc_api_fallback_kind_from_description(tmp_path):
    md = tmp_path / "X.md"
    md.write_text("# X\n\n（@CustomDialog 组件）用于弹窗。\n\n## 属性\n\n### content\n",
                  encoding="utf-8")
    attrs, events, kind = scoring.parse_doc_api(md)
    assert kind == "custom_dialog"
    assert attrs == {"content"}


def test_score_doc_vs_source(tmp_path):
    md = tmp_path / "VvCard.md"
    md.write_text("## 组件类型\n@Builder function VvCard()\n"
                  "## 属性\n### title\n### ghostAttr\n", encoding="utf-8")
    api = _api(kind="builder", attributes=["title", "imageUrl"])
    s = scoring.score_doc_vs_source(md, api, source="")
    assert s.doc_attrs == {"title", "ghostAttr"}
    assert s.kind_correct
    assert s.missing == {"imageUrl"}
    assert "ghostAttr" in s.hallucinated  # in the doc, absent from source, and not anchored
    assert s.coverage == pytest.approx(1 - 1 / 2)
    assert s.precision == pytest.approx(1 - 1 / 2)
