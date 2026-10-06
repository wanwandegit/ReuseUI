"""SlotMatcher: bipartite matching from page child nodes to component slots (props).

Once a component has been identified (a `kg_component` hit), the node's direct children
are mapped onto each slot of `ComponentSlots.visible_props` (image/name/category/price
...). The input side is the page observation (tagged_tree children); the library side is
component knowledge (SlotManifest). Both sides are scored by kind, role, relative
topology, and default text, then assigned greedily.

The split from component identification fixes the role of default text:
  - component identification weights default text at about zero (the identity query does
    not carry subtree text);
  - slot matching brings default text back as weak evidence (default/description join
    text_match).
The two do not conflict: a default value shows what the slot's wording looks like, not
that the page must contain it verbatim.

This stage writes its result to the decision_debug output (slot_assignment) only and does
not feed generation: generation still reads the matched nodes themselves, and the slot
mapping is an audit, evaluation, and diagnostic asset. Generation is wired to
ResolvedComponent only later.

The module depends only on generic node-dict fields (_class / semantic_label /
semantic_role / content_kind / text / x/y/width/height / layers) and does not import
matching.processor, to avoid a circular dependency. Slots use the types from slot_schema
(pure data, no dependencies).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from Agent.matching.slot_schema import ComponentSlots, SlotDef

# Assignment threshold: a slot is left unassigned below it (prefer omissions over noisy
# mappings that would disturb evaluation).
MIN_ASSIGN_SCORE = 0.40

# Typical slot positions (left/right within the parent bounding box). Only a two-sided
# contradiction is penalized: right slot at far left or left slot at far right.
_LEFT_ANCHORED_ROLES = {
    "avatar", "image", "logo", "icon", "cover", "thumbnail", "banner", "back",
}
_RIGHT_ANCHORED_ROLES = {
    "action", "button", "more", "confirm", "cancel", "close", "share",
    "like", "switch", "toggle", "checkbox", "state", "check",
}
# Slot role -> common domain words in the description/default value (used by role_match,
# appended after the slot_schema words to cover page text that holds a domain word).
_ROLE_DOMAIN_WORDS: dict[str, tuple[str, ...]] = {
    "title": ("标题", "名称", "姓名", "标题文字"),
    "name": ("名称", "姓名", "名字", "昵称"),
    "subtitle": ("副标题", "子标题", "描述行"),
    "description": ("简介", "描述", "说明", "摘要"),
    "price": ("价格", "金额", "售价", "¥", "￥", "元"),
    "count": ("数量", "个数", "次数", "人"),
    "time": ("时间", "日期", "时刻", "时长"),
    "message": ("消息", "内容", "通知", "文本"),
    "search": ("搜索", "查找", "检索"),
    "location": ("位置", "地点", "地址"),
    "status": ("状态", "进度", "等级"),
    "avatar": ("头像", "用户"),
    "category": ("分类", "类别", "标签"),
}

_NUMERIC_RE = re.compile(r"\d")


# ── Child kinds (same taxonomy as evidence and processor) ──────────────────────

def _child_text(node: dict, max_items: int = 8) -> str:
    """Recursively collect the node's own texts (raw page-observation content, for text_match)."""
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


def _child_kind(node: dict) -> str:
    """Classify a node into a visual component kind: image/text/number/button/other.

    - image or icon semantics ([图片]/[图标] labels or an image _class) -> image;
    - button -> button;
    - text ([文本] labels or a text class) -> number (when it contains digits) or text.
    """
    cls = str(node.get("_class") or "").strip().lower()
    label = (node.get("semantic_label") or "").strip().lstrip("`").lower()
    if label.startswith("[图标]") or label.startswith("[图片]"):
        return "image"
    if cls in ("button", "symbol") or label.startswith("[按钮]"):
        return "button"
    if cls in ("text", "label") or label.startswith("[文本]") or label.startswith("[文本组]"):
        text = _child_text(node)
        return "number" if _NUMERIC_RE.search(text) else "text"
    return "other"


def _collect_visible_components(node: dict) -> list[tuple[int, dict, str]]:
    """DFS-collect every visual component in the subtree (including text/image/button
    leaves inside nested containers).

    In a real design a component's area may be wrapped in a functional container (for
    example, a product-item component whose direct child is a ProductInfo group holding
    the content texts), so matching only direct children would find nothing. Here:
      - image/icon containers ([图片] labels) are collected whole (their inner decoration
        is not expanded level by level);
      - text/button leaves are collected;
      - other containers are expanded recursively; decorative nodes (shape/background)
        are excluded.

    Returns (collection-order index, node, kind). The index is the assignment's node_ids.
    """
    out: list[tuple[int, dict, str]] = []
    seen: set[int] = set()

    def _walk(n: dict) -> None:
        for c in n.get("layers", []) or []:
            if not isinstance(c, dict) or id(c) in seen:
                continue
            seen.add(id(c))
            cls = str(c.get("_class") or "").strip().lower()
            label = (c.get("semantic_label") or "").strip().lstrip("`").lower()
            if _is_decorative(c):
                # A background shape often wraps a functional container, so a decorative
                # node is not collected itself but is still recursed into so its inner
                # content passes through.
                _walk(c)
                continue
            if label.startswith("[图标]") or label.startswith("[图片]"):
                out.append((len(out), c, "image"))
                continue  # image containers are collected whole; their inner decoration is not expanded
            # [文本组] is a container of several texts, so it is expanded recursively
            # into individual text leaves; only true text/button leaves are collected whole.
            if label.startswith("[文本组]"):
                _walk(c)
                continue
            if (cls in ("text", "label") or label.startswith("[文本]")
                    or cls == "button" or label.startswith("[按钮]")):
                out.append((len(out), c, _child_kind(c)))
                continue
            _walk(c)  # plain container: recurse to find visual components

    _walk(node)
    return out


def _collect_img_refs(node: dict) -> list[str]:
    """Recursively collect the $r('app.media.X') image resource references in the subtree
    (from fills.image_ref).

    Aligned with generation/kg_direct_out._collect_img_refs: nodes of the parsing tree
    (the fills of an image Bitmap) carry the resource reference, and the matching stage
    flattens the first reference into the slot entry for generation to emit directly,
    since the generation-side CodeBlockNode has no fills.
    """
    out: list[str] = []
    if not isinstance(node, dict):
        return out
    for f in node.get("fills") or []:
        if isinstance(f, dict) and f.get("image_ref"):
            stem = f["image_ref"].rsplit("/", 1)[-1].split(".")[0]
            out.append(f"$r('app.media.{stem}')")
    for c in node.get("layers", []) or []:
        if isinstance(c, dict):
            out.extend(_collect_img_refs(c))
    return out


def _is_decorative(node: dict) -> bool:
    cls = str(node.get("_class") or "").strip().lower()
    label = (node.get("semantic_label") or "").strip().lower()
    return (cls in ("shape", "shapepath", "rectangle", "oval", "path", "line")
            or "装饰" in label)


def _relative_position(node: dict, parent: dict) -> float:
    """Horizontal normalized position of the child center within the parent bbox (0=leftmost, 1=rightmost)."""
    pw = float(parent.get("width") or 0)
    if pw <= 0:
        return 0.5
    cx = float(node.get("x") or 0) + float(node.get("width") or 0) / 2
    px = float(parent.get("x") or 0)
    return max(0.0, min(1.0, (cx - px) / pw))


# ── Individual scores ───────────────────────────────────────────────────

def _kind_score(child_kind: str, slot: SlotDef) -> float:
    """How well the component kind matches the slot kind (the most deterministic signal)."""
    sk = slot.kind
    if child_kind == "image":
        return 1.0 if sk == "image" else 0.0
    if child_kind == "button":
        # A button component matches action/button semantic slots, so kind gives no
        # positive evidence (kind is text/image/number)
        return 0.3  # defer to role/position
    if child_kind == "number":
        # Text containing digits ('10:28'/'28898') is still text, so entering a text slot
        # should not be heavily penalized; pure numbers score full in a number slot, and
        # _text_score separates the two by default-value semantics.
        return 1.0 if sk == "number" else (0.9 if sk == "text" else 0.0)
    if child_kind == "text":
        return 1.0 if sk == "text" else (0.4 if sk == "number" else 0.0)
    return 0.0


_TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")


def _role_score(child_kind: str, child_text: str, slot: SlotDef, child=None) -> float:
    """Match of slot role against child-node semantics (domain words are only searched in
    child_text, plus structural format; a weak signal).

    Note: structural words in the semantic label do not take part in domain-word matching.
    A child label looks like `[文本](Me)` or `[文本组](背景=白...)`, where 文本 is a
    structural word of the annotation layer; letting it hit the message/name slot's domain
    word 文本 would lift every text component to the same score (observed on PieChatBubble,
    where 'Me'/'Right aligned' all scored 0.762, broken only by an index tie-break).

    When the document is weak (default and description both empty), format heuristics add
    a semantic placement: time-formatted text goes to the time slot, short text of at most
    8 characters to the name slot, and long body text over 12 characters to the
    message/content slot. These are deterministic observations and do not affect the strong
    text_score evidence from a default hit.
    """
    ti = child_text.strip()
    # 0. Positive evidence for an image slot first: a sibling's semantic label is
    # occasionally misjudged as [按钮] by the annotation layer, but if the subtree carries
    # an image_ref it is an image component and escapes the "image slot gives no credit to
    # a non-image kind" penalty.
    has_img_ref = bool(_collect_img_refs(child)) if child is not None else False
    if slot.kind == "image" and has_img_ref:
        base = 0.8
    # 1. Roughly align slot role with component kind: a text slot should not take an
    # image, and an image slot should not take text
    elif slot.kind == "image" and child_kind != "image":
        base = 0.1
    elif slot.kind == "number" and child_kind == "text" and not _NUMERIC_RE.search(child_text):
        base = 0.15
    else:
        base = 0.5
    # 2. Domain-word refinement: a slot domain word found in the child's text boosts it
    for role in slot.roles:
        for word in _ROLE_DOMAIN_WORDS.get(role, ()):
            if word in child_text:
                base = 0.85
                break
    # 3. Format heuristics (fallback for a weak document; max never overrides a domain hit)
    if any(r in ("time", "date") for r in slot.roles) and _TIME_RE.match(ti):
        base = max(base, 0.9)
    if any(r in ("name", "sender", "avatar") for r in slot.roles) and 0 < len(ti) <= 8:
        base = max(base, 0.8)
    if any(r in ("message", "content", "description") for r in slot.roles) and len(ti) > 12:
        base = max(base, 0.8)
    return base


def _position_score(child_pos: float, slot: SlotDef) -> float:
    """Relative topology: consistency between the slot's left/right anchoring and the child's position."""
    if any(r in _LEFT_ANCHORED_ROLES for r in slot.roles):
        return 0.85 if child_pos < 0.35 else 0.35
    if any(r in _RIGHT_ANCHORED_ROLES for r in slot.roles):
        return 0.85 if child_pos > 0.6 else 0.35
    return 0.5


def _text_score(child_text: str, slot: SlotDef) -> float:
    """Default-value/description text semantic match: token overlap between the child text
    and the slot's default.

    The default value is an example of what the slot's wording looks like, so default text
    re-enters at the slot level: overlap scores 1.0, no overlap is a light penalty of 0.3,
    and a missing default is neutral at 0.5. An exact match such as time.default '10:28'
    against page text '10:28' should be high-confidence evidence, not a weak signal.
    """
    default = (slot.default or "").strip().lower()
    ct = child_text.strip().lower()
    if not default or default in ("-", "[]", "false", "true"):
        return 0.5
    if not ct:
        return 0.5
    tokens = [t for t in re.split(r"[\s,，。;；、\"':]+", default) if t]
    if not tokens:
        return 0.0 if ct else 0.5
    if all(t in ct for t in tokens):
        return 1.0
    if any(len(t) >= 2 and t in ct for t in tokens):
        return 0.85
    return 0.3


def _description_score(child_text: str, slot: SlotDef) -> float:
    """A subject word from the slot description appears in the child text (for example "商品价格" against page "价格")."""
    desc = (slot.description or "").lower()
    subject_words = ("价格", "标题", "名称", "时间", "图片", "头像", "数量",
                     "分类", "状态", "简介", "来源", "日期", "消息", "搜索")
    for w in subject_words:
        if w in desc and w in child_text:
            return 1.0
    return 0.5


def _slot_score(
    child: dict,
    parent: dict,
    child_kind: str,
    slot: SlotDef,
) -> float:
    """SlotScore = 0.35*kind + 0.25*role + 0.15*position + 0.15*text + 0.10*desc."""
    child_text = _child_text(child)
    child_pos = _relative_position(child, parent)
    return (
        0.35 * _kind_score(child_kind, slot)
        + 0.25 * _role_score(child_kind, child_text, slot, child)
        + 0.15 * _position_score(child_pos, slot)
        + 0.15 * _text_score(child_text, slot)
        + 0.10 * _description_score(child_text, slot)
    )


# ── Assignment entry point ──────────────────────────────────────────────

@dataclass
class SlotAssignment:
    """Slot-to-child assignment result (feeds direct generation from the generation stage on)."""

    component: str
    slots: dict[str, dict[str, object]]  # slot name -> {"node_ids": [...], "value": str}
    unassigned: list[int] = None  # noqa: N815  -- indices of unassigned child nodes
    slot_confidence: dict[str, float] = field(default_factory=dict)  # per-slot confidence
    component_confidence: float = 0.0  # component-level confidence (mean of assigned slots, 0-1)

    def to_dict(self) -> dict[str, object]:
        return {
            "component": self.component,
            "slots": self.slots,
            "unassigned": self.unassigned or [],
            "slot_confidence": self.slot_confidence,
            "component_confidence": round(self.component_confidence, 3),
        }

    def direct_out_ready(
        self, slots: ComponentSlots | None,
        *,
        min_avg: float = 0.7,
    ) -> bool:
        """Direct-generation criterion: only a high-confidence mapping may let generation
        synthesize by rule and skip the LLM.

        - slot_assignment must be non-empty (an empty assignment never goes direct);
        - the **mean confidence of assigned slots is at least min_avg** (a low-quality
          mapping is better handed to the LLM to fill in details from the image);
        - **every required slot of the component must be hit**, since a missing required
          prop makes direct generation fail to compile;
        - assigned slots are at least one third of the visible slots (a large shortfall
          means the match is unreliable).
        """
        if not self.slots or not self.slot_confidence:
            return False
        if slots is not None:
            visible = slots.visible_props
            if not visible:
                return False
            required = [p.name for p in visible if p.required]
            missing_required = [r for r in required if r not in self.slots]
            if missing_required:
                return False
            coverage = len(self.slots) / len(visible)
            if coverage < 1 / 3:
                return False
        return self.component_confidence >= min_avg


def match_children_to_slots(
    node: dict,
    slots: ComponentSlots | None,
) -> SlotAssignment | None:
    """Bipartite matching from a hit component's subtree visual components to its slots (a
    pure function).

    Components come from the whole subtree (_collect_visible_components expands nested
    containers deeply). A global top-pair greedy pass assigns all (slot, component) pairs
    in descending score order, with the highest-scoring pairs taking their slot first
    (among number slots of equal score such as price and count, a slight default-text
    difference decides who takes the target). Required slots get a small perturbation to go
    first, and a total score below MIN_ASSIGN_SCORE means the slot stays unassigned.
    """
    if slots is None:
        return None
    candidates = _collect_visible_components(node)
    if not candidates or not slots.visible_props:
        return None

    pairs: list[tuple[float, bool, SlotDef, int]] = []
    for slot in slots.visible_props:
        for idx, child, ck in candidates:
            score = _slot_score(child, node, ck, slot)
            if score >= MIN_ASSIGN_SCORE:
                pairs.append((score, slot.required, slot, idx))

    assigned_child: set[int] = set()
    assigned_slot: set[str] = set()
    result: dict[str, dict[str, object]] = {}
    confidence: dict[str, float] = {}
    # Descending: higher scores take their slot first; a +0.2 perturbation on required slots makes them go before ordinary ones
    pairs.sort(key=lambda t: (-(t[1] and t[0] + 0.2 or t[0]), t[3]))
    for score, _req, slot, idx in pairs:
        if idx in assigned_child or slot.name in assigned_slot:
            continue
        assigned_child.add(idx)
        assigned_slot.add(slot.name)
        entry: dict[str, object] = {
            "node_ids": [idx],
            "value": _child_text(candidates[idx][1]),
        }
        # Image slot: flatten the assigned component's subtree image_ref into the slot
        # entry. During direct generation the generation-side CodeBlockNode has no fills,
        # so it depends on the resource reference carried over here; in a real pipeline
        # the image slot was otherwise dropped and the component rendered a placeholder.
        if slot.kind == "image":
            refs = _collect_img_refs(candidates[idx][1])
            if refs:
                entry["resource"] = refs[0]
        result[slot.name] = entry
        # Confidence: the score includes the required perturbation, so subtract it before
        # recording; without the perturbation it is the raw score
        confidence[slot.name] = round(min(1.0, score - (0.2 if _req else 0.0)), 3)
    # Component-level confidence = mean over assigned slots (0 when nothing was assigned)
    component_conf = (sum(confidence.values()) / len(confidence)) if confidence else 0.0
    return SlotAssignment(
        component=slots.name,
        slots=result,
        unassigned=[i for i, _, _ in candidates if i not in assigned_child],
        slot_confidence=confidence,
        component_confidence=round(component_conf, 3),
    )