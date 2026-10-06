"""Local context: mechanical structured extraction, with no second LLM.

Contract:
  CURRENT NODE          describes only the current node, never copies its subtree
  PARENT                only the direct parent, never recursed into a page summary
  SIBLINGS              only siblings with a clear structural or interaction
                        relation to the current node (same parent, within a band)
  LOCAL ROLE            rule-derived semantic role (segmented_control/tabbar/navigation/...)
  LOCAL SELECTION PATTERN  sibling exclusion / paging / list-expansion patterns

Design constraints:
  - Local context feeds the prompt/input layer and never bypasses the
    identity-evidence gate: it only gives the LLM better local context, and the
    decision chain stays local context -> LLM -> identity-evidence gate -> family rescue.
  - Extraction is pure tree rules and the LLM supplies the interpretation; no
    deterministic evidence is written here.
  - Role inference stays conservative: it reads only the parent container's own
    fields, so summary wording on the page never triggers a local role.

Usage: build_context_block(tagged, node) -> str (or "" when the node is absent).
"""
from __future__ import annotations


def _collect_texts_raw(node: dict, max_chars: int = 200) -> str:
    """Collect the node's subtree text (mechanical, read-only)."""
    out: list[str] = []

    def walk(n: dict) -> None:
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                t = c.get("text")
                if isinstance(t, str) and t.strip():
                    out.append(t.strip())
                walk(c)

    walk(node)
    s = " ".join(out)
    return s[:max_chars]


def _find_node(tree: dict, name: str) -> dict | None:
    if (tree.get("name") or "") == name:
        return tree
    for c in tree.get("layers", []) or []:
        if isinstance(c, dict):
            r = _find_node(c, name)
            if r is not None:
                return r
    return None


def _find_parent_by_id(tree: dict, target: dict) -> dict | None:
    """Find the direct parent by object identity (`is`). Repeated instances that
    share a name must attach to their own real parent; a name-based lookup would
    point every one of them at the first same-named instance."""
    for c in tree.get("layers", []) or []:
        if isinstance(c, dict):
            if c is target:
                return tree
            r = _find_parent_by_id(c, target)
            if r is not None:
                return r
    return None


def _sibling_list(parent: dict, cur: dict) -> list[dict]:
    """Siblings: the direct parent's children other than the node itself."""
    sibs = []
    for c in parent.get("layers", []) or []:
        if isinstance(c, dict) and c is not cur:
            if _has_struct_rel(cur, c):
                sibs.append(c)
    return sibs


def _has_struct_rel(cur: dict, sib: dict) -> bool:
    """Sibling filter: vertical center distance within a height band (mechanical;
    semantic content is not read)."""
    cy, ch = float(cur.get("y") or 0), float(cur.get("height") or 0)
    sy, sh = float(sib.get("y") or 0), float(sib.get("height") or 0)
    if ch <= 0 or sh <= 0:
        return False
    ygap = abs((cy + ch / 2) - (sy + sh / 2))
    return ygap <= max(ch, sh) * 0.75


def _infer_role(node: dict, parent: dict | None, siblings: list[dict]) -> str:
    """Rule-based LOCAL ROLE inference. It reads only the parent container's own
    fields, so page-summary wording never triggers a role."""
    plabel = (parent.get("semantic_label") or "") if parent else ""
    pname = (parent.get("name") or "") if parent else ""
    prole = (parent.get("semantic_role") or "") if parent else ""
    playout = (parent.get("semantic_layout") or "") if parent else ""
    if "分段" in plabel:
        return "segmented_control"
    if "tab" in pname.lower() or prole == "tabbar" or plabel.startswith("[Tab"):
        return "tabbar"
    if prole == "navigation" or "nav" in pname.lower() or "navigation" in pname.lower():
        return "navigation"
    if "dialog" in pname.lower() or plabel.startswith("[弹窗"):
        return "dialog"
    if prole == "grid" or plabel.startswith("[网格"):
        return "grid"
    if "carousel" in pname.lower() or plabel.startswith("[轮播"):
        return "carousel"
    if playout == "horizontal" and len(siblings) >= 1:
        return "horizontal_group"
    if prole and prole != "page":
        return prole
    return "unknown"


def _infer_selection(node: dict, parent: dict | None, siblings: list[dict], role: str) -> str:
    """Rule-based LOCAL SELECTION PATTERN inference; the emitted text is mechanical."""
    playout = (parent.get("semantic_layout") or "") if parent else ""
    nrole = (node.get("semantic_role") or "")
    if role == "segmented_control":
        return ("同父横向排列 {0} 个互斥可选分类项（分段控件形态，选中态由背景/文字色区分），"
                "当前节点为其中之一").format(len(siblings) + 1)
    if playout == "horizontal" and len(siblings) >= 1 and nrole in ("button", "other"):
        return ("同父横向排列 {0} 个兄弟项，观察为互斥选择/切换型（选中态由背景/文字色区分）"
                .format(len(siblings) + 1))
    if playout == "grid":
        return "同父网格排列的兄弟项（网格位置/行列决定身份语义）"
    if playout == "vertical" and len(siblings) >= 1:
        return "同父纵向堆叠的兄弟列表项（列表内条目，身份由条目内容决定）"
    return ""


def build_context_fields(tagged: dict, node: dict) -> dict | None:
    """Mechanically build the audit field dict (parent/siblings/role/selection/current);
    returns None when the node has no parent in the tree.

    Parent and sibling lookup go by object identity (`is`), because the node list
    and the tagged tree hold the same objects, so repeated instances that share a
    name each attach to their own real parent."""
    root = tagged.get("tree") or tagged.get("root") or tagged
    name = node.get("name") or ""
    if not name:
        return None
    parent = _find_parent_by_id(root, node)
    siblings = _sibling_list(parent, node) if parent else []
    role = _infer_role(node, parent, siblings)
    sel = _infer_selection(node, parent, siblings, role)

    nlabel = (node.get("semantic_label") or "").strip()
    nrole = (node.get("semantic_role") or "").strip()
    nlayout = (node.get("semantic_layout") or "").strip()
    ntexts = _collect_texts_raw(node)

    cur_parts = ["CURRENT NODE", "  name: %s" % name]
    if nlabel:
        cur_parts.append("  语义: %s" % nlabel)
    if nrole:
        cur_parts.append("  role: %s" % nrole)
    if nlayout:
        cur_parts.append("  layout: %s" % nlayout)
    if ntexts:
        cur_parts.append("  文本: %s" % ntexts)

    if parent is not None:
        pparts = ["PARENT", "  name: %s" % (parent.get("name") or "")]
        plabel = (parent.get("semantic_label") or "").strip()
        prole = (parent.get("semantic_role") or "").strip()
        playout = (parent.get("semantic_layout") or "").strip()
        if plabel:
            pparts.append("  语义: %s" % plabel)
        if prole:
            pparts.append("  role: %s" % prole)
        if playout:
            pparts.append("  layout: %s" % playout)
        parent_block = "\n".join(pparts)
    else:
        parent_block = "PARENT\n  (无直接父容器)"

    if siblings:
        sib_lines = ["SIBLINGS"]
        for s in siblings:
            sl = (s.get("semantic_label") or "").strip()
            sr = (s.get("semantic_role") or "").strip()
            parts = ["  - %s" % (s.get("name") or "")]
            if sl:
                parts.append("语义=%s" % sl)
            if sr and sr != "other":
                parts.append("role=%s" % sr)
            sib_lines.append(" ".join(parts))
        siblings_block = "\n".join(sib_lines)
    else:
        siblings_block = "SIBLINGS\n  (无结构相关兄弟)"

    role_block = "LOCAL ROLE\n  %s" % (
        role if role != "unknown" else "(无法规则推导，见 PARENT/SIBLINGS 原始字段)")

    sel_block = "LOCAL SELECTION PATTERN\n  %s" % (
        sel if sel else "(无互斥/分页/列表选择模式)")

    return {
        "current": "\n".join(cur_parts),
        "parent": parent_block,
        "siblings": siblings_block,
        "role": role_block,
        "selection": sel_block,
        "_meta": {
            "parent_name": (parent.get("name") or "") if parent else None,
            "sibling_names": [s.get("name") for s in siblings if s.get("name")],
            "role": role,
            "selection_pattern": sel,
        },
    }


def render_context_block(fields: dict, *, label: str = "【本地上下文】") -> str:
    """Serialize the fixed field order. Production always emits all four fields;
    partial variants live only in experiment scripts."""
    order = ("parent", "siblings", "role", "selection")
    lines = [label, fields["current"]]
    for k in order:
        lines.append("")
        lines.append(fields[k])
    return "\n".join(lines) + "\n"


def build_context_block(tagged: dict, node: dict) -> str:
    """Production entry point: the context block ready to inject into the prompt,
    or "" when extraction is impossible."""
    fields = build_context_fields(tagged, node)
    if fields is None:
        return ""
    return render_context_block(fields)


# ── local-context audit helpers (not in the prompt) ───────────

def derive_audit_evidence(ea: dict, max_rows: int = 8) -> list[dict]:
    """Summarize the strong/medium evidence words per candidate from the
    already-computed `_doc_candidate_scores`, the same source as the evidence audit.
    Output is bounded so a decision record cannot grow without limit."""
    rows = []
    for cname, info in (ea or {}).items():
        ev = info.get("evidence") or {}
        strong = [t for t in (ev.get("strong") or []) if len(t) >= 2][:4]
        medium = [t for t in (ev.get("medium") or []) if len(t) >= 2][:4]
        if strong or medium:
            rows.append({"candidate": cname, "strong": strong, "medium": medium})
        if len(rows) >= max_rows:
            break
    return rows


def derive_contradictions(node: dict, cand_names: list[str], doc_texts: dict,
                          max_rows: int = 5) -> list[dict]:
    """Loose shape contradictions, mechanical: list/conversation components against a
    single label, dialog components against a narrow node, grid/masonry components
    against a non-grid layout. For audit only; never injected into the prompt."""
    out = []
    role = (node.get("semantic_role") or "").lower()
    layout = (node.get("semantic_layout") or "").lower()
    label = (node.get("semantic_label") or "").strip()
    if label.startswith("`") and label.endswith("`"):
        label = label[1:-1].strip()
    w = float(node.get("width") or 0)
    is_single_label = label.startswith("[标签]")
    for name in cand_names:
        doc = doc_texts.get(name) or ""
        reasons = []
        if ("列表项" in doc or "会话" in doc or "列表" in doc) and is_single_label:
            reasons.append("组件定位列表/会话类；节点是单个标签无列表结构")
        if ("对话框" in doc or "弹窗" in doc) and w < 375 * 0.5:
            reasons.append("组件为对话框类；节点仅占页宽 %.0f%%" % (w / 375 * 100))
        if ("网格" in doc or "瀑布流" in doc) and layout != "grid" and not is_single_label:
            reasons.append("组件网格/瀑布流类；节点非网格布局")
        if reasons:
            out.append({"candidate": name, "contradictions": reasons})
            if len(out) >= max_rows:
                break
    return out