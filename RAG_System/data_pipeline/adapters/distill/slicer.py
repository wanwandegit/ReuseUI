"""Hybrid slicing.

Slicing stays mechanical preprocessing (locate blocks, cut text); extraction is
still done by the LLM.

ArkTS: a slice is the XxxOptions interface block, the component signature lines,
      every file-level enum/interface/type declaration block, and a truncated
      implementation body. Blocks are packed in order into the remaining token
      budget, and the body fill is cut short with the marker "<实现体已截断>...省略"
      (implementation body truncated, remainder omitted). Reuses
      arkts_utils._extract_brace_block / _find_interface, which are pure brace
      matching and do not depend on a tree-sitter AST.
.d.ts: all declarations, no implementation body, so it is cut to the token budget.
HTML: no dedicated slicer, so it is cut to the token budget (small files are sent whole).
"""

from __future__ import annotations

import re

_IMPL_TRUNCATED_MARK = "<实现体已截断>...省略"


def estimate_tokens(text: str) -> int:
    """Rough token estimate: mixed code and Chinese text are estimated as len // 2 (conservative)."""
    return max(1, len(text) // 2)


def _truncate_chars(text: str, chars: int) -> str:
    """Truncate to chars characters, appending the marker at the cut point."""
    if len(text) <= chars:
        return text
    return text[:chars] + "\n" + _IMPL_TRUNCATED_MARK


def _decl_context(source: str, name: str, brace_helper) -> str:
    """Return the signature line and block body of a type declaration, or "" when not found.

    brace_helper is arkts_utils._extract_brace_block (pure brace matching).
    """
    m = re.search(
        r"(?:export\s+)?(?:interface|class|enum|type)\s+"
        + re.escape(name)
        + r"(?:[^{]*)\{",
        source,
    )
    if not m:
        return ""
    idx = m.end() - 1
    block = brace_helper(source, idx)
    if not block.strip():
        return ""
    line_start = source.rfind("\n", 0, m.start()) + 1
    # sig already contains '{' (m.end() points past it); block is the braces' inner content, so append a closing '}'
    sig = source[line_start : m.end()].rstrip()
    return f"{sig}{block}}}"


def _find_arkts_decls(source: str) -> list:
    """Discover ArkTS component declarations as [(name, kind)], matching languages.ARKTS.discovery_patterns."""
    from .languages import ARKTS, get_profile

    prof = get_profile(ARKTS)
    names = []
    for p in prof.discovery_patterns:
        for mt in re.finditer(p, source):
            names.append((mt.group(1), p))
    # Deduplicate while preserving order; decide kind from the first word of the regex
    seen = set()
    out = []
    for n, p in names:
        if n in seen:
            continue
        seen.add(n)
        kind = "builder" if "function" in p else "component"
        out.append((n, kind))
    return out


def slice_arkts(source: str, budget: int) -> tuple:
    """Hybrid ArkTS slice. Returns (slice_text, degraded).

    degraded=True means the slice fell back (no Options or declaration block was
    found); the caller records the flag.
    """
    from data_pipeline.adapters import arkts_utils

    _brace = arkts_utils._extract_brace_block
    budget_chars = budget * 2  # rough token-to-character conversion (inverse of estimate_tokens)

    key_blocks: list[str] = []

    # 1) Component signature lines, including the declaration form
    decls = _find_arkts_decls(source)
    if decls:
        for name, kind in decls:
            m = re.search(r"(?:export\s+)?(?:function|struct|class)\s+" + re.escape(name) + r"\b[^\n]*", source)
            if m:
                key_blocks.append(f"// 组件 {name}（{kind}）: {m.group(0).strip()}")
            else:
                key_blocks.append(f"// 组件 {name}（{kind}）")

    # 2) Each component's XxxOptions (plural preferred, falling back to the singular NameOption)
    for name, _kind in decls:
        for opt in (f"{name}Options", f"{name}Option"):
            ctx = _decl_context(source, opt, _brace)
            if ctx:
                key_blocks.append(ctx)
                break

    # 3) Every file-level enum/interface/type declaration block (deduplicated)
    seen_ctx: set[str] = set()
    for m in re.finditer(
        r"(?:export\s+)?(?:interface|class|enum|type)\s+([A-Z][A-Za-z0-9_]*)\s*[^{]*\{",
        source,
    ):
        tname = m.group(1)
        ctx = _decl_context(source, tname, _brace)
        if ctx and ctx not in seen_ctx:
            seen_ctx.add(ctx)
            key_blocks.append(ctx)

    # 4) Assemble: pack key blocks in order within the budget, leaving the rest for the truncated body
    out: list[str] = []
    used = 0
    for blk in key_blocks:
        if used + len(blk) > budget_chars:
            break
        out.append(blk)
        used += len(blk)

    remaining = budget_chars - used
    if remaining > 200:
        out.append(_truncate_chars(source, remaining))

    if not out:
        return _truncate_chars(source, budget_chars), True
    return "\n\n".join(out), False


def slice_file(source: str, lang: str, budget: int) -> tuple:
    """Slice by language. Returns (slice_text, degraded).

    An empty slice degrades to a truncation of the whole file.
    """
    if lang == "arkts":
        return slice_arkts(source, budget)
    # dts / html: all declarations, no slicer, so cut to the token budget (small files are sent whole)
    budget_chars = budget * 2
    if len(source) <= budget_chars:
        return source, False
    return _truncate_chars(source, budget_chars), False


# ── per-component reference-closure slicing ─────────────────────────

def _decl_with_deco(source: str, decl_start: int, end: int) -> str:
    """Walk back from decl_start to fold the `@` decorator lines directly above a declaration into the fragment.

    Decorators such as @Component, @Builder and @CustomDialog decide the kind; without
    them the LLM misjudges the declaration form. Returns source[deco_start:end] (decorators
    plus declaration line).
    """
    line_start = source.rfind("\n", 0, decl_start) + 1
    deco_start = line_start
    while deco_start > 0:
        prev_nl = source.rfind("\n", 0, deco_start - 1)
        prev_line = source[prev_nl + 1 : deco_start - 1].strip()
        if prev_line.startswith("@"):
            deco_start = prev_nl + 1
        else:
            break
    return source[deco_start:end].strip()


def _find_sig_line(source: str, name: str, kind: str) -> str:
    """Locate a component signature line (declaration form plus leading decorators), or "" when absent.

    kind is one of builder, component, custom_dialog, reexport or "".
    """
    if kind == "builder":
        pat = r"(?:export\s+)?function\s+" + re.escape(name) + r"\b[^\n]*"
    elif kind == "reexport":
        pat = r"export\s*\{[^}]*\b" + re.escape(name) + r"\b[^}]*\}"
    else:
        pat = r"(?:export\s+)?(?:struct|class)\s+" + re.escape(name) + r"\b[^\n]*"
    m = re.search(pat, source)
    if not m:
        return ""
    return _decl_with_deco(source, m.start(), m.end())


def _struct_body(source: str, name: str, brace_helper) -> str:
    """Return the full `(struct|class) Name { ... }` declaration (decorators + signature line + body, braces included).

    Shaped like _decl_context but also covers struct, which _decl_context never matches
    because its pattern is interface|class|enum|type. brace_helper is
    arkts_utils._extract_brace_block.
    """
    m = re.search(
        r"(?:export\s+)?(?:struct|class)\s+" + re.escape(name) + r"(?:[^{]*)\{",
        source,
    )
    if not m:
        return ""
    block = brace_helper(source, m.end() - 1)
    if not block.strip():
        return ""
    sig = _decl_with_deco(source, m.start(), m.end())
    return f"{sig}{block}}}"


def _collect_file_level_types(source: str, comp_names: set | frozenset = frozenset()) -> list[str]:
    """Extract every top-level enum/interface/type/class declaration block in the file (used for L1, deduplicated and order-preserving).

    comp_names holds the names already marked as components by discovery; those classes
    are not collected again (so an @CustomDialog class Foo does not inflate both L0 and
    L1). struct components are never matched by _decl_context (its pattern has no struct),
    so they cannot reach L1 anyway.
    """
    from data_pipeline.adapters import arkts_utils

    _brace = arkts_utils._extract_brace_block
    seen: set[str] = set()
    out: list[str] = []
    for m in re.finditer(
        r"(?:export\s+)?(?:interface|class|enum|type)\s+([A-Z][A-Za-z0-9_]*)\s*[^{]*\{",
        source,
    ):
        tname = m.group(1)
        if tname in comp_names:
            continue
        ctx = _decl_context(source, tname, _brace)
        if ctx and ctx not in seen:
            seen.add(ctx)
            out.append(ctx)
    return out


# Leaf visual components: appearing inside build() counts as genuine visual rendering.
# Container classes (Column/Row/Stack/Flex/List and the like) do not count; a wrapper
# commonly uses them to lay out and wrap library components.
_LEAF_VISUALS_RE = re.compile(
    r"\b(Text|Image|Button|Shape|Rect|Circle|Ellipse|Path|Polygon|Polyline|"
    r"TextInput|TextArea|Slider|Toggle|Progress|Rating|Checkbox|Radio|Search|"
    r"Select|Counter|Badge|TextClock|LoadingProgress|Gauge|Marquee|QRCode|"
    r"DataPanel|Canvas|Video|Web|XComponent|Refresh|Blank|Divider|AlphabetIndexer)\s*\("
)

# Chained visual styles: any component, anonymous containers included, chains these to draw visuals.
# This covers real components where an anonymous container paints a color block, as in
# `Column().backgroundColor('#...')`.
_VISUAL_STYLES_RE = re.compile(
    r"\.\s*(backgroundColor|backgroundImage|linearGradient|sweepGradient|radialGradient|"
    r"border|borderRadius|shadow|foregroundColor|fillColor|stroke|opacity|blur)\s*\("
)


def is_wrapper_component(source: str, name: str) -> bool:
    """Decide whether a component is a forwarding shell (wrapper): build() renders no visuals directly, only forwards library components.

    A structural fact independent of library and language. Genuine visuals mean a leaf
    visual component call or a chained visual style; container layout plus library
    component forwarding means a wrapper.

    source is the file source of the component and name is the component name. When the
    signature line cannot be located or the body is empty, conservatively return False:
    keep extra candidates rather than delete a genuine component by mistake.
    """
    from data_pipeline.adapters import arkts_utils
    body = _struct_body(source, name, arkts_utils._extract_brace_block)
    if not body.strip():
        return False
    m = re.search(r"\bbuild\s*\(\s*\)\s*\{", body)
    if not m:
        return False
    # Extract the build() body (brace matching)
    i = m.end() - 1
    depth = 0
    build_body = ""
    for j in range(i, len(body)):
        c = body[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                build_body = body[i:j + 1]
                break
    if not build_body.strip():
        return False
    return not (bool(_LEAF_VISUALS_RE.search(build_body)) or bool(_VISUAL_STYLES_RE.search(build_body)))


def collect_refs(body_text: str) -> set[str]:
    """Scan body/Options text for in-library references (component calls, type annotations, Options references).

    Pure regex; takes only identifiers that start with an uppercase letter and removes the
    BUILTIN_IDENTIFIERS allowlist. Returns base names (`FilterChip[]` becomes `FilterChip`,
    `VvBottomTabItemOptions` becomes its base name).
    """
    from .languages import BUILTIN_IDENTIFIERS

    refs: set[str] = set()
    # 1) Component calls that start uppercase: Xxx(  (this excludes lowercase builtins such as forEach( and console.log()
    refs |= set(re.findall(r"\b([A-Z][A-Za-z0-9_]*)\s*\(", body_text))
    # 2) Type annotations: : Xxx  (base name only, stopping before `[` or `<`; lowercase primitives are excluded by [A-Z])
    refs |= set(re.findall(r":\s*([A-Z][A-Za-z0-9_]*)", body_text))
    # 3) Options references: XxxOptions
    for m in re.finditer(r"\b([A-Z][A-Za-z0-9_]*)Options\b", body_text):
        refs.add(m.group(1) + "Options")
    return {r for r in refs if r not in BUILTIN_IDENTIFIERS}


def build_closure_slice(name: str, source: str, index, file_l1: list[str], budget: int) -> tuple:
    """Assemble a closure slice by priority: L0 (required) + L2 (required) + L1 (best effort) + L3 (fallback).

    Returns (slice_text, degraded).
    degraded=True means no target signature line could be located, so the discovered name
    and the declared name disagree; the whole file is truncated as a fallback.

    index is a ComponentIndex exposing .resolve(name) and .resolve_type(name).
    """
    from data_pipeline.adapters import arkts_utils

    _brace = arkts_utils._extract_brace_block
    budget_chars = budget * 2

    rec = index.resolve(name)
    kind = rec.kind if rec is not None else ""
    sig_line = _find_sig_line(source, name, kind)
    if not sig_line:
        # Degrade: no signature line found, so truncate the whole file (the prompt still asks about this single component)
        return _truncate_chars(source, budget_chars), True

    # L0: signature line + Options block; without Options, the struct/class body, which already
    # contains decorators and the signature line, so sig_line is not repeated
    options_block = ""
    for opt in (f"{name}Options", f"{name}Option"):
        ctx = _decl_context(source, opt, _brace)
        if ctx:
            options_block = ctx
            break
    body_block = _struct_body(source, name, _brace) if kind in ("component", "custom_dialog") else ""
    if options_block:
        l0 = f"{sig_line}\n\n{options_block}"
    elif body_block:
        l0 = body_block
    else:
        l0 = sig_line

    # L2: reference closure (required); a component maps to signature line + Options, a type to its declaration block
    refs = collect_refs(options_block or body_block or sig_line)
    seen: set[str] = set()
    l2_blocks: list[str] = []
    for ref in sorted(refs):
        if ref == name or ref in seen:
            continue
        seen.add(ref)
        rec2 = index.resolve(ref)
        if rec2 is not None:
            blk = "\n\n".join(p for p in (rec2.sig_line, rec2.options_block) if p)
        else:
            blk = index.resolve_type(ref) or ""
        if blk:
            l2_blocks.append(blk)
    l2 = "\n\n".join(l2_blocks)

    # Assemble: L0 + L2 are required and are not constrained by the budget
    out: list[str] = []
    used = 0
    for part in (l0, l2):
        if part:
            out.append(part)
            used += len(part) + 2

    # L1 best effort: fill the remaining space in order with the file's full type set (skipping blocks already present)
    existing = set(out)
    l1_added: list[str] = []
    for blk in file_l1 or []:
        if blk in existing:
            continue
        if used + len(blk) + 2 > budget_chars:
            break
        l1_added.append(blk)
        existing.add(blk)
        used += len(blk) + 2
    if l1_added:
        out.append("\n\n".join(l1_added))

    # L3 fallback: use the leftover budget at the end for a truncated implementation body
    remaining = budget_chars - used
    if remaining > 200:
        out.append(_truncate_chars(source, remaining))

    return "\n\n".join(out), False