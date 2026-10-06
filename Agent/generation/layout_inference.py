"""Layout inference: recover a flow layout (Row/Column/Stack) from design absolute
coordinates.

Replaces the previous absolute Stack+position strategy so that generated code uses
ArkUI's idiomatic flow layout and stays compatible with real component-library builder
functions (a builder cannot chain the .position() attribute).

Strategy (hybrid):
  Phase A (rule-based coarse split, this module): detect the arrangement pattern from
    sibling geometry
    - Row: siblings whose vertical ranges overlap heavily are laid out horizontally
    - Column: siblings whose horizontal ranges overlap heavily are stacked vertically
    - Stack fallback: neither purely horizontal nor purely vertical (for example an
      absolutely positioned decorative overlay)
  Phase B (LLM refinement, later): complex nesting that the rules cannot decide (mixed
    Grid/List) is handed to the LLM

The result is attached to the CodeBlockNode.layout field, which prompt_builder reads to
emit flow-layout code. Only the children arrangement of block/page nodes is inferred;
none nodes are already flattened in code_tree and are not handled here.

Thresholds are parameterized for later tuning against rendered results.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from Agent.generation.models import CodeBlockNode

log = logging.getLogger(__name__)

# ── Tuning thresholds ─────────────────────────────────────────────────
# Coordinates come from the Sketch design in pixels (the design's native size, not percentages).

# Overlap-ratio threshold deciding whether siblings share a row or column: the projected
# overlap of two elements along the vertical axis (Row) or horizontal axis (Column), as a
# fraction of the shorter element, must exceed this value to count as aligned.
_OVERLAP_RATIO = 0.5

# Maximum coefficient of variation (std/mean) of the gaps within a group. Above it the
# spacing is considered uneven, possibly a staggered absolutely-positioned layout rather
# than a flow arrangement, and the group falls back to Stack.
_GAP_CV_MAX = 0.4

# Minimum group size: at least 2 elements are needed to attempt grouping; a single element or none falls back to Stack.
_MIN_GROUP = 2

# After a Row/Column decision, the arrangement-consistency ratio all elements must meet:
# at least _CONSISTENCY_RATIO of adjacent pairs increase in the same direction (x rising
# for Row, y rising for Column).
_CONSISTENCY_RATIO = 0.75

# Element-size normalization threshold: when the deviation of element width (Row) or
# height (Column) within a group exceeds this fraction of the mean, the group is marked
# unequal and, though still flowable, needs flexWeight instead of equal shares.
_SIZE_VAR_RATIO = 0.3


@dataclass
class _Rect:
    """Geometric summary of a sibling node (design pixel coordinates)."""
    x: float
    y: float
    w: float
    h: float

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    def v_overlap(self, other: "_Rect") -> float:
        """Overlap length of the vertical (y-axis) interval; <0 means disjoint."""
        return min(self.y2, other.y2) - max(self.y, other.y)

    def h_overlap(self, other: "_Rect") -> float:
        """Overlap length of the horizontal (x-axis) interval; <0 means disjoint."""
        return min(self.x2, other.x2) - max(self.x, other.x)


def _node_rect(node: CodeBlockNode) -> Optional[_Rect]:
    """Extract geometry from the node's visual_props. None if missing, in which case it cannot take part in inference."""
    vp = node.visual_props or {}
    try:
        return _Rect(
            x=float(vp.get("x", 0)),
            y=float(vp.get("y", 0)),
            w=float(vp.get("width", 0)),
            h=float(vp.get("height", 0)),
        )
    except (TypeError, ValueError):
        return None


def _overlap_ratio(a: _Rect, b: _Rect, axis: str) -> float:
    """Compute the overlap ratio of a and b on the given axis (overlap length / shorter
    element's projection).

    axis="v": vertical interval (for Row, siblings in one row should overlap in y)
    axis="h": horizontal interval (for Column, siblings in one column should overlap in x)
    """
    if axis == "v":
        ov = a.v_overlap(b)
        base = min(a.h, b.h)
    else:
        ov = a.h_overlap(b)
        base = min(a.w, b.w)
    if base <= 0:
        return 0.0
    return max(0.0, ov) / base


def _gap_cv(gaps: list[float]) -> float:
    """Coefficient of variation of the gaps (std/mean), measuring gap uniformity. 0 means perfectly uniform."""
    if len(gaps) < 2:
        return 0.0
    mean = sum(gaps) / len(gaps)
    if mean <= 0:
        return 0.0
    var = sum((g - mean) ** 2 for g in gaps) / len(gaps)
    return (var ** 0.5) / mean


def _infer_row_group(rects: list[_Rect]) -> bool:
    """Decide whether this set of rectangles forms a horizontal arrangement (Row).

    Conditions:
    1. every adjacent pair's vertical overlap ratio is at least _OVERLAP_RATIO (same row)
    2. the fraction of pairs with strictly increasing x (horizontal order) is at least
       _CONSISTENCY_RATIO
    3. the coefficient of variation of adjacent gaps is at most _GAP_CV_MAX (spacing fairly
       uniform rather than staggered)
    4. the mean gap is at least 0 (elements do not overlap; a negative gap is a decorative
       overlay and should fall back to Stack)
    """
    n = len(rects)
    if n < _MIN_GROUP:
        return False
    # Sort by x, then check adjacent pairs
    ordered = sorted(rects, key=lambda r: r.x)
    same_row = sum(
        1 for i in range(n - 1)
        if _overlap_ratio(ordered[i], ordered[i + 1], "v") >= _OVERLAP_RATIO
    )
    if same_row / (n - 1) < _CONSISTENCY_RATIO:
        return False
    # Gap uniformity
    gaps = [
        ordered[i + 1].x - ordered[i].x2
        for i in range(n - 1)
    ]
    if _gap_cv(gaps) > _GAP_CV_MAX:
        return False
    # Overlapping elements (negative gap) are a decorative overlay, not a flow arrangement
    if sum(gaps) / len(gaps) < 0:
        return False
    return True


def _infer_column_group(rects: list[_Rect]) -> bool:
    """Decide whether this set of rectangles forms a vertical arrangement (Column). Symmetric to _infer_row_group."""
    n = len(rects)
    if n < _MIN_GROUP:
        return False
    ordered = sorted(rects, key=lambda r: r.y)
    same_col = sum(
        1 for i in range(n - 1)
        if _overlap_ratio(ordered[i], ordered[i + 1], "h") >= _OVERLAP_RATIO
    )
    if same_col / (n - 1) < _CONSISTENCY_RATIO:
        return False
    gaps = [
        ordered[i + 1].y - ordered[i].y2
        for i in range(n - 1)
    ]
    if _gap_cv(gaps) > _GAP_CV_MAX:
        return False
    # Overlapping elements (negative gap) are a decorative overlay, not a flow arrangement
    if sum(gaps) / len(gaps) < 0:
        return False
    return True


def _infer_align(rects: list[_Rect], axis: str) -> str:
    """Infer the alignment.

    Row (axis="v"): look at vertical alignment within the group: similar y means
      top-aligned, similar y2 means bottom-aligned, otherwise center.
    Column (axis="h"): look at horizontal alignment: similar x means left-aligned,
      similar x2 means right-aligned, otherwise center.
    """
    if axis == "v":
        starts = [r.y for r in rects]
        ends = [r.y2 for r in rects]
    else:
        starts = [r.x for r in rects]
        ends = [r.x2 for r in rects]
    span = max(starts) - min(starts) if starts else 0
    end_span = max(ends) - min(ends) if ends else 0
    ref = max(max(r.h for r in rects) if axis == "v" else max(r.w for r in rects), 1)
    if span / ref < _SIZE_VAR_RATIO:
        return "start"   # top/left aligned
    if end_span / ref < _SIZE_VAR_RATIO:
        return "end"     # bottom/right aligned
    return "center"


def _gap_value(rects: list[_Rect], direction: str) -> float:
    """Compute the gap between adjacent elements in pixels, as the mean near the mode. direction: 'row'|'column'."""
    if direction == "row":
        ordered = sorted(rects, key=lambda r: r.x)
        gaps = [ordered[i + 1].x - ordered[i].x2 for i in range(len(ordered) - 1)]
    else:
        ordered = sorted(rects, key=lambda r: r.y)
        gaps = [ordered[i + 1].y - ordered[i].y2 for i in range(len(ordered) - 1)]
    return round(sum(gaps) / len(gaps), 1) if gaps else 0.0


# Content-overflow threshold: when the children's total height exceeds this fraction of the page height, mark it as needing Scroll
_SCROLL_OVERFLOW_RATIO = 1.1

# Semantic keywords for a fixed bottom/top bar (a semantic_label from the matching stage hits these to become a fixed-layer candidate)
_FIXED_BOTTOM_KEYWORDS = (
    "导航栏", "底部导航", "底栏", "底部tab", "tab栏", "tab bar", "tabbar",
    "bottom nav", "bottomnav", "bottomtab", "底部导航栏",
)
_FIXED_TOP_KEYWORDS = (
    "状态栏", "标题栏", "顶栏", "顶部导航", "top bar", "topbar",
    "status bar", "appbar", "顶部标题",
)

# Content-layer semantic keywords: they only mark a responsive scroll=auto candidate and
# no longer force the reference canvas into a Scroll. Whether it scrolls is decided by
# geometric overflow or the runtime screen height.
_SCROLL_CONTENT_KEYWORDS = (
    "列表", "feed", "消息流", "清单", "表单", "list", "timeline", "动态流",
    "信息流", "feed流", "通知流",
)

# Edge-snapping thresholds (fraction of the canvas width/height)
_EDGE_FULL_WIDTH_RATIO = 0.8     # spanning 80% or more of the canvas width counts as full-width
_EDGE_BOTTOM_RATIO = 0.85        # y+h reaching 85%+ of the canvas height counts as bottom-snapped
_EDGE_TOP_RATIO = 0.15           # y below 15% of the canvas height counts as top-snapped

# Component names that mark a Tab-like fixed bottom bar (matching a Tab component in a custom library)
_FIXED_BOTTOM_COMPONENT_HINTS = ("BottomTab", "BottomNav", "TabBar", "NavigationBar", "BottomTabs")


def _normalize_label(label: str) -> str:
    """Strip backtick wrapping and lowercase, for semantic keyword matching."""
    s = (label or "").strip()
    if s.startswith("`") and s.endswith("`"):
        s = s[1:-1].strip()
    return s.lower()


def _is_fixed_layer(node: CodeBlockNode, page_w: float, page_h: float) -> str:
    """Decide whether a node is a fixed viewport layer (floating, not scrolling with
    content, topmost zIndex).

    Returns "" | "bottom" | "top". Signals:
      - a semantic hit on a bottom/top bar keyword;
      - or a kg_component hit on a Tab/navigation component name;
      together with edge snapping (a bottom bar at the bottom, a top bar at the top, both
      spanning the full width).
    Purely geometric bottom-snapping (a create button, a checkout button) does not count
    as a fixed layer: such nodes are not navigation bars and their edge contact is just part
    of the content, so a semantic or component signal is required.
    """
    label = _normalize_label(node.semantic_label)
    comp = node.kg_component or ""

    bottom_sem = any(k in label for k in _FIXED_BOTTOM_KEYWORDS)
    top_sem = any(k in label for k in _FIXED_TOP_KEYWORDS)
    bottom_comp = any(k in comp for k in _FIXED_BOTTOM_COMPONENT_HINTS)

    vp = node.visual_props or {}
    x = float(vp.get("x", 0) or 0)
    y = float(vp.get("y", 0) or 0)
    w = float(vp.get("width", 0) or 0)
    h = float(vp.get("height", 0) or 0)
    if page_w <= 0 or page_h <= 0:
        return ""
    full_width = w / page_w >= _EDGE_FULL_WIDTH_RATIO
    at_bottom = (y + h) / page_h >= _EDGE_BOTTOM_RATIO
    at_top = y / page_h <= _EDGE_TOP_RATIO

    if (bottom_sem or bottom_comp) and full_width and at_bottom:
        return "bottom"
    if top_sem and full_width and at_top:
        return "top"
    return ""


def _infer_needs_scroll(node: CodeBlockNode) -> bool:
    """Detect whether a page's or container's content needs Scroll.

    Only geometric overflow is a hard signal. List/feed semantics are recorded separately
    as responsive_scroll=auto, so a complete single-screen design is not force-reflowed and
    stripped of its y coordinates.

    This applies only to page-type nodes. Fixed layers (bottom/top bars) are excluded from
    the overflow check: they float above the viewport and should not trigger content scroll.
    """
    if node.code_block_type != "page":
        return False

    vp = node.visual_props or {}
    page_height = vp.get("height", 0) or 0
    if page_height <= 0:
        return False

    # 2. Geometric overflow (fixed layers excluded)
    max_bottom = 0.0
    for child in node.children:
        if getattr(child, "fixed_layer", ""):
            continue
        cvp = child.visual_props or {}
        y = cvp.get("y", 0) or 0
        h = cvp.get("height", 0) or 0
        max_bottom = max(max_bottom, y + h)

    # 3. Also check sub_nodes (flattened none nodes, which may hold overflowing content)
    for sub in vp.get("sub_nodes", []):
        if not isinstance(sub, dict):
            continue
        y = sub.get("y", 0) or 0
        h = sub.get("height", 0) or 0
        max_bottom = max(max_bottom, y + h)

    exceeds = max_bottom > page_height * _SCROLL_OVERFLOW_RATIO
    if exceeds:
        log.info("Scroll 检测: %s 内容溢出(%.0fpx > %.0fpx × %.1f)，标记 Scroll",
                 node.name, max_bottom, page_height, _SCROLL_OVERFLOW_RATIO)
    return exceeds


def _has_scroll_semantics(node: CodeBlockNode) -> bool:
    """When a page has list semantics, allow auto-scroll on small screens without changing the reference canvas layout."""
    if any(k in _normalize_label(node.semantic_label) for k in _SCROLL_CONTENT_KEYWORDS):
        return True
    return any(
        any(k in _normalize_label(child.semantic_label) for k in _SCROLL_CONTENT_KEYWORDS)
        for child in node.children
        if not child.fixed_layer
    )


def infer_layout(root: CodeBlockNode) -> None:
    """Recursively infer the layout of the whole code_tree, filling each node's children
    layout field in place.

    For every node with children:
      1. first recurse into all children's subtrees (bottom-up, leaves before parents)
      2. take the children's geometry and decide the arrangement pattern of this group
      3. write root.layout, describing how this node's children are arranged

    For page nodes, the children's fixed layers (bottom/top bars, floating on top) are
    decided first, then the remaining content layer is checked for arrangement pattern and
    need for Scroll.

    layout structure:
      {"type": "row"|"column"|"stack",
       "gap": float,        # row/column only
       "align": str,         # row/column only, start/center/end
       "uniform": bool,      # whether children are equal width (row) / equal height (column)
       "scroll": bool}       # page content needs a Scroll wrapper (content layer)
    fixed_layer attribute on children: "" | "bottom" | "top"
    """
    # 1. Bottom-up: recurse into children first
    for child in root.children:
        infer_layout(child)

    # 1.5 Page: decide fixed layers (bottom/top bars) and set child.fixed_layer
    page_w = float((root.visual_props or {}).get("width", 0) or 0)
    page_h = float((root.visual_props or {}).get("height", 0) or 0)
    if root.code_block_type == "page" and page_w > 0 and page_h > 0:
        for child in root.children:
            fl = _is_fixed_layer(child, page_w, page_h)
            child.fixed_layer = fl
            if fl:
                log.info("固定层判定: %s → %s（悬浮置顶，zIndex 最高）", child.name, fl)

    # 2. Infer the arrangement of this node's children
    if not root.children or len(root.children) < _MIN_GROUP:
        layout: dict = {"type": "stack"}
        if _infer_needs_scroll(root):
            layout["scroll"] = True
            layout["type"] = "column"  # scrollable content layer: vertical flow plus Scroll, not stack+position
        if root.code_block_type == "page" and _has_scroll_semantics(root):
            layout["responsive_scroll"] = "auto"
        root.layout = layout
        return

    # Content-layer children (fixed layers excluded); when a page has fixed layers, the rest go through flow detection
    content_children = [c for c in root.children if not getattr(c, "fixed_layer", "")]
    rects: list[_Rect] = []
    valid_children: list[CodeBlockNode] = []
    for child in content_children:
        r = _node_rect(child)
        if r is None or r.w <= 0 or r.h <= 0:
            # A child missing geometry cannot take part in inference, so the group falls back to Stack (conservative)
            layout = {"type": "stack"}
            if _infer_needs_scroll(root):
                layout["scroll"] = True
                layout["type"] = "column"
            if root.code_block_type == "page" and _has_scroll_semantics(root):
                layout["responsive_scroll"] = "auto"
            root.layout = layout
            return
        rects.append(r)
        valid_children.append(child)

    if _infer_row_group(rects):
        layout = {
            "type": "row",
            "gap": _gap_value(rects, "row"),
            "align": _infer_align(rects, "v"),
            "uniform": _is_uniform_size(rects, "row"),
        }
        # Fidelity: reorder Row children by design x coordinate ascending (visual left to
        # right). rects parallels the children here, so they zip directly. Fixed layers keep
        # their position (at the end).
        content_children[:] = [c for _, c in sorted(zip(rects, content_children), key=lambda p: p[0].x)]
        root.children = content_children + [c for c in root.children if getattr(c, "fixed_layer", "")]
    elif _infer_column_group(rects):
        layout = {
            "type": "column",
            "gap": _gap_value(rects, "column"),
            "align": _infer_align(rects, "h"),
            "uniform": _is_uniform_size(rects, "column"),
        }
        # Fidelity: reorder Column children by design y coordinate ascending (visual top to bottom).
        content_children[:] = [c for _, c in sorted(zip(rects, content_children), key=lambda p: p[0].y)]
        root.children = content_children + [c for c in root.children if getattr(c, "fixed_layer", "")]
    else:
        layout = {"type": "stack"}

    # 3. Detect content overflow / semantic content layer and mark Scroll (fixed layers excluded)
    if _infer_needs_scroll(root):
        layout["scroll"] = True
        if layout["type"] == "stack":
            # Scrollable content layer: vertical flow plus Scroll, not stack+position
            # (position is relative to the visible area and loses meaning inside a Scroll)
            layout["type"] = "column"

    if root.code_block_type == "page" and _has_scroll_semantics(root):
        layout["responsive_scroll"] = "auto"

    root.layout = layout
    log.debug("布局推断 %s: %s (%d 子节点, 固定层 %d)%s",
              root.name, layout["type"], len(valid_children),
              sum(1 for c in root.children if getattr(c, "fixed_layer", "")),
              " [Scroll]" if layout.get("scroll") else "")


def _is_uniform_size(rects: list[_Rect], direction: str) -> bool:
    """Decide whether the elements in the group are of uniform size (width for Row, height
    for Column).

    When uniform they can be shared equally (each child width('1fr')/height('1fr'));
    otherwise each keeps its own size ratio.
    """
    if direction == "row":
        sizes = [r.w for r in rects]
    else:
        sizes = [r.h for r in rects]
    if not sizes:
        return False
    mean = sum(sizes) / len(sizes)
    if mean <= 0:
        return False
    # Largest deviation as a fraction
    max_dev = max(abs(s - mean) for s in sizes) / mean
    return max_dev < _SIZE_VAR_RATIO
