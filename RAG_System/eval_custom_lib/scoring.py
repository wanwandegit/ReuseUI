"""Scoring primitives (no LLM, no network): ground-truth API extraction, generated-code
usage extraction, and three scores.

Core idea: reuse the conversion validator's source anchoring in reverse. Conversion uses
attr_patterns to decide whether an attribute the LLM proposed exists in the source, guarding
against extraction hallucination; here the attributes the generation LLM passes to a custom
component are anchored to the source the same way, and one that cannot be anchored and is not a
universal ArkUI attribute counts as generation hallucination. One anchoring scheme, consistent
at both ends.

The ground truth comes from the adapted_source code (parsed by
arkts_adapter._component_from_file), not from the doc-spec MD: the target is the real API, and
the MD may itself carry extraction defects, so source as oracle also measures the deviation of
the extraction layer.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Puts data_pipeline / Agent on the import path
_RAG_ROOT = Path(__file__).resolve().parent.parent
_PROJ_ROOT = _RAG_ROOT.parent
for _p in (str(_RAG_ROOT), str(_PROJ_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from data_pipeline.adapters import arkts_adapter  # noqa: E402
from data_pipeline.adapters.distill import languages, validator  # noqa: E402

# Fetch the arkts language profile (the source of the anchoring patterns)
_ARKTS_PROFILE = languages.get_profile(languages.ARKTS)
# Reuse the conversion validator's source anchoring (the same test as the conversion stage)
_any_match = validator._any_match

# Allowlist of universal ArkUI attributes/methods: a @Component struct may chain these, so
# they do not count as hallucination. A @Builder function cannot be chained, so any chained
# .method() is a call-form error (see score_call_form).
_UNIVERSAL_ATTRS = frozenset({
    "width", "height", "size", "padding", "margin", "border", "borderRadius",
    "borderWidth", "borderColor", "borderStyle", "backgroundColor", "backgroundImage",
    "backgroundImageSize", "foregroundColor", "opacity", "position", "zIndex",
    "align", "alignSelf", "direction", "markAnchor", "offset",
    "justifyContent", "alignItems", "alignContent", "lineHeight", "letterSpacing",
    "fontSize", "fontStyle", "fontWeight", "fontFamily", "fontColor", "textAlign",
    "textOverflow", "maxLines", "textCase", "decoration", "minFontScale", "maxFontScale",
    "visibility", "flexBasis", "flexGrow", "flexShrink", "aspectRatio", "displayPriority",
    "clip", "mask", "shadow", "blur", "backdropBlur", "saturate", "sepia", "invert",
    "brightness", "contrast", "grayscale", "hueRotate", "colorBlend", "transform",
    "rotate", "scale", "translate", "transition", "geometryTransition",
    "draggable", "enabled", "focusable", "focusOnTouch", "tabIndex", "mouseEffect",
    "overlay", "linearGradient", "sweepGradient", "radialGradient", "fillColor",
    "stroke", "strokeWidth", "strokeColor", "fillStyle", "objectFit",
    "responseRegion", "mouseRegion", "renderGroup", "imageRepeat", "id", "key",
    "sharedTransition", "useShadow", "contentTransition", "customDrawingInfo",
    "borderImage", "outline", "multiSubNodeModifier", "forEachNodeModifier",
})


@dataclass
class ComponentAPI:
    """A component's ground-truth API (parsed from source)."""
    name: str
    kind: str                       # builder / component / custom_dialog / reexport
    attributes: set[str] = field(default_factory=set)     # attribute-name set
    required: set[str] = field(default_factory=set)       # required attribute names
    events: set[str] = field(default_factory=set)         # event-name set
    attr_types: dict[str, str] = field(default_factory=dict)  # name -> type string
    found: bool = True              # whether the component is anchored in the source
    file_stem: str = ""             # source file stem (basis for the import module path)


def ground_truth_api(source_path: str, component: str) -> ComponentAPI:
    """Parse adapted_source code and extract the real API of a component.

    Uses arkts_adapter._component_from_file (tree-sitter) with include={component} to force the
    target component to be kept (avoiding an erroneous drop by the heuristic filter). In a
    multi-component file only the target is taken.
    """
    from pathlib import Path
    p = Path(source_path)
    if not p.exists():
        return ComponentAPI(name=component, kind="unknown", found=False)
    try:
        comps = dict(arkts_adapter._component_from_file(p, include={component}))
    except Exception:
        comps = {}
    comp = comps.get(component)
    if not comp:
        return ComponentAPI(name=component, kind="unknown", found=False)
    attrs, reqs, types = set(), set(), {}
    for name, typ, required, _default, _desc in comp.get("attributes", []):
        attrs.add(name)
        types[name] = typ
        if required:
            reqs.add(name)
    evs = {name for name, _sig in comp.get("events", [])}
    return ComponentAPI(
        name=component,
        kind=comp.get("kind", "unknown"),
        attributes=attrs,
        required=reqs,
        events=evs,
        attr_types=types,
        found=True,
        file_stem=p.stem,
    )


# ── Generated-code usage extraction ─────────────────────

@dataclass
class ComponentUsage:
    """How generated code uses a given custom component."""
    has_import: bool = False
    import_module: str = ""
    call_object_keys: set[str] = field(default_factory=set)   # Comp({ k: v }) top-level keys
    chained_methods: set[str] = field(default_factory=set)    # Comp(...).foo().bar()
    builder_chained: bool = False     # a @Builder call followed by .method() (a call-form error)
    instantiated: bool = False        # a Comp( call appears


def _balanced_paren(code: str, open_idx: int) -> int:
    """Starting at code[open_idx]=='(' return the index of the matching ')' (string literals ignored)."""
    depth = 0
    i = open_idx
    n = len(code)
    quote: str | None = None
    while i < n:
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ('"', "'", "`"):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1  # truncation fallback


def _top_level_keys(obj_text: str) -> set[str]:
    """Extract top-level keys from an object literal's text (the content inside the braces, with
    the outer braces already stripped).

    Depth-aware: top-level keys sit at depth 0; keys nested in a sub-object or array literal are
    excluded at depth >= 1.
    """
    keys: set[str] = set()
    depth = 0
    i = 0
    n = len(obj_text)
    quote: str | None = None
    while i < n:
        ch = obj_text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ('"', "'", "`"):
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif depth == 0 and ch == ":":
            # Walk back to the nearest identifier and take it as the key
            j = i - 1
            while j >= 0 and obj_text[j] in " \t":
                j -= 1
            k_end = j + 1
            k_start = k_end
            while k_start > 0 and (obj_text[k_start - 1].isalnum() or obj_text[k_start - 1] == "_"):
                k_start -= 1
            ident = obj_text[k_start:k_end]
            if ident and not ident[0].isdigit():
                keys.add(ident)
        i += 1
    return keys


def extract_usage(generated_code: str, component: str) -> ComponentUsage:
    """Extract how generated code uses a component (import, call arguments, chained methods)."""
    u = ComponentUsage()
    if not generated_code or not component:
        return u

    # import statement
    m = re.search(
        rf"import\s*\{{[^}}]*\b{re.escape(component)}\b[^}}]*\}}\s*from\s*['\"]([^'\"]+)['\"]",
        generated_code,
    )
    if m:
        u.has_import = True
        u.import_module = m.group(1)

    # All Comp( call sites (leading non-identifier so XxxComp is not matched; excludes function definition lines)
    for cm in re.finditer(rf"(?<![\w$]){re.escape(component)}\s*\(", generated_code):
        # @Builder export function VvCard(opt) is a declaration, not an instantiation: skip when the previous token is function
        if re.search(r"\bfunction$", generated_code[:cm.start()].rstrip()):
            continue
        open_idx = cm.end() - 1
        close_idx = _balanced_paren(generated_code, open_idx)
        arg_text = generated_code[open_idx + 1:close_idx]
        u.instantiated = True

        # Argument object { ... }: take the first top-level {
        brace = re.search(r"\{", arg_text)
        if brace:
            obj_start = brace.start()
            obj_close = _balanced_brace_in(arg_text, obj_start)
            obj_text = arg_text[obj_start + 1:obj_close]
            u.call_object_keys |= _top_level_keys(obj_text)

        # For a chained .method(, count only the run attached to the call expression (a
        # multi-line . chain is legal and stops at a new statement), instead of scanning the rest
        # of the file and wrongly picking up .onClick/.width() elsewhere.
        u.chained_methods = _chained_on_call(generated_code, close_idx)
        u.builder_chained = bool(u.chained_methods)
        break  # analyzing only the first call site is enough

    return u


def _chained_on_call(code: str, close_idx: int) -> set[str]:
    """From the call's closing ')' read the .method(...) chain attached to that call expression.

    It consumes only a continuous run of whitespace (newlines included), `.`, an identifier, `(`,
    and balanced arguments. After a `.method(...)` it ends the chain when the next non-whitespace
    is not `.` (a new statement, `}`, `;`, and so on). Line comments between links are supported.
    Returns the set of method names (excluding build).
    """
    methods: set[str] = set()
    i = close_idx + 1
    n = len(code)
    while True:
        # Skip whitespace and line comments
        j = i
        while j < n and code[j] in " \t\r\n":
            j += 1
        if j < n and code[j:j + 2] == "//":
            nl = code.find("\n", j)
            i = n if nl < 0 else nl + 1
            continue
        if j >= n or code[j] != ".":
            break
        # Read the method name
        k = j + 1
        m_start = k
        while k < n and (code[k].isalnum() or code[k] == "_"):
            k += 1
        name = code[m_start:k]
        if not name:
            break
        # A method name counts only when '(' follows it (this excludes things like './xx')
        p = k
        while p < n and code[p] in " \t":
            p += 1
        if p >= n or code[p] != "(":
            break
        if name != "build":
            methods.add(name)
        # Skip the method call's arguments (balancing parentheses), then continue to the next link
        i = _balanced_paren(code, p) + 1
    return methods


def _balanced_brace_in(text: str, open_idx: int) -> int:
    """Starting at text[open_idx]=='{' return the index of the matching '}'."""
    depth = 0
    i = open_idx
    n = len(text)
    quote: str | None = None
    while i < n:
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
                return i
        i += 1
    return n


# ── Source anchoring (reuses attr_patterns) ────────────

def _anchors_in_source(name: str, source: str) -> bool:
    """Whether name anchors to a token in the source (same semantics as validator._any_match)."""
    return _any_match(source, name, _ARKTS_PROFILE.attr_patterns)


# ── Scores ────────────────────────────────────────────────────

@dataclass
class ApiFidelityScore:
    used: set[str] = field(default_factory=set)
    correct: set[str] = field(default_factory=set)         # used and in the source API
    hallucinated: set[str] = field(default_factory=set)    # used but in neither the source API nor the universal attributes
    missing_required: set[str] = field(default_factory=set)  # required but not passed
    score: float = 0.0       # correct / max(1, used); lower with more hallucination


def score_api_fidelity(usage: ComponentUsage, api: ComponentAPI,
                       source: str) -> ApiFidelityScore:
    """Attributes passed by generated code versus the source's real API.

    - Both object keys and chained methods count as used (chained methods are legal only on a
      @Component struct).
    - In api.attributes/events, or anchored in the source, or in the universal-attribute
      allowlist means correct.
    - Otherwise hallucinated.
    - A required attribute not passed means missing_required.
    """
    s = ApiFidelityScore()
    if not api.found:
        s.score = 0.0
        return s
    # Chained methods count as used only for a @Component struct (@Builder chaining is a call-form error, scored separately)
    used = set(usage.call_object_keys)
    if api.kind in ("component", "custom_dialog"):
        used |= usage.chained_methods
    s.used = used

    valid = api.attributes | api.events
    for name in used:
        if name in valid or name in _UNIVERSAL_ATTRS:
            s.correct.add(name)
        elif _anchors_in_source(name, source):
            s.correct.add(name)  # anchored in the source (inline fields / sibling-component attributes)
        else:
            s.hallucinated.add(name)

    s.missing_required = api.required - used
    denom = max(1, len(used))
    # Correctness reduced by the hallucination share: no hallucination gives full marks, and hallucination covering half of used gives 0.5
    s.score = (len(s.correct) / denom) * (1 - len(s.hallucinated) / denom)
    s.score = max(0.0, min(1.0, s.score))
    return s


@dataclass
class ImportScore:
    correct: bool = False
    expected_module: str = ""
    actual_module: str = ""
    reason: str = ""


def expected_import_module(namespace: str, component: str, api: ComponentAPI) -> str:
    """The expected import module path.

    Same semantics as prompt_builder._component_import_module: prefer the import recorded in
    docs/custom/<lib>/*.md, and fall back to @ohos.<lib>.<file_stem>. Here the source file_stem
    serves as the fallback.
    """
    # Try to read the import line from docs/custom/<lib>/<comp>.md
    lib_name = namespace.split(":")[-1] if ":" in namespace else namespace
    from pathlib import Path
    docs_dir = _RAG_ROOT / "data_pipeline" / "docs" / "custom" / lib_name
    if docs_dir.is_dir():
        _ire = re.compile(r"import\s*\{[^}]*\}\s*from\s*['\"](@ohos[^'\"]+)['\"]")
        for md in docs_dir.glob("*.md"):
            try:
                txt = md.read_text(encoding="utf-8")
                mt = _ire.search(txt)
                if mt and re.search(rf"\b{re.escape(component)}\b", txt[:200]):
                    return mt.group(1)
            except OSError:
                continue
    prefix = f"@ohos.{lib_name}."
    return f"{prefix}{api.file_stem or component}"


def score_import(usage: ComponentUsage, namespace: str,
                 api: ComponentAPI) -> ImportScore:
    s = ImportScore()
    s.expected_module = expected_import_module(namespace, api.name, api)
    s.actual_module = usage.import_module
    if not usage.has_import:
        s.reason = "缺失 import 语句"
        return s
    if usage.import_module == s.expected_module:
        s.correct = True
        return s
    # Lenient: a match on the module's tail segment (the stem after the last .) also counts, since a copy-import rewrite changes the path to ../dir/Comp
    exp_stem = s.expected_module.rsplit(".", 1)[-1]
    if exp_stem and exp_stem in usage.import_module:
        s.correct = True
        s.reason = f"模块路径变体（期望 {s.expected_module}，实际 {usage.import_module}）"
        return s
    s.reason = f"模块不符（期望 {s.expected_module}，实际 {usage.import_module}）"
    return s


@dataclass
class CallFormScore:
    correct: bool = False
    kind: str = ""
    reason: str = ""


def score_call_form(usage: ComponentUsage, api: ComponentAPI) -> CallFormScore:
    """Whether the call form matches the component's declaration form.

    - @Builder function: must be called directly as Comp({...}), no chained .method().
    - @Component struct: instantiate Comp(), chaining allowed.
    - @CustomDialog: via a Controller, not strictly judged.
    """
    s = CallFormScore(kind=api.kind)
    if not api.found:
        s.reason = "组件未在源码锚到，无法判定形式"
        return s
    if not usage.instantiated:
        s.reason = "未出现组件调用"
        return s
    if api.kind == "builder":
        if usage.builder_chained:
            s.reason = "@Builder function 被链式调用 .method()（返回 void，编译报错）"
            return s
        s.correct = True
        return s
    if api.kind in ("component", "custom_dialog"):
        s.correct = True
        return s
    s.correct = True  # unknown/reexport is not strictly judged
    return s


# ── Extraction layer: doc-spec MD vs source ──────────────────

@dataclass
class DocFidelityScore:
    """The API a doc-spec MD describes versus the source's real API."""
    component: str = ""
    doc_attrs: set[str] = field(default_factory=set)
    doc_events: set[str] = field(default_factory=set)
    src_attrs: set[str] = field(default_factory=set)
    src_events: set[str] = field(default_factory=set)
    missing: set[str] = field(default_factory=set)       # in the source but not the doc (missed by extraction)
    hallucinated: set[str] = field(default_factory=set)  # in the doc but not the source (extraction hallucination)
    kind_correct: bool = False
    coverage: float = 0.0   # share of source attributes covered by the doc
    precision: float = 0.0  # share of doc attributes that are correct


def parse_doc_api(md_path) -> tuple[set[str], set[str], str]:
    """Extract attribute names, event names, and kind from a doc-spec MD.

    Structural conventions (docs_template.component_md): a "## 组件类型" section containing
    '@Builder function' / '@Component struct' gives the kind; otherwise the leading description
    decides it, falling back on "（@Builder 组件）" / '@Component' / '@CustomDialog'. Under the
    "## 属性" section each "### <name>" H3 heading on its own line is an attribute name, and
    under "## 事件" each "### <name>" is an event name.
    """
    from pathlib import Path
    p = Path(md_path)
    if not p.exists():
        return set(), set(), "unknown"
    txt = p.read_text(encoding="utf-8")
    kind = "unknown"
    # 1) Prefer the "## 组件类型" section
    m = re.search(r"## 组件类型.*?(@Builder function|@Component struct|@CustomDialog struct)", txt, re.DOTALL)
    if m:
        ktxt = m.group(1)
        if "CustomDialog" in ktxt:
            kind = "custom_dialog"
        elif "Builder" in ktxt:
            kind = "builder"
        else:
            kind = "component"
    else:
        # 2) Fallback: declaration-form markers in the leading description (arkts_adapter appends the kind to description)
        head = txt[:800]
        if "@CustomDialog" in head:
            kind = "custom_dialog"
        elif "@Builder" in head:
            kind = "builder"
        elif "@Component" in head:
            kind = "component"
    # Slice out each H2 section
    def section(name: str) -> str:
        mm = re.search(rf"^## {re.escape(name)}\s*$(.*?)(?=^## |\Z)", txt, re.DOTALL | re.MULTILINE)
        return mm.group(1) if mm else ""
    attrs = set(re.findall(r"^### (\w+)\s*$", section("属性"), re.MULTILINE))
    events = set(re.findall(r"^### (\w+)\s*$", section("事件"), re.MULTILINE))
    return attrs, events, kind


def score_doc_vs_source(md_path, api: ComponentAPI, source: str) -> DocFidelityScore:
    s = DocFidelityScore(component=api.name)
    s.doc_attrs, s.doc_events, doc_kind = parse_doc_api(md_path)
    s.src_attrs = api.attributes
    s.src_events = api.events
    s.kind_correct = (doc_kind == api.kind) or api.kind in ("reexport", "unknown")
    s.missing = (api.attributes | api.events) - (s.doc_attrs | s.doc_events)
        # Hallucination: in the doc but in neither the source nor the anchoring
    for n in (s.doc_attrs | s.doc_events) - (api.attributes | api.events):
        if n in _UNIVERSAL_ATTRS:
            continue
        if not _anchors_in_source(n, source):
            s.hallucinated.add(n)
    total_src = len(api.attributes | api.events) or 1
    s.coverage = 1 - len(s.missing) / total_src
    total_doc = len(s.doc_attrs | s.doc_events) or 1
    s.precision = 1 - len(s.hallucinated) / total_doc
    return s
