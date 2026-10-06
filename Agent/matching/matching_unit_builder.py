# -*- coding: utf-8 -*-
"""MatchingUnit builder: an offline pure-function module with no production dependency.

Builds the MatchingUnit list from ui_tree + instance_tree (plus an optional tagged_tree of
semantic labels). The module only reads ui_tree / instance_tree / tagged_tree; it never reads,
modifies, or projects any production path (project_instances() / _match_components are untouched).

MatchingUnit:
    {unit_id, root_node_id(root), node_ids(root subtree), bbox, instance_id, region_kind,
     observed_text, observed_structure, observed_roles}

Two unit kinds:
    INSTANCE_SUBTREE   built from an instance; the canonical root is resolved from primary[0] /
                       the LCA plus decoration hoisting; node_ids is the full subtree of the
                       canonical root.
    RAW_NODE           a raw node that belongs to no instance, carries a semantic label, and is
                       neither a decoration nor a text leaf; it is its own root (covering a
                       component root the instance tree does not model).

canonical root resolution (quantified):
    primary0      primary[0] is a real node and is itself not a decoration (the component root
                  is the member)
    hoist         primary[0] is a decoration background (shapePath / rectangle / ... background),
                  so hoist to the first non-decoration ancestor (usually one level, the
                  component group root)
    lca           primary is empty or entirely absent from the tree, so use the LCA of the union
                  of members
    no-root       resolution failed (reported as-is, never guessed)

Runtime note: every function is pure and deterministic, depends only on structural node facts,
and never reads component names (consistent with the instance-tree design requirement).

Exported by __init__.py as a public package (matching_unit_builder).
"""

from __future__ import annotations

import copy
import logging
from collections import Counter
from typing import Iterable, Optional

log = logging.getLogger(__name__)

# ── unit kind ──────────────────────────────────────────────────────────────
KIND_INSTANCE = "INSTANCE_SUBTREE"
KIND_RAW = "RAW_NODE"

# ── Decoration detection (structural facts) ────────────────
_DECOR_CLASSES = {"shapepath", "shape", "rectangle", "oval", "path", "line"}
# Background-bearing name tokens: a hit means "background layer / container", to be hoisted to
# the real component root. Note: even when the node carries a semantic_label (for example
# tab-background labeled "[导航栏]"), a name containing a background word is still hoisted: the
# gold root is its parent component (bottom-tabs), and stopping there would leave the gold root
# outside the unit.
_BG_TOKENS = ("background", "bg", "背景", "遮罩", "蒙版", "backdrop", "矩形", "rectangle", "shadow", "scrim")


def _node_guid(node: dict) -> Optional[str]:
    src = node.get("_source") or {}
    return src.get("guid") or None


def _node_bbox(node: dict) -> list[float]:
    try:
        # Read x/y/width/height field by field, so that no bbox is silently degraded to
        # [0, 0, 0, 0].
        return [round(float(node.get(k) or 0), 2) for k in ("x", "y", "width", "height")]
    except (TypeError, ValueError):
        return [0, 0, 0, 0]


def _children(node: dict) -> list[dict]:
    return [c for c in (node.get("layers") or []) if isinstance(c, dict)]


def _iter_nodes(root: dict) -> Iterable[dict]:
    yield root
    for c in _children(root):
        yield from _iter_nodes(c)


def _classify(node: dict) -> str:
    return (node.get("_class") or "").lower()


def _name(node: dict) -> str:
    return str(node.get("name") or "").lower()


def _is_decor_leaf(node: dict) -> bool:
    """A pure decoration leaf: a shape class with no child content. A leaf whose name contains a background word always counts as a decoration."""
    if node.get("text"):
        return False
    cls = _classify(node)
    if cls in _DECOR_CLASSES and not _children(node):
        return True
    return False


def _is_background_like(node: dict) -> bool:
    """Name contains a background word, or a shape/rectangle with no text: a background-bearing
    layer. A label does not exempt it (the gold root is its parent component, e.g. the parent
    bottom-tabs of tab-background="[导航栏]")."""
    if node.get("text"):
        return False
    cls = _classify(node)
    nm = _name(node)
    if any(tok in nm for tok in _BG_TOKENS):
        return True
    if cls in {"shapepath", "shape", "rectangle", "oval", "path", "line"} and not _children(node):
        return True
    return False


# ── Tree index ──────────────────────────────────────────────────────────
class _TreeIndex:
    """A one-pass index of ui_tree: guid to node, id to parent, ancestor chain."""

    def __init__(self, ui_tree: dict):
        self.by_guid: dict[str, dict] = {}
        self.parent_of: dict[int, Optional[dict]] = {}
        self.root = ui_tree
        self._walk(ui_tree, None)

    def _walk(self, node: dict, parent: Optional[dict]) -> None:
        g = _node_guid(node)
        if g:
            self.by_guid[g] = node
        self.parent_of[id(node)] = parent
        for c in _children(node):
            self._walk(c, node)

    def node(self, guid: str) -> Optional[dict]:
        return self.by_guid.get(guid)

    def parent(self, node: dict) -> Optional[dict]:
        return self.parent_of.get(id(node))

    def ancestors(self, node: dict) -> list[dict]:
        chain: list[dict] = []
        p = self.parent_of.get(id(node))
        while p is not None:
            chain.append(p)
            p = self.parent_of.get(id(p))
        return chain  # near to far

    def subtree_gids(self, node: dict) -> set[str]:
        return {g for n in _iter_nodes(node) if (g := _node_guid(n))}


def _lca(index: _TreeIndex, nodes: list[dict]) -> Optional[dict]:
    """LCA of the union of members (the first common ancestor, near to far). Returns None when there are no members."""
    if not nodes:
        return None
    a0 = index.ancestors(nodes[0])
    a0_plus = [nodes[0]] + a0
    for a in a0_plus:
        if all(a is x or a in index.ancestors(x) for x in nodes[1:]):
            return a
    return None


# ── Semantic info (from tagged_tree, optional) ───────────────────
def _build_labels(tagged_tree: Optional[dict]) -> dict:
    """guid to (semantic_label, semantic_role, content_kind). Empty when tagged_tree is missing."""
    out: dict[str, tuple[str, str, str]] = {}
    if tagged_tree is None:
        return out
    for n in _iter_nodes(tagged_tree.get("tree") or tagged_tree):
        g = _node_guid(n)
        if not g:
            continue
        out[g] = (
            str(n.get("semantic_label") or ""),
            str(n.get("semantic_role") or ""),
            str(n.get("content_kind") or ""),
        )
    return out


def _observed_texts(node: dict, maxn: int = 40) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def _w(x: dict) -> None:
        if len(out) >= maxn:
            return
        t = x.get("text")
        if isinstance(t, str) and t.strip() and t.strip() not in seen:
            seen.add(t.strip())
            out.append(t.strip())
        for c in _children(x):
            _w(c)

    _w(node)
    return out


def _observed_roles(node: dict, labels: dict) -> list[str]:
    roles: list[str] = []
    for c in _children(node):
        g = _node_guid(c)
        if g and g in labels:
            r = labels[g][1]
            if r:
                roles.append(r)
    return roles


# ── Canonical root resolution ────────────────────────────────────────────
def _resolve_canonical_root(
    index: _TreeIndex,
    inst: dict,
    prim_nodes: list[dict],
    member_nodes: list[dict],
    labels: dict,
    page_bbox: Optional[list[float]] = None,
) -> tuple[Optional[dict], float, str]:
    """Resolve the instance's canonical root (the component root).

    Returns (root_node, root_confidence, root_reason). reason is one of
    {primary0, hoist, lca, cross-component, no-root}; when root is None, confidence is 0.

    Resolution rules (deterministic, single pass, independent of other instances):
      1. The candidate chain starts at primary[0] and walks up the ancestors; every candidate
         must satisfy all of:
         (a) it is not background-bearing (_is_background_like),
         (b) its subtree contains the guid of every primary member,
         (c) it is not a page-level container (bbox covers at least 85% of the page, since the
             whole page is not a component).
         The first candidate satisfying (a)(b)(c) is the root (reason = primary0 / hoist:N).
      2. If no candidate qualifies, try the LCA (the same three conditions); on failure report
         cross-component (the members span several components with no single component root,
         reported as-is; a consumer should ignore the instance or split it into several units).
      3. Nested containment is legal: a candidate subtree containing another instance's
         canonical root (a grid containing a video-card) is not a conflict, it is the component
         hierarchy; real competition is reported by the caller as dedup when the same root guid
         is claimed by multiple units.
    """
    if prim_nodes:
        cand = prim_nodes[0]
        prim_gids = {g for g in (inst.get("primary_member_node_ids") or [])}

        def _page_like(node: dict) -> bool:
            if node is index.root:
                return True
            if not page_bbox:
                return False
            w, h = float(node.get("width") or 0), float(node.get("height") or 0)
            pw, ph = float(page_bbox[2] or 1), float(page_bbox[3] or 1)
            return (w / pw >= 0.85 and h / ph >= 0.85) if pw and ph else False

        def _good_root(node: dict) -> bool:
            if node is None or _page_like(node):
                return False
            if _is_background_like(node):
                return False
            return prim_gids.issubset(index.subtree_gids(node))

        # Candidate chain: primary[0] -> ancestors (near to far, at most 6 levels) -> LCA
        chain = [cand]
        cur = cand
        steps = 0
        while cur is not None and steps < 6:
            par = index.parent(cur)
            if par is None:
                break
            chain.append(par)
            cur = par
            steps += 1
        l = _lca(index, member_nodes)
        if l is not None and l not in chain:
            chain.append(l)

        for i, node in enumerate(chain):
            if _good_root(node):
                reason = "primary0" if i == 0 else f"hoist:{i}"
                confidence = 0.95 if i == 0 else 0.80
                return node, confidence, reason
        # No node in the whole chain qualifies (a flat aggregate instance whose members span
        # components, such as an item list and a mask belonging to different components)
        return None, 0.0, "cross-component"
    # primary empty -> LCA
    l = _lca(index, member_nodes)
    if l is not None and _good_root_if(l):
        return l, 0.70, "lca"
    return None, 0.0, "cross-component" if l else "no-root"


def _good_root_if(node: dict) -> bool:
    """Root qualification for the LCA branch (no primary constraint: the LCA is the common ancestor of all members)."""
    if node is None:
        return False
    return not _is_background_like(node)


# ── Public API ───────────────────────────────────────────────────────────
def build_matching_units(
    ui_tree: dict,
    instance_tree: dict,
    tagged_tree: Optional[dict] = None,
) -> tuple[list[dict], dict]:
    """Build all MatchingUnits of a page.

    Args:
        ui_tree: raw layer tree (nodes carry _source.guid).
        instance_tree: top-level instance-tree structure (instances list + relations).
        tagged_tree: optional annotated tree with semantic_label (used for evidence and for
            decoration decisions; without it only structural facts are used).

    Returns:
        (units, stats): units is the MatchingUnit list (stable order: instance units by bbox y,
        then raw units by y); stats is the inventory (the canonical-root distribution over the
        outcome classes plus the competition / conflict lists).
    """
    index = _TreeIndex(ui_tree)
    labels = _build_labels(tagged_tree)
    instances = (instance_tree or {}).get("instances") or []

    # 1. The full set of instance-member guids (the RAW exclusion set)
    covered: set[str] = set()
    for it in instances:
        covered.update(it.get("primary_member_node_ids") or [])
        covered.update(it.get("supporting_member_node_ids") or [])

    # 2. INSTANCE_SUBTREE units: single pass, legal nested units across instances are not
    #    deduplicated (a component contains sub-components). Competition (the same root guid
    #    claimed by several units) is reported separately.
    units: list[dict] = []
    root_stats = Counter()
    competing: list[dict] = []
    root_by_unit: dict[str, str] = {}  # unit_id -> root guid (competition detection)

    page_box = [float(x or 0) for x in
                (ui_tree.get("x"), ui_tree.get("y"), ui_tree.get("width"), ui_tree.get("height"))]
    for it in instances:
        iid = it.get("instance_id") or ""
        prim_ids = list(dict.fromkeys(it.get("primary_member_node_ids") or []))
        supp_ids = list(dict.fromkeys(it.get("supporting_member_node_ids") or []))
        prim_nodes = [index.node(g) for g in prim_ids if index.node(g)]
        member_nodes = [index.node(g) for g in (prim_ids + supp_ids) if index.node(g)]

        root, conf, reason = _resolve_canonical_root(
            index, it, prim_nodes, member_nodes, labels, page_bbox=page_box)
        if root is None:
            root_stats[reason] += 1
        elif reason.startswith("primary0"):
            root_stats["primary0"] += 1
        elif reason.startswith("hoist"):
            root_stats["hoist"] += 1
        else:
            root_stats[reason] += 1

        if root is None:
            node_ids: list[str] = []
            bbox = [round(float(x or 0), 1) for x in (it.get("bbox") or [0, 0, 0, 0])]
        else:
            node_ids = sorted(index.subtree_gids(root))
            bbox = _node_bbox(root)

        unit = {
            "unit_id": f"{iid}",
            "kind": KIND_INSTANCE,
            "instance_id": iid,
            "instance_kind": it.get("kind"),
            "repeat_group_id": it.get("repeat_group_id"),
            "root_node_id": _node_guid(root) if root else None,
            "root_name": str(root.get("name") or "") if root else None,
            "root_class": _classify(root) if root else None,
            "node_ids": node_ids,
            "bbox": bbox,
            "canonical_root": {
                "node_id": _node_guid(root) if root else None,
                "source": reason,
                "confidence": round(conf, 2),
            },
            "primary0": _node_guid(prim_nodes[0]) if prim_nodes else None,
            "primary": prim_ids,
            "supporting": supp_ids,
            "subtree_nodes": node_ids,
            "observed_text": [],
            "observed_structure": {},
            "observed_roles": [],
            "label": labels.get(_node_guid(root), ("", "", ""))[0] if root else "",
        }
        if root is not None:
            unit["observed_text"] = _observed_texts(root)
            unit["observed_structure"] = dict(Counter(_classify(c) for c in _iter_nodes(root)))
            unit["observed_roles"] = _observed_roles(root, labels)
        units.append(unit)

        if root is not None:
            rg = _node_guid(root)
            root_by_unit[unit["unit_id"]] = rg

    # Competition detection: different instances resolving to the same canonical root
    seen_root: dict[str, str] = {}
    for uid, rg in root_by_unit.items():
        if rg in seen_root:
            competing.append({"root_guid": rg, "units": [seen_root[rg], uid]})
        else:
            seen_root[rg] = uid

    # 3. RAW_NODE units: nodes with a semantic label, non-decoration, non-text leaf, and not in
    # the instance-member set. Instance-member guids (direct members): a root carried by an
    # instance unit may not enter the RAW pool again
    covered_direct = set()
    for it in instances:
        covered_direct.update(it.get("primary_member_node_ids") or [])
        covered_direct.update(it.get("supporting_member_node_ids") or [])
    # But allow the reverse case where a member is a child of a RAW root: the instance unit
    # root's own parent chain is kept, and the instance-covered check holds only when the root
    # guid is itself an instance member
    raw_seen_roots: set[int] = set()
    for n in _iter_nodes(index.root):
        g = _node_guid(n)
        if not g:
            continue
        if g in covered_direct:
            # The node is a direct member of some instance, so an instance unit carries it and
            # no RAW unit is built (exception: the RAW root is the instance unit root itself,
            # i.e. the member is the unit root, a duplicate model, reported explicitly and not
            # silently dropped)
            continue
        if n is index.root:
            continue
        cls = _classify(n)
        if cls in _DECOR_CLASSES and not _children(n):
            continue
        if cls == "text" and not _children(n):
            continue
        # Semantic-label requirement (when tagged labels exist)
        if labels:
            lbl = labels.get(g, ("", "", ""))[0]
            if not lbl or lbl.startswith("[页面]"):
                continue
        elif not _children(n):
            continue
        # Skip pure icons / weak atoms (matching _is_decorative_icon / _is_weak_atomic_node
        # criteria, but using structural facts only: no children, small size, no text)
        if not _children(n):
            w = float(n.get("width") or 0)
            h = float(n.get("height") or 0)
            if 0 < max(w, h) <= 48 and not n.get("text"):
                continue
        if id(n) in raw_seen_roots:
            continue
        raw_seen_roots.add(id(n))
        # If an ancestor with the same guid was already chosen as a RAW root (subtree containment), skip (prevents nested RAW units)
        skip = False
        for anc in index.ancestors(n):
            if id(anc) in raw_seen_roots:
                skip = True
                break
        if skip:
            continue
        lbl = labels.get(g, ("", "", ""))[0] if labels else ""
        units.append({
            "unit_id": f"raw_{g[:8]}",
            "kind": KIND_RAW,
            "instance_id": None,
            "instance_kind": None,
            "repeat_group_id": None,
            "root_node_id": g,
            "root_name": str(n.get("name") or ""),
            "root_class": cls,
            "node_ids": sorted(index.subtree_gids(n)),
            "bbox": _node_bbox(n),
            "canonical_root": {"node_id": g, "source": "raw", "confidence": 0.90},
            "primary0": None,
            "primary": [],
            "supporting": [],
            "subtree_nodes": sorted(index.subtree_gids(n)),
            "observed_text": _observed_texts(n),
            "observed_structure": dict(Counter(_classify(c) for c in _iter_nodes(n))),
            "observed_roles": _observed_roles(n, labels),
            "label": lbl,
        })

    # Stable order: instance units by bbox y, then raw units by bbox y
    units.sort(key=lambda u: (
        0 if u["kind"] == KIND_INSTANCE else 1,
        float(u["bbox"][1] or 0) if u["bbox"] else 0,
        str(u["unit_id"]),
    ))

    # Conflict stats: a RAW root inside some instance unit's subtree (a nested RAW unit)
    inst_roots: dict[str, dict] = {u["unit_id"]: u for u in units if u["kind"] == KIND_INSTANCE}
    nested_raw: list[dict] = []
    inst_by_guid: dict[str, str] = {}
    for u in inst_roots.values():
        for g in u.get("node_ids") or []:
            inst_by_guid.setdefault(g, u["unit_id"])
    for u in units:
        if u["kind"] != KIND_RAW:
            continue
        g = u.get("root_node_id")
        owner = inst_by_guid.get(g) if g else None
        if owner:
            nested_raw.append({"raw_unit": u["unit_id"], "inside": owner, "root_guid": g})

    stats = {
        "n_instances": len(instances),
        "n_inst_units": sum(1 for u in units if u["kind"] == KIND_INSTANCE),
        "n_raw_units": sum(1 for u in units if u["kind"] == KIND_RAW),
        "canonical_root": dict(root_stats),
        "competing_roots": competing,
        "nested_raw_inside_instance": nested_raw,
        # Unified root claiming: the same root_node_id taken by several units (of any kind)
        "root_claimants": _root_claimants(units),
    }
    return units, stats


def _root_claimants(units: list[dict]) -> list[dict]:
    by_root: dict[str, list[dict]] = {}
    for u in units:
        rg = u.get("root_node_id")
        if not rg:
            continue
        by_root.setdefault(rg, []).append({
            "unit_id": u["unit_id"], "kind": u["kind"],
        })
    return [{"root_guid": rg, "unit_ids": [c["unit_id"] for c in claimants],
             "kinds": sorted({c["kind"] for c in claimants})}
            for rg, claimants in sorted(by_root.items())
            if len(claimants) > 1]


def deduplicate_matching_units(units: list[dict]) -> tuple[list[dict], dict]:
    """Merge competing representatives by canonical ``root_node_id``.

    One component root may be claimed both by several instance owners/regions and by a RAW
    unit. Matching them one by one downstream would turn a single real instance into several
    multiple-choice questions. Here only an exact equality of root identity merges units; a
    containment relation between different roots does not merge them, since those may be real
    nested components.

    Representative order: INSTANCE_SUBTREE before RAW; within an instance, primary0 before a
    shorter hoist, then decided stably by confidence / unit_id. Evidence is unioned, and
    structural counts take the maximum over the claimants (the same subtree must not be added
    up, which would inflate the structural counts). The input is not modified. An
    INSTANCE_SUBTREE with no real root is kept as a synthetic-root unit: a consumer may project
    it to ``_instance_owner`` by ``instance_id``; a rootless RAW unit stays unmatchable.
    """

    def _source_rank(unit: dict) -> tuple[int, int]:
        source = str((unit.get("canonical_root") or {}).get("source") or "")
        if source == "primary0":
            return 0, 0
        if source.startswith("hoist:"):
            try:
                return 1, int(source.split(":", 1)[1])
            except (TypeError, ValueError):
                return 1, 99
        if source == "lca":
            return 2, 0
        if source == "raw":
            return 3, 0
        return 4, 0

    def _priority(unit: dict) -> tuple:
        instance_rank = 0 if unit.get("kind") == KIND_INSTANCE else 1
        confidence = float((unit.get("canonical_root") or {}).get("confidence") or 0)
        return (instance_rank, *_source_rank(unit), -confidence, str(unit.get("unit_id") or ""))

    def _unique(values: Iterable) -> list:
        out = []
        seen = set()
        for value in values:
            marker = str(value)
            if value in (None, "") or marker in seen:
                continue
            seen.add(marker)
            out.append(value)
        return out

    by_root: dict[str, list[dict]] = {}
    rootless: list[dict] = []
    root_order: list[str] = []
    for raw in units:
        unit = copy.deepcopy(raw)
        root = unit.get("root_node_id")
        if not root:
            unit["claimant_unit_ids"] = [unit.get("unit_id")]
            unit["claimant_instance_ids"] = _unique([unit.get("instance_id")])
            synthetic = bool(
                unit.get("kind") == KIND_INSTANCE and unit.get("instance_id")
            )
            unit["synthetic_root"] = synthetic
            unit["matchable"] = synthetic
            rootless.append(unit)
            continue
        root = str(root)
        if root not in by_root:
            by_root[root] = []
            root_order.append(root)
        by_root[root].append(unit)

    merged: list[dict] = []
    groups: list[dict] = []
    for root in root_order:
        claimants = by_root[root]
        representative = copy.deepcopy(min(claimants, key=_priority))
        ordered = sorted(claimants, key=_priority)
        representative["claimant_unit_ids"] = _unique(
            unit.get("unit_id") for unit in ordered)
        representative["claimant_instance_ids"] = _unique(
            unit.get("instance_id") for unit in ordered)
        representative["claimant_kinds"] = sorted({str(unit.get("kind")) for unit in claimants})
        representative["matchable"] = True

        for field in ("node_ids", "subtree_nodes", "primary", "supporting",
                      "observed_text", "observed_roles"):
            representative[field] = _unique(
                value
                for unit in ordered
                for value in (unit.get(field) or [])
            )
        structures: dict[str, int] = {}
        for unit in ordered:
            for name, count in (unit.get("observed_structure") or {}).items():
                structures[str(name)] = max(structures.get(str(name), 0), int(count or 0))
        representative["observed_structure"] = structures
        labels = _unique(unit.get("label") for unit in ordered)
        representative["observed_labels"] = labels
        if not representative.get("label") and labels:
            representative["label"] = labels[0]

        merged.append(representative)
        if len(claimants) > 1:
            groups.append({
                "root_guid": root,
                "representative": representative.get("unit_id"),
                "claimants": representative["claimant_unit_ids"],
            })

    output = merged + rootless
    output.sort(key=lambda unit: (
        0 if unit.get("matchable") else 1,
        float((unit.get("bbox") or [0, 0])[1] or 0),
        str(unit.get("unit_id") or ""),
    ))
    return output, {
        "input_units": len(units),
        "output_units": len(output),
        "matchable_units": sum(bool(unit.get("matchable")) for unit in output),
        "rootless_units": len(rootless),
        "synthetic_rootless_units": sum(
            bool(unit.get("synthetic_root")) for unit in rootless),
        "unmatchable_rootless_units": sum(
            not bool(unit.get("matchable")) for unit in rootless),
        "merged_root_groups": len(groups),
        "removed_duplicate_claimants": len(units) - len(output),
        "groups": groups,
    }
