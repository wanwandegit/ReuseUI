"""Tree abstraction: turn a visual-granularity tree into a code-abstraction tree.

Walks tagged_tree bottom-up and asks the LLM to decide code_block_type
(block / none) and code_block_name for each node.
Intermediate nodes marked none are flattened in a later stage (code_tree.py),
where children are hoisted to the nearest code-block ancestor.

Process:
1. _process: recursive traversal, children before the current node (bottom-up)
2. pruning: nodes that are too small and carry no semantic label are marked none
   directly, skipping the LLM call
3. _analyze: builds a prompt, calls the LLM, with dedup caching (identical
   name+class+label+children is called only once)
4. _extract_json: tolerant JSON extraction from the LLM output (three fallbacks:
   direct parse, code-block extraction, single-brace matching)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sys
from typing import Any, Optional

from Agent.generation.abstraction_prompts import ABSTRACTION_PROMPT, ABSTRACTION_SYSTEM
from Agent.claude_cli.client import ClaudeCLI

log = logging.getLogger(__name__)

# Valid code_block_type values; any other LLM value degrades to none
_VALID_TYPES = {"block", "none"}


def _extract_json(text: str) -> Optional[dict]:
    """Tolerant JSON extraction from an LLM response.

    Three fallbacks:
    1. parse the whole text directly (the LLM sometimes emits JSON directly)
    2. extract a ```json ... ``` code block (the LLM wraps it in a fence)
    3. match balanced brace pairs (final fallback, supports nested structure)
    """
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except Exception:
            pass
    for obj in _find_balanced_braces(text):
        try:
            return json.loads(obj)
        except Exception:
            continue
    return None


def _find_balanced_braces(text: str):
    """Extract balanced brace pairs from text, supporting nesting"""
    i = 0
    while i < len(text):
        if text[i] == '{':
            depth = 0
            start = i
            while i < len(text):
                if text[i] == '{':
                    depth += 1
                elif text[i] == '}':
                    depth -= 1
                    if depth == 0:
                        yield text[start:i + 1]
                        break
                i += 1
        i += 1


def _cache_key(node: dict, child_labels: list[str]) -> str:
    """Build the cache key: one LLM call per identical name + class + semantic_label + children"""
    raw = f"{node.get('name')}|{node.get('_class')}|{node.get('semantic_label')}|{','.join(child_labels)}"
    return hashlib.sha1(raw.encode()).hexdigest()


# System UI semantic keywords (used only when the matching stage explicitly
# labeled the node as a system bar)
# Only full system-UI names match; words like "时间"/"状态"/"网络" that may appear
# in normal content are excluded
_SYSTEM_UI_KEYWORDS = frozenset({
    "状态栏", "系统状态栏", "系统栏",
    "导航栏", "底部导航栏", "系统导航栏", "系统导航",
    "status bar", "status_bar", "navigation bar", "bottom nav",
    "手势导航", "系统指示器",
})


def _is_system_ui(node: dict) -> bool:
    """Decide whether a node is phone system UI (status bar / navigation bar).

    Returns True only when the matching stage explicitly labeled a system-UI
    semantic tag, never relying on position heuristics (device models and status
    bar crops differ, so position rules misfire easily).

    Exception: a node labeled with a navigation-bar keyword whose subtree holds
    app business icons (user/bell/film/heart/search/home etc.) is treated as an
    app tab bar rather than the system navigation bar and is not pruned. A real
    system navigation bar or status bar only carries system indicators such as
    time, battery, signal, or the gesture handle, never business icons.
    """
    label = (node.get("semantic_label") or "").lower()
    name = (node.get("name") or "").lower()
    for kw in _SYSTEM_UI_KEYWORDS:
        if kw.lower() in label or kw.lower() in name:
            # A navigation-bar keyword with app business icons is an app tab bar, not pruned
            if "导航" in kw or "nav" in kw.lower():
                if _has_app_tab_icon(node):
                    return False
            return True
    return False


# Typical app tab-bar business icon names (distinct from system time/battery/signal)
# Note: "home"/"house" are deliberately excluded because the system gesture bar
# "Home Indicator" contains "home" and would be caught by mistake.
_APP_TAB_ICON_KEYWORDS = frozenset({
    "user", "users", "profile", "avatar", "account", "我的",
    "bell", "notification", "铃铛", "通知",
    "film", "movie", "video", "play", "主页", "首页",
    "heart", "favorite", "star", "收藏", "喜欢",
    "search", "搜索", "cart", "购物车", "settings", "设置",
    "message", "chat", "消息",
})


def _has_app_tab_icon(node: dict) -> bool:
    """Decide whether a node's subtree contains an app business icon name (tells
    an app tab bar apart from the system navigation bar).

    Collects node's name and its children's names recursively; a hit on any
    business icon name counts as an app tab bar.
    """
    stack = [node]
    while stack:
            cur = stack.pop()
            if not isinstance(cur, dict):
                continue
            n = (cur.get("name") or "").lower()
            for kw in _APP_TAB_ICON_KEYWORDS:
                if kw.lower() in n:
                    return True
            for c in cur.get("layers", []):
                if isinstance(c, dict):
                    stack.append(c)
    return False


class TreeAbstracter:
    """Annotate tagged_tree bottom-up with code_block_type / code_block_name.

    Usage:
        abstracter = TreeAbstracter(generator, max_concurrent=5)
        abstracted_tree = await abstracter.run(tagged_tree)
    """

    def __init__(self, generator: ClaudeCLI, max_concurrent: int = 5):
        self._gen = generator
        self._sem = asyncio.Semaphore(max_concurrent)   # concurrency cap to avoid overloading the LLM API
        self._cache: dict[str, dict] = {}                # _cache_key -> LLM result
        self._generation_unit_mode = False

    async def run(self, tagged_tree: dict) -> dict:
        """Annotate tagged_tree and return a deep-copied new tree (the input is not modified)"""
        import copy
        tree = copy.deepcopy(tagged_tree)
        self._generation_unit_mode = bool(tree.get("_generation_units_projected"))
        await self._process(tree)
        # In generation-unit mode only a canonical unit may be a block; an ordinary
        # node, even with visual properties, is only visual evidence for its unit or
        # page and must not be re-promoted to a generation task by the second pass.
        if not self._generation_unit_mode:
            self._promote_orphan_visual_nodes(tree)
        self._merge_nested_same_name(tree)
        self._dedupe_sibling_same_name(tree)
        self._collapse_passthrough_blocks(tree)
        self._merge_overlay_fills(tree)
        return tree

    @staticmethod
    def _demote_whole_subtree(node: dict) -> None:
        """Explicitly mark a knowledge-graph node's whole subtree none (matching
        how generation's _collect_children absorbs them).

        Subtree nodes keep name/label etc. (referenced by slot_assignment / prompt
        when the parent component renders their content), but are no longer blocks
        of their own: they are not independent components.
        """
        stack = [node]
        while stack:
            cur = stack.pop()
            for c in cur.get("layers", []) or []:
                if not isinstance(c, dict):
                    continue
                c["code_block_type"] = "none"
                c["code_block_name"] = None
                c["is_code_block"] = False
                stack.append(c)

    @staticmethod
    def _prepare_generation_unit(node: dict) -> list[dict]:
        """Demote ordinary nodes inside a unit and return the directly nested
        generation units.

        A nested unit is an independent generation boundary and must not be
        absorbed by the outer unit; descending stops at a nested unit, whose own
        ``_process`` handles its inner boundary. The remaining nodes keep their
        full visual facts but are all marked none, so they only feed the parent
        unit's visual_props.
        """
        nested_units: list[dict] = []

        def walk(current: dict) -> None:
            for child in current.get("layers", []) or []:
                if not isinstance(child, dict):
                    continue
                if child.get("_generation_unit"):
                    nested_units.append(child)
                    continue
                child["code_block_type"] = "none"
                child["code_block_name"] = None
                child["is_code_block"] = False
                walk(child)

        walk(node)
        return nested_units

    @staticmethod
    def _merge_overlay_fills(tree: dict) -> None:
        """Merge the fills of a full-size overlay layer into its parent.

        Design files often contain a Background/Mask layer the size of the whole
        page (e.g. the dark-theme #051618 covering everything). Once that layer is
        marked code_block_type=none its fills are lost, and generation then uses
        the parent's default background (#FFFFFF) as the page background.

        This walks the tree: for each node marked none that matches its parent's
        size, it merges the node's fills into the parent's fills list (overlay
        first, background last) and clears the none node's fills to avoid
        duplication.
        """
        def _pixel_equal(a: float | None, b: float | None) -> bool:
            return a is not None and b is not None and abs(a - b) < 1

        def walk(node: dict) -> None:
            pw = node.get("width")
            ph = node.get("height")
            for child in node.get("layers", []):
                if not isinstance(child, dict):
                    continue
                walk(child)
                if child.get("code_block_type") != "none":
                    continue
                cw = child.get("width")
                ch = child.get("height")
                if not (_pixel_equal(cw, pw) and _pixel_equal(ch, ph)):
                    continue
                child_fills = child.get("fills", [])
                if not child_fills:
                    continue
                parent_fills = node.get("fills", [])
                if not isinstance(parent_fills, list):
                    parent_fills = []
                # Merge the overlay fills into the parent (overlay first, base color last)
                merged = list(child_fills) + parent_fills
                node["fills"] = merged
                # Clear the child fills so _collect_visual_props does not extract them twice
                child["fills"] = []
                log.info("覆盖层合并: %s 的 fills 已合并到父 %s（%s）",
                         child.get("name", "?"), node.get("name", "?"),
                         [f.get("backgroundColor", f.get("linearGradient", "?")) for f in child_fills])

        walk(tree)

    def _merge_nested_same_name(self, tree: dict) -> None:
        """Merge same-named nested code_block nodes so code_block_name is globally
        unique.

        Root cause: every node is named by an independent LLM call that cannot see
        the parent's name, so several nested levels of one UI unit all become
        same-named blocks (e.g. SearchBox inside SearchBox inside SearchBox). Under
        generation's child-first _collect_component_files, only the deepest
        same-named file survives (usually the one with empty fills), the middle
        layer that had the fills is dropped, and gradients/backgrounds are lost or
        distinct semantic nodes reference each other incorrectly.

        Merge strategy: when a child is a block with the same name as its parent,
        the child is demoted to none and absorbed by the parent. Keeping the layer
        that has fills wins: if the child has fills and the parent does not, the
        parent is demoted and the child keeps block status (the fills are hoisted
        to the effective layer). No numeric suffixes are used (they break filename
        recognition during the claude CLI compile fix).
        """
        def walk(node: dict) -> None:
            layers = node.get("layers", []) or []
            for child in layers:
                if not isinstance(child, dict):
                    continue
                walk(child)
                # Child is a block with the parent's name -> merge (child demoted to none)
                if (child.get("code_block_type") == "block"
                        and child.get("code_block_name") == node.get("code_block_name")
                        and node.get("code_block_type") == "block"
                        and not child.get("_generation_unit")
                        and not node.get("_generation_unit")):
                    child_fills = child.get("fills", []) or []
                    parent_fills = node.get("fills", []) or []
                    child_has_fills = bool(child_fills)
                    parent_has_fills = bool(parent_fills)
                    if child_has_fills and not parent_has_fills:
                        # Child has fills, parent does not -> demote the parent, keep the child as block
                        node["code_block_type"] = "none"
                        node["code_block_name"] = None
                        log.info("同名合并: 父 %s 降级 none（子 %s 含 fills 保留）",
                                 child.get("code_block_name"), child.get("code_block_name"))
                    else:
                        # Parent has fills or neither does -> demote the child (parent absorbs it)
                        child["code_block_type"] = "none"
                        child["code_block_name"] = None
                        log.info("同名合并: 子 %s 降级 none（父 %s 消化）",
                                 child.get("code_block_name") or node.get("code_block_name"),
                                 node.get("code_block_name"))

        walk(tree)

    def _dedupe_sibling_same_name(self, tree: dict) -> None:
        """Deduplicate non-nested same-named blocks (siblings or nodes in different
        branches): keep the first, demote the rest to none.

        Handles what _merge_nested_same_name misses: distinct semantic nodes that
        the LLM named identically but that are not in a parent/child relation (e.g.
        the top SearchBox and an in-card avatar group both called SearchBox). The
        first occurrence is kept (usually the outer, more prominent one) and later
        same-named blocks are demoted to none and absorbed by their respective
        parents, so that under generation's child-first _collect_component_files
        not just one file survives, leaving the others referencing the wrong file
        and rendering duplicate components. No numeric suffixes are used (the
        claude CLI cannot resolve numbered filenames during the compile fix).
        """
        seen: set[str] = set()

        def walk(node: dict) -> None:
            name = node.get("code_block_name")
            if name and node.get("code_block_type") == "block":
                # Every canonical unit is a separate instance and same-named
                # duplicates must all be kept: the file-collection layer later
                # resolves same-named component files with stable numeric suffixes.
                if node.get("_generation_unit"):
                    pass
                elif name in seen:
                    node["code_block_type"] = "none"
                    node["code_block_name"] = None
                    log.info("跨分支重名降级: %s → none（已存在同名 block）", name)
                else:
                    seen.add(name)
            for child in node.get("layers", []) or []:
                if isinstance(child, dict):
                    walk(child)

        walk(tree)

    # Fields (geometry/metadata) ignored during passthrough-block merging, treated as "no own visual"
    _PASSTHROUGH_META_KEYS = {
        "name", "_class", "x", "y", "width", "height",
        "code_block_type", "code_block_name", "is_code_block",
        "semantic_label", "layers", "_generation_unit",
        "generation_unit_id", "generation_unit_kind", "matching_unit_id",
        "canonical_root_guid", "_generation_units_projected",
        "generation_unit_count",
    }

    def _collapse_passthrough_blocks(self, tree: dict) -> None:
        """Merge "pure passthrough" blocks: a block with no visual of its own,
        exactly one child block, and a frame identical to its parent demotes the
        parent to none.

        Root cause: at the tree-abstraction stage each node is named by an
        independent LLM call, so several nested levels of one UI unit all become
        blocks (e.g. TitleTextGroup -> TitleTextBlock -> PathBreadcrumb ->
        WelcomeHeader, four levels each wrapping one 100% child). These pure
        wrappers inflate the number of LLM generation calls and leave single-child
        passthrough chains like ActivityItem -> RideOptionCard -> TaxiIconText.

        Merge conditions (all must hold to demote the parent):
          1. the parent is a block with exactly 1 effective child block (computed
             through none nodes);
          2. the parent has no visual of its own (no fills/text/border and other
             non-geometry fields);
          3. the child block's frame equals the parent's exactly (x/y/width/height
             all equal), so the child fills the parent completely and hoisting
             keeps coordinates and rendering unchanged.

        Traverses bottom-up (post-order): children are handled first, so
        passthrough chains collapse level by level. Frames that do not match (the
        child covers only part of the parent) are left alone to avoid coordinate
        drift.

        Special case: when the parent has a kg_component and the child does not,
        the parent's kg_component and kg_lib are inherited by the child so library
        component references are not lost.
        """
        def effective_block_children(node: dict) -> list[dict]:
            """Collect the effective child blocks, looking through none nodes"""
            res: list[dict] = []
            for child in node.get("layers", []) or []:
                if not isinstance(child, dict):
                    continue
                if child.get("code_block_type") == "block":
                    res.append(child)
                else:
                    res.extend(effective_block_children(child))
            return res

        def has_own_visual(node: dict) -> bool:
            """Whether a node has visual properties of its own (non-geometry, non-metadata fields such as fills/text/border)"""
            for k, v in node.items():
                if k in self._PASSTHROUGH_META_KEYS:
                    continue
                if v not in (None, "", [], {}):
                    return True
            # Non-empty fills also count (lists/dicts are handled above; this is a fallback)
            return False

        def frame_eq(a: dict, b: dict) -> bool:
            return (
                a.get("x") == b.get("x")
                and a.get("y") == b.get("y")
                and a.get("width") == b.get("width")
                and a.get("height") == b.get("height")
            )

        def walk(node: dict) -> None:
            for child in node.get("layers", []) or []:
                if isinstance(child, dict):
                    walk(child)
            # Post-order: children are done. A pure passthrough block demotes itself to none
            if node.get("code_block_type") != "block":
                return
            if node.get("_generation_unit"):
                return
            eff = effective_block_children(node)
            if len(eff) != 1 or has_own_visual(node):
                return
            child = eff[0]
            if child.get("_generation_unit"):
                return
            if not frame_eq(node, child):
                return
            # Nodes with a kg_component reference are not merged (keep the library component's own identity)
            if node.get("kg_component") or child.get("kg_component"):
                log.info("透传跳过: %s 或子 %s 有 kg_component，保留 block",
                         node.get("code_block_name") or node.get("name"),
                         child.get("code_block_name") or child.get("name"))
                return
            # Before passthrough merge: if the parent has kg_component and the child does not, inherit it
            parent_kg = node.get("kg_component")
            parent_lib = node.get("kg_lib")
            if parent_kg and not child.get("kg_component"):
                child["kg_component"] = parent_kg
                child["kg_lib"] = parent_lib or child.get("kg_lib", "")
                log.info("透传合并: 父 kg_component=%s 继承给子 %s",
                         parent_kg, child.get("code_block_name") or child.get("name"))
            name = node.get("code_block_name") or node.get("name")
            node["code_block_type"] = "none"
            node["code_block_name"] = None
            node["is_code_block"] = False
            log.info("透传合并: %s 降级 none（子 %s frame 全等，提升）",
                     name, child.get("code_block_name") or child.get("name"))

        walk(tree)

    def _promote_orphan_visual_nodes(self, tree: dict) -> None:
        """Second pass, top-down: promote none nodes with substantial visual weight
        inside a "bare page region" to blocks.

        Root cause: during tree abstraction the LLM marks page titles or top
        circular icons as none (assuming the parent component will absorb them),
        but their nearest block ancestor is the page root. After flattening they
        hang only on the page's visual_props.sub_nodes, and the page-generation
        LLM usually references only block children, so titles and icons are lost
        entirely (observed on 03_music: the top Now Playing title and circular
        icon vanish from the output).

        Promotion conditions (all must hold):
          1. code_block_type=none with no block on the ancestor chain up to the
             parent (no component to absorb it);
          2. not system UI;
          3. substantial visual: non-empty text, or a kg_component, or fills that
             are not a full-page overlay (frame differs from the parent's) with
             area >= 800 (excluding plain backgrounds and dividers).

        Small icons/text inside a library component's subtree (a VvMusicPlayList
        block, etc.) are not promoted: the component already absorbs them.
        """

        def _px_eq(a, b):
            return a is not None and b is not None and abs(a - b) < 1

        def walk(node: dict, ancestor_block: bool) -> None:
            pw = node.get("width")
            ph = node.get("height")
            for child in node.get("layers", []) or []:
                if not isinstance(child, dict):
                    continue
                if (child.get("code_block_type") == "none"
                        and not ancestor_block
                        and not _is_system_ui(child)):
                    has_text = bool((child.get("text") or "").strip())
                    fills = child.get("fills") or []
                    cw = child.get("width") or 0
                    ch = child.get("height") or 0
                    same_frame = _px_eq(cw, pw) and _px_eq(ch, ph)
                    visual = (
                        has_text
                        or bool(child.get("kg_component"))
                        or (bool(fills) and not same_frame and cw * ch >= 800)
                    )
                    if visual:
                        child["code_block_type"] = "block"
                        child["code_block_name"] = (
                            child.get("code_block_name") or child.get("name")
                        )
                        child["is_code_block"] = True
                        log.info("裸页面区域强制 block: %s（无 block 祖先兜底）",
                                 child.get("name"))
                walk(child, ancestor_block or child.get("code_block_type") == "block")

        walk(tree, False)

    # --------------------------------------------------

    async def _process(self, node: dict, depth: int = 0) -> None:
        """Recursive processing: children first, then the current node (so the
        parent's prompt can reference the children's labels).

        Children run in parallel (asyncio.gather) with LLM calls throttled by _sem:
        parallel but never above the concurrency cap. The current node is handled
        only after all children finish (gather is a barrier), keeping the bottom-up
        semantics.

        A knowledge-graph node (a library component the matching stage already
        recognized) is a leaf: its whole subtree is marked none (the component
        absorbs the content) and neither children nor the LLM are visited. Building
        a product card into 10+ separate blocks wastes calls that are never
        referenced, since generation's _build_code_node calls _demote_kg_children
        with children=[] for kg nodes (and it slows the bottom-up serial chain).
        """
        children = node.get("layers", [])
        child_dicts = [c for c in children if isinstance(c, dict)]
        # ── kg leaf shortcut: mark the whole subtree none and the node itself a
        #    block (using the library component name), with no recursion and no LLM
        #    call. Marking the subtree none matches generation's _demote_kg_children,
        #    and post-processing (_merge_same_name/_collapse etc.) can still walk the
        #    full tree.
        if node.get("kg_component"):
            self._demote_whole_subtree(node)
            node["code_block_type"] = "block"
            node["code_block_name"] = node["kg_component"]
            node["is_code_block"] = True
            log.info("kg 叶子节点: %s → block（子树 %d 个子节点降级 none，组件吸收）",
                     node.get("name"), len(child_dicts))
            return
        # ── canonical generation unit: this node is fixed as one block. Inner
        #    ordinary layers only supply visual facts; only nested units are
        #    recursed into, with no per-node abstraction LLM call.
        if self._generation_unit_mode and node.get("_generation_unit"):
            nested_units = self._prepare_generation_unit(node)
            if nested_units:
                await asyncio.gather(
                    *(self._process(child, depth + 1) for child in nested_units)
                )
            node["code_block_type"] = "block"
            node["code_block_name"] = (
                node.get("name") or node.get("semantic_label") or "GenerationUnit"
            )
            node["is_code_block"] = True
            log.info("generation unit: %s → block（嵌套 Unit=%d，内部节点不单独抽象）",
                     node.get("generation_unit_id") or node.get("name"),
                     len(nested_units))
            return
        if child_dicts:
            await asyncio.gather(
                *(self._process(child, depth + 1) for child in child_dicts)
            )

        # In matching-unit mode every non-unit node is only structure and visual
        # evidence for its page or unit, so after units are found recursively the
        # node is demoted directly with no per-node abstraction LLM call.
        if self._generation_unit_mode:
            node["code_block_type"] = "none"
            node["code_block_name"] = None
            node["is_code_block"] = False
            return

        # Pruning: phone system UI (status bar / navigation bar) is marked none and
        # generates no code, but a node with a kg_component (the matching stage
        # recognized a library component) is not skipped: a custom navigation bar
        # such as BottomNavBar is labeled a navigation bar yet is really app UI.
        if _is_system_ui(node) and not node.get("kg_component"):
            node["code_block_type"] = "none"
            node["code_block_name"] = None
            # Clear kg_component so generation does not inject knowledge-graph context for it
            node.pop("kg_component", None)
            node.pop("kg_lib", None)
            log.info("系统UI跳过: %s (%s)", node.get("name"), node.get("semantic_label", "")[:40])
            return

        # Pruning: a node that is too small and has no semantics is marked none
        # directly, saving an LLM call, but a node with a kg_component (a library
        # component) is always analyzed.
        should_analyze = bool(
            node.get("semantic_label")
            or len(children) > 0
            or (node.get("width", 0) > 50 and node.get("height", 0) > 50)
            or node.get("kg_component")  # a node with a library component is always analyzed
        )

        if not should_analyze:
            node["code_block_type"] = "none"
            node["code_block_name"] = None
            return

        # Deterministic rule: a label+value text group is forced to block (guards
        # against a wrong none from the LLM). Root cause: the matching size filter
        # used to drop small text labels (see processor._process_layer), leaving
        # such groups with only a single label child, which the LLM often called
        # "too fine-grained" and marked none, silently losing the whole group (e.g.
        # the "1h 44m" value in an info-bar Length column). Two or more children
        # with a [文本] semantic label mark a meaningful text group (Length+1h 44m
        # / Language+Indonesian / Review+44), so it becomes a block directly without
        # a per-group LLM decision. A node that already has a kg_component is left
        # to _analyze to name after the library component.
        text_children = [
            c for c in children if isinstance(c, dict)
            and (c.get("semantic_label") or "").startswith("[文本]")
        ]
        if not node.get("kg_component") and len(text_children) >= 2:
            node["code_block_type"] = "block"
            node["code_block_name"] = node.get("name")
            node["is_code_block"] = True
            log.info("文本组强制 block: %s (%d 个文本子节点)",
                     node.get("name"), len(text_children))
            return

        child_labels = [
            c.get("semantic_label", "N/A") for c in children if isinstance(c, dict)
        ]
        result = await self._analyze(node, child_labels)

        cb_type = result.get("code_block_type", "none")
        if cb_type not in _VALID_TYPES:  # invalid LLM value, degrade to none
            cb_type = "none"
        node["code_block_type"] = cb_type
        node["code_block_name"] = result.get("code_block_name")

        # Kept for backward compatibility (downstream may still read is_code_block)
        node["is_code_block"] = cb_type != "none"

        # No per-node DEBUG logging (it duplicates abstracted_tree.json and floods on large trees)

    async def _analyze(self, node: dict, child_labels: list[str]) -> dict:
        """Build a prompt, call the LLM to analyze the node, and cache the result.

        _sem controls concurrency and _cache avoids duplicate calls.
        """
        key = _cache_key(node, child_labels)
        if key in self._cache:
            return self._cache[key]

        kg_component = node.get("kg_component", "")
        kg_lib = node.get("kg_lib", "")
        if kg_component and kg_lib:
            kg_info = f"{kg_lib}.{kg_component}（matching 阶段已识别，请保留为 block 并用此名）"
        elif kg_component:
            kg_info = f"{kg_component}（matching 阶段已识别，请保留为 block 并用此名）"
        else:
            kg_info = "无"
        prompt = ABSTRACTION_PROMPT.format(
            node_name=node.get("name", "N/A"),
            node_class=node.get("_class", "N/A"),
            semantic_label=node.get("semantic_label", "N/A"),
            width=node.get("width", 0),
            height=node.get("height", 0),
            child_count=len(child_labels),
            child_labels="\n".join(f"- {l}" for l in child_labels) if child_labels else "无子组件",
            kg_info=kg_info,
        )

        print(f"[abstract] 分析节点: {node.get('name', '?')} (children={len(child_labels)})", file=sys.stderr)
        async with self._sem:
            print(f"[abstract] 拿 semaphore: {node.get('name', '?')}", file=sys.stderr)
            resp = await self._gen.generate(ABSTRACTION_SYSTEM, prompt)
            print(f"[abstract] LLM 返回: {node.get('name', '?')} ({len(resp)} 字符)", file=sys.stderr)

        parsed = _extract_json(resp)
        if parsed and parsed.get("code_block_type") in _VALID_TYPES:
            self._cache[key] = parsed
            return parsed

        # Parse failure or an invalid LLM type degrades to none
        default = {"code_block_type": "none", "code_block_name": None, "reason": "解析失败"}
        self._cache[key] = default
        return default
