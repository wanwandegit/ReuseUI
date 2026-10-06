"""Unit tests for _ensure_export: a component file's struct must carry export,
otherwise a page importing it fails with "File ... is not a module".
"""

import sys
from pathlib import Path

import pytest

# Make the Agent package importable (tests/ sits under the project root)
_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.generation.processor import _ensure_export  # noqa: E402


def test_adds_export_to_plain_struct():
    code = "@Component\nstruct LoginForm {\n  build() {}\n}\n"
    out = _ensure_export(code)
    assert "@Component\nexport struct LoginForm {" in out
    # export must not be duplicated
    assert out.count("export struct") == 1


def test_keeps_existing_export_unchanged():
    code = "@Component\nexport struct StatusBarComp {\n  build() {}\n}\n"
    out = _ensure_export(code)
    assert out == code


def test_handles_component_with_args():
    code = "@Component\nstruct Comp {\n  build() {}\n}\n"
    out = _ensure_export(code)
    assert "export struct Comp {" in out


def test_preserves_indentation():
    code = "@Component\n  struct IndentedComp {\n    build() {}\n  }\n"
    out = _ensure_export(code)
    assert "@Component\n  export struct IndentedComp {" in out


def test_handles_blank_line_between_decorator_and_struct():
    code = "@Component\n\nstruct Comp {\n  build() {}\n}\n"
    out = _ensure_export(code)
    assert "export struct Comp {" in out


def test_does_not_touch_non_component_struct():
    # a struct without the @Component decorator is left unchanged
    code = "struct PlainStruct {\n  x: number = 0\n}\n"
    out = _ensure_export(code)
    assert out == code


def test_multiple_structs_all_get_export():
    code = (
        "@Component\nstruct A {\n  build() {}\n}\n"
        "@Component\nexport struct B {\n  build() {}\n}\n"
        "@Component\nstruct C {\n  build() {}\n}\n"
    )
    out = _ensure_export(code)
    assert "export struct A {" in out
    assert "export struct B {" in out
    assert "export struct C {" in out
    assert out.count("export struct") == 3


def test_real_world_loginform_regression():
    """A real output fragment: a LoginForm section emitted without export."""
    code = (
        "// 登录表单区\n"
        "@Component\n"
        "struct LoginFormSection {\n"
        "  @State login: string = ''\n"
        "  build() {}\n"
        "}\n"
    )
    out = _ensure_export(code)
    assert "export struct LoginFormSection {" in out
