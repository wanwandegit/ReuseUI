"""Code tree construction: convert the abstract tree into a CodeBlockNode tree.

Takes the dict tree produced by the parsing stage, in which each node carries a
code_block_type, and converts it into a strongly typed CodeBlockNode tree that
binds visual properties and output file paths.

Core rules:
1. code_block_type=block -> a standalone code block, placed in the parent's children
2. code_block_type=none  -> flattened; its children are hoisted to the nearest
   enclosing code block (recursively through _collect_children)

Visual property collection (_collect_visual_props):
  Recursively gathers style properties (color, font size, border, and so on)
  from a node and its none-typed descendants, stopping descent at each
  code-block boundary (block). When properties of the same name conflict, their
  values are merged into a list.

The name field keeps its original value (the Sketch layer name) and is not
converted to PascalCase; file_path is produced internally by _to_pascal so that
it stays a valid filename.
"""

from __future__ import annotations

import logging
import re

from Agent.generation.models import CodeBlockNode

log = logging.getLogger(__name__)


# Output path templates
_PAGE_DIR = "entry/src/main/ets/pages"
_COMP_DIR = "entry/src/main/ets/components"


def _to_pascal(name: str) -> str:
    """Convert any naming style to PascalCase.

    A name that is already PascalCase is returned unchanged. Otherwise every run
    of characters outside [A-Za-z0-9] is treated as a separator and the parts are
    joined with an initial capital. This keeps characters such as the colon in a
    Sketch name out of the ArkTS file name, where a colon would also be read as
    an NTFS alternate data stream on Windows. An empty name returns
    "UnknownComponent".
    """
    if not name:
        return "UnknownComponent"
    if re.match(r"^[A-Z][a-zA-Z0-9]+$", name):
        return name
    parts = re.split(r"[^A-Za-z0-9]+", name)
    result = "".join(p[:1].upper() + p[1:] for p in parts if p)
    return result or "UnknownComponent"


def _file_path(name: str, code_block_type: str) -> str:
    """Compute the output file path from code_block_type.

    page -> entry/src/main/ets/pages/{PascalCase}.ets
    any other type -> the empty string: no standalone file is written, and the
    parent component decides how the code is organized.
    """
    if code_block_type == "page":
        return f"{_PAGE_DIR}/{_to_pascal(name)}.ets"
    return ""


# ---- Visual ----

# Internal fields skipped when extracting a node's visual properties
_SKIP_KEYS = {
    "layers", "code_block_name", "is_code_block",
    # Matching-unit and component-decision metadata live in dedicated
    # CodeBlockNode fields, so they are not duplicated into visual_props, which
    # would pollute the visual prompt.
    "_generation_unit", "_generation_units_projected",
    "generation_unit_id", "generation_unit_kind", "generation_unit_count",
    "matching_unit_id", "canonical_root_guid",
    "_page_ir_node_id",
    "kg_component", "kg_lib", "slot_assignment", "resolved_component",
}


def _extract_own_props(node: dict) -> dict:
    """Extract a node's own non-empty fields, excluding internal management fields.

    For text nodes, detect private-use-area characters (U+E000 to U+F8FF). These
    render only under a specific font, for example Apple SF Symbols, and cannot
    be shown on HarmonyOS, so an icon_hint is appended telling the model to
    substitute a real component.
    """
    own: dict = {}
    for k, v in node.items():
        if k in _SKIP_KEYS:
            continue
        if v not in (None, "", [], {}):
            own[k] = v
    # Detect private-use-area characters
    text_val = own.get("text")
    if isinstance(text_val, str) and any("" <= ch <= "" for ch in text_val):
        own["icon_hint"] = "SF Symbol / 图标字体私用区字符，HarmonyOS 无法渲染，请用基础组件或 SymbolGlyph 替代"
    return own


def _collect_visual_props(node: dict, depth: int = 0) -> dict:
    """Recursively collect visual properties from a node and its none-typed descendants.

    Every non-empty field of the current node is collected directly. None-typed
    descendants are grouped into a sub_nodes array, and each child keeps the
    association between its properties instead of being flattened. A block
    boundary keeps all of its non-empty fields as a reference and is not
    descended into.
    """
    props = _extract_own_props(node)

    sub_nodes: list[dict] = []
    for child in node.get("layers", []):
        if not isinstance(child, dict):
            continue
        cb_type = child.get("code_block_type", "none")

        if cb_type == "none":
            # Recurse through the none container
            child_result = _collect_visual_props(child, depth + 1)
            child_own = _extract_own_props(child)
            child_sub = child_result.pop("sub_nodes", None)

            # Whether the child has visual content of its own: anything beyond
            # the base geometry fields counts
            has_visual = any(
                k not in ("name", "_class", "x", "y", "width", "height", "code_block_type")
                for k in child_own
            )
            has_children = bool(child_sub)

            if has_visual:
                # The child has its own visual content, so keep it as its own
                # grouped entry
                if child_sub:
                    child_own["sub_nodes"] = child_sub
                sub_nodes.append(child_own)
            elif has_children:
                # Pure container with no visual content of its own; pass its
                # child groups through
                sub_nodes.extend(child_sub)
            # else: neither visual content nor children, so skip it (empty container)

            # Also keep the kg_component reference: a node carrying a component
            # reference is retained even when code_block_type=none
            if child.get("kg_component") and not has_visual:
                entry = _extract_own_props(child)
                entry["kg_component"] = child["kg_component"]
                entry["_is_kg_reference"] = True
                # Carry any child groups along as well
                if child_sub:
                    entry["sub_nodes"] = child_sub
                sub_nodes.append(entry)
        else:
            # Reached a code-block boundary; keep all non-empty fields as a
            # reference
            entry = _extract_own_props(child)
            entry["code_block_type"] = cb_type
            sub_nodes.append(entry)

    if sub_nodes:
        props["sub_nodes"] = sub_nodes

    return props


# --- Tree ---

def _build_code_node(
    node: dict,
    is_root: bool,
) -> CodeBlockNode | None:
    """Build the CodeBlockNode subtree rooted at an abstract-tree node.

    - A none-typed node returns None; flattening is handled by _collect_children
    - is_root=True forces code_block_type="page"
    - Also collects visual properties and child nodes
    """
    cb_type_raw = node.get("code_block_type", "none")
    if cb_type_raw == "none":
        return None

    raw_name = node.get("code_block_name") or node.get("name") or "Component"
    name = raw_name

    if is_root:
        cb_type = "page"
    else:
        cb_type = cb_type_raw

    # For a node matched to a library component, demote its children to none
    # before collecting visual properties. Otherwise _collect_visual_props would
    # see them as block boundaries, keep only a reference and not expand their
    # text, losing the library component's child content such as "Horror",
    # "18+", and "4.5".
    if node.get("kg_component"):
        _demote_kg_children(node)

    visual = _collect_visual_props(node)

    cbn = CodeBlockNode(
        name=name,
        code_block_type=cb_type,
        file_path=_file_path(name, cb_type),
        semantic_label=node.get("semantic_label", ""),
        visual_props=visual,
        kg_component=node.get("kg_component", ""),
        kg_lib=node.get("kg_lib", ""),
        slot_assignment=node.get("slot_assignment") or {},
        resolved_component=node.get("resolved_component") or {},
        generation_unit_id=node.get("generation_unit_id", ""),
        generation_unit_kind=node.get("generation_unit_kind", ""),
        source_node_id=node.get("_page_ir_node_id", ""),
    )
    # For a node matched to a library component, its children are absorbed by the
    # component and no standalone block is emitted. Otherwise the prompt would
    # carry two contradictory instructions, "reuse the library component" and
    # "implement the child node", and the model would bypass the library and
    # re-implement it, for example wrapping SubContent itself instead of using
    # the matched ContentRating. The children's visual information already
    # reached sub_nodes through _collect_visual_props, and the library component
    # renders the matching content from its parameters.
    if node.get("kg_component"):
        cbn.children = []
    else:
        cbn.children = _collect_children(node)
    return cbn


def _demote_kg_children(node: dict) -> None:
    """Demote every descendant block of a matched node to none, absorbed by the library component.

    Walks the layers tree recursively: any descendant with
    code_block_type=block becomes none.
    """
    for child in node.get("layers", []) or []:
        if not isinstance(child, dict):
            continue
        if child.get("code_block_type") == "block":
            child["code_block_type"] = "none"
            child["code_block_name"] = None
            child["is_code_block"] = False
            log.info("kg 节点 %s 吸收子块 %s（降级 none，由库组件渲染）",
                     node.get("code_block_name") or node.get("name"),
                     child.get("name"))
        _demote_kg_children(child)


def _collect_children(
    node: dict,
) -> list[CodeBlockNode]:
    """Collect child code-block nodes from node.layers.

    Children of none-typed nodes are flattened: their descendants are extracted
    recursively to the current level. Every block-typed node is placed in the
    children list.

    Special rule: even when code_block_type=none, a node that carries a
    kg_component, meaning the matching stage identified it as a library
    component, is forced into a standalone block so its library-component
    reference is preserved.
    """
    children: list[CodeBlockNode] = []

    for child in node.get("layers", []):
        if not isinstance(child, dict):
            continue
        cb_type = child.get("code_block_type", "none")
        if cb_type == "none":
            # A none node with a kg_component is promoted to a block so its
            # library-component reference is preserved
            if child.get("kg_component"):
                # Mark it as a block so _build_code_node creates a standalone node
                child["code_block_type"] = "block"
                child["code_block_name"] = child.get("code_block_name") or child.get("kg_component")
                cbn = _build_code_node(child, is_root=False)
                if cbn:
                    children.append(cbn)
                continue
            sub_children = _collect_children(child)
            children.extend(sub_children)
        else:
            cbn = _build_code_node(child, is_root=False)
            if cbn:
                children.append(cbn)

    return children


class CodeTreeBuilder:
    """Build a CodeBlockNode tree from the abstract tree.

    Usage:
        builder = CodeTreeBuilder()
        code_tree = builder.build(abstracted_tree)
    """

    def build(self, abstracted_tree: dict) -> CodeBlockNode:
        """Build the CodeBlockNode tree.

        When the root itself is none-typed, a default page node is created as the
        root and the children are attached under it, so the output tree always
        has a page root.
        """
        root = _build_code_node(abstracted_tree, is_root=True)
        if root is None:
            # Root is none, so create a default page node as a fallback
            raw_name = abstracted_tree.get("code_block_name") or abstracted_tree.get("name") or "Index"
            name = raw_name
            visual = _collect_visual_props(abstracted_tree)
            root = CodeBlockNode(
                name=name,
                code_block_type="page",
                file_path=_file_path(name, "page"),
                semantic_label=abstracted_tree.get("semantic_label", ""),
                visual_props=visual,
                kg_component=abstracted_tree.get("kg_component", ""),
                kg_lib=abstracted_tree.get("kg_lib", ""),
                slot_assignment=abstracted_tree.get("slot_assignment") or {},
                resolved_component=abstracted_tree.get("resolved_component") or {},
                generation_unit_id=abstracted_tree.get("generation_unit_id", ""),
                generation_unit_kind=abstracted_tree.get("generation_unit_kind", ""),
                source_node_id=abstracted_tree.get("_page_ir_node_id", ""),
            )
            root.children = _collect_children(abstracted_tree)

        # Layout inference: annotate each node's children bottom-up with a flow
        # layout kind (row/column/stack) so prompt_builder emits flow-layout
        # code, which the real component-library builders accept, instead of
        # absolute Stack+position layout.
        from Agent.generation.layout_inference import infer_layout
        infer_layout(root)
        return root
