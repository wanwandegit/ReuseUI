"""Component index (ComponentIndex): maps component and type names to declaration context.

Pure regex plus brace matching: no tree-sitter, and no dependency on the AST-based
arkts_adapter path (the brace-matching helper lives in arkts_utils). Each file's source
is read once and cached for all component tasks in that file, avoiding repeated IO.

Component discovery (_discover_decls) is self-contained pure regex and matches the
languages.ARKTS.discovery_patterns semantics: it matches struct|class directly without
stripping a Component suffix, and additionally records re-exports
(`export { X }` / `export { X as Y }`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from data_pipeline.adapters import arkts_utils
from . import slicer

log = __import__("logging").getLogger(__name__)

# Declaration discovery regexes: pure regex matching struct|class directly, with
# no struct-to-class preprocessing and no Component suffix stripping.
_CUSTOM_DIALOG_RE = re.compile(
    r"@CustomDialog\b\s*(?:@\w+\s*\n\s*)*\s*(?:export\s+)?(?:struct|class)\s+([A-Z][A-Za-z0-9_]*)"
)
_COMPONENT_RE = re.compile(
    r"@Component\b\s*(?:@\w+\s*\n\s*)*\s*(?:export\s+)?(?:struct|class)\s+([A-Z][A-Za-z0-9_]*)"
)
_BUILDER_FN_RE = re.compile(
    r"@Builder\b\s*(?:@\w+\s*\n\s*)*\s*export\s+function\s+([A-Z][A-Za-z0-9_]*)"
)
_REEXPORT_RE = re.compile(r"export\s*\{\s*([^}]+)\s*\}")
_TYPE_NAME_RE = re.compile(
    r"(?:export\s+)?(?:interface|class|enum|type)\s+([A-Z][A-Za-z0-9_]*)"
)


@dataclass
class CompRecord:
    name: str
    kind: str                # builder / component / custom_dialog / reexport / unknown
    file: Path               # source file that declares it
    file_stem: str
    sig_line: str            # signature line, including the declaration form
    options_block: str       # {Name}Options -> {Name}Option -> struct/class body (brace matching)
    is_wrapper: bool = False  # forwarding shell: build() renders no visuals, excluded from matching


class ComponentIndex:
    """Index over every component and type in the library.

    Looks up declarations (resolve), type blocks (resolve_type), the cached
    source (source_of) and file-local type names (local_types).
    """

    def __init__(self):
        self._comp_by_name: dict[str, CompRecord] = {}
        self._type_block: dict[str, str] = {}        # type name -> declaration block (global)
        self._source_by_file: dict[Path, str] = {}
        self._local_types: dict[Path, list[str]] = {}

    def resolve(self, name: str) -> CompRecord | None:
        return self._comp_by_name.get(name)

    def resolve_type(self, name: str) -> str | None:
        return self._type_block.get(name)

    def source_of(self, path: Path) -> str:
        return self._source_by_file.get(path, "")

    def local_types(self, path: Path) -> list[str]:
        return self._local_types.get(path, [])


def _discover_decls(source: str) -> dict[str, str]:
    """Discover ArkTS component declarations, returning {name: kind}, re-exports included.

    kind is one of {custom_dialog, component, builder, reexport}. custom_dialog and
    builder take priority over component and reexport.
    """
    decls: dict[str, str] = {}

    def _add(nm: str, kind: str):
        nm = nm.strip()
        if not nm or not nm.isidentifier():
            return
        if nm not in decls or (kind in ("custom_dialog", "builder") and decls[nm] in ("component", "reexport")):
            decls[nm] = kind

    for m in _CUSTOM_DIALOG_RE.finditer(source):
        _add(m.group(1), "custom_dialog")
    for m in _BUILDER_FN_RE.finditer(source):
        _add(m.group(1), "builder")
    for m in _COMPONENT_RE.finditer(source):
        _add(m.group(1), "component")
    for m in _REEXPORT_RE.finditer(source):
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            nm = part.split(" as ")[-1].strip() if " as " in part else part
            _add(nm, "reexport")
    return decls


def _build_options_block(source: str, name: str, kind: str) -> str:
    """Return the declaration block for name, trying each candidate in order.

    Candidates are {Name}Options, then {Name}Option, then the struct/class body,
    each located by brace matching.
    """
    _brace = arkts_utils._extract_brace_block
    for opt in (f"{name}Options", f"{name}Option"):
        ctx = slicer._decl_context(source, opt, _brace)
        if ctx:
            return ctx
    if kind in ("component", "custom_dialog"):
        return slicer._struct_body(source, name, _brace)
    return ""


def build_component_index(files) -> ComponentIndex:
    """Build the index from the files returned by _discover_files.

    Each file's source is read once and cached. Component discovery runs
    _discover_decls (re-exports and kinds included); type discovery runs
    slicer._collect_file_level_types, which yields file-level blocks and maps
    global type names to their blocks.
    """
    idx = ComponentIndex()
    for fi in files:
        p = fi.path
        try:
            source = p.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            log.warning("[distill-index] 读取 %s 失败（%s），跳过", p.name, e)
            continue
        idx._source_by_file[p] = source

        # component declarations (kinds and re-exports included)
        decls = _discover_decls(source)
        comp_names = set(decls)
        for name, kind in decls.items():
            if name in idx._comp_by_name:
                continue  # global dedup: files are pre-sorted by priority, first occurrence wins
            # Only @Component/@CustomDialog structs can carry a build() forwarding shell;
            # @Builder functions and re-exports are never marked (is_wrapper stays False).
            is_wrapper = (
                kind in ("component", "custom_dialog")
                and slicer.is_wrapper_component(source, name)
            )
            idx._comp_by_name[name] = CompRecord(
                name=name,
                kind=kind,
                file=p,
                file_stem=p.stem,
                sig_line=slicer._find_sig_line(source, name, kind),
                options_block=_build_options_block(source, name, kind),
                is_wrapper=is_wrapper,
            )

        # file-level types plus a global type-name to block map (cross-file resolve_type)
        type_blocks = slicer._collect_file_level_types(source, comp_names)
        idx._local_types[p] = type_blocks
        for blk in type_blocks:
            tm = _TYPE_NAME_RE.search(blk)
            if tm:
                idx._type_block.setdefault(tm.group(1), blk)

    return idx
