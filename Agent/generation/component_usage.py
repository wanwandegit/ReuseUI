"""Track component-library usage in generated ArkTS code.

Scan a generated code tree and count the components actually used, split by category:
- official ArkUI components (Button, Text, Stack and so on)
- custom-library components (external libraries such as @ohos.<lib>., whose prefix is
  read dynamically from custom_libs.json)
- LLM-generated components (export struct definitions)

Usage:
  from Agent.generation.component_usage import track_component_usage
  report = track_component_usage(code_tree).to_dict()
  # accumulate into the final summary layer: report.record_components(report)
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from pathlib import Path
from typing import Optional

from Agent.generation.models import CodeBlockNode

log = logging.getLogger(__name__)

# Official built-in ArkUI component names (kept in sync with prompt_builder.ARKUI_RESERVED_NAMES,
# plus a few extra common components that do not clash)
ARKUI_COMPONENTS: frozenset[str] = frozenset({
    "Badge", "Navigation", "NavBar", "NavRouter", "List", "Grid", "GridItem",
    "Row", "Column", "Stack", "Flex", "Scroll", "ScrollBar", "Tabs", "TabBar",
    "TabContent", "ListItem", "ListItemGroup", "Text", "Image", "Button",
    "TextInput", "TextArea", "Search", "Checkbox", "Radio", "Switch", "Slider",
    "Progress", "LoadingProgress", "Panel", "Dialog", "Menu", "MenuItem",
    "MenuDivider", "Select", "Picker", "DatePicker", "TimePicker",
    "TextPicker", "CalendarPicker", "Rating", "Toggle", "Counter",
    "AlphabetIndexer", "Refresh", "Span", "ContainerSpan", "SymbolGlyph",
    "Video", "Web", "Canvas", "Shape", "Circle", "Ellipse", "Line",
    "Polyline", "Polygon", "Path", "Rect", "ImageSpan", "RichText",
    "Measurable", "Blank", "Divider", "Gauge",
    "PatternLock", "PluginComponent", "QRCode", "RadioGroup",
    "RemoteWindow", "Sheet", "SideBarContainer", "Stepper", "StepperItem",
    "TextClock", "TextTimer", "XComponent", "FormComponent", "WaterFlow",
    # Extra: common ArkUI components that do not clash
    "ColumnSplit", "RowSplit", "RelativeContainer", "CheckboxGroup",
    "MenuItemGroup", "NavDestination", "NavPathStack",
    "AlphabetIndexer", "BindContent", "CustomDialog", "DialogController",
    "Animatable", "AttributeChanger", "StateStyles", "TransitionEffect",
    "GeometryTransition", "MotionPath",
})

# Custom-library import prefixes (the LLM writes the path injected by the knowledge graph,
# and _rewrite_library_imports rewrites it later). Prefixes are read dynamically from
# custom_libs.json rather than hard-coded per library, matching the fallback contract of
# processor._load_custom_lib_config: an @ohos.<lib>. prefix plus a ../<lib>/ rewrite path.
def _custom_lib_prefixes() -> tuple[str, ...]:
    """Read the custom-library import prefixes (@ohos.<lib>.) from the registry."""
    try:
        import json as _json
        _rag = Path(__file__).resolve().parent.parent.parent / "RAG_System"
        data = _json.loads((_rag / "data_pipeline" / "custom_libs.json").read_text(encoding="utf-8"))
        return tuple(
            f"@ohos.{lib['name']}."
            for lib in data.get("libraries", [])
            if lib.get("name")
        )
    except Exception:
        return ()


def _custom_lib_rewritten_paths() -> tuple[str, ...]:
    """Read the rewritten local path prefixes (../<lib>/) from the registry."""
    try:
        import json as _json
        _rag = Path(__file__).resolve().parent.parent.parent / "RAG_System"
        data = _json.loads((_rag / "data_pipeline" / "custom_libs.json").read_text(encoding="utf-8"))
        return tuple(
            f"../{lib['name']}/"
            for lib in data.get("libraries", [])
            if lib.get("name")
        )
    except Exception:
        return ()

# Match a component call, CapWord( or CapWord({
_COMPONENT_CALL_RE = re.compile(
    r"(?<![.\w])"           # not preceded by . or a word character
    r"([A-Z]\w*)"           # name starting with an uppercase letter
    r"(?:\s*\(\s*\{|\s*\()" # immediately followed by ( or ({
)

# Match an import { A, B } from '...' statement
_IMPORT_RE = re.compile(r"import\s*\{([^}]+)\}\s*from\s*['\"]([^'\"]+)['\"]")

# Match export struct X
_EXPORT_STRUCT_RE = re.compile(r"export\s+struct\s+(\w+)")

# Match a @Component-decorated struct (not necessarily exported)
_COMPONENT_STRUCT_RE = re.compile(r"@Component\s*\n\s*(?:export\s+)?struct\s+(\w+)")


class ComponentUsageReport:
    """Report of component usage."""

    def __init__(self) -> None:
        # {component name: {count: int, files: set[str]}}
        self.official: dict[str, dict] = {}
        self.custom_lib: dict[str, dict] = {}
        self.generated: dict[str, dict] = {}
        # library name -> components used (for quick browsing)
        self.libs_used: dict[str, set[str]] = defaultdict(set)

    def to_dict(self) -> dict:
        """Convert to a serializable dict for JSON logging."""
        def _fmt(d: dict) -> dict:
            return {k: {"count": v["count"], "files": sorted(v["files"])}
                    for k, v in sorted(d.items())}
        return {
            "official": _fmt(self.official),
            "custom_lib": _fmt(self.custom_lib),
            "generated": _fmt(self.generated),
        }

    @property
    def total_components(self) -> int:
        """Number of distinct components used (deduplicated)."""
        return len(self.official) + len(self.custom_lib) + len(self.generated)

    @property
    def total_calls(self) -> int:
        """Total number of component call sites."""
        return (
            sum(v["count"] for v in self.official.values())
            + sum(v["count"] for v in self.custom_lib.values())
            + sum(v["count"] for v in self.generated.values())
        )


def track_component_usage(root: CodeBlockNode) -> ComponentUsageReport:
    """Scan an entire code tree and count component usage.

    Args:
        root: the root node of the code tree (CodeBlockNode)

    Returns:
        a populated ComponentUsageReport object
    """
    report = ComponentUsageReport()

    # Collect every code segment to scan (node generated_code plus component files)
    code_segments: list[tuple[str, str]] = _collect_code_segments(root)

    # The set of custom components known globally (export struct definitions)
    known_custom_components: set[str] = set()
    for code, _fname in code_segments:
        for m in _EXPORT_STRUCT_RE.finditer(code):
            known_custom_components.add(m.group(1))
        # Also scan @Component structs, which may not be exported
        for m in _COMPONENT_STRUCT_RE.finditer(code):
            known_custom_components.add(m.group(1))

    # Scan each segment's import statements to map component name -> module
    imported_components: dict[str, str] = {}  # component name -> module path
    imported_lib_components: dict[str, str] = {}  # library component name -> library name
    for code, _fname in code_segments:
        for m in _IMPORT_RE.finditer(code):
            names_str = m.group(1)  # "A, B" or "X as Y, Z"
            module = m.group(2)     # "@ohos.movieapp.StatusBar" or "../components/Name"
            for name in (n.strip() for n in names_str.split(",")):
                if not name:
                    continue
                # Handle the import { X as Y } alias: the code calls Y, while X is the library component's original name
                if " as " in name:
                    original, alias = (p.strip() for p in name.split(" as ", 1))
                else:
                    original = alias = name
                imported_components[alias] = module
                # Decide whether this is a custom-library component
                if module.startswith(_custom_lib_prefixes()):
                    # @ohos.<lib>.Component -> lib=<lib>, component=Component
                    parts = module.split(".")
                    lib_name = parts[1] if len(parts) >= 2 else "custom"
                    imported_lib_components[alias] = lib_name
                    report.libs_used[lib_name].add(original)
                elif any(module.find(p) != -1 for p in _custom_lib_rewritten_paths()):
                    # Rewritten path ../<lib>/Name -> take the library name from the path segment
                    lib_name = Path(module).parent.name
                    imported_lib_components[alias] = lib_name
                    report.libs_used[lib_name].add(original)

    # Scan component calls in the code
    for code, fname in code_segments:
        for m in _COMPONENT_CALL_RE.finditer(code):
            comp_name = m.group(1)
            if not _is_component_call(code, m.start()):
                continue
            _record_usage(
                comp_name, fname, report,
                imported_components, imported_lib_components,
                known_custom_components,
            )

    # Aggregate library usage: lib -> component names
    return report


def _collect_code_segments(root: CodeBlockNode) -> list[tuple[str, str]]:
    """Recursively collect all generated code segments and their file names"""
    segments: list[tuple[str, str]] = []
    _collect(root, segments)
    return segments


def _collect(node: CodeBlockNode, out: list[tuple[str, str]]) -> None:
    """Recursively collect code from a node and its children"""
    if node.generated_code:
        fname = node.file_path or f"{node.name}.ets"
        out.append((node.generated_code, fname))
    for filename, code in node.component_files.items():
        out.append((code, filename))
    for child in node.children:
        _collect(child, out)


def _is_component_call(code: str, match_start: int) -> bool:
    """Decide whether a match position is really a component call (not a property name or type annotation).

    Heuristics:
    - preceded by . -> chained property call, skip (for example .width())
    - preceded by : -> type annotation, skip
    - preceded by @ -> decorator, skip
    - preceded by new -> constructor, skip
    """
    if match_start == 0:
        return True
    prev_char = code[match_start - 1]
    # Chained calls such as .width() and .height()
    if prev_char == ".":
        return False
    # :Button type annotation
    if prev_char == ":":
        return False
    # @Component decorator
    if prev_char == "@":
        return False
    # The previous character is a word character (part of a method name)
    if prev_char.isalnum() or prev_char == "_":
        return False
    return True


def _record_usage(
    comp_name: str, fname: str, report: ComponentUsageReport,
    imported_components: dict[str, str],
    imported_lib_components: dict[str, str],
    known_custom_components: set[str],
) -> None:
    """Classify a component call and record it in the report"""
    target: dict[str, dict] | None = None

    # 1. Check whether it is a custom-library component
    if comp_name in imported_lib_components:
        target = report.custom_lib
    # 2. Check whether it is an LLM-generated component (export struct)
    elif comp_name in known_custom_components:
        target = report.generated
    # 3. Check whether it is an official ArkUI component
    elif comp_name in ARKUI_COMPONENTS:
        target = report.official
    # 4. Fall back to the import: names imported from @kit.ArkUI or @ohos also count as official
    elif comp_name in imported_components:
        mod = imported_components[comp_name]
        if mod.startswith(("@kit.ArkUI", "@ohos.")):
            target = report.official

    if target is not None:
        if comp_name not in target:
            target[comp_name] = {"count": 0, "files": set()}
        target[comp_name]["count"] += 1
        target[comp_name]["files"].add(fname)
