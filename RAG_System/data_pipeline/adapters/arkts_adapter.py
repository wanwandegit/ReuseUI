"""ArkTS tree-sitter extractor, kept only as an evaluation ground-truth oracle.

Production registration converts component libraries through the LLM only, so the rule-based
extraction here is not on that path: `register_lib.run_adapter` calls `distill_adapter`
uniformly. The tree-sitter AST extraction in this module serves only `ground_truth_api` in
`eval_custom_lib/scoring.py`, which parses the real API from adapted source to measure
deviation in the extraction layer.

The pure helpers (brace matching, kind display text) live in `arkts_utils.py` and are reused
by the conversion pipeline (slicer/index/docs_template/distill_adapter); this module re-exports
them for backward compatibility. New code should import from
`data_pipeline.adapters.arkts_utils` directly.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from data_pipeline.adapters import arkts_utils, docs_template as tmpl
from data_pipeline.adapters.arkts_utils import (  # noqa: F401  # backward-compatible re-export
    _extract_brace_block,
    _kind_call_hint,
    _kind_display,
)

# enum: `export enum ChipSize {` / `export enum AccessibilitySelectedType {`
_ENUM_RE = re.compile(r"export\s+enum\s+([A-Z][A-Za-z0-9_]*)\s*\{")

# field: `  label: LabelOptions;` / `  enabled?: boolean` / `  onClose?: () => void`
#       / `public type: 'tab' | 'capsule'` / `public multiply: boolean = false`
_FIELD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|readonly|static|declare)\s+)*"
    r"([A-Za-z_][A-Za-z0-9_]*)(\?)?\s*:\s*(.+?);?\s*$"
)

# Components/decorators (used on preprocessed text to decide whether a declaration is a component)
_DECORATOR_COMPONENT = ("@Component", "@CustomDialog")

# @Prop / @Link / @ObjectLink / @State decorators (used to extract struct input parameters)
_STRUCT_DECORATOR_RE = re.compile(
    r"@(?:Prop|PropRef|Link|ObjectLink|StorageProp|StorageLink|State|Watch)"
    r"(?:\([^)]*\))?\s*"
)

# A decorated field line inside a struct: @Prop name: type = default;
_STRUCT_FIELD_RE = re.compile(
    r"^\s*(?:@(?:Prop|PropRef|Link|ObjectLink|StorageProp|StorageLink|State)"
    r"(?:\([^)]*\))?\s*)*"
    r"(?:public\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*(\?)?\s*:\s*(.+?);?\s*$"
)


def _strip_comment(text: str) -> str:
    """Strip // line comments and /* */ block comments so they do not disturb parsing."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return text


def _ts_parse(text: str):
    """Parse with tree-sitter after the struct-to-class preprocessing. Returns the syntax tree."""
    import tree_sitter_typescript
    from tree_sitter import Language, Parser

    lang = Language(tree_sitter_typescript.language_typescript())
    parser = Parser(lang)
    tree = parser.parse(text.encode("utf-8"))
    return tree


def _preprocess(text: str) -> str:
    """ArkTS-to-TS preprocessing: rewrite `struct` declarations as `class`."""
    return re.sub(r"\bstruct\s+(?=[A-Z])", "class ", text)


def _has_decorator(text: str, decl_start: int, decorators) -> bool:
    """Check whether the lines before a declaration carry a component decorator (@Component/@CustomDialog/@Builder and similar)."""
    before = text[max(0, decl_start - 600) : decl_start]
    lines = [ln.strip() for ln in before.splitlines() if ln.strip()]
    # A decorator sits right before the declaration, so take the last 3 non-empty lines
    return any(any(d in ln for d in decorators) for ln in lines[-3:])


def _find_interface(text: str, name: str) -> str:
    """Find an interface/class definition by name and return its block contents (handles extends/implements clauses)."""
    m = re.search(
        r"(?:export\s+)?(?:interface|class)\s+"
        + re.escape(name)
        + r"(?:[^{]*)\{",
        text,
    )
    if not m:
        return ""
    return _extract_brace_block(text, m.end() - 1)


def _find_enum_values(text: str) -> list:
    """Extract the value list [(value, desc)] from an enum block's text."""
    values = []
    for m in re.finditer(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*[^,\n]*)?,?\s*$", text, re.M):
        v = m.group(1).strip()
        if v and v != "enum":
            values.append((v, ""))
    return values


def _find_enums(text: str) -> list:
    """Collect every export enum in the file: [(type_name, [(value, desc)])]"""
    enums = []
    for m in _ENUM_RE.finditer(text):
        name = m.group(1)
        block = _extract_brace_block(text, m.end() - 1)
        enums.append((name, _find_enum_values(block)))
    return enums


def _find_exported_types(text: str) -> list:
    """Collect every export interface / export class in the file (non-component classes) to
    supplement type information.

    Returns [(type_name, [(value, desc)])], the same shape as enums, used for the types
    section. Excludes classes decorated with @Component/@CustomDialog, {Name}Options classes,
    and utility classes.
    """
    types = []
    seen = set()
    for m in re.finditer(
        r"export\s+(?:interface|class)\s+([A-Z][A-Za-z0-9_]*)(?:[^{]*)\{",
        text,
    ):
        name = m.group(1)
        if name in seen:
            continue
        seen.add(name)
        # Exclude xxxOptions / xxxOption / xxxModifier / xxxTheme / xxxGestureModifier
        if re.search(r"(?:Options?|Modifier|Theme|GestureModifier|Controller)$", name):
            continue
        # Exclude classes decorated with @Component / @CustomDialog
        before = text[max(0, m.start() - 300) : m.start()]
        if any(d in before for d in _DECORATOR_COMPONENT):
            continue
        block = _extract_brace_block(text, m.end() - 1)
        if block.strip():
            fields = _find_interface_fields(block)
            # Convert to (value, desc): value is the field name, desc the type
            type_values = [(fname, f"{ftype}{' (必填)' if required else ''}") for fname, ftype, required, _ in fields]
            if type_values:
                types.append((name, type_values))
    return types


def _find_interface_fields(block: str) -> list:
    """Extract the field list [(name, type, required, default)] from an interface/class block."""
    fields = []
    for line in block.splitlines():
        m = _FIELD_RE.match(line)
        if not m:
            continue
        fname, opt, raw_type = m.group(1), bool(m.group(2)), m.group(3).strip()
        if not fname:
            continue
        default = ""
        ftype = raw_type
        m_eq = re.search(r"\s+=\s+", raw_type)
        if m_eq:
            ftype, default = raw_type[: m_eq.start()].strip(), raw_type[m_eq.end() :].strip()
        fields.append((fname, ftype, not opt, default))
    return fields


# Name suffixes that mark an internal helper struct (a blocklist that reduces knowledge-graph noise)
_HELPER_SUFFIXES = (
    "Example", "ContentLayout", "MenuSection", "Inner", "Struct",
    "IconGroupSuffix", "ItemArray", "SingleIconStyle", "TextArrowLayout",
    "ListFilterRow", "MultiFilterRow", "ComponentV2", "PopupV2ComponentV2",
    "Item",
)


def _is_helper_name(name: str) -> bool:
    """Heuristically decide whether a struct is an internal helper rather than a public component."""
    if name.endswith(_HELPER_SUFFIXES):
        return True
    # Shapes such as XxxIconGroupSuffix / XxxComponentV2
    return bool(re.search(r"(IconGroupSuffix|ComponentV2)$", name))


def _parse_options_fields(block: str):
    """Parse the fields of an options interface/class into (attributes, events)."""
    attributes = []  # (name, type, required, default, desc)
    events = []      # (name, signature)
    for line in block.splitlines():
        m = _FIELD_RE.match(line)
        if not m:
            continue
        fname, opt, raw_type = m.group(1), bool(m.group(2)), m.group(3).strip()
        if not fname:
            continue
        default = ""
        ftype = raw_type
        # A default-value assignment ` = ` is a standalone equals sign (whitespace on both sides); the `=>` arrow, `>=`, `<=`, and `==` do not contain it
        m_eq = re.search(r"\s+=\s+", raw_type)
        if m_eq:
            ftype, default = raw_type[: m_eq.start()].strip(), raw_type[m_eq.end() :].strip()
        # Decide whether this is a callback: an on* prefix with a function type, or a non-on* name whose type contains =>/Callback/Function
        is_callback = ("=>" in ftype or "Callback" in ftype or "Function" in ftype)
        if fname.startswith("on") and is_callback:
            events.append((fname, f"callback: {ftype}"))
        elif is_callback:
            # A non-on* callback such as action: () => void also counts as an event
            events.append((fname, f"callback: {ftype}"))
        else:
            attributes.append((fname, ftype, not opt, default, ""))
    return attributes, events


def _extract_struct_props(text: str, comp_name: str) -> tuple:
    """Extract @Prop/@Link/@ObjectLink decorated fields from a @Component struct definition.

    Returns (attributes, events) in the same shape as _parse_options_fields.
    """
    # Find the definition block of @Component struct {Name}
    m = re.search(
        r"@Component\b\s*(?:@\w+\b[^@]*)*\s*(?:export\s+)?(?:class|struct)\s+"
        + re.escape(comp_name)
        + r"(?:[^{]*)\{",
        text,
    )
    if not m:
        return [], []
    struct_block = _extract_brace_block(text, m.end() - 1)

    attributes = []
    events = []
    lines = struct_block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        # Skip pure decorator lines (an @xxx line that carries no field declaration)
        stripped = line.strip()
        if re.match(r"^@\w+", stripped) and not _STRUCT_FIELD_RE.match(stripped):
            i += 1
            continue
        fm = _STRUCT_FIELD_RE.match(stripped) if stripped else None
        if not fm:
            i += 1
            continue
        fname = fm.group(1)
        opt = bool(fm.group(2) if fm.lastindex and fm.group(2) else "")
        raw_type = fm.group(3).strip() if fm.lastindex else ""
        if not fname:
            i += 1
            continue
        # Extract the decorators on this line (@Prop / @ObjectLink / @Link and similar)
        decorators = [d.strip() for d in re.findall(
            r"@(?:Prop|PropRef|Link|ObjectLink|StorageProp|StorageLink|State|Watch)"
            r"(?:\([^)]*\))?",
            stripped,
        )]
        has_input_decorator = any(
            d.startswith(("@Prop", "@Link", "@ObjectLink", "@PropRef"))
            for d in decorators
        )
        # Skip when no input decorator is present (@State is internal state, not an external input parameter)
        if not has_input_decorator:
            i += 1
            continue
        default = ""
        ftype = raw_type
        m_eq = re.search(r"\s+=\s+", raw_type)
        if m_eq:
            ftype, default = raw_type[: m_eq.start()].strip(), raw_type[m_eq.end() :].strip()
        is_callback = ("=>" in ftype or "Callback" in ftype or "Function" in ftype)
        if fname.startswith("on") and is_callback:
            events.append((fname, f"callback: {ftype}"))
        elif is_callback:
            events.append((fname, f"callback: {ftype}"))
        else:
            decorator_name = decorators[0] if decorators else "@Prop"
            attributes.append((fname, ftype, not opt, default, decorator_name))
        i += 1
    return attributes, events


def _decl_name(node, text: str) -> str:
    """Return the name of a class/interface/enum/function declaration."""
    fn = node.child_by_field_name("name")
    if fn:
        return text[fn.start_byte : fn.end_byte]
    # Fallback: parse the first identifier in the node's text
    m = re.match(r"(?:export\s+)?(?:class|interface|enum|function)\s+([A-Za-z_][A-Za-z0-9_]*)", text[node.start_byte : node.end_byte])
    return m.group(1) if m else ""


_CLASS_FROM_DECORATOR = re.compile(
    r"@(?:Component|CustomDialog)\b\s*(?:@\w+\s*\n\s*)*"
    r"(?:export\s+)?class\s+([A-Z][A-Za-z0-9_]*)"
)
_FN_FROM_BUILDER = re.compile(r"@Builder\b\s*(?:@\w+\s*\n\s*)*\s*export\s+function\s+([A-Z][A-Za-z0-9_]*)")
_REEXPORT_RE = re.compile(r"export\s*\{\s*([A-Za-z0-9_,\s]+)\s*\}")


# Decorator to component source kind (used to filter helper structs)
_CUSTOM_DIALOG_RE = re.compile(
    r"@CustomDialog\b\s*(?:@\w+\s*\n\s*)*(?:export\s+)?class\s+([A-Z][A-Za-z0-9_]*)"
)
_COMPONENT_RE = re.compile(
    r"@Component\b\s*(?:@\w+\s*\n\s*)*(?:export\s+)?class\s+([A-Z][A-Za-z0-9_]*)"
)


def _regex_declarations(text: str) -> dict:
    """Regex fallback: find component declarations tree-sitter missed because of parse errors.

    Returns {name: kind}, where kind is one of custom_dialog, component, builder, reexport.
    """
    names: dict[str, str] = {}

    def _add(nm: str, kind: str):
        nm = re.sub(r"Component$", "", nm)
        if nm.isidentifier():
            # custom_dialog / builder take priority over component / reexport
            if nm not in names or kind in ("custom_dialog", "builder"):
                names[nm] = kind

    for m in _CUSTOM_DIALOG_RE.finditer(text):
        _add(m.group(1), "custom_dialog")
    for m in _COMPONENT_RE.finditer(text):
        _add(m.group(1), "component")
    for m in _FN_FROM_BUILDER.finditer(text):
        _add(m.group(1), "builder")
    for m in _REEXPORT_RE.finditer(text):
        for nm in m.group(1).split(","):
            nm = nm.strip()
            if nm:
                _add(nm, "reexport")
    return names


def _collect_declarations(text: str, tree):
    """Identify component candidates: tree-sitter first, regex as fallback (tree-sitter often
    reports ERROR on complex files).

    Returns ({name: kind}, enums).
    """
    root = tree.root_node
    found: dict[str, str] = {}   # name -> kind
    enums: list = []             # [(name, values)]

    def walk(node):
        if node.type in ("class_declaration", "enum_declaration"):
            handle(node)
            return
        for ch in node.named_children:
            walk(ch)

    def handle(n):
        name = _decl_name(n, text)
        if not name or not name.isidentifier():
            return
        if n.type == "class_declaration":
            if _has_decorator(text, n.start_byte, _DECORATOR_COMPONENT):
                found[re.sub(r"Component$", "", name)] = "component"
        elif n.type == "enum_declaration":
            # Find the position of the enum's {, not its } (n.end_byte-1 points at } and would yield an empty block)
            m_brace = re.search(r"\{", text[n.start_byte : n.end_byte])
            if m_brace:
                brace_pos = n.start_byte + m_brace.start()
                block = _extract_brace_block(text, brace_pos)
                enums.append((name, _find_enum_values(block)))

    for n in root.named_children:
        walk(n)

    # Merge in the regex fallback (fills in declarations tree-sitter missed)
    for nm, kind in _regex_declarations(text).items():
        if nm not in found or kind in ("custom_dialog", "builder"):
            found[nm] = kind

    return found, enums


def _extract_jsdoc_description(text: str, comp_name: str) -> str:
    """Extract the JSDoc comment before a component's @Builder function as its scene description.

    Walks back from `@Builder export function <comp_name>` to the nearest `/** ... */` comment
    block and returns its description line, or an empty string when none is found.
    """
    # Locate @Builder export function <comp_name>
    func_pattern = re.compile(
        r"@Builder\s+export\s+function\s+" + re.escape(comp_name) + r"\b"
    )
    fm = func_pattern.search(text)
    if not fm:
        return ""
    # Walk back from the function declaration to the nearest /** ... */ comment block
    prefix = text[:fm.start()]
    # Take the last /** ... */ comment
    jsdoc = re.findall(r"/\*\*\s*\n(.*?)\*/", prefix, re.DOTALL)
    if not jsdoc:
        return ""
    # Use the last comment block
    lines = []
    for line in jsdoc[-1].splitlines():
        cleaned = re.sub(r"^\s*\*\s?", "", line).strip()
        if cleaned:
            lines.append(cleaned)
    if not lines:
        return ""
    # Prefer the second line (the concrete description) and fall back to the first: the first
    # line is usually a "MovieApp 自定义组件库 - Xxx" heading and only the second describes it.
    if len(lines) >= 2 and len(lines[1]) > 4:
        return lines[1][:120]
    return lines[0][:120]


def _component_from_file(path: Path, include=None):
    """Parse a single .ets file with tree-sitter and return [(component_name, doc_dict), ...].

    May return several components from one file (multi-component files such as dialog.ets with
    its seven Dialogs).
    include: a manual allowlist (set); listed components are kept even when the heuristic
    filter classifies them as helper structs.
    """
    include = include or set()
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    text = _preprocess(_strip_comment(raw))
    try:
        tree = _ts_parse(text)
    except Exception as e:
        print(f"[warn] tree-sitter 解析失败 {path}: {e}")
        return []

    decls, enums = _collect_declarations(text, tree)
    if not decls:
        return []

    # Helper-struct filter: @CustomDialog (dialogs are always public) and @Builder factory
    # functions are always kept; @Component / re-exports are kept only when a <Name>Options
    # exists or the name contains the file's base name, and obvious helper names are excluded
    # by the blocklist. The manual allowlist (include) wins.
    base = re.sub(r"[_-]", "", path.stem).lower()
    kept: dict[str, str] = {}
    for comp_name, kind in decls.items():
        if comp_name in include:
            kept[comp_name] = kind
            continue
        if kind in ("custom_dialog", "builder"):
            kept[comp_name] = kind
            continue
        has_opts = bool(_find_interface(text, f"{comp_name}Options"))
        # Fall back to {Name}Option (singular)
        if not has_opts:
            has_opts = bool(_find_interface(text, f"{comp_name}Option"))
        name_key = re.sub(r"component$", "", comp_name.lower())
        if _is_helper_name(comp_name):
            continue
        if has_opts or base in name_key:
            kept[comp_name] = kind

    if not kept:
        return []

    # Collect every export enum in the file
    types = list(enums)
    # Collect every export interface/class into types as well
    types.extend(_find_exported_types(text))

    result = []
    for comp_name in sorted(kept):
        # Try {Name}Options, then {Name}Option, then struct props, in that order
        opts_name = f"{comp_name}Options"
        opts_block = _find_interface(text, opts_name)
        attributes, events = _parse_options_fields(opts_block) if opts_block else ([], [])
        # If {Name}Options has no fields, try {Name}Option (singular)
        if not attributes and not events:
            opts_name = f"{comp_name}Option"
            opts_block = _find_interface(text, opts_name)
            attributes, events = _parse_options_fields(opts_block) if opts_block else ([], [])

        # Also extract @Prop/@Link decorated fields from the @Component struct
        struct_attrs, struct_events = _extract_struct_props(text, comp_name)
        # Merge: struct fields rank below options fields and never overwrite a same-named field
        existing_names = {a[0] for a in attributes} | {e[0] for e in events}
        for attr in struct_attrs:
            if attr[0] not in existing_names:
                attributes.append(attr)
        for evt in struct_events:
            if evt[0] not in existing_names:
                events.append(evt)

        result.append((comp_name, {
            "name": comp_name,
            "kind": kept[comp_name],  # builder / component / custom_dialog / reexport
            "attributes": attributes,
            "events": events,
            "types": types,
            "description": _extract_jsdoc_description(raw, comp_name),
        }))
    return result


def _discover_components(lib_root: Path, include=None):
    """Scan <lib>/<name>/source/*.ets and <lib>/source/*.ets, parse each file, then dedupe globally.

    include: a manual allowlist (set or list); these components are always kept.
    """
    include = set(include or [])
    files: dict[str, list[Path]] = {}
    for pattern in ("*/source/*.ets", "source/*.ets"):
        for f in sorted(lib_root.glob(pattern)):
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*?)(?:_v\d+)?\.ets$", f.name)
            if m:
                files.setdefault(m.group(1), []).append(f)

    by_name: dict[str, dict] = {}
    for base, fs in files.items():
        # Prefer the primary file with no _vN suffix; when only variants exist, take the latest
        primary = next((f for f in fs if not re.search(r"_v\d+\.ets$", f.name)), None) or fs[-1]
        for comp_name, comp in _component_from_file(primary, include=include):
            # Record the file stem to build correct import paths (multi-component files)
            comp["_file_stem"] = base
            # Names are deduped within a file; on a cross-file clash the first seen is kept (it carries more fields)
            by_name.setdefault(comp_name, comp)

    return list(by_name.items())


def _build_example(comp_name: str, kind: str, attributes: list) -> str:
    """Build a real, usable call example from the declaration form and the parsed attributes.

    attributes: [(name, type, required, default, desc)]
    """
    if not attributes:
        return f"{comp_name}({{ }})\n// 按组件实际属性传参"
    # Pick the first 3 attributes for the example arguments (required first)
    required = [(a[0], a[1]) for a in attributes if a[2]]
    optional = [(a[0], a[1]) for a in attributes if not a[2]]
    picked = (required + optional)[:3]
    args = []
    for pname, ptype in picked:
        if "ResourceStr" in ptype:
            args.append(f"{pname}: $r('app.media.ic_demo')")
        elif "boolean" in ptype:
            args.append(f"{pname}: true")
        elif "number" in ptype or "Number" in ptype or "number[]" in ptype:
            args.append(f"{pname}: 0")
        else:
            args.append(f"{pname}: '示例文本'")
    args_str = ",\n    ".join(args)
    if kind == "component":
        # @Component struct: the constructor arguments are the @Prop fields, so instantiate by passing them
        return f"{comp_name}({{\n    {args_str}\n}})"
    # @Builder function: an options object argument
    return f"{comp_name}({{\n    {args_str}\n}})\n// 按组件实际 options 配置"


def run(lib_root: Path, out_root: Path, import_base: str = "@ohos.arkui.advanced", include=None) -> list:
    """Run the adapter: parse the component library and write standard MD plus Readme-CN.md.
    Returns the list of component names.

    include: a manual allowlist (list); components the heuristic filter may have dropped are
    always kept.
    """
    components = _discover_components(lib_root, include=include)
    if not components:
        raise SystemExit(f"未在 {lib_root} 发现 @Builder export function 组件")

    names = []
    for comp_name, comp in components:
        # Use the file stem, not the component name, as the import path.
        # For a multi-component file (SectionHeader.ets also holding ContentCardRow), using the
        # component name would generate @ohos.movieapp.ContentCardRow while the real file is
        # SectionHeader.ets, leaving the import path unresolvable after _copy_library_sources.
        file_stem = comp.get("_file_stem", comp_name)
        module = f"import {{ {comp_name} }} from '{import_base}.{file_stem}'"
        kind = comp.get("kind", "builder")
        kind_display = _kind_display(kind)
        # The leading description carries the declaration form so DocEntity.summary already holds the key information and a retrieval hit has it
        description = comp.get("description") or f"{comp_name} 自定义组件。"
        if kind_display not in description:
            description = f"{description}（{kind_display} 组件）"
        examples = [_build_example(comp_name, kind, comp["attributes"])]
        md = tmpl.component_md(
            name=comp_name,
            description=description,
            module=module,
            kind=kind,
            attributes=comp["attributes"],
            events=comp["events"],
            types=comp["types"],
            examples=examples,
        )
        tmpl.write_component_doc(out_root, comp_name, md)
        names.append(comp_name)

    tmpl.write_readme(out_root, names)
    return names


def main() -> None:
    p = argparse.ArgumentParser(description="ArkTS @Component 组件库 → doc-spec 标准 MD")
    p.add_argument("--src", required=True, help="组件库根目录")
    p.add_argument("--out", required=True, help="输出 docs 根目录（含 Readme-CN.md）")
    p.add_argument("--import-base", default="@ohos.arkui.advanced",
                   help="生成 import 语句的模块前缀")
    args = p.parse_args()
    names = run(Path(args.src), Path(args.out), args.import_base)
    print(f"生成 {len(names)} 个组件文档: {', '.join(names)}")
    print(f"输出到: {args.out}（含 Readme-CN.md）")


if __name__ == "__main__":
    main()
