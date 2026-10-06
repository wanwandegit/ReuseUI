"""Instance tree builder: derive the visual instance layer from a cleaned ui_tree using local rules only, with no LLM.

Design constraints:
1. Instance generation never reads component names, only content facts (title/body/metadata/image/icon).
2. No fixed sample coordinates.
3. The original ui_tree is never modified (every instance member references a _source.guid or a stable hash).
4. Not every visual repetition is forced to be a component repetition (similar containers that differ in size or structure are not merged).
5. When an instance confidence is below threshold, component results are not propagated (the matching consumer decides).
6. Every instance can be traced back to the original nodes (primary/supporting member id indices).
7. If instance tree construction fails, matching falls back to node level (SpatialState.instance_tree=None suffices).
8. Every instance decision is explainable through the evidence and debug records.

Instance source priority:
1. Native Sketch Symbol instances (a node carrying symbol_id / symbol_master_id).
2. Existing container instances (a container holding several meaningful children, not a pure background/Mask/decorative wrapper).
3. Flat node aggregation (sibling text/image/metadata aggregated into one instance by geometry and content role).

Repeat groups and variants: instances with similar normalized layout signatures join the same repeat_group_id and structurally compatible variants (text_meta / text_meta_image) may coexist. Ownership resolution guarantees a primary node belongs to a single subject instance, backgrounds and Masks are demoted to supporting members, and unabsorbed nodes are written to unassigned_node_ids.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Callable, Optional

from Agent.perception.instance_models import _node_identity, make_instance, merged_bbox

log = logging.getLogger(__name__)

# Geometry and content-fact constants (generic, not tied to any component or sample coordinate)
_DECORATIVE_CLASSES = {"shapepath", "shape", "rectangle", "oval", "path", "line"}
_CONTAINER_CLASSES = {"group", "shapegroup", "symbolmaster", "artboard", "frame", "symbol"}
_TEXT_CLASSES = {"text"}
_IMAGE_CLASSES = {"image", "bitmap"}
_DECORATIVE_LABELS = {
    "background", "bg", "mask", "遮罩", "背景", "蒙版", "backdrop", "shadow",
    "scrim", "overlay", "hover", "placeholder", "占位",
}
# Metadata text such as time or source (rule facts, not component names)
_META_PATTERNS = [
    re.compile(r"^\d{1,2}:\d{2}$"),        # 07:30
    re.compile(r"^\d{1,2}月\d{1,2}日$"),   # month and day, e.g. "8月21日"
    re.compile(r"^\d{4}-\d{2}(-\d{2})?$"), # 2024-08-21
    re.compile(r"^\d+\s*\u5206\u949f"),    # N minutes
    re.compile(r"^\d+\s*[mM]ins?$"),       # 9 mins
    re.compile(r"^(昨天|前天|刚刚|今天)"),  # relative day words such as "昨天"
]
_MAX_META_LEN = 32

# Flat aggregation parameters
# Vertical merge threshold within a content column: the in-row gap from a title to its
# metadata is about 20-30px, while the gap between cards is about 75-90px. A threshold of
# 48 separates consecutive text within a row from separation between cards, so a news list
# is not merged into one over-long content column.
_FLAT_V_GAP_MAX = 48.0       # max vertical gap between adjacent texts in one content column (px)
_FLAT_H_GAP_MAX = 28.0       # max horizontal gap between text and an image/icon to its right (px)
_FLAT_ROW_ALIGN_EPS = 6.0    # y-alignment tolerance for adjacent texts (px)
_FLAT_MIN_TEXTS = 2          # a flat aggregation needs at least 2 texts
_FLAT_MAX_HEIGHT_RATIO = 0.35  # aggregated group height must not exceed this fraction of the page height
_FLAT_MAX_WIDTH_RATIO = 0.8
_FLAT_SINGLE_TITLE_MIN_AREA = 1200  # min area for a single-text row to become an instance (px²)
_FLAT_SINGLE_TITLE_MIN_SPAN = 24     # min width/height for a single-text row to become an instance (px)
_FLAT_WIDE_TITLE_MIN_WIDTH = 150.0   # min width for a compact row to count as a content anchor row (px)
_FLAT_CARD_TITLE_MIN_WIDTH = 80.0    # min width for title/body text inside a card background shape (px)

# Container instance parameters
_CONTAINER_MIN_TEXTS = 2     # a container needs at least 2 meaningful texts
_CONTAINER_DIRECT_CHILD_SCORE = 0.55  # lower bound on the fraction of non-decorative direct children
_CONTAINER_MIN_CHILDREN = 2
_CONTAINER_MAX_OVERLAP = 0.92  # a container overlapping the page/an ancestor container beyond this value does not become its own instance
# Lower bound on a container instance's text content: at least one title-role (wide) text
# or at least 2 direct children that carry text. Real cards (the component area) always
# contain title/body text; a separator or a timestamp group is metadata rather than the
# card itself, so a container with only small labels or pure metadata is not an instance carrier.
_CONTAINER_MIN_TITLE_TEXT = 10    # min width of a direct-child text (px); below this it counts as a label

# Repeat groups
_REPEAT_MIN_MEMBERS = 2      # at least 2 sibling instances with the same signature
_REPEAT_MAX_OVERLAP = 0.30
# Same-group size compatibility: a large area or height ratio means different container
# types. A chat bubble group, an input bar, and a keyboard can all be container plus three
# texts yet be semantically unrelated, so grouping by text count alone would propagate a
# component across unrelated types. A news card with a header image is roughly 2.9x a list
# row, which is still allowed.
_REPEAT_MAX_AREA_RATIO = 3.5

# Ownership resolution
_SUPPORTING_MAX_AREA = 0.06   # max share of the page area (backgrounds/Masks etc.)

# Component names are forbidden here: the instance stage only allows content-role words
_CONTENT_ROLES = {"title", "body", "metadata", "image", "icon"}


def build_instance_tree(
    ui_tree: dict,
    *,
    enabled: bool = True,
    page_name: str = "",
    debug: bool = False,
) -> Optional[dict]:
    """Derive the instance tree from a cleaned ui_tree; the input tree is not modified.

    Returns the top-level structure; returns None when enabled=False or construction fails
    (the caller then falls back to node-level matching).
    """
    if not enabled or not isinstance(ui_tree, dict):
        return None
    try:
        builder = _InstanceBuilder(ui_tree, debug=debug)
        return builder.run(page_name=page_name)
    except Exception as e:  # noqa: BLE001: an instance-tree failure must not block parsing
        log.warning("实例树构建失败，回退节点级匹配: %s", e)
        return None


def _is_decorative_node(node: dict) -> bool:
    """Decide whether a node is a background, Mask, or decorative layer (name heuristic plus size and absence of text)."""
    cls = (node.get("_class") or "").lower()
    if cls in _TEXT_CLASSES:
        return False
    name = (node.get("name") or "").lower()
    if any(tok in name for tok in _DECORATIVE_LABELS):
        return True
    if cls not in _DECORATIVE_CLASSES and cls not in _CONTAINER_CLASSES:
        return False
    if node.get("text"):
        return False
    w = float(node.get("width") or 0)
    h = float(node.get("height") or 0)
    if not node.get("layers"):
        # a leaf shape with no children: a rounded corner, fill, or small Mask overlay
        return True
    # overlay container: no text, a shape class, and an area close to the union of its children (a decorative wrapper)
    inner = [_node_identity(c) for c in node.get("layers", []) if isinstance(c, dict)]
    if not inner:
        return True
    area = w * h
    if area <= 0:
        return True
    _x0 = min(float(c.get("x") or 0) for c in node["layers"] if isinstance(c, dict))
    _y0 = min(float(c.get("y") or 0) for c in node["layers"] if isinstance(c, dict))
    _x1 = max(float(c.get("x") or 0) + float(c.get("width") or 0)
              for c in node["layers"] if isinstance(c, dict))
    _y1 = max(float(c.get("y") or 0) + float(c.get("height") or 0)
              for c in node["layers"] if isinstance(c, dict))
    inner_area = max(0.0, _x1 - _x0) * max(0.0, _y1 - _y0)
    return inner_area <= 0 or area / inner_area > 4.0


def _node_role(node: dict) -> str:
    """Provisional content role: title/body/metadata/image/icon/unknown.

    Describes content facts only and never uses component names; text is taken from the
    node's own text field (a leaf) and containers are not recursed into (the caller handles
    container roles separately).
    """
    cls = (node.get("_class") or "").lower()
    if cls in _IMAGE_CLASSES or (cls in _CONTAINER_CLASSES and node.get("image_ref")):
        return "image"
    if cls not in _TEXT_CLASSES:
        return "unknown"
    raw = (node.get("text") or "").strip()
    if not raw or len(raw) > 120:
        return "unknown" if raw else "unknown"
    lowered = raw.lower()
    if _is_icon_like(raw):
        return "icon"
    # time/source/category metadata (short text matching a known pattern)
    if len(raw) <= _MAX_META_LEN and any(p.search(raw) for p in _META_PATTERNS):
        return "metadata"
    # Long text containing punctuation separators is body; otherwise title. Word and
    # character counts are the key signal: short labels such as "3 Hours" are titles, and
    # only texts matching a known metadata pattern are metadata. The rule: a text within
    # the meta length limit that contains a Chinese date (N年N月N日) is metadata, other
    # short texts are titles.
    if len(raw) <= _MAX_META_LEN and re.search(r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日", raw):
        return "metadata"
    if re.search(r"[，。！？.!?]", raw) and len(raw) >= 12:
        return "body"
    return "title"


def _is_icon_like(text: str) -> bool:
    """Icon test: short text (<=6 characters), no descriptive CJK words, containing symbol glyphs."""
    if not text or len(text) > 6:
        return False
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    # pure emoji, arrow, or letter glyphs
    if any(ch in text for ch in "▶︎►●■◆★☆❤♥♪♫✓✕×→←↑↓"):
        return True
    return not cjk and not re.fullmatch(r"[A-Za-z0-9\s.,!?'\"-]+", text)


def _iter_nodes(root: dict):
    """Yield every dict node in depth-first order, including the root."""
    yield root
    for c in root.get("layers", []) or []:
        if isinstance(c, dict):
            yield from _iter_nodes(c)


def _iterator(root: dict, predicate: Callable[[dict], bool] = lambda n: True):
    for n in _iter_nodes(root):
        if predicate(n):
            yield n


def _children(node: dict) -> list[dict]:
    return [c for c in node.get("layers", []) or [] if isinstance(c, dict)]


def _rect(node: dict) -> tuple[float, float, float, float]:
    return tuple(float(node.get(k) or 0) for k in ("x", "y", "width", "height"))


def _area(node: dict) -> float:
    return float(node.get("width") or 0) * float(node.get("height") or 0)


def _iou_rect(a: tuple, b: tuple) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _contains_rect(outer: tuple, inner: tuple, eps: float = 1.0) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return (ox <= ix + eps and oy <= iy + eps
            and ox + ow >= ix + iw - eps and oy + oh >= iy + ih - eps)


class _InstanceBuilder:
    def __init__(self, ui_tree: dict, debug: bool = False):
        self.tree = ui_tree
        self.page_w = float(ui_tree.get("width") or 1.0)
        self.page_h = float(ui_tree.get("height") or 1.0)
        self.page_area = self.page_w * self.page_h or 1.0
        self.debug = debug
        # all nodes (including the root) and the "id to ancestor chain" map
        self.all_nodes: list[dict] = list(_iter_nodes(ui_tree))
        self.distinct_ids: dict[str, dict] = {}
        for n in self.all_nodes:
            self.distinct_ids.setdefault(_node_identity(n), n)
        self.parent_of: dict[int, Optional[dict]] = {}
        self._build_parent_map()
        self.instances: list[dict] = []
        self.relations: list[dict] = []
        self.repeat_seqs: dict[str, int] = defaultdict(int)
        # ownership: primary claims (a primary belongs to a single subject instance) and supporting claims
        self._primary_claimed: dict[str, str] = {}
        self._support_claimed: dict[str, str] = {}
        self._region_parent: dict[str, Optional[dict]] = {}

    # ── Node info ─────────────────────────────────────────

    def _build_parent_map(self) -> None:
        def walk(n: dict, parent: Optional[dict]) -> None:
            self.parent_of[id(n)] = parent
            for c in _children(n):
                walk(c, n)
        walk(self.tree, None)

    def _sibling_nodes(self, node: dict) -> list[dict]:
        parent = self.parent_of.get(id(node))
        if parent is None:
            return []
        return [c for c in _children(parent) if c is not node]

    def _subtree_texts(self, node: dict, limit: int = 20) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()

        def walk(n: dict) -> None:
            if len(out) >= limit:
                return
            t = (n.get("text") or "").strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
            for c in _children(n):
                walk(c)
        walk(node)
        return out

    def _subtree_has_text(self, node: dict) -> bool:
        return any((c.get("text") or "").strip() for c in _iter_nodes(node))

    # ── Skip claimed subjects ──────────────────────

    def _effective_children(self, container: dict) -> list[dict]:
        """Direct children of a container, excluding nodes already claimed by another subject instance (primary members are mutually exclusive).

        A node nested inside an instantiated member (already absorbed into some instance's
        subject members) is not a candidate for a new subject instance and can only become
        a supporting member. During backtracking the same node may be reached through an
        ancestor container (already a subject instance) and through its own container, so it
        is excluded here uniformly.
        """
        return [c for c in _children(container)
                if _node_identity(c) not in self._primary_claimed]

    # ── 1. Native Sketch Symbol instances ──────────────────

    def _symbol_instances(self) -> int:
        made = 0
        for node in self.all_nodes:
            src = node.get("_source") or {}
            symbol_id = src.get("symbol_id") or node.get("symbolId") or ""
            symbol_master = src.get("symbol_master_id") or node.get("symbolMasterID") or ""
            if not (symbol_id or symbol_master):
                continue
            if node.get("_class", "").lower() == "artboard":
                continue
            gid = _node_identity(node)
            if gid in self._primary_claimed:
                continue
            members = self._collect_symbol_members(node)
            primary = [gid]
            supporting = [m for m in members if m != gid]
            box = merged_bbox([node] + [self.distinct_ids[m] for m in supporting
                                        if m in self.distinct_ids])
            inst = make_instance(
                self._new_instance_id("symbol"),
                "symbol",
                [node],
                bbox=box,
                primary_member_node_ids=primary,
                supporting_member_node_ids=supporting,
                confidence=0.95,
                evidence={"source_symbol": True, "symbol_id": symbol_id or symbol_master},
            )
            self._register(inst)
            self._mark_members_claimed(primary, supporting)
            made += 1
        return made

    def _collect_symbol_members(self, node: dict) -> list[str]:
        """Collect the stable ids of all nodes in a symbol node's subtree (members outside the subject become supporting)."""
        out: list[str] = []
        for n in _iter_nodes(node):
            gid = _node_identity(n)
            if gid not in out:
                out.append(gid)
        return out

    # ── 2. Existing container instances ─────────────────

    def _existing_container_instances(self) -> int:
        made = 0
        # small to large: child containers are instantiated first and a parent only absorbs the still-unclaimed children.
        containers = [n for n in self.all_nodes
                      if (n.get("_class") or "").lower() in _CONTAINER_CLASSES]
        containers.sort(key=_area)
        # Nested-container dedup: an inner and outer wrapper of the same card both carry
        # semantic text, so instantiating both would split one card into two instances. The
        # outermost is instantiated and the inner one yields: an inner container spatially
        # absorbed by an outer container (IoU >= 0.8) skips instantiation.
        nested_suppressed: set[int] = set()
        for outer in containers:
            if (outer.get("_class") or "").lower() == "artboard":
                continue
            for inner in containers:
                if inner is outer or id(inner) in nested_suppressed:
                    continue
                if self._overlaps_major_ancestor(inner):
                    continue
                if _iou_rect(_rect(outer), _rect(inner)) >= 0.8 and _area(inner) < _area(outer):
                    nested_suppressed.add(id(inner))
        # A container absorbed by a card background does not become its own instance: a
        # semantic container sitting inside a region background shape, if instantiated
        # first, would later let the flat shape anchor absorb that background into the same
        # header-card instance, producing two duplicate instances for one card. The rule: a
        # container spatially contained by a card-background shape (a shapePath/rectangle
        # covering 20k to 55% of the page) yields to the shape anchor. Tab bars and
        # navigation containers (at least 2 short horizontal labels) are not absorbed, since
        # they are independent components and the shape is only their background.
        _card_bg_shapes = [
            n for n in self.all_nodes
            if (n.get("_class") or "").lower() in _DECORATIVE_CLASSES
            and 20000 <= _area(n) <= self.page_area * 0.55
            # A shape containing a tab/navigation container is not a card background; it does
            # not take part in card instantiation, so the tab container itself becomes a
            # compact instance.
            and not any(self._is_tab_like_container(c) for c in
                        (n.get("layers") or []) if isinstance(c, dict))
        ]
        for container in containers:
            if id(container) in nested_suppressed:
                continue
            if (container.get("_class") or "").lower() == "artboard":
                continue
            if self._is_tab_like_container(container):
                continue
            if self._is_short_value_container(container):
                # A short-value/time group (07:00+AM, a number, etc.) is not a card container;
                # making it an instance would claim its members before matching's label+value
                # structure can, keeping a time row from aggregating into a time picker.
                continue
            ca = _area(container)
            if ca <= 0:
                continue
            cr = _rect(container)
            # Card-background suppression: a container spatially contained by a card-background
            # shape with an area share below 0.9 yields to the background (absorbed by
            # _flat_regions into a whole-card instance). Tab/navigation containers are
            # excluded, since they are independent components and the background is only
            # their fill.
            if any(
                _area(s) > ca and _contains_rect(_rect(s), cr) and ca / _area(s) < 0.9
                and not self._is_tab_like_container(container)
                for s in _card_bg_shapes
            ):
                nested_suppressed.add(id(container))

        for container in containers:
            if id(container) in nested_suppressed:
                continue
            if (container.get("_class") or "").lower() == "artboard":
                continue
            if self._is_short_value_container(container):
                # A short-value/time group does not become its own container instance (same as above; left for the label+value structure)
                continue
            gid = _node_identity(container)
            if gid in self._primary_claimed:
                continue
            eff = self._effective_children(container)
            if len(eff) < _CONTAINER_MIN_CHILDREN:
                # A middle wrapper container holding a header-card title and body may have
                # only 1 direct child container yet contribute 2 texts across its subtree.
                # It is still recognized as a card container (an existing container
                # instance), and its members join the instance.
                if not eff and len(self._subtree_texts(container)) >= _CONTAINER_MIN_TEXTS:
                    eff = [c for c in _children(container)]
                else:
                    continue
            scores = [1 - _is_decorative_node(c) for c in eff]
            if not scores:
                continue
            non_decor_ratio = sum(scores) / len(scores)
            if non_decor_ratio < _CONTAINER_DIRECT_CHILD_SCORE:
                continue
            texts = self._subtree_texts(container)
            if len(texts) < _CONTAINER_MIN_TEXTS:
                continue
            # A container needs "card voice": at least one title-width text or at least one
            # non-label direct child (width >= _CONTAINER_MIN_TITLE_TEXT). Timestamps and
            # AM/07:00 wheel groups are metadata or fields rather than cards and should not
            # become instance carriers; the width of a real form-item container shows up in
            # its text widths.
            text_widths = [float(n.get("width") or 0) for n in _iter_nodes(container)
                           if (n.get("text") or "").strip()]
            wide_texts = [w for w in text_widths if w >= _CONTAINER_MIN_TITLE_TEXT]
            if not wide_texts and not any(
                    float(n.get("width") or 0) >= _CONTAINER_MIN_TITLE_TEXT
                    and not _is_decorative_node(n) for n in eff):
                continue
            # overlapping the page or an ancestor container too much means a page-level wrapper, not an instance
            if self._overlaps_major_ancestor(container):
                continue
            # subject members = non-decorative direct children; decorative direct children and decorative layers deeper in the subtree = supporting
            primary = [gid]
            primary += [_node_identity(c) for c in eff if not _is_decorative_node(c)]
            supporting_ids: list[str] = []
            for c in eff:
                if _is_decorative_node(c):
                    supporting_ids.append(_node_identity(c))
            for m in self._all_descendant_ids(container):
                if m not in primary and m not in supporting_ids:
                    supporting_ids.append(m)
            # dedup, preserving order
            primary = list(dict.fromkeys(primary))
            supporting_ids = list(dict.fromkeys(supporting_ids))
            inst = make_instance(
                self._new_instance_id("container"),
                "container",
                [self.distinct_ids[i] for i in primary if i in self.distinct_ids],
                primary_member_node_ids=primary,
                supporting_member_node_ids=supporting_ids,
                confidence=0.85,
                evidence={
                    "has_title": any(r == "title" for r in
                                     [self._kind_of_leaf(n) for n in eff]),
                    "has_metadata": bool(texts),
                    "has_image": any(_node_role(n) == "image" for n in eff),
                    "geometry_aligned": True,
                    "source_symbol": False,
                },
            )
            self._register(inst)
            made += 1
            # A container instance claims only itself and its non-decorative direct children;
            # once a direct child is absorbed, its subtree is marked as supporting members and
            # no longer stands as a subject on its own.
            for pid in primary:
                self._primary_claimed.setdefault(pid, inst["instance_id"])
            for sid in supporting_ids:
                self._support_claimed.setdefault(sid, inst["instance_id"])
        return made


    def _is_short_value_container(self, container: dict) -> bool:
        """Short-value/time group test: every text in the container is a time, AM/PM, or a number of <=8 characters.

        Such groups are field-value components, not standalone card containers. They stay in
        the flat layer so the label+value structure (matching _propose_schema_regions) can
        aggregate them into a time-picker row.
        """
        texts = [t for t in self._subtree_texts(container) if t.strip()]
        if not texts:
            return False
        pat = re.compile(r"^(\d{1,2}:\d{2}(:\d{2})?|AM|PM|[A-Za-z]{1,3}|\d{1,5})$")
        return all(pat.match(t.strip()) for t in texts) and all(len(t.strip()) <= 8 for t in texts)

    def _is_tab_like_container(self, container: dict) -> bool:
        """Tab-bar/navigation container test: at least 2 short-label direct children (width <= 60px) laid out horizontally.

        A card's title and body (wide texts) do not satisfy this.
        """
        labels = []
        for c in _children(container):
            t = (c.get("text") or "").strip()
            if not t:
                continue
            w = float(c.get("width") or 0)
            if 0 < w <= 60 and len(t) <= 8:
                labels.append(c)
        if len(labels) < 2:
            return False
        ys = [float(c.get("y") or 0) for c in labels]
        return max(ys) - min(ys) <= _FLAT_ROW_ALIGN_EPS

    def _kind_of_leaf(self, node: dict) -> str:
        return _node_role(node)

    def _all_descendant_ids(self, node: dict) -> list[str]:
        out: list[str] = []
        for n in _iter_nodes(node):
            gid = _node_identity(n)
            if gid not in out:
                out.append(gid)
        return out

    def _overlaps_major_ancestor(self, node: dict) -> bool:
        """Whether a container overlaps the page or an ancestor container too much (a page-level wrapper, not an instance carrier)."""
        r = _rect(node)
        # a page-level wrapper (bbox covering >= 75% of the page) is not an instance carrier
        if self.page_area > 0 and _area(node) >= self.page_area * 0.75:
            return True
        ancestors: list[dict] = []
        p = self.parent_of.get(id(node))
        while p is not None:
            ancestors.append(p)
            p = self.parent_of.get(id(p))
        for anc in ancestors:
            if (anc.get("_class") or "").lower() == "artboard":
                continue
            ar = _rect(anc)
            if _area(anc) <= 0:
                continue
            if _iou_rect(r, ar) >= _CONTAINER_MAX_OVERLAP:
                return True
        return False

    # ── 3. Flat node aggregation ────────────────────────

    def _flat_regions(self) -> int:
        made = 0
        # Page-level containers (the root, an artboard, a large container) are the aggregation
        # domains, since flat fragments often have no intermediate container. The candidate
        # list is copied and aggregation only registers results rather than mutating the tree
        # in place.
        domains = self._flat_domains()
        for domain in domains:
            made += self._flat_regions_in(domain)
        return made


    def _propose_nav_instances(self, domain: dict) -> int:
        """A whole bottom or top navigation bar as one instance.

        A full-width background shape (>=300px wide, area 20k to 55%) containing at least 2
        short-label or text-free icon groups becomes a container instance with bbox equal to
        the background. Label rows in a bottom bar therefore no longer become separate
        20px-tall instances, and the bar bbox aligns with the whole background.
        """
        made = 0

        def _nav_groupish(g: dict) -> bool:
            tw = [float(x.get("width") or 0) for x in _iter_nodes(g)
                  if (x.get("text") or "").strip()]
            return (not tw) or (tw and max(tw) <= 60.0)

        for shape in _iter_nodes(domain):
            if id(shape) == id(domain):
                continue
            if (shape.get("_class") or "").lower() not in _DECORATIVE_CLASSES:
                continue
            if _node_identity(shape) in self._primary_claimed:
                continue
            sw = float(shape.get("width") or 0)
            sh = float(shape.get("height") or 0)
            if sw < 300.0 or sh <= 0:
                continue
            area = sw * sh
            if not (20000 <= area <= self.page_area * 0.55):
                continue
            inner_groups = [
                c for c in (shape.get("layers") or [])
                if isinstance(c, dict) and (c.get("_class") or "").lower()
                in _CONTAINER_CLASSES
            ]
            if len(inner_groups) < 2 or not all(_nav_groupish(g) for g in inner_groups):
                continue
            nav_box = [round(float(shape.get("x") or 0), 2),
                       round(float(shape.get("y") or 0), 2),
                       round(float(shape.get("width") or 0), 2),
                       round(float(shape.get("height") or 0), 2)]
            if nav_box[2] <= 0 or nav_box[3] <= 0:
                continue
            nav_prim = [_node_identity(shape)] + [_node_identity(g) for g in inner_groups]
            nav_inst = make_instance(
                self._new_instance_id("container"),
                "container",
                inner_groups,
                bbox=nav_box,
                primary_member_node_ids=nav_prim,
                confidence=0.85,
                evidence={
                    "has_title": True,
                    "has_metadata": True,
                    "has_image": False,
                    "geometry_aligned": True,
                    "source_symbol": False,
                },
            )
            self._register(nav_inst)
            made += 1
            for pid in nav_prim:
                self._primary_claimed.setdefault(pid, nav_inst["instance_id"])
        return made

    def _flat_domains(self) -> list[dict]:
        root = self.tree
        domains = [root]
        for n in self.all_nodes:
            cls = (n.get("_class") or "").lower()
            if cls == "artboard":
                domains.append(n)
            elif cls in _CONTAINER_CLASSES and _area(n) >= self.page_area * 0.5:
                domains.append(n)
        # dedup (the same node may appear more than once)
        seen: set[int] = set()
        out = []
        for d in domains:
            if id(d) not in seen:
                seen.add(id(d))
                out.append(d)
        return out

    def _flat_regions_in(self, domain: dict) -> int:
        made = 0
        # navigation/toolbar shapes go first, independent of unclaimed text, since their member groups may already be claimed by containers or flat aggregation
        made += self._propose_nav_instances(domain)
        # flat candidates: unclaimed text/image leaves in the domain plus unclaimed icon containers
        cands: list[dict] = []
        for node in _iter_nodes(domain):
            if id(node) == id(domain):
                continue
            if _node_identity(node) in self._primary_claimed:
                continue
            cls = (node.get("_class") or "").lower()
            if cls in _TEXT_CLASSES or cls in _IMAGE_CLASSES:
                cands.append(node)
            elif cls in _CONTAINER_CLASSES and not node.get("layers") \
                    and _is_icon_like((node.get("name") or "")[:0]):
                # an empty icon container (no children, no text)
                cands.append(node)
            elif cls == "group" and _node_role(node) in ("image", "icon"):
                cands.append(node)
        if len(cands) < _FLAT_MIN_TEXTS:
            return made
        texts = [n for n in cands if (n.get("_class") or "").lower() in _TEXT_CLASSES
                 and (n.get("text") or "").strip()]
        # Spatial card-background anchors: a design often draws a card area as a page-level
        # flat shapePath/rectangle background without the parsing stage collecting its inner
        # text into a subtree (those texts remain page siblings). For each unclaimed
        # card-background shape (medium area, not full page, containing at least 2 unclaimed
        # texts whose centers lie inside the shape bbox) the shape itself is a container: it
        # absorbs the inner unclaimed texts plus geometrically adjacent images into an
        # instance, and the remaining unclaimed texts are then segmented into rows.
        claimed_here: set[int] = set()
        # process shapes in ascending area (small images and avatars first, card backgrounds
        # last, so a large background cannot grab another card's text first)
        shapes = [n for n in _iter_nodes(domain)
                  if (n.get("_class") or "").lower() in _DECORATIVE_CLASSES
                  and id(n) != id(domain)]
        # Per-image clip frames (small photo/clip shapes, area <= 30k px²) are excluded as
        # card backgrounds; they absorb only when they contain at least 2 texts, as a
        # fallback image container
        for shape in sorted(shapes, key=_area):
            if id(shape) in claimed_here:
                continue
            if _node_identity(shape) in self._primary_claimed:
                continue
            cls = (shape.get("_class") or "").lower()
            area = _area(shape)
            sw = float(shape.get("width") or 0)
            sh = float(shape.get("height") or 0)
            if sw <= 0 or sh <= 0:
                continue
            # a full-page background (covering >= 75% of the page area) is not a card background, skip
            if area >= self.page_area * 0.75:
                continue
            # card background: not full page (<= 55% of the page area), not a fragment (>= 20k px²), non-degenerate aspect, and not a Line (h=0)
            is_card_bg = (
                20000 <= area <= self.page_area * 0.55
                and (sw / sh if sh else 0) <= 8
            )
            if not is_card_bg:
                # small clip frame: absorb only if it contains >= 2 unclaimed texts (an image container)
                contained_small = [
                    t for t in texts
                    if id(t) not in claimed_here
                    and self._in_box(shape, t)
                ]
                if len(contained_small) < _FLAT_MIN_TEXTS:
                    continue
                contained = contained_small
            else:
                contained = [
                    t for t in texts
                    if id(t) not in claimed_here
                    and self._in_box(shape, t)
                ]
                if len(contained) < _FLAT_MIN_TEXTS:
                    continue
                # A card-background shape must contain title/body content. A tab-bar or
                # navigation background contains only short labels, not card content.
                # Title/body text means role title or body with width >= 100px.
                # Exception: a panel background (a full-width panel >= 300px wide, such as a
                # login form panel) holds several short labels (account, password, sign in)
                # but is itself a form container, so it absorbs whenever it contains at least
                # 2 unclaimed texts.
                cardish = [
                    t for t in contained
                    if _node_role(t) in ("title", "body")
                    and float(t.get("width") or 0) >= _FLAT_CARD_TITLE_MIN_WIDTH
                ]
                is_panel = sw >= 300.0
                if not cardish and not is_panel:
                    continue
            # Image members (unclaimed image containers inside the shape box):
            #   - _class directly image/bitmap;
            #   - carrying an image_ref fill (avatar/thumbnail/cover);
            #   - a clipped or masked group (photo1/photo2/photo3, Mask Group via
            #     hasClippingMask or a name containing mask) plus a text-free large group
            #     (area 3k to 90k).
            images = []
            for n in _iter_nodes(domain):
                if id(n) in claimed_here or id(n) == id(shape):
                    continue
                if _node_identity(n) in self._primary_claimed:
                    continue
                if not self._in_box(shape, n):
                    continue
                ccls = (n.get("_class") or "").lower()
                if ccls in _IMAGE_CLASSES:
                    images.append(n)
                    continue
                refs = n.get("image_ref") or [f.get("image_ref") for f in (n.get("fills") or []) if f.get("image_ref")]
                if refs:
                    images.append(n)
                    continue
                if ccls not in _CONTAINER_CLASSES:
                    continue
                if not n.get("layers"):
                    continue
                if self._subtree_has_text(n):
                    continue
                area_n = _area(n)
                if not (3000 <= area_n <= 90000):
                    continue
                nm = (n.get("name") or "").lower()
                if n.get("hasClippingMask") or "mask" in nm \
                        or any(k in nm for k in ("photo", "image", "picture", "cover", "avatar", "poster", "图", "img")):
                    images.append(n)
                    continue
            # instance bbox = the card-background shape bbox (a header-card area is defined by its background rectangle)
            box = [round(float(shape.get("x") or 0), 2), round(float(shape.get("y") or 0), 2),
                   round(float(shape.get("width") or 0), 2), round(float(shape.get("height") or 0), 2)]
            members = contained + images
            if box[2] <= 0 or box[3] <= 0:
                continue
            primary_ids = [_node_identity(shape)] + [_node_identity(t) for t in contained] \
                + [_node_identity(i) for i in images]
            roles = {_node_role(t) for t in contained}
            inst = make_instance(
                self._new_instance_id("region"),
                "article",
                members,
                bbox=box,
                primary_member_node_ids=primary_ids,
                variant="image_title_content_meta" if images else "text_title_content",
                confidence=0.84,
                evidence={
                    "has_title": "title" in roles,
                    "has_metadata": "metadata" in roles,
                    "has_image": bool(images),
                    "geometry_aligned": True,
                    "source_symbol": False,
                },
            )
            self._register(inst)
            made += 1
            for pid in primary_ids:
                self._primary_claimed.setdefault(pid, inst["instance_id"])
            for t in contained:
                claimed_here.add(id(t))
            for n in images:
                claimed_here.add(id(n))
        texts = [t for t in texts if id(t) not in claimed_here]
        if len(texts) < _FLAT_MIN_TEXTS:
            return made
        # Row segmentation: texts are sorted by y (same-row texts merged), and adjacent rows
        # are joined by a row-level rule (a title/body row followed by a short metadata or
        # title row). Within a component the row gap is about 19.6 to 31.2px while the gap
        # between cards is about 49.2 to 85.6px, so a single gap threshold would be pierced
        # by the mid-range 31.2px gap. Row roles are used instead:
        #   - a content row (containing body, or a wide title, plus a following short row)
        #     absorbs the short row below it;
        #   - a short row (all title/metadata) can only close a content row, never open a new
        #     card on its own.
        rows: list[list[dict]] = []
        for t in sorted(texts, key=lambda n: (float(n.get("y") or 0), float(n.get("x") or 0))):
            ry = float(t.get("y") or 0)
            placed = False
            for row in rows:
                top = min(float(m.get("y") or 0) for m in row)
                bottom = max(float(m.get("y") or 0) + float(m.get("height") or 0) for m in row)
                if abs(ry - top) <= _FLAT_ROW_ALIGN_EPS or ry - bottom <= 2.0:
                    row.append(t)
                    placed = True
                    break
            if not placed:
                rows.append([t])
        # Row classification: content rows (containing body or a wide row) versus short rows (compact rows of height <= 24)
        def _row_is_content(row: list[dict]) -> bool:
            if not row:
                return False
            roles = {_node_role(m) for m in row}
            if "body" in roles:
                return True
            h = max(float(m.get("height") or 0) for m in row)
            w = max(float(m.get("width") or 0) for m in row)
            if h <= 24:
                # a compact row: a wide title (>=150px) is a content anchor row, while a narrow label or metadata text is not an independent content row
                return w >= _FLAT_WIDE_TITLE_MIN_WIDTH
            return True
        # a content row absorbs a short row below it when the gap is within the threshold (title to metadata)
        grouped: list[list[dict]] = []
        for row in rows:
            grouped.append(list(row))
        for i, row in enumerate(grouped):
            if not _row_is_content(row):
                continue
            bottom = max(float(m.get("y") or 0) + float(m.get("height") or 0) for m in row)
            ax = min(float(m.get("x") or 0) for m in row)
            ar = max(float(m.get("x") or 0) + float(m.get("width") or 0) for m in row)
            for j in range(len(grouped) - 1, i, -1):
                nxt = grouped[j]
                if not nxt:
                    continue
                nxt_roles = {_node_role(m) for m in nxt}
                ty = float(nxt[0].get("y") or 0)
                nx0 = min(float(m.get("x") or 0) for m in nxt)
                nx1 = max(float(m.get("x") or 0) + float(m.get("width") or 0) for m in nxt)
                if _row_is_content(nxt):
                    continue  # a content row never merges into another content row (between cards)
                if ty - bottom > _FLAT_V_GAP_MAX:
                    continue
                if min(ar, nx1) - max(ax, nx0) < 1:
                    continue
                if {_node_role(m) for m in row} == {"metadata"}:
                    continue
                row.extend(nxt)
                grouped[j] = []
                break
        for row in grouped:
            if not row or len(row) < _FLAT_MIN_TEXTS:
                continue
            if not _row_is_content(row):
                # a short row alone is not a card
                continue
            inst = self._assemble_band(domain, row)
            if inst is None:
                continue
            self._register(inst)
            made += 1
        # Label plus short-value group instances: when a short label text has at least 2
        # unclaimed short-value groups (07:00+AM, etc.) on the row below it, they are combined
        # into one instance. The component's matching query only needs the label and value
        # texts to hit the time-picker document.
        self._label_value_group_regions(domain)
        # Texts left unassigned after row segmentation may belong to a card that is only a
        # single title row. Such rows do not form a card, but their texts stay in the
        # unassigned list (never silently absorbed) and the caller falls back to node-level
        # matching.
        return made


    def _label_value_group_regions(self, domain: dict) -> int:
        """A short label text plus short-value groups becomes one instance.

        When a short label text has 2 short-value groups (07:00+AM / 07:30+AM) on the row
        below it, they are aggregated here into an instance whose bbox is the union of the
        label and the value groups. These groups were skipped by _is_short_value_container
        and do not become container instances on their own.
        """
        made = 0
        value_groups: list[dict] = []
        for n in self.all_nodes:
            if not isinstance(n, dict):
                continue
            if (n.get("_class") or "").lower() not in _CONTAINER_CLASSES:
                continue
            if _node_identity(n) in self._primary_claimed:
                continue
            if self._is_short_value_container(n):
                value_groups.append(n)
        if len(value_groups) < 2:
            return 0
        rows: dict[float, list[dict]] = {}
        for g in value_groups:
            gy = round(float(g.get("y") or 0), 1)
            placed = False
            for ky in sorted(rows):
                if abs(ky - gy) <= _FLAT_ROW_ALIGN_EPS:
                    rows[ky].append(g)
                    placed = True
                    break
            if not placed:
                rows[gy] = [g]
        for gy, groups in rows.items():
            if len(groups) < 2:
                continue
            label: Optional[dict] = None
            for node in _iter_nodes(domain):
                if not isinstance(node, dict):
                    continue
                if (node.get("_class") or "").lower() not in _TEXT_CLASSES:
                    continue
                if _node_identity(node) in self._primary_claimed:
                    continue
                ty = float(node.get("y") or 0)
                if not (ty < gy):
                    continue
                if gy - (ty + float(node.get("height") or 0)) > _FLAT_V_GAP_MAX:
                    continue
                if float(node.get("width") or 0) >= 120:
                    continue
                if (node.get("text") or "").strip():
                    label = node
                    break
            if label is None:
                continue
            members = groups + [label]
            box = merged_bbox(members)
            prim = [_node_identity(label)] + [_node_identity(g) for g in groups]
            prim = list(dict.fromkeys(prim))
            inst = make_instance(
                self._new_instance_id("region"),
                "article",
                members,
                bbox=box,
                primary_member_node_ids=prim,
                supporting_member_node_ids=[],
                variant="text_meta",
                confidence=0.84,
                evidence={
                    "has_title": True,
                    "has_metadata": True,
                    "has_image": False,
                    "geometry_aligned": True,
                    "source_symbol": False,
                },
                extra={"label_value_group": True},
            )
            self._register(inst)
            made += 1
            for pid in prim:
                self._primary_claimed.setdefault(pid, inst["instance_id"])
        return made

    def _text_proximity_gap(self, a: dict, b: dict) -> Optional[float]:
        """Geometric gap between two texts: the gap when they are vertically adjacent in the same column, otherwise None.

        Vertical adjacency (either order): the gap is the distance from the bottom of the
        upper text to the top of the lower text. Horizontal adjacency (y overlap >= 1px) with
        touching x returns 0. Same column means the two x ranges overlap by >= 1px.
        """
        ax = float(a.get("x") or 0)
        ay = float(a.get("y") or 0)
        aw = float(a.get("width") or 0)
        ah = float(a.get("height") or 0)
        bx = float(b.get("x") or 0)
        by = float(b.get("y") or 0)
        bw = float(b.get("width") or 0)
        bh = float(b.get("height") or 0)
        a_right, a_bottom = ax + aw, ay + ah
        b_right, b_bottom = bx + bw, by + bh
        x_overlap = min(a_right, b_right) - max(ax, bx)
        if x_overlap < 1:
            return None
        y_overlap = min(a_bottom, b_bottom) - max(ay, by)
        if y_overlap >= 1:
            return 0.0  # same row (y overlap)
        if a_bottom <= by:
            return by - a_bottom
        if b_bottom <= ay:
            return ay - b_bottom
        return None

    def _assemble_band(self, domain: dict, texts: list[dict]) -> Optional[dict]:
        """A text band plus geometry becomes an instance: text roles, images on the right, and icon supporting members above or below.

        All geometry is in the aggregation-domain coordinate system (node x/y are page
        coordinates, which is what parsing emits and is consistent with the domain). Images
        and icons must be geometrically adjacent to the text band.
        """
        # text block bbox
        xs0 = min(float(t.get("x") or 0) for t in texts)
        ys0 = min(float(t.get("y") or 0) for t in texts)
        xs1 = max(float(t.get("x") or 0) + float(t.get("width") or 0) for t in texts)
        ys1 = max(float(t.get("y") or 0) + float(t.get("height") or 0) for t in texts)
        # find geometrically adjacent images/icons inside the domain (right of the same row, or above)
        images: list[dict] = []
        support: list[dict] = []
        for n in _iter_nodes(domain):
            if id(n) == id(domain) or n in texts:
                continue
            if _node_identity(n) in self._primary_claimed:
                continue
            cls = (n.get("_class") or "").lower()
            is_image = cls in _IMAGE_CLASSES or _node_role(n) == "image"
            is_icon_leaf = cls in _CONTAINER_CLASSES and not n.get("layers") \
                and _is_icon_like((n.get("text") or "") or (n.get("name") or ""))
            if is_image or n.get("image_ref"):
                if self._near_right(texts, n):
                    images.append(n)
            elif is_icon_leaf and self._near_right(texts, n):
                images.append(n)
            elif cls in _DECORATIVE_CLASSES and self._near(texts, n, 60):
                support.append(n)
        primary_ids = [_node_identity(t) for t in texts] + [_node_identity(i) for i in images]
        support_ids = [_node_identity(n) for n in support]
        box = merged_bbox(texts + images)
        roles = {_node_role(t) for t in texts}
        has_title = "title" in roles
        if not has_title:
            # Wide text (title-like: the row's only large text) also counts as a title. A
            # long text line of width >= 250px with no body evidence is treated as a title,
            # a conservative relaxation.
            has_title = any(
                float(t.get("width") or 0) >= 250 and _node_role(t) == "body"
                for t in texts
            )
        evidence = {
            "has_title": has_title,
            "has_metadata": "metadata" in roles,
            "has_image": bool(images),
            "geometry_aligned": True,
            "source_symbol": False,
        }
        # instance size guard: must not exceed a fraction of the page (prevents a whole-page column from being merged)
        w = box[2]
        h = box[3]
        if h > self.page_h * _FLAT_MAX_HEIGHT_RATIO and w * h > self.page_area * 0.25:
            return None
        variant = self._variant_of(texts, images)
        inst = make_instance(
            self._new_instance_id("region"),
            "article",
            texts + images,
            bbox=box,
            primary_member_node_ids=primary_ids,
            supporting_member_node_ids=support_ids,
            variant=variant,
            confidence=0.82,
            evidence=evidence,
        )
        # claim subject members
        for pid in primary_ids:
            self._primary_claimed.setdefault(pid, inst["instance_id"])
        for sid in support_ids:
            self._support_claimed.setdefault(sid, inst["instance_id"])
        return inst

    def _near_right(self, texts: list[dict], n: dict) -> bool:
        """Whether n sits to the right of the text band on the same row (or is a small icon above it)."""
        nx = float(n.get("x") or 0)
        ny = float(n.get("y") or 0)
        nw = float(n.get("width") or 0)
        nh = float(n.get("height") or 0)
        if _area(n) <= 0:
            return False
        for t in texts:
            tx = float(t.get("x") or 0)
            ty = float(t.get("y") or 0)
            tw = float(t.get("width") or 0)
            th = float(t.get("height") or 0)
            # right of the same row: x adjacent (gap <= H_GAP) with vertical y overlap
            if nx - (tx + tw) <= _FLAT_H_GAP_MAX and nx >= tx + tw - 1 \
                    and ny < ty + th and ny + nh > ty:
                return True
            # above (an icon or small image above the text with x overlap)
            if ty - (ny + nh) <= _FLAT_H_GAP_MAX and ty >= ny + nh - 1 \
                    and min(tx + tw, nx + nw) - max(tx, nx) >= 1:
                return True
        return False

    def _near(self, texts: list[dict], n: dict, gap: float) -> bool:
        for t in texts:
            tx = float(t.get("x") or 0)
            ty = float(t.get("y") or 0)
            tw = float(t.get("width") or 0)
            th = float(t.get("height") or 0)
            nx = float(n.get("x") or 0)
            ny = float(n.get("y") or 0)
            nw = float(n.get("width") or 0)
            nh = float(n.get("height") or 0)
            if (min(tx + tw, nx + nw) - max(tx, nx)) >= -40 \
                    and (min(ty + th, ny + nh) - max(ty, ny)) >= -40:
                return True
        return False

    def _in_box(self, shape: dict, node: dict, pad: float = 1.0) -> bool:
        """Whether the center of node falls inside the shape bbox (within pad)."""
        sx0 = float(shape.get("x") or 0)
        sy0 = float(shape.get("y") or 0)
        sw = float(shape.get("width") or 0)
        sh = float(shape.get("height") or 0)
        cx = float(node.get("x") or 0) + float(node.get("width") or 0) / 2
        cy = float(node.get("y") or 0) + float(node.get("height") or 0) / 2
        return sx0 - pad <= cx <= sx0 + sw + pad and sy0 - pad <= cy <= sy0 + sh + pad

    def _variant_of(self, texts: list[dict], images: list[dict]) -> str:
        has_image = bool(images)
        roles = {_node_role(t) for t in texts}
        if has_image and "metadata" in roles:
            return "text_meta_image"
        if "metadata" in roles:
            return "text_meta"
        if has_image and "title" in roles and "body" in roles:
            return "image_title_content_meta"
        if "title" in roles and "body" in roles:
            return "text_title_content"
        if "title" in roles:
            return "text_title"
        if "body" in roles:
            return "text_content"
        return "text"

    # ── Repeat groups and variants ───────────────────

    def _assign_repeat_groups(self) -> None:
        """Instances with similar signatures join the same repeat_group_id; structurally compatible variants may coexist.

        The signature is kind plus member-type counts (text/image/number/other). The aspect
        ratio is not part of the exact grouping key, because cards in one list vary widely in
        aspect ratio with text length; grouping compatibility is instead controlled by the
        member tolerance in _variants_compatible, and a bbox conflict guard applies on
        joining.
        """
        grouped = self._signature_groups()
        if not grouped:
            return
        group_id_seqs: dict[str, int] = defaultdict(int)
        sign_to_group: dict[tuple, str] = {}
        # group by primary signatures (signatures with at least 2 members)
        primary_sigs: list[tuple] = []
        singleton_sigs: list[tuple] = []
        for sig, members in grouped.items():
            if len(members) >= _REPEAT_MIN_MEMBERS:
                primary_sigs.append(sig)
            else:
                singleton_sigs.append(sig)
        for sig in sorted(primary_sigs, key=lambda s: (-len(grouped[s]), s)):
            members = grouped[sig]
            # non-overlap check
            if any(_iou_rect(_rect(a), _rect(b)) > _REPEAT_MAX_OVERLAP
                   for i, a in enumerate(members) for b in members[i + 1:]):
                continue
            # size-compatibility guard: instances whose area or height differ too much
            # (>3.5x) are not the same card family, since component propagation must not
            # cross container types. Pure geometry, no semantics.
            if not self._repeat_size_compatible(members):
                continue
            # vertical-gap guard (same reasoning as above)
            ys = sorted(float(m.get("bbox")[1] or 0) for m in members)
            max_gap = max(b - a for a, b in zip(ys, ys[1:])) if len(ys) > 1 else 0.0
            if max_gap > 400.0:
                continue
            base_group = sign_to_group.get(sig)
            if base_group is None:
                base_group = "group_" + str(len(sign_to_group) + 1)
                sign_to_group[sig] = base_group
            members.sort(key=lambda m: (float(m.get("bbox")[1] or 0),
                                        float(m.get("bbox")[0] or 0)))
            for idx, inst in enumerate(members):
                inst["repeat_group_id"] = base_group
                inst["repeat_index"] = idx
                inst["repeat_count"] = len(members)
            # compatible variants: members whose signatures are allowed to differ from the
            # primary signature join the same group (including singleton signatures), so a
            # header card merges into the list group and takes part in component propagation
            for other_sig, other_members in grouped.items():
                if other_sig == sig or not self._variants_compatible(sig, other_sig):
                    continue
                target_group = sign_to_group.get(other_sig)
                if target_group is None:
                    sign_to_group[other_sig] = base_group
                elif target_group != base_group:
                    continue  # already merged into another group; stay unique
                # size-compatibility guard: variant merging also requires geometric
                # compatibility, so containers of very different heights stay separate and a
                # component is not propagated across them.
                if not self._repeat_size_compatible(
                        [m for m in members if m.get("repeat_group_id") == base_group]
                        + list(other_members)):
                    continue
                for inst in sorted(other_members,
                                   key=lambda m: (float(m.get("bbox")[1] or 0),
                                                 float(m.get("bbox")[0] or 0))):
                    inst["repeat_group_id"] = base_group
                    inst["repeat_index"] = sum(
                        1 for i in self.instances
                        if i.get("repeat_group_id") == base_group
                        and i.get("repeat_index") is not None
                    )
                for inst in other_members:
                    inst["repeat_count"] = max(
                        (i.get("repeat_index") or 0) + 1 for i in self.instances
                        if i.get("repeat_group_id") == base_group
                    )
        # singletons that never joined a group (signatures with fewer than 2 members): check compatibility with existing groups
        for sig in singleton_sigs:
            if sig in sign_to_group:
                continue
            for base_sig, base_group in sign_to_group.items():
                if self._variants_compatible(sig, base_sig):
                    for inst in sorted(grouped[sig],
                                       key=lambda m: (float(m.get("bbox")[1] or 0),
                                                     float(m.get("bbox")[0] or 0))):
                        inst["repeat_group_id"] = base_group
                        inst["repeat_index"] = sum(
                            1 for i in self.instances
                            if i.get("repeat_group_id") == base_group
                            and i.get("repeat_index") is not None
                        )
                    sign_to_group[sig] = base_group
                    break
        # normalize repeat_count across a group's members (group size = number of members)
        group_sizes: dict[str, int] = defaultdict(int)
        for inst in self.instances:
            if inst.get("repeat_group_id"):
                group_sizes[inst["repeat_group_id"]] += 1
        for inst in self.instances:
            g = inst.get("repeat_group_id")
            if g and group_sizes.get(g):
                inst["repeat_count"] = group_sizes[g]
                if inst.get("repeat_index") is None:
                    inst["repeat_index"] = 0

    def _signature_groups(self) -> dict[tuple, list[dict]]:
        out: dict[tuple, list[dict]] = defaultdict(list)
        for inst in self.instances:
            sig = self._instance_signature(inst)
            out[sig].append(inst)
        return out

    def _instance_signature(self, inst: dict) -> tuple:
        """Coarse structural signature: kind, text-member count, subject-member count bucket, member-kind histogram, layout, and aspect bucket.

        Cards in one visual list may differ slightly in size and text count, but their
        subject-member composition must be of the same kind (a list row and a mini player
        cannot share a group).
        """
        prim_ids = inst.get("primary_member_node_ids", [])
        textish = 0
        member_kinds: dict[str, int] = defaultdict(int)
        for pid in prim_ids:
            node = self.distinct_ids.get(pid)
            if node is None:
                continue
            cls = (node.get("_class") or "").lower()
            if cls in _TEXT_CLASSES and (node.get("text") or "").strip():
                textish += 1
            if cls in _CONTAINER_CLASSES:
                member_kinds["container"] += 1
            elif cls in _IMAGE_CLASSES:
                member_kinds["image"] += 1
            elif cls in _TEXT_CLASSES:
                member_kinds["text"] += 1
            elif cls in _DECORATIVE_CLASSES:
                member_kinds["shape"] += 1
            else:
                member_kinds["other"] += 1
        # member-kind histogram bucketed by count (1/2/3/4/5+), so text-length differences do not split a group
        kind_hist = tuple(sorted(
            (k, 1 if v == 1 else 2 if v <= 3 else 3 if v <= 6 else 4)
            for k, v in member_kinds.items()
        ))
        box = inst.get("bbox") or []
        w = float(box[2] or 0) if len(box) > 2 else 0.0
        h = float(box[3] or 0) if len(box) > 3 else 0.0
        aspect = w / h if h > 0 else 0.0
        if aspect <= 0:
            aspect_bucket = "none"
        elif aspect < 2:
            aspect_bucket = "tall"
        elif aspect < 4:
            aspect_bucket = "boxy"
        elif aspect < 6:
            aspect_bucket = "wide"
        elif aspect < 10:
            aspect_bucket = "banner"
        else:
            aspect_bucket = "strip"
        member_count_bucket = (
            1 if len(prim_ids) <= 1 else
            2 if len(prim_ids) <= 4 else
            3 if len(prim_ids) <= 7 else
            4 if len(prim_ids) <= 10 else 5
        )
        layout = "row" if w and h and w >= 2 * h else ("col" if h > w else "square")
        # Text-member count buckets: 0 (a text-free control row), 1-3 (an ordinary row), 4+
        # (a rich-text row). Within one list a difference of one text (3 versus 4 primary
        # members) is still the same family, while a mini player with no text falls into
        # bucket 0 and is naturally separated from list rows.
        textish_bucket = 0 if textish == 0 else (1 if textish <= 3 else 2)
        return (
            inst.get("kind", "region"),
            textish_bucket,
            member_count_bucket,
            kind_hist,
            layout,
            aspect_bucket,
        )


    def _repeat_size_compatible(self, insts: list[dict]) -> bool:
        """Size compatibility of instances in one group: both the area ratio and the height ratio are <= _REPEAT_MAX_AREA_RATIO.

        Pure geometry (no semantics or component names): cards in one list may differ slightly
        in width and height with text length, but unrelated containers such as a chat bubble
        group, an input bar, and a keyboard differ by more than 3.5x and must not share a
        group, otherwise component propagation would mislabel across them.
        """
        box_area = [float(m.get("bbox")[2] or 0) * float(m.get("bbox")[3] or 0)
                    for m in insts]
        box_h = [float(m.get("bbox")[3] or 0) for m in insts]
        area_max, area_min = max(box_area), min(box_area) if box_area else 0.0
        h_max, h_min = max(box_h), min(box_h) if box_h else 0.0
        if area_min > 0 and area_max / area_min > _REPEAT_MAX_AREA_RATIO:
            return False
        if h_min > 0 and h_max / h_min > _REPEAT_MAX_AREA_RATIO:
            return False
        return True

    def _variants_compatible(self, a: tuple, b: tuple) -> bool:
        if a[0] != b[0]:
            return False
        # The structural signature stays conservative on member composition but allows image
        # and no-image variants in the same group (a header card and a list row are both
        # article with text and optional image). A list row and a mini player already differ
        # in container count bucket, so they split.
        if a[1] != b[1]:        # textish_bucket
            return False
        if a[2] != b[2]:        # member_count_bucket
            return False
        # only the two core member kinds, container and text, must match, while image/shape are allowed to differ
        def _core_kind(sig: tuple) -> tuple:
            hist = dict(sig[3])
            return (hist.get("container", 0), hist.get("text", 0))
        if _core_kind(a) != _core_kind(b):
            return False
        if a[4] != b[4]:        # layout
            return False
        return a[5] == b[5]     # aspect_bucket


    # ── Ownership resolution ──────────────────────────

    def _resolve_supporting(self) -> None:
        """Mark unabsorbed decorative or background nodes as supporting members of the best-fitting subject instance.

        Rule: a decorative node fully contained by an instance bbox and not yet claimed is
        demoted to a supporting member (no new instance). A pure background node covered by
        several instances is claimed only once.
        """
        for node in self.all_nodes:
            if not _is_decorative_node(node):
                continue
            gid = _node_identity(node)
            if gid in self._primary_claimed or gid in self._support_claimed:
                continue
            area = _area(node)
            if area > self.page_area * _SUPPORTING_MAX_AREA:
                continue
            best: Optional[dict] = None
            best_area = -1.0
            for inst in self.instances:
                box = inst["bbox"]
                if _contains_rect(tuple(box), _rect(node)):
                    a = float(box[2]) * float(box[3])
                    if a > best_area:
                        best_area = a
                        best = inst
            if best is not None:
                best.setdefault("supporting_member_node_ids", [])
                if gid not in best["supporting_member_node_ids"]:
                    best["supporting_member_node_ids"].append(gid)
                self._support_claimed[gid] = best["instance_id"]
                if self.debug:
                    log.debug("实例所有权: %s 降为 %s 的 supporting 成员",
                              gid, best["instance_id"])

    def _relations_for_overlaps(self) -> None:
        """Write cross-instance visual overlaps (overlays or popups that do not absorb each other) into relations."""
        insts = self.instances
        for i in range(len(insts)):
            a = insts[i]
            for b in insts[i + 1:]:
                iou = _iou_rect(tuple(a["bbox"]), tuple(b["bbox"]))
                if iou > 0.15:
                    self.relations.append({
                        "type": "overlap",
                        "from": a["instance_id"],
                        "to": b["instance_id"],
                        "iou": round(iou, 2),
                    })

    # ── Instance build helpers ─────────────────────────

    def _new_instance_id(self, kind: str) -> str:
        self.repeat_seqs[kind] += 1
        return f"{kind}_{self.repeat_seqs[kind]:03d}"

    def _register(self, inst: dict) -> None:
        self.instances.append(inst)

    def _mark_members_claimed(self, primary: list[str], supporting: list[str]) -> None:
        for pid in primary:
            self._primary_claimed.setdefault(pid, primary[0] if primary else "")
        for sid in supporting:
            self._support_claimed.setdefault(sid, supporting[0] if supporting else "")

    # ── Unassigned nodes ────────────────────────────────

    def _unassigned(self) -> list[str]:
        out = []
        for n in self.all_nodes:
            if id(n) == id(self.tree):
                continue
            gid = _node_identity(n)
            if gid in self._primary_claimed or gid in self._support_claimed:
                continue
            out.append(gid)
        return out

    # ── Main flow ─────────────────────────────────────────

    def run(self, page_name: str = "") -> dict:
        # 1. symbol instances
        self._symbol_instances()
        # 2. existing containers
        self._existing_container_instances()
        # 3. flat aggregation
        self._flat_regions()
        # 4. repeat groups and variants
        self._assign_repeat_groups()
        # 5. ownership resolution (demote decorative layers)
        self._resolve_supporting()
        self._relations_for_overlaps()
        unassigned = self._unassigned()
        tree = {
            "schema_version": 1,
            "page": page_name or self.tree.get("name", ""),
            "source_tree": "ui_tree.json",
            "instances": self.instances,
            "relations": self.relations,
            "unassigned_node_ids": unassigned,
        }
        if self.debug:
            log.info("实例树: %d 实例, %d 关系, %d 未分配节点",
                     len(self.instances), len(self.relations), len(unassigned))
        return tree


# ═══════════════════════════════════════════════════════════════════════════
# Result projection
#
# generation is not required in the short term to read a separate instance tree. Matching
# results are projected back onto tagged_tree: each instance synthesizes an "instance owner"
# node under the page root (marked _instance_owner), primary members move into its subtree
# and are marked instance_member, and matching treats the owner as an ordinary node in
# candidate pre-screening and LLM matching. When it is matched, kg_component lands on the
# owner and its members are absorbed by generation's parent-child dedup instead of
# generating a component separately. In the long term generation will consume instance_tree
# directly.
#
# Projection is a pure local rule: it only regroups the layers list of tagged_tree and adds
# flag fields, never reading component names or modifying the content fields of original nodes.
# ═══════════════════════════════════════════════════════════════════════════

_REGION_MARKERS = ("_anchored_region", "_struct_region", "_schema_region", "_repeated_region")


def _collect_member_texts(node: dict, limit: int = 6) -> str:
    """Collect the visible text of member nodes (the text field or a "[文本](...)" label content)."""
    parts: list[str] = []
    seen: set[str] = set()

    def walk(n: dict) -> None:
        if len(parts) >= limit:
            return
        t = (n.get("text") or "").strip()
        if not t:
            lbl = (n.get("semantic_label") or "").strip()
            if lbl.startswith("`"):
                lbl = lbl[1:-1].strip()
            if lbl.startswith("[文本]") and "(" in lbl and lbl.endswith(")"):
                t = lbl[lbl.index("(") + 1:-1].strip()
        if t and t not in seen:
            seen.add(t)
            parts.append(t)
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                walk(c)
    walk(node)
    return "|".join(parts)


def instance_semantic_label(instance: dict, member_nodes: list[dict]) -> str:
    """Semantic label for an instance: assemble a label from member facts (no component names).

    Text prefers the title (role title, widest text) rather than an arbitrary first member,
    because matching pre-screening matches the label tokens as substrings and the title is the
    most discriminative signal of a card; a short label alone would send pre-screening to
    noisy candidates.
    """
    order = {"title": 0, "body": 1, "metadata": 2, "other": 3, "icon": 4, "image": 5, "unknown": 6}
    seen_texts: list[str] = []
    # keep all top-level members (not only those with direct text): subtree texts must also
    # reach the query, otherwise a conversation row that carries no text of its own but
    # contains a title and a time would fall back to the full candidate set and miss.
    names: list[dict] = list(member_nodes)
    names.sort(key=lambda m: (
        order.get(_node_role(m), 6),
        -float(m.get("width") or 0),
    ))
    # collect every visible text in the member subtree (recursive): the owner's matching
    # query needs subtree texts to hit the document. Reading only the direct layer would leave
    # the owner with just a container name or a short label, sending pre-screening back to the
    # full candidate set and missing the match.
    collected: list[str] = []
    seen_all: set[str] = set()

    def _walk_own(n: dict) -> None:
        if len(collected) >= 8:
            return
        t = (n.get("text") or "").strip()
        if not t:
            lbl = (n.get("semantic_label") or "").strip()
            if lbl.startswith("`"):
                lbl = lbl[1:-1].strip()
            if lbl.startswith("[文本]") and "(" in lbl and lbl.endswith(")"):
                t = lbl[lbl.index("(") + 1:-1].strip()
            else:
                # structural semantic labels ("[输入框]", "[输入栏]", "[日期周视图头部]",
                # "[重复区域]", etc.) must also reach the query: they are the discriminative
                # words of their documents, and grabbing text only would leave the
                # pre-screening query without them and miss the match.
                t = _structure_label_word(lbl)
        if t and t not in seen_all:
            seen_all.add(t)
            collected.append(t)
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                _walk_own(c)

    for m in names:
        _walk_own(m)
    seen_texts = collected
    texts = "|".join(seen_texts)[:120]
    kind = instance.get("kind", "")
    variant = instance.get("variant", "")
    body = f"类型={kind}"
    if variant:
        body += f"; 变体={variant}"
    # content fact words (generic visual-construct descriptions, not component names): they
    # let the matching query hit structural words in the document (an avatar, a name, the
    # latest message, a time).
    ev = instance.get("evidence") or {}
    if ev.get("has_image"):
        body += "; 含头像"
    if ev.get("has_title") or ev.get("has_metadata"):
        body += "; 含名称"
    if ev.get("has_metadata"):
        body += "; 含时间"
    if "content" in (variant or "") or not ev.get("has_metadata"):
        body += "; 含消息"
    if texts:
        body += f"; 含文本 {texts}"
    return f"[实例]({body})"




def _structure_label_word(lbl: str) -> str:
    """Extract discriminative words from a structural semantic label (no component names).

    Given inputs such as "[输入框](背景=浅灰...)", "[容器](背景=白; 日历周视图头部; ...)", or
    "[重复区域]([图标](...); 同构单元数量=6)", it takes the type word and the discriminative
    description words in parentheses and joins them into a phrase that can hit a document. The
    goal is for the query to contain the structural words the document describes so the
    pre-screening candidates include the right component, without introducing component names.
    """
    s = lbl.strip()
    if not s:
        return ""
    # strip backticks
    if s.startswith("`"):
        s = s[1:-1].strip()
    if not s.startswith("["):
        return ""
    # take the type word inside [ ]
    end = s.find("]")
    if end <= 1:
        return ""
    type_word = s[1:end]
    if type_word == "文本" or type_word.startswith("文本"):
        return ""  # text labels take the text branch directly
    # description inside parentheses: keep discriminative words such as calendar, week view, input, search, date, button, icon, check
    rest = s[end+1:]
    rest = rest.strip().strip("(").strip(")")
    keep = []
    for w in ("日历", "周视图", "日期", "输入", "搜索", "工具栏", "按钮", "图标",
              "开心", "笑脸", "添加", "复选", "对勾", "勾选", "刷新", "列表", "分类",
              "网格", "卡片", "头部", "底部", "导航", "标签", "任务", "消息", "图片"):
        if w in rest and w not in keep:
            keep.append(w)
    if not keep:
        # at least carry the type word (input box, container, repeat region, etc.)
        keep = [type_word] if type_word not in ("容器", "重复区域") else []
    return "|".join(keep)

def _preserve_moved_texts(parent: dict, moved: dict) -> None:
    """Merge a moved member's subtree text back into its former parent chain (append only, never overwrite).

    Text merges only into the direct parent's text field (the member's former position keeps no
    structure and the parent chain is a hollow shell). Guards:
      - a parent that is the page root or a decorative Shape/background direct child of the
        root (shapePath/shape/rectangle/oval without a composite semantic label) is not
        backfilled, to avoid polluting with whole-page text;
      - a parent already absorbed (instance_member/instance_id) is not backfilled, to avoid
        absorbing it twice.
    Only semantic containers (a group or container with composite semantics, such as a
    new-item parent chain) are backfilled. The layers structure is unchanged and no node is
    created; only existing text observations are restored.

    Args:
        parent: the direct parent node before the member was moved away
        moved: the member node moved into the owner
    """
    if not parent or not moved:
        return
    # Guard 0: the direct parent is the page root or page (when a whole member is moved away
    # the parent is an artboard). The page-root text is a whole-page summary, so backfilling
    # would pollute it. It fires when the parent is an artboard/page or has no semantic_label
    # and a page-covering bbox.
    _pcls0 = (parent.get("_class") or "").lower()
    if _pcls0 in ("artboard", "page", "frame"):
        return
    if not parent.get("semantic_label") and not parent.get("text"):
        # a bare container with no label and no text (usually the page root or a decorative wrapper) is not backfilled
        pw = float(parent.get("width") or 0)
        ph = float(parent.get("height") or 0)
        if pw >= 340 and ph >= 700:
            return
    # Guard 1: system semantic labels (whole page, icon, status bar, decoration) are not
    # backfilled, since a full-screen background carrying a page label would wrongly compete
    # after absorbing whole-page text.
    plabel = (parent.get("semantic_label") or "").strip().lstrip("`")
    for _syskw in ("[页面]", "[图标]", "[状态栏]", "[装饰]", "[形状]"):
        if plabel.startswith(_syskw):
            return
    # Guard 2: candidate-container semantic labels are not backfilled. These nodes are
    # functional containers in the matching pool (container, popup, dialog, list, segmented
    # control, etc.) whose text observations are already handled by the instance owner/member
    # mechanism (the owner's content_texts include member texts), so backfilling would only
    # create duplicate evidence. Only carrier-chain nodes (button, label, text, a plain shape,
    # and other non-candidate containers) are backfilled, restoring the direct carrier text of
    # their hollow subtree.
    _F3A_SKIP_LABEL_HEAD = (
        "[容器]", "[堆叠容器]", "[弹窗]", "[对话框]", "[列表]", "[卡片]", "[轮播]",
        "[分段控件]", "[导航栏]", "[标签栏]", "[网格]", "[播放器]", "[滚动区]",
        "[实例]", "[页面]", "[分段]", "[标签页]", "[下拉面板]",
        # navigation units: their text is handled by the owner (the bottom navigation container); backfilling would compete as a duplicate
        "[导航项]", "[选项卡]", "[标签项]", "[导航]", "[底部导航]",
    )
    for _kw in _F3A_SKIP_LABEL_HEAD:
        if plabel.startswith(_kw):
            return
    # Guard 3: skip when the direct parent is a decorative background or a whole-page
    # shapePath without a composite semantic label; a container-like shape is backfilled only
    # if it has a semantic label.
    pclass = (parent.get("_class") or "").lower()
    if pclass in ("shapepath", "shape", "rectangle", "oval", "path", "line"):
        if not plabel.startswith("["):
            return
    # Guard 4: skip when the parent was already absorbed (an earlier instance during
    # projection marked it member/id); it has left the matching pool, so backfilling would
    # only feed the owner and never return to the direct carrier.
    if parent.get("instance_member") or (parent.get("instance_id")
                                         and not parent.get("_instance_owner")):
        return
    texts: list[str] = []
    for n in _iter_nodes(moved):
        t = n.get("text")
        if isinstance(t, str) and t.strip():
            texts.append(t.strip())
    if not texts:
        return
    # append only, never overwrite: keep the parent's existing text (it may be a text itself or already merged)
    existing = parent.get("text")
    existing_items = [x.strip() for x in str(existing).split("|")] if existing else []
    merged: list[str] = []
    for t in dict.fromkeys(existing_items + texts):  # dedup, preserving order
        if t:
            merged.append(t)
    parent["text"] = "|".join(merged)


def project_instances(
    tagged_tree: dict, instance_tree: dict, preserve_text: bool = False,
) -> list[dict]:
    """Project the instance tree onto tagged_tree: owner nodes plus member absorption; returns the owner node list.

    - Each owner is synthesized under the page root (_class=group, bbox=instance bbox,
      semantic_label assembled from member facts, marked _instance_owner=True).
    - Primary members still in the tree move into the owner subtree and are marked
      instance_member=True; supporting members stay in place (marked with instance_id only).
    - Members already absorbed by an existing synthetic instance (anchored, structural,
      signature, or repeat) are not moved again, to preserve their semantics; an instance is
      skipped if all of its primary members are absorbed.
    - Post-projection cleanup (dedup):
      1) dedup the primary list of one instance (a container instance may list itself or a
         descendant twice);
      2) after members are absorbed, an ancestor container (a group in a member's ancestor
         chain that was not absorbed) whose direct children are all absorbed and whose bbox is
         contained by the owner is marked instance_member=True, so this hollow container
         carrying a semantic_label does not re-enter component matching and duplicate the
         label;
      3) among instance owners with an ancestor-descendant overlap, the inner owner yields
         (marked instance_member) and the outer owner keeps the unique matching carrier.

    When preserve_text=True (off by default), a moved member's subtree text is merged back into
    its former parent chain (append only, no change to layers or structure), restoring the text
    observations lost when projection swallowed the text layer, except for the page root (to
    avoid whole-page text pollution). There is no change to the matching layer and no new
    identity evidence is created.
    """
    if not isinstance(instance_tree, dict):
        return []
    instances = instance_tree.get("instances") or []
    if not instances:
        return []

    # rebuild the node id to node and node to direct parent maps from the current tagged_tree
    id_to_node: dict[str, dict] = {}
    parent_of: dict[int, Optional[dict]] = {}

    def _walk(n: dict, parent: Optional[dict]) -> None:
        gid = _node_identity(n)
        if gid not in id_to_node:
            id_to_node[gid] = n
        parent_of[id(n)] = parent
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                _walk(c, n)
    _walk(tagged_tree, None)

    def _has_region_ancestor(n: dict) -> bool:
        p = parent_of.get(id(n))
        while p is not None:
            if any(p.get(mk) for mk in _REGION_MARKERS):
                return True
            p = parent_of.get(id(p))
        return False

    def _collect_ancestors(node: dict) -> list[dict]:
        """Ancestor chain from the root to node (excluding node itself)."""
        chain: list[dict] = []
        p = parent_of.get(id(node))
        while p is not None:
            chain.append(p)
            p = parent_of.get(id(p))
        chain.reverse()
        return chain

    def _contains(outer: dict, inner: dict, eps: float = 1.0) -> bool:
        ox, oy, ow, oh = (float(outer.get(k) or 0) for k in ("x", "y", "width", "height"))
        ix, iy, iw, ih = (float(inner.get(k) or 0) for k in ("x", "y", "width", "height"))
        return (ox <= ix + eps and oy <= iy + eps
                and ox + ow >= ix + iw - eps and oy + oh >= iy + ih - eps)

    # ── Projection guard: unit boundaries ──────
    # A region-level component boundary (a horizontal card selector or a multi-card carousel)
    # could be taken for an existing container instance, in which case projection absorbed the
    # real component boundary as an instance_member and left the owner as a generic instance
    # container with no role evidence, so the component abstained.
    #
    # Fix: an ownership-boundary guard. A region-level component boundary container (a
    # multi-card area such as a card group or carousel) is not absorbed by a container instance
    # and stays as an independent node in the matching pool. Implementation: an instance whose
    # primary includes a region boundary container is a misbuilt container instance and is
    # skipped entirely (no owner, no absorption); an instance whose primary lies entirely
    # inside a boundary subtree is also skipped, since its content is already part of the
    # boundary container. The boundary container and its subtree stay in the tree and take part
    # in matching. A boundary is recognized by a semantic_label type word in the
    # region-boundary set together with at least one card-like semantic node in the subtree.
    _REGION_BOUNDARY_LABELS = ("卡片组", "轮播图", "卡片栏", "轮播栏", "横向卡片", "Carousel", "carousel")


    def _region_boundary_member(node: dict) -> bool:
        """Whether a member is a region-level component boundary container (a multi-card or carousel area) that must be exempt from absorption."""
        lbl = str(node.get("semantic_label") or "")
        head = lbl[1:lbl.find("]")] if lbl.startswith("[") and "]" in lbl else lbl
        if not any(w in head for w in _REGION_BOUNDARY_LABELS):
            return False
        # a subtree with card-like semantic nodes means a multi-card area (a region boundary); a single-card container does not count
        def _has_card_child(n):
            for c in _children(n):
                cl = str(c.get("semantic_label") or "")
                cr = (c.get("semantic_role") or "").strip().lower()
                if cl.lstrip("`").startswith(("[卡片]", "[卡片组]")) or cr in ("card", "carousel"):
                    return True
                if _has_card_child(c):
                    return True
            return False
        return _has_card_child(node)

    # first pass: identify every region boundary container and its subtree id set
    boundary_zones: list[tuple[dict, set[str]]] = []
    seen_bz: set[int] = set()
    for inst in instances:
        for gid in inst.get("primary_member_node_ids") or []:
            node = id_to_node.get(gid)
            if node is None or id(node) in seen_bz:
                continue
            if _region_boundary_member(node):
                boundary_zones.append((node, {_node_identity(c) for c in _iter_nodes(node)}))
                seen_bz.add(id(node))
    if boundary_zones:
        log.debug("实例投影 F1: 识别 %d 个区域边界容器（%s）",
                  len(boundary_zones),
                  ", ".join(str(n.get("name", "")) for n, _ in boundary_zones))

    owners: list[dict] = []
    root_children = tagged_tree.setdefault("layers", [])
    for idx, instance in enumerate(instances):
        primary_ids = list(dict.fromkeys(instance.get("primary_member_node_ids") or []))
        supporting_ids = list(dict.fromkeys(instance.get("supporting_member_node_ids") or []))
        if not primary_ids:
            continue

        # Branch 1: primary directly contains a region boundary container itself, so this is a
        # misbuilt container instance and is skipped (no owner, no absorption; the boundary
        # container and its subtree stay in the tree as independent nodes).
        if any(id_to_node.get(g) is n for g in primary_ids for n, _ in boundary_zones):
            log.debug("实例投影 F1: 跳过误建容器实例 %s（primary 含区域边界 %s）",
                      instance.get("instance_id", ""),
                      ", ".join(str(n.get("name", "")) for n, _ in boundary_zones
                                if any(id_to_node.get(g) is n for g in primary_ids)))
            continue
        # Branch 2: primary lies entirely inside a region boundary subtree, so the content
        # already belongs to the boundary container; skip without building an owner.
        if any(all(g in sub_ids for g in primary_ids)
               for _, sub_ids in boundary_zones):
            log.debug("实例投影 F1: 跳过 %s（primary 全在区域边界子树内）",
                      instance.get("instance_id", ""))
            continue

        movable: list[dict] = []
        for gid in primary_ids:
            node = id_to_node.get(gid)
            if node is None:
                continue
            if _has_region_ancestor(node):
                continue
            movable.append(node)
        if not movable:
            continue
        movable_ids = {_node_identity(m) for m in movable}
        # move only top-level members (whose ancestors are not members of the same instance); subtrees stay intact
        top_members = [
            m for m in movable
            if not any(_is_descendant_of(a, m) for a in movable if a is not m)
        ]
        bbox = instance.get("bbox") or merged_bbox(movable)
        owner: dict = {
            "name": f"实例_{instance.get('instance_id', '')}",
            "_class": "group",
            "x": round(float(bbox[0]), 2),
            "y": round(float(bbox[1]), 2),
            "width": round(float(bbox[2]), 2),
            "height": round(float(bbox[3]), 2),
        }
        member_nodes = top_members or movable
        owner["semantic_label"] = instance_semantic_label(instance, member_nodes)
        owner["_instance_owner"] = True
        owner["instance_id"] = instance.get("instance_id", "")
        owner["instance_kind"] = instance.get("kind", "")
        owner["variant"] = instance.get("variant", "")
        owner["confidence"] = float(instance.get("confidence") or 0.75)
        owner["semantic_confidence"] = float(instance.get("confidence") or 0.75)
        for key in ("repeat_group_id", "repeat_index", "repeat_count"):
            if instance.get(key) is not None:
                owner[key] = instance[key]
        owner["layers"] = []

        # move primary members into the owner (preserving order) and mark them instance_member
        for m in top_members or movable:
            p = parent_of.get(id(m))
            if p is None:
                continue
            siblings = p.get("layers", [])
            if m in siblings:
                siblings.remove(m)
            m["instance_member"] = True
            m["instance_id"] = owner["instance_id"]
            owner["layers"].append(m)
            # preserve_text: after a member is moved away, merge its subtree text back into the
            # former parent chain (append only, no change to layers or structure), restoring
            # previously observed text.
            if preserve_text:
                _preserve_moved_texts(p, m)
        # mark supporting members (do not move them)
        for gid in supporting_ids:
            node = id_to_node.get(gid)
            if node is not None:
                node.setdefault("instance_id", owner["instance_id"])
                if node.get("instance_member") is None:
                    node["instance_id"] = owner["instance_id"]

        # cleanup A: absorb hollow ancestors (after members moved away, an ancestor group that
        # becomes hollow and is covered by the owner is marked member, so it does not re-enter
        # the matching pool with a semantic_label)
        for m in top_members or movable:
            for anc in _collect_ancestors(m):
                if anc.get("_instance_owner") or anc.get("instance_member"):
                    continue
                children = [c for c in anc.get("layers", []) or [] if isinstance(c, dict)]
                if anc.get("instance_id") and anc.get("instance_id") != owner["instance_id"]:
                    continue  # already absorbed by another owner
                absorbed_all = (not children) or all(
                    c.get("instance_member") or c.get("instance_id")
                    for c in children
                )
                if absorbed_all and _contains(owner, anc):
                    # Child-owner check: when anc's direct children are absorbed by several
                    # different owners, anc is not a hollow shell but a real container shared by
                    # non-nested owners; absorbing it would mark a complete semantic unit as
                    # instance_member and drop it from the matching pool and miss its component.
                    # A legitimate hollow absorption has a unique child owner and is unaffected.
                    child_owners = {
                        c.get("instance_id") for c in children
                        if c.get("instance_id")
                    }
                    if len(child_owners) > 1:
                        anc["instance_member"] = False
                        anc.pop("instance_id", None)
                        continue
                    # Multi-owner guard: when two owners cover different direct children of the
                    # same ancestor, both trigger this branch and the ancestor would be wrongly
                    # marked instance_member and leave the matching pool. If anc was already
                    # given an instance_id by a different owner, the two owners are non-nested
                    # and geometrically overlapping, so this is not a real hollow absorption;
                    # the absorption is cancelled and the ancestor returns to the matching pool.
                    existing = anc.get("instance_id")
                    if existing and existing != owner["instance_id"]:
                        anc["instance_member"] = False
                        anc.pop("instance_id", None)
                        continue
                    anc["instance_member"] = True
                    anc["instance_id"] = anc.get("instance_id") or owner["instance_id"]
        root_children.append(owner)
        owners.append(owner)
        log.debug("实例投影: %s（kind=%s）吸收 %d 个成员",
                  owner["instance_id"], instance.get("kind", ""), len(owner["layers"]))

    # Cleanup B: de-duplicate overlapping instance owners where one is an ancestor of another
    # (a login card owner vs a container inside the card). Only the inner owner whose bbox is
    # fully contained in a larger owner, and whose primary members all lie inside that outer
    # owner's bbox, is absorbed. Two same-size owners (a container vs a full card) do not match
    # this exclusive condition and are left to hollow-shell absorption and the matching layer.
    if len(owners) > 1:
        to_keep: list[dict] = []
        for o in owners:
            bigger = [
                x for x in owners if x is not o and _contains(x, o)
                and (float(x.get("width") or 0) * float(x.get("height") or 0)
                     > float(o.get("width") or 0) * float(o.get("height") or 0))
            ]
            if not bigger:
                to_keep.append(o)
                continue
            # The inner owner's members are all contained in the outer one (no separate visual
            # content), so it yields. Conservative condition: the inner bbox is fully (1.0)
            # contained in the outer one, not merely high IoU; a full nesting is required, and
            # a large aspect-ratio difference fails containment (see _contains).
            o["instance_member"] = True
            # Keeping the owner's knowledge-graph carrier flag would make it keep matching;
            # drop the owner marker so only the outer owner carries the component. The member
            # marker's instance_id stays for generation to absorb.
            o.pop("_instance_owner", None)
            # When yielding, fold the inner owner into the outer subtree instead of leaving it
            # as a root-level member: the member text and structure the inner owner carried keep
            # participating in matching alongside the outer. A month calendar's key signals (the
            # month "2026年8月" and the weekday row) are carried by the inner container instance,
            # so leaving it at root level would push all its text into a member node and leave
            # the outer wrapper hollow: the local component-document index would match nothing
            # for that component document, producing an empty query and a full fallback
            # candidate set, which misses the component in both the primary and review passes.
            outer = max(bigger, key=lambda x: (
                float(x.get("width") or 0) * float(x.get("height") or 0)))
            if o in root_children:
                root_children.remove(o)
            outer.setdefault("layers", []).append(o)
            for c in o.get("layers", []) or []:
                if isinstance(c, dict):
                    c["instance_member"] = True
        owners = to_keep
    return owners


def _is_descendant_of(ancestor: dict, node: dict) -> bool:
    """Whether node lies inside ancestor's subtree (recursing along layers)."""
    if ancestor is node:
        return True
    for c in ancestor.get("layers", []) or []:
        if isinstance(c, dict) and _is_descendant_of(c, node):
            return True
    return False