"""SlotManifest: parsing a doc-spec into a component's slot-semantics inventory.

Parses the attribute table of `RAG_System/data_pipeline/docs/custom/<lib>/<component>.md` into
structured slot definitions (kind / roles / required / default / description), used by slot
matching to solve the bipartite matching of "page node to component prop". Core principles:

  - the manifest is component knowledge, ComponentEvidence is page observation; the two are not
    mixed;
  - the kind classification (text/image/number/other) is identical to the older
    `_load_doc_component_schema`, so existing signature synthesis / disambiguation has zero
    behaviour change;
  - an `on*` callback (event) is marked `is_callback` and does not take part in the visible-
    component count: the old implementation read the `value:` type and wrongly classified
    `onSearch(value: string)` as text and `onChange(value: number)` as number into the signature,
    but a callback is not a visible component;
  - roles are fine-grained slot semantics (title/subtitle/avatar/action...), inferred
    deterministically from the prop name plus description plus default value (a first layer with
    no LLM), orthogonal to the annotation layer's coarse roles (text/image/button); slot matching
    uses them to match page child nodes.

The module parses only the custom-library doc-spec directory; it depends on no LLM / Neo4j, is
purely local and deterministic, and can be replayed offline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


# ── doc-spec parameter table structure ────────────────────────────────

_PROP_HEADER_RE = re.compile(r"^###\s+(\w+)")
_SIG_VALUE_RE = re.compile(r"^\w+\(\s*value:\s*([^)]*)")     # title(value: ResourceStr)
_VALUE_TYPE_RE = re.compile(r"value:\s*([A-Za-z_]\w*(?:\[\])?)")  # complete type including []
_TABLE_ROW_RE = re.compile(
    r"^\|\s*value\s*\|\s*([^|]+?)\s*\|\s*(是|否)\s*\|\s*(.*?)\s*\|"
)

# Image-semantic prop-name keywords (identical to the older comp_schema classification, to avoid behaviour drift)
_IMAGE_PROP_KEYWORDS = (
    "image", "logo", "icon", "avatar", "cover", "thumb", "photo", "picture",
    "src", "background", "banner", "poster",
)

_VISIBLE_KINDS = ("text", "image", "number")


def _base_type(raw_type: str) -> str:
    """Array types reduce to the base type (ResourceStr[] -> ResourceStr), matching the older value:[type] handling."""
    return re.sub(r"\[\]$", "", raw_type or "").strip()


def _clean_default(raw: str) -> str:
    """Clean a default value: strip surrounding quotes and whitespace; `-` (the no-default marker) becomes empty."""
    s = (raw or "").strip().strip("'\"")
    return "" if s == "-" else s


def _is_callback_prop(name: str) -> bool:
    """ArkUI on* callback convention: on followed by an uppercase letter. A callback is not a visible component."""
    return len(name) > 2 and name.startswith("on") and name[2].isupper()


# ── Slot kind classification (as comp_schema) ──────────────────

def _prop_kind(name: str, raw_type: str) -> str:
    """prop type to visible-component kind.

    Every `on*` callback is other (a callback does not render); ResourceStr/string becomes text or
    an image semantic (by the prop-name keywords, judged on the lowercased name, so a camel-case
    name like buildingImage still hits image); number becomes number; everything else
    (boolean / enum / color / Length / custom array) becomes other.
    """
    if _is_callback_prop(name):
        return "other"
    low = name.lower()
    base = _base_type(raw_type).lower()
    if base in ("resourcestr", "string"):
        return "image" if any(k in low for k in _IMAGE_PROP_KEYWORDS) else "text"
    if base == "number":
        return "number"
    return "other"


# ── Slot-role inference (exact, suffix, contains, kind) ─────
# Rule order is priority: an exact full name is best (the subtitle/title substring clash is
# caught by the exact rule first), a suffix is next (ArkUI naming conventions such as
# XxxText/XxxIcon), and contains is weakest (common words with a high substring-collision risk go
# nowhere else). All deterministic, no LLM.

_EXACT_ROLES: dict[str, tuple[str, ...]] = {
    "title": ("title",),
    "subtitle": ("subtitle", "description"),
    "name": ("name", "title"),
    "description": ("description", "content"),
    "content": ("content", "description"),
    "summary": ("summary", "description"),
    "badge": ("badge", "label"),
    "category": ("category", "tag"),
    "source": ("source", "meta"),
    "message": ("message", "text"),
    "notice": ("notice", "message"),
    "avatar": ("avatar", "image"),
    "logo": ("logo", "image"),
    "icon": ("icon", "image"),
    "cover": ("cover", "image"),
    "image": ("image",),
    "images": ("image", "list"),
    "src": ("image",),
    "search": ("search", "action"),
    "value": ("value", "number"),
    "price": ("price", "number"),
    "money": ("price", "number"),
    "count": ("count", "number"),
    "score": ("score", "count"),
    "rank": ("rank", "count"),
    "progress": ("progress", "number"),
    "time": ("time", "meta"),
    "status": ("status", "state"),
    "state": ("status", "state"),
    "label": ("label",),
    "labels": ("label", "list"),
    "tag": ("tag", "label"),
    "tags": ("tag", "label", "list"),
    "placeholder": ("placeholder", "input"),
    "input": ("input", "text"),
    "email": ("email", "message"),
    "text": ("text",),
    "output": ("output", "value"),
    "metric": ("metric", "value"),
    "texts": ("text", "list"),
}

# (suffix, roles): a name ending in suffix matches; order-sensitive, subtitle before title
_SUFFIX_ROLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("subtitle", ("subtitle", "description")),
    ("label", ("label", "tag")),
    ("placeholder", ("placeholder", "input")),
    ("title", ("title",)),
    ("description", ("description",)),
    ("avatar", ("avatar", "image")),
    ("category", ("category", "tag")),
    ("source", ("source", "meta")),
    ("icon", ("icon", "image")),
    ("image", ("image",)),
    ("logo", ("logo", "image")),
    ("thumbnail", ("image", "thumbnail")),
    ("banner", ("banner", "image")),
    ("count", ("count", "number")),
    ("price", ("price", "number")),
    ("score", ("score", "count")),
    ("rank", ("rank", "count")),
    ("progress", ("progress", "number")),
    ("time", ("time", "meta")),
    ("date", ("date", "time")),
    ("year", ("date", "time")),
    ("month", ("date", "time")),
    ("day", ("date", "time")),
    ("location", ("location",)),
    ("position", ("location",)),
    ("status", ("status", "state")),
    ("state", ("status", "state")),
    ("search", ("search", "action")),
    ("password", ("password", "input")),
    ("text", ("text", "value")),
    ("value", ("value", "number")),
    ("guess", ("value", "number")),
)

# (token, roles): a hit on containment; only strong semantic words with no substring-collision risk
_CONTAINS_ROLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("avatar", ("avatar", "image")),
    ("logo", ("logo", "image")),
    ("currency", ("price", "number")),
    ("discount", ("discount", "price")),
    ("promotion", ("promotion", "price")),
    ("bonus", ("bonus", "price")),
    ("likes", ("count", "social")),
    ("comments", ("count", "social")),
    ("shares", ("count", "social")),
    ("vote", ("count", "social")),
    ("steps", ("steps", "count")),
    ("search", ("search", "action")),
    ("password", ("password", "input")),
)

# Description-text refinement: domain words in the description are appended to the role list (the prop-name rules' result is not replaced)
_DESC_ROLE_TERMS: tuple[tuple[str, str], ...] = (
    ("价格", "price"), ("金额", "price"), ("售价", "price"),
    ("标题", "title"), ("名称", "name"), ("昵称", "name"), ("姓名", "name"),
    ("头像", "avatar"), ("图片", "image"), ("图像", "image"), ("照片", "image"),
    ("图标", "icon"), ("副标题", "subtitle"), ("简介", "description"),
    ("摘要", "description"), ("正文", "content"),
    ("标签", "tag"), ("分类", "category"), ("角标", "badge"),
    ("数量", "count"), ("个数", "count"), ("次数", "count"), ("人数", "count"),
    ("时间", "time"), ("日期", "date"), ("时刻", "time"),
    ("状态", "status"), ("进度", "progress"), ("得分", "score"), ("分数", "score"),
    ("位置", "location"), ("地点", "location"), ("来源", "source"),
    ("提示", "message"), ("消息", "message"), ("搜索", "search"),
    ("按钮", "button"), ("操作", "action"), ("占位", "placeholder"),
    ("步骤", "steps"), ("声音", "audio"), ("音乐", "audio"),
)


def _infer_roles(name: str, kind: str, is_list: bool, description: str) -> tuple[str, ...]:
    """prop to slot role: exact, then suffix, then contains, then kind fallback, and refined by the description."""
    low = name.lower()
    roles = _EXACT_ROLES.get(low)
    if roles is None:
        for suffix, cand in _SUFFIX_ROLES:
            if low.endswith(suffix):
                roles = cand
                break
    if roles is None:
        for token, cand in _CONTAINS_ROLES:
            if token in low:
                roles = cand
                break
    if roles is None:
        if kind == "image":
            roles = ("image",)
        elif kind == "number":
            roles = ("number",)
        else:
            roles = ("text",) if kind == "text" else ()
    if is_list and roles and "list" not in roles:
        roles = roles + ("list",)
    for term, r in _DESC_ROLE_TERMS:
        if term in (description or "") and r not in roles:
            roles = roles + (r,)
    return roles


# ── Data structures ──────────────────────────────────────────────────────

@dataclass
class SlotDef:
    """The slot definition of a single prop."""

    name: str
    kind: str                    # text / image / number / other (same as the older comp_schema)
    raw_type: str                # full declared type: ResourceStr / ResourceStr[] / number
    roles: tuple[str, ...]       # slot-semantic roles (title/subtitle/avatar/action...)
    required: bool = False
    default: str = ""            # placeholder example value in the description column (e.g. '新闻' / false / 28898)
    description: str = ""        # the description line between the declaration and the parameter table
    declaration: str = ""        # the raw `title(value: ResourceStr)` text
    is_callback: bool = False    # on* callback (not a visible component)

    @property
    def is_list(self) -> bool:
        return self.raw_type.endswith("]")

    @property
    def visible(self) -> bool:
        return not self.is_callback and self.kind in _VISIBLE_KINDS

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "kind": self.kind,
            "raw_type": self.raw_type,
            "roles": list(self.roles),
            "required": self.required,
            "default": self.default,
            "is_callback": self.is_callback,
        }


@dataclass
class ComponentSlots:
    """The slot inventory of one component (the parse result of a single doc-spec file)."""

    name: str
    summary: str = ""            # the component summary in the doc's leading paragraph
    props: list[SlotDef] = field(default_factory=list)

    def get(self, name: str) -> SlotDef | None:
        for p in self.props:
            if p.name == name:
                return p
        return None

    @property
    def visible_props(self) -> list[SlotDef]:
        return [p for p in self.props if p.visible]

    def kind_map(self) -> dict[str, str]:
        """The older comp_schema view: {lowercased prop name: kind} (a callback is other, same as
        the older implementation).

        Lowercasing the prop name keeps the older `_load_doc_component_schema` key format, so
        existing consumers (_match_signature_components / _schema_match_score iterate items()) and
        regression tests (schema.get('selectedhour')) are unchanged. Slot-level data uses the
        original camel-case name.
        """
        return {p.name.lower(): p.kind for p in self.props}


@dataclass
class SlotManifest:
    """The slot inventory of every custom-library component (name -> ComponentSlots)."""

    components: dict[str, ComponentSlots] = field(default_factory=dict)

    def get(self, name: str) -> ComponentSlots | None:
        return self.components.get(name)

    def comp_schema(self) -> dict[str, dict[str, str]]:
        """Derive the older comp_schema format: {component: {prop: kind}}, for existing signature consumers."""
        return {name: cs.kind_map() for name, cs in self.components.items() if cs.kind_map()}

    def visible_slot_counts(self) -> dict[str, int]:
        return {name: len(cs.visible_props) for name, cs in self.components.items()}


# ── Parse entry point ───────────────────────────────────────────────────

def _docs_root() -> Path:
    return (Path(__file__).resolve().parent.parent.parent
            / "RAG_System" / "data_pipeline" / "docs" / "custom")


def _parse_component_file(path: Path) -> ComponentSlots | None:
    name = path.stem
    if name.lower().startswith("readme"):
        return None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    summary = ""
    props: list[SlotDef] = []
    i = 0
    n = len(lines)
    # Leading component summary: the first non-empty line after # Name
    for k in range(1, min(n, 24)):
        s = lines[k].strip()
        if s and not s.startswith("#"):
            summary = s
            break

    while i < n:
        line = lines[i].strip()
        m = _PROP_HEADER_RE.match(line)
        if not m:
            i += 1
            continue
        prop_name = m.group(1)
        # Target declaration line: the prop name + `value:` (excludes on* event blocks and `### ` lines wrongly matched in a type section)
        declaration = ""
        raw_type = ""
        for j in range(i + 1, min(i + 4, n)):
            s = lines[j]
            if (prop_name in s and "value:" in s and "(" in s and ")" in s):
                declaration = s.strip()
                tm = _VALUE_TYPE_RE.search(s)
                if tm:
                    raw_type = tm.group(1)
                break
        # Description: the first non-empty line after the declaration and before **参数：**; the next ### is the prop boundary
        description = ""
        for k in range(i + 1, min(i + 30, n)):
            s = lines[k].strip()
            if not s:
                continue
            if s.startswith("###") or s.startswith("## "):
                break
            if s.startswith("**参数"):
                break
            if "=>" in s:
                continue  # an on* declaration line `onPress(() => void)` carries no value: and was not captured as a declaration
            if s.startswith("|") or s == declaration:
                continue
            description = s
            break
        # Required / default: the parameter-table row (| value | type | yes/no | description |);
        # stop at the next ### (prop boundary) or ## (section boundary) so an on* event block with
        # no table does not cross the prop boundary and grab a later prop's default.
        required = False
        default = ""
        for k in range(i + 1, min(i + 30, n)):
            s = lines[k].strip()
            if s.startswith("###") or s.startswith("## "):
                break
            if not s.startswith("|"):
                continue
            tm = _TABLE_ROW_RE.match(s)
            if tm:
                required = tm.group(2) == "是"
                default = _clean_default(tm.group(3))
                break
        kind = _prop_kind(prop_name, raw_type if raw_type else "")
        # A callback is not visible, so it gets no slot roles (slot matching will not match a page node to an on*)
        roles = () if _is_callback_prop(prop_name) else \
            _infer_roles(prop_name, kind, raw_type.endswith("]"), description)
        props.append(SlotDef(
            name=prop_name,
            kind=kind,
            raw_type=raw_type,
            roles=roles,
            required=required,
            default=default,
            description=description,
            declaration=declaration,
            is_callback=_is_callback_prop(prop_name),
        ))
        i += 1

    if not props:
        return None
    return ComponentSlots(name=name, summary=summary, props=props)


def build_slot_manifest(lib_names: list[str]) -> SlotManifest:
    """Build a SlotManifest from the doc-spec directory (a pure function, replayable offline / testable)."""
    manifest = SlotManifest()
    root = _docs_root()
    for lib in lib_names:
        lib_dir = root / lib
        if not lib_dir.is_dir():
            continue
        for p in sorted(lib_dir.glob("*.md")):
            cs = _parse_component_file(p)
            if cs:
                manifest.components[cs.name] = cs
    return manifest


# ── Structural evidence schema (from slot roles) ─────────────────
# The legacy comp_schema exposes only text/image/number/other (the four _prop_kind classes),
# while slot_schema's roles already carry semantics such as icon/progress/button/input. From here
# extract the "primitive structural roles a component expects", for observation-side structural
# matching, isolated from the legacy recall.

# Control/interaction primitive roles (focused on these four first; button is compatible with control)
_CONTROL_PRIMITIVE_ROLES = {"button", "icon", "progress", "input"}


def _is_primitive_control_role(role: str) -> str | None:
    """Normalize a slot role to a structural primitive (button/icon/progress/input); return None
    for a non-control role (image/text/number/title and similar are not control structures)."""
    if role == "button" or role == "control":
        return "button"
    if role == "icon":
        return "icon"
    if role == "progress":
        return "progress"
    if role == "input":
        return "input"
    return None


def structure_schema(manifest: SlotManifest) -> dict[str, set[str]]:
    """The set of primitive structural roles each component expects (control only: button / icon /
    progress / input).

    Extracted from the roles of visible props (a callback / invisible prop does not count). Used
    for structural matching: `observation-side control roles intersect component control roles`
    non-empty means a structural match. Does not change comp_schema / _schema_match_score (the
    legacy recall is fully isolated).
    """
    out: dict[str, set[str]] = {}
    for cname, cs in manifest.components.items():
        roles: set[str] = set()
        # Filter on callbacks only: a control role such as icon/progress may land on a kind=other
        # prop (e.g. playing: boolean -> kind=other, roles=['icon']), which visible_props would drop.
        for p in cs.props:
            if p.is_callback:
                continue
            for r in p.roles:
                prim = _is_primitive_control_role(r)
                if prim:
                    roles.add(prim)
        if roles:
            out[cname] = roles
    return out
