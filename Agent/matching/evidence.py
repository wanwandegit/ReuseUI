"""ComponentEvidence: the observation contract for component matching (the basis for
separating identity from content).

Splits the signals of a tagged_tree node into four independent evidence blocks:
  - identity: component identity (semantic label / role / layout / child roles / structural
    signature); none of it describes specific text;
  - geometry: geometric observation (bbox);
  - content: content observation (the actual text of the subtree);
  - symbol: design-file Symbol / instance relations.

Architecture principle: component identity is judged independently of specific content by
default, so that specific content (a user name, "iPhone 17") does not push a card toward
different candidates. Subtree text is used as content evidence only for recall from the
local component-document index (_prescreen_data_driven) and in the later slot matching.
The identity description produced by identity_evidence.summary() is meant solely for
candidate ranking (a bge query) and is naturally separate from content.

This module depends only on the generic fields of a node dict (semantic_* / _class /
x/y/width/height / text / symbol_* / instance_*) and does not import
matching.processor, avoiding a circular dependency.
"""

from __future__ import annotations

from dataclasses import dataclass, field


# Direct child _class -> structural signature kind (a light mapping mirroring the tree-skeleton
# view of processor._node_signature_kind; no semantic heuristics here, semantics are carried by
# semantic_child_roles/kinds)
_STRUCT_CLASS_KIND = {
    "image": "image",
    "imag": "image",
    "icon": "icon",
    "text": "text",
    "label": "text",
    "button": "button",
    "number": "number",
    "group": "group",
    "container": "container",
    "stack": "group",
    "shape": "shape",
    "shapepath": "shape",
    "svg": "svg",
}


def _structure_kinds(node: dict) -> list[str]:
    """Sequence of child component kinds for the direct children
    (e.g. ['image', 'text', 'text', 'group'])."""
    kinds: list[str] = []
    for c in node.get("layers", []) or []:
        if not isinstance(c, dict):
            continue
        cls = str(c.get("_class") or "").strip().lower()
        kinds.append(_STRUCT_CLASS_KIND.get(cls, "other"))
    return kinds


def _collect_texts_raw(node: dict, max_items: int = 12) -> str:
    """Recursively collect the text field of the subtree
    (same conventions as processor._collect_node_texts_raw)."""
    texts: list[str] = []
    seen: set[str] = set()

    def _walk(n: dict) -> None:
        if len(texts) >= max_items:
            return
        t = n.get("text")
        if isinstance(t, str):
            t = t.strip()
            if t and t not in seen:
                seen.add(t)
                texts.append(t)
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                _walk(c)

    _walk(node)
    return "|".join(texts)


@dataclass
class IdentityEvidence:
    """Component identity signals (without specific text)."""

    label: str = ""  # semantic_label, e.g. "[卡片](背景=白; 横向排列)" (card, white background, horizontal)
    role: str = ""  # semantic_role
    content_kind: str = ""  # content_kind
    layout: str = ""  # semantic_layout
    child_roles: tuple[str, ...] = ()  # semantic_child_roles
    child_kinds: tuple[str, ...] = ()  # semantic_child_kinds
    structure: tuple[str, ...] = ()  # sequence of direct-child component kinds (_class -> kind)

    def summary(self) -> str:
        """Compress into an identity description for candidate ranking / the LLM
        (guaranteed to contain no subtree text)."""
        parts: list[str] = []
        if self.label:
            parts.append(self.label)
        if self.role and self.role != "other":
            parts.append(f"角色={self.role}")
        if self.content_kind and self.content_kind != "other":
            parts.append(f"内容={self.content_kind}")
        if self.layout:
            parts.append(f"布局={self.layout}")
        if self.child_roles:
            parts.append("子角色=" + "+".join(str(v) for v in self.child_roles))
        elif self.child_kinds:
            parts.append("子类型=" + "+".join(str(v) for v in self.child_kinds))
        if self.structure:
            parts.append("结构=" + "+".join(self.structure))
        return " ".join(p for p in parts if p)


@dataclass
class GeometryEvidence:
    """Geometric observation (bbox)."""

    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0


@dataclass
class ContentEvidence:
    """Content observation (the actual text of the subtree, raw form, for recall from the
    local component-document index and later slot matching)."""

    texts: str = ""


@dataclass
class SymbolEvidence:
    """Design-file Symbol / instance relations."""

    symbol_id: str = ""
    symbol_master_id: str = ""
    instance_owner: bool = False
    instance_member: bool = False

    @property
    def present(self) -> bool:
        return bool(self.symbol_id or self.symbol_master_id)


@dataclass
class ComponentEvidence:
    """A single component-matching observation: identity / geometry / content / symbol
    kept separate."""

    node_id: int = -1
    identity: IdentityEvidence = field(default_factory=IdentityEvidence)
    geometry: GeometryEvidence = field(default_factory=GeometryEvidence)
    content: ContentEvidence = field(default_factory=ContentEvidence)
    symbol: SymbolEvidence | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "node_id": self.node_id,
            "identity_summary": self.identity.summary(),
            "identity": {
                "label": self.identity.label,
                "role": self.identity.role,
                "content_kind": self.identity.content_kind,
                "layout": self.identity.layout,
                "child_roles": list(self.identity.child_roles),
                "child_kinds": list(self.identity.child_kinds),
                "structure": list(self.identity.structure),
            },
            "geometry": {
                "bbox": [self.geometry.x, self.geometry.y,
                         self.geometry.width, self.geometry.height],
            },
            "content_texts": self.content.texts,
            "symbol": ({
                "symbol_id": self.symbol.symbol_id,
                "symbol_master_id": self.symbol.symbol_master_id,
                "instance_owner": self.symbol.instance_owner,
                "instance_member": self.symbol.instance_member,
            } if self.symbol and self.symbol.present else None),
        }


def build_component_evidence(node: dict, node_id: int = -1) -> ComponentEvidence:
    """Build a ComponentEvidence from a tagged_tree node (pure function, for shadow / tests).

    It reads only the generic fields of the node dict; node_id is supplied by the caller
    (matching-pool index or id(node)).
    """
    def _get(key: str) -> str:
        v = node.get(key)
        return str(v) if isinstance(v, bool) else (v if isinstance(v, str) else "")

    roles = tuple(str(v) for v in (node.get("semantic_child_roles") or []))
    kinds = tuple(str(v) for v in (node.get("semantic_child_kinds") or []))

    symbol = None
    if node.get("symbol_id") or node.get("symbol_master_id"):
        symbol = SymbolEvidence(
            symbol_id=_get("symbol_id"),
            symbol_master_id=_get("symbol_master_id"),
            instance_owner=bool(node.get("_instance_owner")),
            instance_member=bool(node.get("instance_member")),
        )

    return ComponentEvidence(
        node_id=node_id,
        identity=IdentityEvidence(
            label=_get("semantic_label"),
            role=_get("semantic_role"),
            content_kind=_get("content_kind"),
            layout=_get("semantic_layout"),
            child_roles=roles,
            child_kinds=kinds,
            structure=tuple(_structure_kinds(node)),
        ),
        geometry=GeometryEvidence(
            x=float(node.get("x") or 0),
            y=float(node.get("y") or 0),
            width=float(node.get("width") or 0),
            height=float(node.get("height") or 0),
        ),
        content=ContentEvidence(texts=_collect_texts_raw(node)),
        symbol=symbol,
    )