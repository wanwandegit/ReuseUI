"""Tests for the custom component-library registration CLI: type detection, subprocess env
construction and registry updates.

register_lib.py is the single entry point that brings a custom component library into the
knowledge graph system (NAMESPACE=custom:<lib>, the sole basis for cross-library isolation).
detect_type and build_env are pure functions. After stubbing
registry.DEFAULT_REGISTRY_PATH, update_registry can be checked without a real knowledge
graph service: re-registering a library replaces the old entry, components are sorted and
deduplicated, and a missing namespace falls back to custom:<name>.
"""

import sys
from pathlib import Path

import pytest

_RAG_ROOT = Path(__file__).resolve().parent.parent
if str(_RAG_ROOT) not in sys.path:
    sys.path.insert(0, str(_RAG_ROOT))

from data_pipeline import register_lib  # noqa: E402
from data_pipeline.adapters import registry  # noqa: E402


# ── detect_type ───────────────────────────────────────────

def test_detect_type_arkts(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "Foo.ets").write_text("export struct Foo {}", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "arkts"


def test_detect_type_dts(tmp_path):
    (tmp_path / "lib.d.ts").write_text("declare module", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "dts"


def test_detect_type_html(tmp_path):
    (tmp_path / "index.html").write_text("<div/>", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "html"


def test_detect_type_fallback_md(tmp_path):
    (tmp_path / "README.md").write_text("# lib", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "md"


def test_detect_type_ets_beats_dts(tmp_path):
    (tmp_path / "x.d.ts").write_text("declare", encoding="utf-8")
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "Y.ets").write_text("export struct Y {}", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "arkts"


def test_detect_type_generic(tmp_path):
    (tmp_path / "Card.vue").write_text("<template></template>", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "generic"


def test_detect_type_generic_beats_readme_md(tmp_path):
    # A repository in any language often ships a README.md, so a README must not make
    # detection return md (md means "already a doc-spec").
    (tmp_path / "Card.jsx").write_text("export default () => null", encoding="utf-8")
    (tmp_path / "README.md").write_text("# lib", encoding="utf-8")
    assert register_lib.detect_type(tmp_path) == "generic"


# ── build_env ─────────────────────────────────────────────

def test_build_env_namespace_and_graph(tmp_path):
    env = register_lib.build_env("mylib", "custom:mylib", tmp_path)
    assert env["NAMESPACE"] == "custom:mylib"
    assert env["GRAPH_NAME"] == "arkui-mylib"
    assert env["DOCS_ROOT"] == str(tmp_path)
    assert env["GRAPH_DIR"] == "data_pipeline/graph_data"
    assert Path(env["CSV_DIR"]).name == "structure_csv"
    assert "arkui-mylib" in env["CSV_DIR"]


# ── update_registry / registry semantics ─────────────────

def test_update_registry_first_register_and_reregister(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "DEFAULT_REGISTRY_PATH", tmp_path / "custom_libs.json")
    register_lib.update_registry(
        lib_name="demo", namespace="custom:demo", source="D:/libs/demo",
        components=["Zed", "Alpha", "Zed"], overrides=["Button"], include=["Foo.ets"],
    )
    reg = registry.load_registry()
    libs = [l for l in reg["libraries"] if l["name"] == "demo"]
    assert len(libs) == 1
    lib = libs[0]
    assert lib["components"] == ["Alpha", "Zed"]          # sorted and deduplicated
    assert lib["overrides_official"] == ["Button"]
    assert lib["include"] == ["Foo.ets"]
    assert lib["namespace"] == "custom:demo"

    # Re-registering the same library replaces the old entry instead of accumulating it.
    register_lib.update_registry(
        lib_name="demo", namespace="custom:demo", source="D:/libs/demo2",
        components=["NewComp"], overrides=[], include=[],
    )
    reg = registry.load_registry()
    libs = [l for l in reg["libraries"] if l["name"] == "demo"]
    assert len(libs) == 1
    assert libs[0]["components"] == ["NewComp"]
    assert libs[0]["source"] == "D:/libs/demo2"


def test_update_registry_keeps_other_libs(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "DEFAULT_REGISTRY_PATH", tmp_path / "custom_libs.json")
    register_lib.update_registry("a", "custom:a", "s", ["Ca"], [], [])
    register_lib.update_registry("b", "custom:b", "s", ["Cb"], [], [])
    names = sorted(l["name"] for l in registry.load_registry()["libraries"])
    assert names == ["a", "b"]


def test_components_by_namespace_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "DEFAULT_REGISTRY_PATH", tmp_path / "custom_libs.json")
    reg = {"libraries": [
        {"name": "vcl", "namespace": "custom:vcl", "components": ["VvCard", "VvTabs"]},
        {"name": "other", "components": ["Chip"]},   # missing namespace falls back to custom:<name>
    ]}
    registry.save_registry(reg)
    by_ns = registry.components_by_namespace()
    assert by_ns["custom:vcl"] == {"VvCard", "VvTabs"}
    assert by_ns["custom:other"] == {"Chip"}
