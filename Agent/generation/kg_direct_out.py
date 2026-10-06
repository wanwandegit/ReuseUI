"""High-confidence direct output for knowledge-graph components: skip the LLM when a library
component matches and its slot mapping is reliable.

Generating one LLM call per node, bottom-up, is the main cost of generation. A reused library
component (one already matched) should be instantiated mechanically, yet routing it through
the LLM costs a full generation pass (reading the injected document and filling child text
into properties) and the LLM may reimplement the component instead of reusing the library
one. This module adds deterministic direct output:

  node.kg_component + node.slot_assignment + SlotManifest
      -> rule-based synthesis of wrapper code (import alias + instantiate with parameters)

It applies only to the high-confidence mappings for which SlotAssignment.direct_out_ready()
holds. The document's declaration must be an explicit @Component struct (a @Builder function
or an unmarked declaration falls back to the LLM), and a missing required slot, an unreliable
text or numeric slot value, or an image slot with no resource reference also falls back to
the LLM: it is better to be slow once than to emit code that does not compile.

The generated code is consumed by the parent node's import mechanism
(_collect_component_files / _extract_export_structs) and has the same component_file shape as
the LLM output.
"""

from __future__ import annotations

import re

from Agent.matching.slot_schema import ComponentSlots, build_slot_manifest
from Agent.generation.prompt_builder import _load_component_doc

_STRUCT_MARKER_RE = re.compile(r"@Component struct", re.IGNORECASE)
_IMPORT_MODULE_RE = re.compile(
    r"import\s*\{[^}]*\}\s*from\s*['\"]([^'\"]+)['\"]"
)
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_]")


def _safe_filename(name: str) -> str:
    return _SAFE_NAME_RE.sub("_", name or "Component") or "Component"


def _parse_import_module(component: str, doc: str) -> str:
    """Extract the library component's real import module path (@ohos.vcl.X) from the
    import section of the component document."""
    m = _IMPORT_MODULE_RE.search(doc)
    if m:
        return m.group(1).strip()
    return f"@ohos.custom.{component}"


def _fmt_text(value: str) -> str:
    """Render a text slot value as an ArkTS string literal (escaping single quotes and
    backslashes)."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _fmt_number(value: str) -> tuple[str, bool]:
    """Render a numeric slot value as an ArkTS number literal; a non-numeric value is
    unreliable and falls back to the LLM."""
    v = (value or "").strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", v):
        return v, True
    return "", False


def _collect_img_refs(node) -> list[str]:
    """Recursively collect the $r('app.media.X') image resource references of a node subtree
    (from fills.image_ref).

    node may be a raw tagged_tree node (a dict with layers) or a generation-side
    CodeBlockNode (with visual_props.fills); both shapes are searched.
    """
    out: list[str] = []
    if isinstance(node, dict):
        fills = node.get("fills") or ((node.get("visual_props") or {}).get("fills") or [])
        for f in fills:
            if isinstance(f, dict) and f.get("image_ref"):
                stem = f["image_ref"].rsplit("/", 1)[-1].split(".")[0]
                out.append(f"$r('app.media.{stem}')")
        for c in node.get("layers", []) or []:
            out.extend(_collect_img_refs(c))
        for c in node.get("children", []) or []:
            out.extend(_collect_img_refs(c))
    else:
        # CodeBlockNode: visual_props.fills
        vp = getattr(node, "visual_props", None) or {}
        for f in vp.get("fills", []) or []:
            if isinstance(f, dict) and f.get("image_ref"):
                stem = f["image_ref"].rsplit("/", 1)[-1].split(".")[0]
                out.append(f"$r('app.media.{stem}')")
    return out


def _first_image_ref(node) -> str:
    """First image resource reference of the node and its subtree; empty string when none
    (an optional image slot is then omitted)."""
    refs = _collect_img_refs(node)
    return refs[0] if refs else ""


# Run-level cache: parse a SlotManifest once per generation run (parsing ~100 documents is costly)
_SLOT_MANIFEST_CACHE: dict[str, object] = {}


def _load_slot_manifest(lib_name: str) -> ComponentSlots | object:
    cached = _SLOT_MANIFEST_CACHE.get(lib_name)
    if cached is not None:
        return cached
    manifest = build_slot_manifest([lib_name]) if lib_name else None
    _SLOT_MANIFEST_CACHE[lib_name] = manifest
    return manifest


def get_component_slots(lib_name: str, comp: str) -> ComponentSlots | None:
    """Load the library slot manifest and return the ComponentSlots for the given component
    (None when absent)."""
    manifest = _load_slot_manifest(lib_name)
    if manifest is None:
        return None
    return manifest.get(comp) if hasattr(manifest, "get") else None


def build_kg_direct_out(
    namespace: str,
    comp: str,
    node: dict,
    slots: ComponentSlots | None,
    assignment: dict | object,
    *,
    wrapper_name: str = "",
) -> str | None:
    """Synthesize wrapper code for a knowledge-graph component by rule (returns .ets code, or
    None to fall back to the LLM when the mapping is unreliable).

    Args:
        namespace: component library namespace (e.g. 'custom:vcl'; _load_component_doc takes
            the part after ':')
        comp: exact library component name (e.g. VvCartProductItem)
        node: page-side node visual context (children/fills/layers, used to look up image
            resource references)
        slots: the ComponentSlots definition of this component from the SlotManifest (None
            means no direct output)
        assignment: the slot assignment (a dict, or an object exposing to_dict)
        wrapper_name: name of the wrapper struct (defaults to comp; when it equals the
            library component name the import is aliased automatically)

    Returns:
        The wrapper code to emit directly (import + @Component struct + instantiation), or None.
    """
    if not assignment or not slots:
        return None
    if hasattr(assignment, "to_dict"):
        assignment = assignment.to_dict()
    assigned: dict[str, dict] = assignment.get("slots") or {}
    if not assigned:
        return None

    doc = _load_component_doc(namespace, comp)
    if not doc or not _STRUCT_MARKER_RE.search(doc):
        # @Builder function or unmarked declaration: the form is unknown, so direct output
        # risks a compile error; hand it to the LLM
        return None

    # ── Generate slot params ─────
    params: list[str] = []
    for p in slots.visible_props:
        slot_value = assigned.get(p.name)
        if p.kind == "image":
            # Prefer the resource flattened during matching (matching-side tagged_tree nodes
            # carry fills, generation-side CodeBlockNodes do not); fall back to searching the
            # current node subtree so an image slot is not dropped.
            val = (slot_value or {}).get("resource") or _first_image_ref(node)
            if val:
                params.append(f"{p.name}: {val}")
            elif p.required:
                return None  # a required image slot has no resource, so no direct output
            # an optional image slot is omitted (the library placeholder image covers it)
            continue
        if slot_value is None:
            if p.required:
                return None
            continue
        value = (slot_value.get("value") or "").strip()
        if not value and p.required:
            return None
        if p.kind == "number":
            num, ok = _fmt_number(value)
            if not ok:
                return None  # a numeric slot value is not a pure number, so no direct output
            params.append(f"{p.name}: {num}")
        else:
            params.append(f"{p.name}: {_fmt_text(value)}")

    if not params:
        return None  # no instantiation params at all, so direct output is pointless

    wrapper = _safe_filename(wrapper_name or comp)
    # An import alias is needed only when the wrapper struct shares the library component's
    # name; otherwise import the original name (aliasing to the same name is redundant and
    # risks a clash).
    alias = f"{comp}Lib" if wrapper == comp else comp
    import_clause = f"{comp} as {alias}" if alias != comp else comp
    mod = _parse_import_module(comp, doc)

    lines = [
        f"import {{ {import_clause} }} from '{mod}'",
        "",
        "@Component",
        f"export struct {wrapper} {{",
        "  build() {",
        f"    {alias}({{",
    ]
    for i, param in enumerate(params):
        comma = "," if i < len(params) - 1 else ""
        lines.append(f"      {param}{comma}")
    lines += [
        "    })",
        "      .width('100%')",
        "      .height('100%')",
        "  }",
        "}",
    ]
    return "\n".join(lines)