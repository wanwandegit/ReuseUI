"""Language profile registry.

One profile per language, giving the LLM an "extraction-point hint" and the validator a
"declaration grep pattern". With lang="auto" the language is inferred per file from the
extension.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Language keys (the values of the lang parameter). "generic" is the any-text-language
# fallback: its discovery goes through manifest/LLM, not a regex profile.
ARKTS, DTS, HTML, MD, REACT, GENERIC = "arkts", "dts", "html", "md", "react", "generic"


def _tok(n: str) -> str:
    r"""Word-boundary token regex (lookarounds on both sides, so a prefix such as XxxYyy does
    not match).

    Note: the argument n is the placeholder `{n}` and must be returned as is; the validator
    replaces it via `.replace("{n}", re.escape(name))`, so calling re.escape here would turn it
    into `\{n\}` and break that replace.
    """
    return r"(?<![\w$])" + n + r"(?![\w$])"


@dataclass
class LanguageProfile:
    """Language profile: discovery patterns, extraction-point hint, and validator anchoring
    patterns.

    `{n}` is a placeholder in the patterns, replaced at runtime by re.escape(name).
    discovery_patterns are run with finditer, and group(1) is the component name.
    """

    name: str
    extensions: tuple
    extract_hint: str
    discovery_patterns: tuple = ()
    # Anchoring patterns ({n} placeholder)
    component_patterns: tuple = ()
    attr_patterns: tuple = ()
    event_patterns: tuple = ()
    type_patterns: tuple = ()


profiles: dict[str, LanguageProfile] = {
    ARKTS: LanguageProfile(
        name=ARKTS,
        extensions=(".ets",),
        extract_hint=(
            "提取点：@Builder export function / @Component struct 的 options interface 字段、"
            "@Prop 装饰字段、enum 枚举、on* 回调；实现体截断段可据实现推断 "
            "default（Options interface 无默认值，default 只能从实现体推断，推断不出就留空）/description/example。"
        ),
        discovery_patterns=(
            r"@Builder\b\s*(?:@\w+\s*\n\s*)*\s*export\s+function\s+([A-Z][A-Za-z0-9_]*)\b",
            r"@(?:Component|CustomDialog)\b\s*(?:@\w+\s*\n\s*)*(?:export\s+)?(?:struct|class)\s+([A-Z][A-Za-z0-9_]*)\b",
        ),
        component_patterns=(
            r"export\s+function\s+{n}\b",
            r"@(?:Component|CustomDialog)\b[^@]{0,200}?(?:struct|class)\s+{n}\b",
            r"(?:struct|class)\s+{n}\b",
        ),
        attr_patterns=(
            _tok("{n}"),
            r"\b{n}\s*[?:=]",
            r"set\s+{n}\s*\(",
            r"this\.{n}\b",
        ),
        event_patterns=(
            _tok("{n}"),
            r"\b{n}\s*[?:=]",
        ),
        type_patterns=(
            r"(?:export\s+)?(?:interface|enum|type)\s+{n}\b",
            r"declare\s+(?:interface|enum|type|class)\s+{n}\b",
        ),
    ),
    DTS: LanguageProfile(
        name=DTS,
        extensions=(".d.ts",),
        extract_hint=(
            ".d.ts 声明文件：提取 interface 的属性、方法签名、事件声明（on* 回调）、"
            "type 别名枚举与 enum 枚举。dts 无实现体，default 一律留空。"
        ),
        discovery_patterns=(
            r"(?:export\s+)?interface\s+([A-Z][A-Za-z0-9_]*)Attribute\s+extends\s+CommonAttribute\b",
        ),
        component_patterns=(
            r"interface\s+{n}Attribute\s+extends\s+CommonAttribute\b",
            r"declare\s+class\s+{n}\b",
            r"(?:export\s+)?interface\s+{n}\b",
        ),
        attr_patterns=(
            _tok("{n}"),
            r"\b{n}\s*[?:=]",
        ),
        event_patterns=(
            _tok("{n}"),
        ),
        type_patterns=(
            r"(?:export\s+)?(?:interface|enum|type)\s+{n}\b",
            r"declare\s+(?:interface|enum|type|class)\s+{n}\b",
        ),
    ),
    HTML: LanguageProfile(
        name=HTML,
        extensions=(".html", ".htm"),
        extract_hint=(
            "HTML 自定义元素库：提取自定义元素名（customElements.define 或 <x-xxx> 标签）、"
            "属性（setter / this.<prop> / 属性名）、@Event 或 addEventListener 事件、slot 插槽。"
            "该库为 reference-only：generation 时 LLM 会读本 API 文档在 ArkTS 里重新实现等价组件，"
            "因此 description 要写清行为语义，example 给 ArkTS 调用形态。"
        ),
        discovery_patterns=(
            r"customElements\.define\s*\(\s*['\"]([^'\"]+)['\"]",
            r"<template\s+[^>]*id\s*=\s*['\"]([^'\"]+)['\"]",
        ),
        component_patterns=(
            # The component name is the element tag (e.g. x-rating), matched whole, with no
            # x- prefix added
            r"customElements\.define\s*\(\s*['\"]{n}['\"]",
            r"<{n}\b",
        ),
        attr_patterns=(
            _tok("{n}"),
            r"this\.{n}\b",
            r"\b{n}\s*:",
            r"\b{n}\s*=\s*['\"]",
        ),
        event_patterns=(
            _tok("{n}"),
            r"addEventListener\s*\(\s*['\"]{n}['\"]",
        ),
        type_patterns=(
            r"(?:export\s+)?(?:interface|enum|type)\s+{n}\b",
        ),
    ),
    GENERIC: LanguageProfile(
        name=GENERIC,
        extensions=(),  # generic does not filter by extension (is_generic_source_file decides)
        extract_hint=(
            "任意语言 UI 组件库源码（reference-only）：识别该语言的组件声明形态（类/函数/"
            "结构体/Widget/View/Component/SFC 等顶层可复用声明），提取对外属性（props/构造参数/"
            "字段）、事件回调（on*/addEventListener/回调参数）、枚举与对象类型。该库不会 1:1 "
            "编译进工程，generation 会读本文档在 ArkUI 里等价重实现：description 必须写清行为"
            "语义，example 给 ArkTS 调用形态。"
        ),
        # No language-specific discovery/anchoring syntax: everything falls back to weak
        # anchoring by word-boundary token presence.
        discovery_patterns=(),
        component_patterns=(_tok("{n}"),),
        attr_patterns=(_tok("{n}"),),
        event_patterns=(_tok("{n}"),),
        type_patterns=(_tok("{n}"),),
    ),
    REACT: LanguageProfile(
        name=REACT,
        extensions=(".tsx", ".ts"),
        extract_hint=(
            "React/TSX 组件（reference-only）：识别组件声明形态（export default 函数组件 / "
            "const X = (props) => / forwardRef·memo 包装的组件；组件名与目录名或 default 导出同名），"
            "提取 props 接口（interface/type XxxProps）的属性字段（含必填/可选标记与 TS 类型）、"
            "on* 事件回调（签名如 (e) => void 或 MouseEventHandler<T>）、枚举与对象类型。"
            "该库不会 1:1 编译进工程，generation 会读本文档在 ArkUI 里等价重实现：description "
            "必须写清行为语义，example 给 ArkTS 调用形态。"
        ),
        discovery_patterns=(
            r"export\s+default\s+(?:function\s+)?([A-Z][A-Za-z0-9_]*)\b",
            r"export\s+(?:const|function)\s+([A-Z][A-Za-z0-9_]*)\b",
        ),
        component_patterns=(
            r"export\s+default\s+(?:function\s+)?{n}\b",
            r"(?:export\s+)?(?:const|function)\s+{n}\b",
            # Fallback existence check (the discovery layer already anchored the file by
            # directory/declaration): a React default export can be an alias (e.g.
            # input-number exporting TypedInputNumber as its default), so a word-boundary
            # token hit suffices; the distillation target list filters hallucinated names out.
            _tok("{n}"),
        ),
        attr_patterns=(
            _tok("{n}"),
            r"\b{n}\s*[?]?\s*:",
        ),
        event_patterns=(
            _tok("{n}"),
            r"\b{n}\s*[?]?\s*:",
        ),
        type_patterns=(
            r"(?:export\s+)?(?:interface|enum|type)\s+{n}\b",
            r"declare\s+(?:interface|enum|type|class)\s+{n}\b",
        ),
    ),
}


def detect_lang(ext: str) -> str:
    """Infer the language from the extension (used per file when lang='auto')."""
    ext = (ext or "").lower()
    if ext == ".ets":
        return ARKTS
    if ext == ".d.ts":
        return DTS
    if ext in (".tsx", ".ts"):
        return REACT
    if ext in (".html", ".htm"):
        return HTML
    return MD


def file_ext(path) -> str:
    """Return a file's normalized extension, giving `.d.ts` priority.

    `Path("foo.d.ts").suffix` returns `.ts` rather than `.d.ts` (a suffix splits at the last
    dot), which would misclassify a .d.ts declaration file as an unknown language and skip it
    during discovery; so check the full file name first.
    """
    name = str(getattr(path, "name", path)).lower()
    if name.endswith(".d.ts"):
        return ".d.ts"
    _, dot, ext = name.rpartition(".")
    return f".{ext}" if dot else ""


def detect_lang_for_file(path) -> str:
    """Infer the language from the file path rather than the bare suffix, so a .d.ts
    declaration file maps to DTS."""
    return detect_lang(file_ext(path))


def get_profile(name: str) -> LanguageProfile:
    prof = profiles.get(name)
    if not prof:
        raise ValueError(f"未知语言 profile: {name!r}（支持 {sorted(profiles)}）")
    return prof


def all_extensions() -> set:
    exts = set()
    for prof in profiles.values():
        exts.update(prof.extensions)
    return exts


# ── generic source-file filter (denylist) ─────────
# Generic applies no extension allowlist (that would lock the languages back down); it only
# excludes clearly non-source artifacts: images/media/fonts/archives/binaries plus
# docs/manifests/config. Markdown is excluded too (doc-spec documents are copied by
# markdown_adapter and are not source distillation).
GENERIC_NON_SOURCE_EXTS = frozenset({
    # Images / media
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".avif",
    ".mp3", ".mp4", ".wav", ".mov", ".webm",
    # Fonts
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
    # Documents / archives
    ".pdf", ".zip", ".gz", ".tar", ".7z", ".rar",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".md", ".markdown", ".rst", ".txt",
    # Config / manifest / lock / data
    ".json", ".yml", ".yaml", ".toml", ".ini", ".xml", ".csv", ".tsv", ".lock",
    # Binaries / build artifacts
    ".bin", ".exe", ".dll", ".so", ".dylib", ".wasm", ".map", ".min",
})

GENERIC_NON_SOURCE_NAMES = frozenset({
    "license", "licence", "readme", "changelog", "notice", "authors",
    "contributing", "codeowners", "makefile", "dockerfile", "cmakelists",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "composer.lock",
    "gemfile.lock", "package.json", "tsconfig.json", "vite.config",
    ".gitignore", ".gitattributes", ".npmrc", ".prettierrc",
})


def is_generic_source_file(path) -> bool:
    """Whether a file is a candidate source for generic distillation (pure extension/name
    test, no IO).

    Generic is the any-language fallback: the denylist excludes clearly non-source files and
    every other text file is a candidate. .ets/.d.ts/.html never reach the generic branch (the
    detection stage routes them first), so no special case is needed here.
    """
    name = str(getattr(path, "name", path)).lower()
    ext = str(getattr(path, "suffix", "")).lower()
    if ext in GENERIC_NON_SOURCE_EXTS:
        return False
    if name.startswith("."):
        return False
    if ".min." in name:
        return False
    for n in GENERIC_NON_SOURCE_NAMES:
        if name == n or name.startswith(n + "."):
            return False
    return True


# Built-in allowlist for the reference scan (collect_refs): ArkUI built-in components,
# system types, and TS global names. When one of these capitalized identifiers appears in a
# component call, a type annotation, or an XxxOptions position it is not an in-library
# reference and is not expanded into the transitive closure. Missing an entry only adds a few
# resolve-to-None misses that are discarded harmlessly, whereas wrongly listing an in-library
# component name would drop a real reference, so it is better to under-list and never list a
# library name here.
BUILTIN_IDENTIFIERS = frozenset({
    # ArkUI built-in components (commonly instantiated inside a component body)
    "Text", "Image", "Button", "Row", "Column", "Stack", "Flex", "Grid", "GridItem",
    "List", "ListItem", "ListItemGroup", "Scroll", "Swiper", "Tabs", "TabContent",
    "ForEach", "LazyForEach", "If", "Else", "TextInput", "TextArea", "Search", "Select",
    "Menu", "MenuItem", "Divider", "Blank", "RelativeContainer", "Navigation",
    "NavDestination", "NavRouter", "NavBar", "Toolbar", "ScrollBar", "Refresh",
    "Badge", "Progress", "LoadingProgress", "Slider", "Toggle", "Checkbox",
    "CheckboxGroup", "Radio", "Rating", "Counter", "DatePicker", "TimePicker",
    "TextPicker", "TextClock", "CalendarPicker", "AlphabetIndexer", "PatternLock",
    "QRCode", "Web", "Canvas", "CanvasRenderingContext2D", "Path", "Polygon",
    "Polyline", "Circle", "Ellipse", "Rect", "Shape", "Line", "Marquee", "Panel",
    "DataPanel", "Gauge", "Stepper", "StepperItem", "WaterFlow", "FlowItem",
    "GridRow", "GridCol", "SideBarContainer", "PullToRefresh", "SymbolGlyph",
    "SymbolSpan", "RichText", "Span", "ImageSpan", "Hyperlink",
    # ArkUI resource/size/style types (common in ": Xxx" annotations)
    "ResourceStr", "ResourceColor", "Resource", "PixelMap", "Length", "Dimension",
    "Color", "Padding", "Margin", "EdgeWidths", "BorderRadiuses", "SizeOptions",
    "ConstraintSizeOptions", "Position", "Offset", "FontWeight", "FontStyle",
    "FontColor", "TextAlign", "TextOverflow", "ImageFit", "ImageInterpolation",
    "Visibility", "FlexAlign", "ItemAlign", "LayoutDirection", "Axis", "Direction",
    "BackgroundBlurStyle", "ShadowOptions", "BlurStyle", "LinearGradient",
    "SweepGradient", "RadialGradient", "DrawContext", "BorderOptions",
    "LengthMetrics", "AlignRulesOption", "SafeAreaType", "Edge", "TextCase",
    "TextHeightStyle", "TextContentStyle", "TextInputType", "EnterKeyType",
    "CaretStyle", "InputType", "SelectOptions", "CommonAttribute",
    "CustomAttribute", "TextAttribute", "ImageAttribute", "ColumnAttribute",
    "RowAttribute", "StackAttribute",
    # TS/JS global names
    "Array", "Map", "Set", "Promise", "Record", "Partial", "Pick", "Omit", "Readonly",
    "Required", "Object", "String", "Number", "Boolean", "Function", "Symbol", "Date",
    "Math", "JSON", "RegExp", "Error", "WeakMap", "WeakSet", "LocalStorage",
    "AppStorage", "Environment", "CustomDialogController",
})