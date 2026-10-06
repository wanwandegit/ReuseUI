"""Pure-function tests for the recognition layer (eval_recognition): page-tree synthesis
and hit classification.

eval_recognition evaluates the end-to-end "design sketch to kg_component" recognition and
matching layer (two LLM calls per case). This file covers only the zero-LLM pure functions:
_build_page_tree's page-tree construction (structurally identical to the parsing output,
with fair geometric guards) and _classify's hit classification.
"""

import sys
from pathlib import Path

import pytest

_RAG_ROOT = Path(__file__).resolve().parent.parent
if str(_RAG_ROOT) not in sys.path:
    sys.path.insert(0, str(_RAG_ROOT))

from eval_custom_lib import dataset, eval_recognition  # noqa: E402


def _case(**kw) -> dataset.EvalCase:
    c = dataset.EvalCase(
        candidate_id="c1", component="VvCard", display_name="卡片展示",
        group="cards_content", category="card", adaptation_note="", dependency_decoupling="",
    )
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def test_build_page_tree_structure():
    c = _case()
    tree = eval_recognition._build_page_tree(c, "[卡片](圆角矩形)", 360, 640)
    assert tree["_class"] == "artboard"
    assert tree["semantic_label"] == "[页面]"
    node = tree["layers"][0]
    assert node["_class"] == "group"
    assert node["semantic_label"] == "[卡片](圆角矩形)"
    # The component node spans the whole page: its geometric center sits exactly on the
    # lower-half boundary, so bottom-navigation candidates are not wrongly dropped by the
    # geometric guard.
    assert node["y"] == 0 and node["height"] == 640
    assert node["y"] + node["height"] / 2 >= 640 * 0.5
    # The subtree's text layer exists and carries the spec text, the equivalent of
    # visible text in a real design sketch.
    text_layer = node["layers"][0]
    assert text_layer["_class"] == "text"
    assert "VvCard" not in text_layer["text"]  # spec_text uses display_name, never the component name (no answer leak)


def test_build_page_tree_spec_text_uses_display_name():
    c = _case(display_name="通用卡片", component="VvCard")
    tree = eval_recognition._build_page_tree(c, "", 100, 100)
    assert "通用卡片" in tree["layers"][0]["layers"][0]["text"]
    assert "VvCard" not in tree["layers"][0]["layers"][0]["text"]


def test_classify_exact_hit():
    tree = eval_recognition._build_page_tree(_case(), "", 100, 100)
    tree["layers"][0]["kg_component"] = "VvCard"
    kind, got = eval_recognition._classify(tree, "VvCard")
    assert kind == "exact_hit" and got == "VvCard"


def test_classify_mislabeled():
    tree = eval_recognition._build_page_tree(_case(), "", 100, 100)
    tree["layers"][0]["kg_component"] = "VvOtherCard"
    kind, got = eval_recognition._classify(tree, "VvCard")
    assert kind == "mislabeled" and got == "VvOtherCard"


def test_classify_no_hit():
    tree = eval_recognition._build_page_tree(_case(), "", 100, 100)
    kind, got = eval_recognition._classify(tree, "VvCard")
    assert kind == "no_hit" and got == ""


def test_run_skips_when_lib_not_registered(monkeypatch):
    monkeypatch.setattr(dataset, "lib_registered", lambda lib: False)
    res = eval_recognition.run(lib_name="vcl", limit=1)
    assert res["summary"]["lib_not_registered"] == 1
    assert res["summary"]["evaluated"] == 0
    assert all(r.get("skipped") for r in res["details"])
