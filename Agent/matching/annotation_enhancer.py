"""Generic semantic-annotation enrichment.

This module only consumes the tree, semantic labels and geometry facts already produced
by perception/annotator. It never reads component-library names and does no concrete
custom-component classification. It provides downstream matching with:

* stable node paths and generic semantic roles;
* content kinds such as text / image / container / decorative;
* child-structure summaries, evidence and conservative confidence;
* repeat_group_id / index for clearly isomorphic instances under the same parent.

Enrichment is written into plain fields; the original semantic_label and layers are left
untouched. When the structure is unclear the fields stay empty, so the annotation layer
does not turn into a hard-coded component classifier.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any


_DECORATIVE_CLASSES = {"shapepath", "shape", "rectangle", "oval", "path", "line"}
_INTERACTIVE_ROLES = {"button", "input", "textfield", "search", "picker", "tab", "checkbox", "switch"}
_REGION_ROLES = {
    "page", "container", "group", "card", "list", "form", "dialog", "modal",
    "popup", "toolbar", "navbar", "navigation", "tabbar", "panel", "section",
    "grid", "table", "repeated_item", "repeated_region",
}

# ── Tab item semantics canonicalization (semantic_role only) ────────
# A tab item is an "icon plus text" clickable unit, so it is normalized to the canonical
# role `tab_item` rather than being disguised as an icon; the structure signature then
# classifies tab_item into the control/icon family. Without this, a tab child left with
# its raw label, such as "[导航项]" (navigation item), "[选项卡]" (tab), "[标签页]" (tab
# page), "[Tabs]", "[TabItem]" or "[标签]" (label), keeps role navigation/other: the
# signature _observed_structure_signature counts no icon, a BottomTabs whose
# structure_schema is {icon} never matches, identity has the semantic source only, and
# the decision abstains. Guard: a plain text "[标签]" (label) is converted only inside a
# tab-container context, never on its own.
_TAB_ITEM_LABELS = ("[导航项]", "[选项卡]", "[标签页]", "[Tabs]", "[TabItem]", "[标签]")


def _is_tab_container(node: dict[str, Any]) -> bool:
    """Return whether a node is a tab container (navigation bar / tab bar / tabbar semantics)."""
    role = (node.get("semantic_role") or "").lower()
    if role in {"navigation", "tabbar", "tabs"}:
        return True
    head = _label_head(node.get("semantic_label") or "")
    return head in {"导航栏", "标签栏", "标签导航", "tabbar", "tabs", "导航"}


def normalize_tab_item_roles(tree: dict[str, Any]) -> dict[str, Any]:
    """Normalize tab-semantic children to the canonical role `tab_item` inside a tab
    container.

    Only `semantic_role` is changed; `semantic_label`, `content_kind` and the subtree are
    left as they are. Guard rules:
      - the parent is a tab container (role navigation/tabbar/tabs, or label
        "[导航栏]" (navigation bar) / "[标签栏]" (tab bar));
      - the child label starts with one of _TAB_ITEM_LABELS;
      - "[标签]" (label) is converted only when at least 2 sibling tab items exist (a
        plain text label is not converted).
    Returns the same tree (semantic_role is changed in place) so calls can be chained.
    """
    def walk(node: dict[str, Any]) -> None:
        children = [c for c in node.get("layers", []) or [] if isinstance(c, dict)]
        if _is_tab_container(node) and children:
            tab_kids = [
                c for c in children
                if _label_head(c.get("semantic_label") or "") in
                   {h.strip("[]") for h in _TAB_ITEM_LABELS}
            ]
            # require at least 2 tab-semantic children before treating this as a real
            # tab container (avoids converting a lone "[标签]" (label))
            if len(tab_kids) >= 2:
                for c in children:
                    head = _label_head(c.get("semantic_label") or "")
                    if head in {h.strip("[]") for h in _TAB_ITEM_LABELS}:
                        if head == "标签" and len(tab_kids) < 3:
                            # conservative: a plain "[标签]" (label) mixed in is not converted
                            continue
                        c["semantic_role"] = "tab_item"
        for c in children:
            walk(c)

    walk(tree)
    return tree


def _label_head(label: str) -> str:
    label = (label or "").strip().lstrip("`")
    match = re.match(r"\[([^\]]+)\]", label)
    return match.group(1).strip().lower() if match else ""


def _role_from_label(label: str) -> str:
    """Normalize an annotation label to a generic role, never a concrete component name."""
    head = _label_head(label)
    if not head:
        return ""
    aliases = (
        (("页面", "page"), "page"),
        (("重复区域", "重复列表项", "重复项", "repeated"), "repeated_item"),
        (("导航栏", "导航", "navbar", "navigation"), "navigation"),
        (("标签栏", "标签导航", "tabbar", "tabs"), "tabbar"),
        (("搜索框", "搜索栏", "search", "searchbar"), "search"),
        (("输入框", "输入", "表单字段", "textfield", "input"), "input"),
        (("按钮", "button"), "button"),
        (("选择器", "picker"), "picker"),
        (("弹窗", "对话框", "模态框", "dialog", "modal", "popup"), "dialog"),
        (("表单", "form"), "form"),
        (("卡片", "card"), "card"),
        (("列表", "list"), "list"),
        (("网格", "grid"), "grid"),
        (("工具栏", "toolbar"), "toolbar"),
        (("面板", "panel"), "panel"),
        (("区域", "分区", "section"), "section"),
        (("图标", "icon"), "icon"),
        (("图片", "照片", "image"), "image"),
        (("文本", "文字", "文本组", "text"), "text"),
        (("装饰线", "分隔线", "decorative"), "decorative"),
        (("容器", "组合", "组", "container", "group"), "container"),
    )
    for names, role in aliases:
        if any(name in head for name in names):
            return role
    return "other"


def _text_value(node: dict[str, Any]) -> str:
    values: list[str] = []
    text = node.get("text")
    if isinstance(text, str) and text.strip():
        values.append(text.strip())
    for child in node.get("layers", []) or []:
        if isinstance(child, dict):
            value = _text_value(child)
            if value:
                values.append(value)
    return "|".join(values[:12])


def _content_kind(node: dict[str, Any], role: str) -> str:
    cls = str(node.get("_class") or "").lower()
    label = _label_head(node.get("semantic_label") or "")
    if cls == "text" or role == "text":
        return "text"
    if role in {"icon", "image"} or any(token in label for token in ("图标", "图片", "image", "icon")):
        return "image"
    if cls in _DECORATIVE_CLASSES or role == "decorative":
        return "decorative"
    if node.get("layers") or role in _REGION_ROLES or cls in {"group", "frame", "symbol"}:
        return "container"
    if role in _INTERACTIVE_ROLES:
        return "interactive"
    return "other"


def _layout_kind(children: list[dict[str, Any]]) -> str:
    rects = []
    for child in children:
        try:
            rects.append((float(child.get("x") or 0), float(child.get("y") or 0),
                          float(child.get("width") or 0), float(child.get("height") or 0)))
        except (TypeError, ValueError):
            continue
    if len(rects) < 2:
        return ""
    xs = [r[0] for r in rects]
    ys = [r[1] for r in rects]
    avg_w = sum(r[2] for r in rects) / len(rects)
    avg_h = sum(r[3] for r in rects) / len(rects)
    x_range = max(xs) - min(xs)
    y_range = max(ys) - min(ys)
    if y_range <= max(avg_h * 0.6, 1.0) and x_range > max(avg_w * 0.3, 1.0):
        return "horizontal"
    if x_range <= max(avg_w * 0.6, 1.0) and y_range > max(avg_h * 0.3, 1.0):
        return "vertical"
    if x_range > max(avg_w, 1.0) and y_range > max(avg_h, 1.0):
        return "grid"
    return "stacked"


def _bbox(node: dict[str, Any]) -> tuple[float, float, float, float]:
    return tuple(float(node.get(k) or 0) for k in ("x", "y", "width", "height"))


def _iou(a: dict[str, Any], b: dict[str, Any]) -> float:
    ax, ay, aw, ah = _bbox(a)
    bx, by, bw, bh = _bbox(b)
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _signature(node: dict[str, Any]) -> tuple[Any, ...]:
    children = [c for c in node.get("layers", []) or [] if isinstance(c, dict)]
    kinds = defaultdict(int)
    for child in children:
        kinds[child.get("content_kind") or _content_kind(
            child, _role_from_label(child.get("semantic_label") or "")
        )] += 1
    _, _, w, h = _bbox(node)
    ratio = round(w / h, 1) if h else 0.0
    return (
        node.get("semantic_role") or _role_from_label(node.get("semantic_label") or ""),
        node.get("_class"),
        tuple(sorted(kinds.items())),
        ratio,
    )


def _node_evidence(node: dict[str, Any], role: str, kind: str,
                   children: list[dict[str, Any]]) -> list[str]:
    evidence: list[str] = []
    if node.get("semantic_label"):
        evidence.append("semantic_label")
    if isinstance(node.get("text"), str) and node.get("text", "").strip():
        evidence.append("text_content")
    if children:
        evidence.append("child_structure")
        layout = _layout_kind(children)
        if layout:
            evidence.append(f"layout:{layout}")
    style = node.get("style")
    if node.get("fills") or (isinstance(style, dict) and style.get("fills")):
        evidence.append("visual_fill")
    if node.get("width") is not None and node.get("height") is not None:
        evidence.append("geometry")
    if kind == "decorative":
        evidence.append("decorative_class")
    if role in _INTERACTIVE_ROLES:
        evidence.append("interactive_role")
    return evidence


def _confidence(role: str, kind: str, evidence: list[str], node: dict[str, Any]) -> float:
    if kind == "text" and node.get("text"):
        return 0.98
    score = 0.45
    if "semantic_label" in evidence:
        score += 0.18
    if "child_structure" in evidence:
        score += 0.12
    if "geometry" in evidence:
        score += 0.08
    if "text_content" in evidence:
        score += 0.08
    if role in _INTERACTIVE_ROLES or kind == "decorative":
        score += 0.05
    return round(min(score, 0.95), 2)


def enrich_semantic_annotations(tree: dict[str, Any]) -> dict[str, Any]:
    """Add generic structural fields to an annotation tree, leaving the original labels
    intact.

    Tab container canonicalization (normalize_tab_item_roles) runs first: it normalizes
    the tab-semantic children of a tab container to the canonical role `tab_item`,
    changing semantic_role only and never semantic_label. It must run before the walk
    below computes the semantic_child_roles summary; otherwise a parent records the old
    child roles (navigation/other) and the downstream structure signature still counts no
    icon.
    """
    normalize_tab_item_roles(tree)

    def walk(node: dict[str, Any], path: str) -> None:
        children = [c for c in node.get("layers", []) or [] if isinstance(c, dict)]
        for index, child in enumerate(children):
            walk(child, f"{path}.{index}")

        # tab_item is a canonical role: keep it rather than re-derive and overwrite it
        role = node.get("semantic_role")
        if role != "tab_item":
            role = _role_from_label(node.get("semantic_label") or "")
        kind = _content_kind(node, role)
        evidence = _node_evidence(node, role, kind, children)
        node["annotation_node_id"] = path
        node["semantic_role"] = role or ("text" if kind == "text" else "other")
        node["content_kind"] = kind
        node["semantic_evidence"] = evidence
        node["semantic_confidence"] = _confidence(role, kind, evidence, node)
        if children:
            node["semantic_layout"] = _layout_kind(children)
            node["semantic_child_kinds"] = sorted({
                c.get("content_kind") or "other" for c in children
            })
            node["semantic_child_roles"] = sorted({
                c.get("semantic_role") or "other" for c in children
            })
        else:
            node.pop("semantic_layout", None)
            node.pop("semantic_child_kinds", None)
            node.pop("semantic_child_roles", None)

    walk(tree, "root")

    # Repeat-group annotation only for clearly isomorphic, non-overlapping containers
    # under the same parent. This is annotation metadata: it neither overwrites
    # semantic_label nor names a library component directly.
    def mark_repeats(parent: dict[str, Any]) -> None:
        children = [c for c in parent.get("layers", []) or [] if isinstance(c, dict)]
        groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for child in children:
            if child.get("content_kind") != "container":
                continue
            if child.get("semantic_role") in {"page", "navigation", "toolbar"}:
                continue
            w, h = float(child.get("width") or 0), float(child.get("height") or 0)
            if w < 32 or h < 24:
                continue
            groups[_signature(child)].append(child)
        for members in groups.values():
            if len(members) < 3:
                continue
            if any(_iou(a, b) > 0.25 for i, a in enumerate(members)
                   for b in members[i + 1:]):
                continue
            members.sort(key=lambda n: (float(n.get("y") or 0), float(n.get("x") or 0)))
            group_id = f"{parent.get('annotation_node_id', 'root')}:repeat"
            for index, member in enumerate(members):
                member["repeat_group_id"] = group_id
                member["repeat_index"] = index
                member["repeat_count"] = len(members)
                member["semantic_evidence"] = sorted(set(
                    member.get("semantic_evidence", []) + ["repeat_structure"]
                ))
                member["semantic_confidence"] = round(
                    min(float(member.get("semantic_confidence") or 0) + 0.05, 0.98), 2
                )
        for child in children:
            mark_repeats(child)

    mark_repeats(tree)
    return tree


__all__ = ["enrich_semantic_annotations", "normalize_tab_item_roles", "_is_tab_container"]
