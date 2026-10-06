"""Compilation-stage tests: error parsing and deterministic rule-layer repair.

Rule-layer invariant: rule repairs cost no LLM calls and are fully deterministic;
only what the rules cannot fix goes to the LLM tool repair. Covers:
- ProjectCompiler._parse_errors: the three hvigor output formats, same-position
  deduplication, relative-path normalization
- _build_command: the Windows .bat suffix and the posix behavior
- CompileFixer rule layer (all offline, no LLM): fence cleanup, over-long hex
  truncation, API spelling correction, gradient-to-flat-color degradation,
  @Prop backgroundColor conflict rename, page import completion
"""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.compilation.compiler import ProjectCompiler  # noqa: E402
from Agent.compilation.fixer import CompileFixer  # noqa: E402
from Agent.compilation.models import CompileError  # noqa: E402
from Agent.arkts_sanitize import escape_multiline_string_literals  # noqa: E402


def _compiler():
    info = SimpleNamespace(
        hvigor_path=Path("tool/hvigorw"),
        node_path=Path("node/node.exe"),
        oh_sdk_path=Path("sdk/openharmony"),
        ohpm_path=Path("tool/ohpm"),
        oh_sdk_version="5.0.0",
    )
    return ProjectCompiler(info)


def _fixer():
    return CompileFixer(None)


def _write(tmp_path, rel, content):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


# ── _parse_errors ─────────────────────────────────────────

def test_parse_errors_all_three_formats(tmp_path):
    c = _compiler()
    idx = tmp_path / "entry" / "src" / "main" / "ets" / "pages" / "Index.ets"
    bar = tmp_path / "entry" / "src" / "main" / "ets" / "components" / "Bar.ets"
    fwd = str(idx).replace("\\", "/")  # posix style, used by formats 2 and 3
    fwd_bar = str(bar).replace("\\", "/")
    out = "\n".join([
        f"ERROR: {idx}(15,5): ArkTS: Cannot find name 'Foo'",
        f"ets: file:///{fwd_bar}:20:7  ERROR Type mismatch",
        f"Error Message: Cannot find name 'Baz' At File: {fwd}:253:38",
    ])
    errs = c._parse_errors(out, tmp_path)
    assert len(errs) == 3
    assert errs[0].file_path == "entry/src/main/ets/pages/Index.ets"
    assert (errs[0].line, errs[0].column) == (15, 5)
    assert "Cannot find name 'Foo'" in errs[0].message
    assert errs[1].file_path == "entry/src/main/ets/components/Bar.ets"
    assert "Type mismatch" in errs[1].message
    assert errs[2].message == "Cannot find name 'Baz'"
    assert (errs[2].line, errs[2].column) == (253, 38)


def test_parse_errors_dedup_same_position(tmp_path):
    c = _compiler()
    fwd = str(tmp_path / "Index.ets").replace("\\", "/")
    out = (
        f"ERROR: {fwd}(15,5): ArkTS: Cannot find name 'Foo'\n"
        f"ets: file:///{fwd}:15:5  ERROR Cannot find name 'Foo'\n"
    )
    errs = c._parse_errors(out, tmp_path)
    assert len(errs) == 1
    assert errs[0].file_path == "Index.ets"


def test_parse_errors_clean_output(tmp_path):
    c = _compiler()
    assert c._parse_errors("BUILD SUCCESSFUL in 12s", tmp_path) == []


# ── _build_command ────────────────────────────────────────

def test_build_command_windows_appends_bat(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    c = _compiler()
    cmd = c._build_command()
    assert cmd[0].endswith(".bat")
    assert cmd[1:3] == ["--mode", "module"]


def test_build_command_posix_no_bat(monkeypatch):
    monkeypatch.setattr(os, "name", "posix")
    c = _compiler()
    assert c._build_command()[0].endswith("hvigorw")


# ── fixer rule layer ────────────────────────────────────

def test_fix_fence_leak_removes_first_line(tmp_path):
    p = _write(tmp_path, "entry/Foo.ets",
               "```component_file:Foo.ets\n@Entry\n@Component\nexport struct Foo {\n  build() {}\n}\n")
    _fixer()._fix_fence_leak(tmp_path)
    text = p.read_text(encoding="utf-8")
    assert not text.startswith("```")
    assert "@Entry" in text


def test_fix_fence_leak_no_fence_unchanged(tmp_path):
    content = "@Component\nexport struct Bar {\n  build() {}\n}\n"
    p = _write(tmp_path, "entry/Bar.ets", content)
    _fixer()._fix_fence_leak(tmp_path)
    assert p.read_text(encoding="utf-8") == content


def test_escape_multiline_string_literal_keeps_visual_line_break():
    source = "Text('Summer\nVibes')\nText('Rap Zone')\n// 'comment'\n"
    fixed = escape_multiline_string_literals(source)
    assert "Text('Summer\\nVibes')" in fixed
    assert "Text('Rap Zone')" in fixed
    assert "// 'comment'" in fixed


def test_fix_multiline_string_literal_rule(tmp_path):
    p = _write(tmp_path, "entry/Foo.ets", "Text('Summer\nVibes')\n")
    errors = [CompileError(
        file_path="entry/Foo.ets", line=1, column=13,
        message="Unterminated string literal.",
    )]
    _fixer()._fix_multiline_strings(tmp_path, errors)
    assert p.read_text(encoding="utf-8") == "Text('Summer\\nVibes')\n"


def test_fix_invalid_colors_truncates_long_hex(tmp_path):
    p = _write(tmp_path, "entry/C.ets",
               ".backgroundColor('#00002A0718')\n.fontColor('#123456789')\n.fill('#80FF0000')\n")
    _fixer()._fix_invalid_colors(tmp_path)
    text = p.read_text(encoding="utf-8")
    assert "#00002A0718" not in text
    assert "#00002A07" in text
    assert "#12345678" in text
    # a valid 8-digit ARGB is left alone
    assert "#80FF0000" in text


def test_fix_common_typos_corrects_api_names(tmp_path):
    p = _write(tmp_path, "entry/T.ets",
               ".alignItems(HorizontalAlignment.Center)\n.justifyContent(FlexAlignment.SpaceBetween)\n")
    _fixer()._fix_common_typos(tmp_path)
    text = p.read_text(encoding="utf-8")
    assert "HorizontalAlignment" not in text
    assert "HorizontalAlign.Center" in text
    assert "FlexAlign.SpaceBetween" in text


def test_fix_gradient_on_color_degrades_to_flat(tmp_path):
    src = ".fill({\n  angle: 180,\n  colors: [['#FF0000', 0.0], ['#00FF00', 1.0]]\n})\n"
    p = _write(tmp_path, "entry/G.ets", src)
    _fixer()._fix_gradient_on_color(tmp_path)
    text = p.read_text(encoding="utf-8")
    assert "angle" not in text
    assert ".fill('#FF0000')" in text


def test_fix_bgcolor_conflict_renames_prop(tmp_path):
    p = _write(tmp_path, "entry/components/FooCard.ets",
               "@Component\nexport struct FooCard {\n"
               "  @Prop backgroundColor: ResourceColor\n"
               "  build() {\n"
               "    Column().backgroundColor(this.backgroundColor)\n"
               "  }\n"
               "}\n")
    errs = [CompileError(
        file_path="entry/components/FooCard.ets", line=3, column=9,
        message="Property 'backgroundColor' in type 'FooCard' is not assignable "
                "to the same property in base type 'CommonMethod'")]
    _fixer()._fix_bgcolor_conflict(tmp_path, errs)
    text = p.read_text(encoding="utf-8")
    assert "@Prop backgroundColor" not in text
    assert "@Prop bgColor: ResourceColor" in text
    assert "this.bgColor" in text


def test_fix_bgcolor_conflict_no_error_noop(tmp_path):
    content = "@Component\nexport struct Bar {\n  @Prop backgroundColor: ResourceColor\n}\n"
    p = _write(tmp_path, "entry/components/Bar.ets", content)
    _fixer()._fix_bgcolor_conflict(tmp_path, [])
    assert p.read_text(encoding="utf-8") == content


def test_fix_missing_imports_adds_page_import(tmp_path):
    _write(tmp_path, "entry/src/main/ets/components/StatusBar.ets",
           "@Component\nexport struct StatusBar {\n  build() {}\n}\n")
    p = _write(tmp_path, "entry/src/main/ets/pages/Index.ets",
               "import { router } from '@ohos.router';\n"
               "\n"
               "@Entry\n@Component\nstruct Index {\n"
               "  build() {\n    StatusBar()\n  }\n"
               "}\n")
    _fixer()._fix_missing_imports(tmp_path)
    text = p.read_text(encoding="utf-8")
    assert "import { StatusBar } from '../components/StatusBar'" in text
    # an already imported router is not added again
    assert text.count("from '@ohos.router'") == 1


def test_fix_missing_imports_no_dirs_noop(tmp_path):
    _fixer()._fix_missing_imports(tmp_path)  # empty directory, must not raise
