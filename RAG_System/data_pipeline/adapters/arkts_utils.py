"""Pure ArkTS helper functions (no tree-sitter, no AST).

Common helpers split out of arkts_adapter.py that are unrelated to rule-based
extraction, reused by the distillation chain:

- `_extract_brace_block`: pure brace matching (it skips braces inside string
  literals); slicer.py / index.py use it to slice Options/interface/enum/struct
  blocks.
- `_kind_display` / `_kind_call_hint`: declaration kind to Chinese description
  and call-style hint; docs_template.py / distill_adapter.py use them when
  rendering the "component kinds" section.

Why they live in a separate module: the extraction chain needs these pure
functions but not the tree-sitter AST path of the rule extractor
`arkts_adapter`, which stays available for evaluation as a ground-truth oracle.
Keeping them here lets slicer/index/docs_template/distill_adapter reuse a single
brace-matching helper without importing the whole of arkts_adapter (and its
tree-sitter dependency).
"""

from __future__ import annotations


def _extract_brace_block(text: str, open_idx: int, max_len: int = 6000) -> str:
    """Extract block content from the position of '{' to its matching '}'
    (skipping braces inside string literals)."""
    depth = 0
    quote: str | None = None
    i = open_idx
    end = min(len(text), open_idx + max_len)
    while i < end:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ('"', "'", "`"):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i]
        i += 1
    return text[open_idx + 1 : end]


def _kind_display(kind: str) -> str:
    """Declaration kind to Chinese description (written into the first paragraph
    of the document and the "component kinds" section, so the model can decide
    how to call it)."""
    return {
        "builder": "@Builder function",
        "component": "@Component struct",
        "custom_dialog": "@CustomDialog struct",
        "element": "HTML 自定义元素",
        "react": "React 函数组件",
        "reexport": "re-export 组件",
        "unknown": "未知声明形式",
    }.get(kind, kind or "@Builder function")


def _kind_call_hint(kind: str) -> str:
    """Declaration kind to call-style hint. The element/react/unknown hints serve
    distillation of non-ArkTS libraries."""
    if kind == "component":
        return "用 @Component 装饰的 struct，在 build() 中直接实例化 `CompName()`，可链式设置属性。"
    if kind == "custom_dialog":
        return "用 @CustomDialog 装饰的 struct，通过 CustomDialogController 弹窗展示。"
    if kind == "element":
        return "HTML 自定义元素（reference-only）：不可直接 import，需读取本 API 文档在 ArkTS 中重新实现等价组件。"
    if kind == "react":
        return ("React 函数组件（reference-only）：原生以 JSX 调用 `<Name prop={...} onXxx={...} />`，"
                "属性经 props 对象传入；本库不 1:1 编译进工程，需读取本 API 文档在 ArkUI 中重新实现等价组件。")
    if kind == "unknown":
        return "声明形式未知，按本文档属性配置使用；无法确定时参照同类组件调用方式。"
    # builder / reexport -> call the @Builder function directly
    return "用 @Builder 装饰的全局函数，在 build() 中直接调用 `CompName({...参数})`，返回 void，不能链式 .width()/.height()/.position()。"
