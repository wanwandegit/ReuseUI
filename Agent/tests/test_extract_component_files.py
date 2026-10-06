"""Tests for _extract_component_files: both the single-block and two-block formats yield code.

A model sometimes emits a two-block form: an empty component_file block followed by an
arkts block holding the code. A regex that read only the component_file block matched
empty content and wrote a zero-byte component file, so the page's import failed with
"is not a module" and the repair pass could not fix it within three rounds. The extractor
must therefore fall back to the following arkts block when the component_file block is empty.
"""

import sys
from pathlib import Path

import pytest

_PROJ_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJ_ROOT))

from Agent.generation.processor import _extract_component_files  # noqa: E402


# ── one-block ─
SINGLE_BLOCK = """\
```arkts
@Entry
@Component
struct Page {
  build() {}
}
```

```component_file:Foo.ets
@Component
export struct Foo {
  build() {}
}
```
"""


def test_single_block_format():
    cf = _extract_component_files(SINGLE_BLOCK)
    assert "Foo.ets" in cf
    assert "export struct Foo" in cf["Foo.ets"]
    assert len(cf) == 1


# ── two-block (real format) ─────
TWO_BLOCK = """\
```arkts
@Entry
@Component
struct Page {
  build() {}
}
```

```component_file:PlaybackControlBar.ets
```
```arkts
@Component
struct IconGroupLayer2 {
  build() {
    Stack() {
      Column().width('100%')
    }
  }
}
```
```component_file:WelcomeHeading.ets
```
```arkts
@Component
export struct WelcomeHeading {
  build() {}
}
```
"""


def test_two_block_format():
    cf = _extract_component_files(TWO_BLOCK)
    assert set(cf.keys()) == {"PlaybackControlBar.ets", "WelcomeHeading.ets"}
    # the key point: the two-block form must not yield empty content
    assert cf["PlaybackControlBar.ets"], "PlaybackControlBar 内容不应为空"
    assert cf["WelcomeHeading.ets"], "WelcomeHeading 内容不应为空"
    assert "struct IconGroupLayer2" in cf["PlaybackControlBar.ets"]
    assert "export struct WelcomeHeading" in cf["WelcomeHeading.ets"]


def test_two_block_not_empty():
    """Core assertion: the code extracted from the two-block form is longer than zero."""
    cf = _extract_component_files(TWO_BLOCK)
    for name, code in cf.items():
        assert len(code) > 0, f"{name} 提取为空（0 字节文件 bug 回归）"


# ── mixed formats ─────
MIXED = """\
```component_file:A.ets
@Component
export struct A { build() {} }
```
```component_file:B.ets
```
```arkts
@Component
export struct B { build() {} }
```
"""


def test_mixed_formats():
    cf = _extract_component_files(MIXED)
    assert set(cf.keys()) == {"A.ets", "B.ets"}
    assert "export struct A" in cf["A.ets"]
    assert "export struct B" in cf["B.ets"]
    assert len(cf["B.ets"]) > 0


# ── degenerate case ───
def test_two_block_no_following_code():
    text = "```component_file:Empty.ets\n```\n后面没有代码块，只有文字说明"
    cf = _extract_component_files(text)
    # A valid file name with empty content is still recorded, and _ensure_export backstops it.
    assert "Empty.ets" in cf
    assert cf["Empty.ets"] == ""


def test_filename_validation():
    """Skip file names containing non-ASCII characters or path traversal."""
    text = "```component_file:../evil.ets\n```\n```arkts\nx\n```"
    cf = _extract_component_files(text)
    assert "../evil.ets" not in cf
    assert cf == {} or all(not k.startswith(".") for k in cf)
