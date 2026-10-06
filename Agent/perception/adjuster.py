"""Sketch design-file structure repairer: extract and fix component structure from .sketch files

SketchStructureAdjuster is the core of the parsing module. It converts a .sketch
file into a structurally correct, clearly layered UI tree. Processing pipeline:

1. Unzip the .sketch file, then read meta.json and the page JSON
2. Build the Node tree (extract_layer_info_to_node / build_nodes_from_page)
3. Remove invisible and off-interface nodes (remove_invisible_and_outside_nodes)
4. Correct text node sizes (adjust_text_nodes) by rendering with PIL to measure the actual text extent
5. Optimize container positions (optimize_node_positions) by shrinking containers to their child bounds
6. Restructure the hierarchy (restructure_hierarchy) by reassigning parents and children by spatial containment
7. Emit JSON (node_to_json / extract_fills_by_type), converting Sketch styles to ArkUI format

Core design decisions:
- Text correction: Sketch text boxes are usually larger than the actual text, so PIL re-renders to compute the precise size
- Hierarchy restructuring: Sketch layer nesting may not match the visual hierarchy (for example,
  siblings that are actually in a containment relation), so containment is rebuilt from spatial
  position, smallest parent first
- Name merging: when an intermediate container is removed, its name is merged into the child
  (joined with + or /), preserving semantic information for the later matching stage
- Style conversion: fills in the output JSON use an ArkUI-friendly format (hex colors, linearGradient
  dict, image_ref paths), so the LLM does not need to understand Sketch's internal format
"""

from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from Agent.perception.node import Node


class SketchStructureAdjuster:
    """Sketch design-file structure repairer; a 7-step pipeline that turns a .sketch into a structurally correct UI tree"""

    def __init__(
        self,
        sketch_file_path: str,
        interface_min_width: int = 200,
        interface_min_height: int = 200,
        debug: bool = False,
    ):
        self.sketch_file_path = sketch_file_path
        self.temp_dir = Path(tempfile.mkdtemp(prefix="sketch_adjust_"))
        self.design_name = ""
        self.interface_min_width = interface_min_width
        self.interface_min_height = interface_min_height
        self.debug = debug
        # Image reference collection: {MSJSONFileReference._ref: filename}
        self._image_ref_map: Dict[str, str] = {}

    # ── File IO ────────────────────────────────────────────────────────────

    def extract_sketch_file(self):
        """Extract the .sketch file into the temp directory (a .sketch is a zip archive)"""
        with zipfile.ZipFile(self.sketch_file_path, "r") as zip_ref:
            zip_ref.extractall(self.temp_dir)

    def load_meta_data(self) -> Dict:
        """Load meta.json to get the page and artboard mapping table"""
        meta_path = self.temp_dir / "meta.json"
        with open(meta_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def load_page_data(self, page_id: str) -> Dict:
        """Load the JSON data for the given page"""
        page_path = self.temp_dir / "pages" / f"{page_id}.json"
        with open(page_path, "r", encoding="utf-8") as f:
            return json.load(f)

    # ── Node construction ─────────────────────────────────────────────────

    def extract_layer_info_to_node(
        self,
        layer: Dict,
        parent_node: Optional[Node] = None,
        is_second_level: bool = False,
    ) -> Optional[Node]:
        frame = layer.get("frame", {})
        rel_x = frame.get("x", 0)
        rel_y = frame.get("y", 0)
        width = frame.get("width", 0)
        height = frame.get("height", 0)
        visible = layer.get("isVisible", True)
        parent_abs_coords = (parent_node.abs_x, parent_node.abs_y) if parent_node else (0, 0)

        node_data = {
            "name": layer.get("name", "Unnamed Layer"),
            "guid": layer.get("do_objectID", ""),
            "rel_x": rel_x,
            "rel_y": rel_y,
            "width": width,
            "height": height,
            "visible": visible,
        }
        node = Node(
            node_data,
            parent_node,
            parent_abs_coords,
            original_layer=layer.copy(),
            interface_min_width=self.interface_min_width,
            interface_min_height=self.interface_min_height,
        )

        layer_class = layer.get("_class", "")
        if is_second_level and layer_class in ["artboard", "symbolMaster", "group"]:
            if layer_class == "group":
                if width >= self.interface_min_width and height >= self.interface_min_height:
                    node.is_interface = True
            else:
                node.is_interface = True
            # is_interface is updated afterwards, because at __init__ time it is still False
            if node.is_interface:
                node.is_protected = True

        if "layers" in layer and isinstance(layer["layers"], list):
            for sublayer in reversed(layer["layers"]):
                child_node = self.extract_layer_info_to_node(sublayer, node, is_second_level=False)
                if child_node:
                    node.children.append(child_node)

        return node

    def build_nodes_from_page(self, page_data: Dict) -> List[Node]:
        """Build the Node tree from page data, returning a list rooted at the page node"""
        page_name = page_data.get("name", "Page")
        page_id = page_data.get("do_objectID", "")

        page_node_data = {
            "name": page_name,
            "guid": page_id,
            "rel_x": 0,
            "rel_y": 0,
            "width": 0,
            "height": 0,
            "visible": True,
        }
        page_node = Node(page_node_data, None, (0, 0))
        for layer in reversed(page_data.get("layers", [])):
            layer_node = self.extract_layer_info_to_node(layer, page_node, is_second_level=True)
            if layer_node:
                page_node.children.append(layer_node)
        page_node.update_bounds_from_children()
        return [page_node]

    # ── Text node adjustment ────────────────────────────────────────────

    @staticmethod
    def is_english_character(char: str) -> bool:
        return ord(char) < 128

    def normalize_text_for_rendering(self, text: str) -> str:
        placeholder = "\u3000"
        result = []
        for ch in text:
            if ch == "\n":
                result.append("\n")
            elif self.is_english_character(ch):
                result.append(ch)
            else:
                result.append(placeholder)
        return "".join(result)

    def render_text_size_with_pil(
        self, text: str, font_size: float, max_width: float, line_spacing: float = 1.2
    ) -> Tuple[float, float]:
        """Render text with PIL to compute the actual rendered width and height

        Simulates word wrap: accumulate width character by character, wrapping when
        it exceeds max_width.
        Returns: (max_line_width, total_height)
        """
        try:
            font = ImageFont.truetype("arial.ttf", int(font_size))
        except IOError:
            font = ImageFont.load_default()

        dummy_img = Image.new("RGB", (int(max_width) + 10, 10000))
        draw = ImageDraw.Draw(dummy_img)

        lines = []
        current = ""
        for ch in text:
            if ch == "\n":
                lines.append(current)
                current = ""
                continue
            test = current + ch
            bbox = draw.textbbox((0, 0), test, font=font)
            w = bbox[2] - bbox[0]
            if w <= max_width:
                current = test
            else:
                if current:
                    lines.append(current)
                current = ch
        if current:
            lines.append(current)

        max_line_width = 0
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            max_line_width = max(max_line_width, bbox[2] - bbox[0])

        line_height = font_size * line_spacing
        total_height = len(lines) * line_height
        return max_line_width, total_height

    @staticmethod
    def compute_new_x(old_x, old_w, new_w, alignment):
        if alignment == 0:
            return old_x
        elif alignment == 1:
            return old_x + old_w - new_w
        elif alignment == 2:
            return old_x + (old_w - new_w) / 2
        elif alignment == 3:
            return old_x
        return old_x

    def get_font_info_from_layer(self, layer: Dict) -> Dict[str, Any]:
        """Extract font information from a Sketch layer (size, font name, line height, alignment)

        Tries two paths: attributedString (preferred) and style.textStyle.encodeAttributes (fallback)
        """
        font_info = {"font_size": 12.0, "font_name": "Helvetica", "line_height": 14.4, "alignment": 0}

        attributed_string = layer.get("attributedString")
        if attributed_string:
            attributes = attributed_string.get("attributes", [])
            if attributes:
                attr_data = attributes[0].get("attributes", {})
                font_attr = attr_data.get("MSAttributedStringFontAttribute")
                if font_attr:
                    font_descriptor = font_attr.get("attributes", {})
                    font_info["font_size"] = font_descriptor.get("size", 12.0)
                    font_info["font_name"] = font_descriptor.get("name", "Helvetica")
                paragraph_style = attr_data.get("paragraphStyle", {})
                font_info["line_height"] = paragraph_style.get("maximumLineHeight", font_info["font_size"] * 1.2)
                font_info["alignment"] = paragraph_style.get("alignment", 0)
        elif "style" in layer and layer["style"]:
            style = layer.get("style", {})
            text_style = style.get("textStyle", {})
            encode_attrs = text_style.get("encodeAttributes", {})
            if encode_attrs:
                font_attr = encode_attrs.get("MSAttributedStringFontAttribute")
                if font_attr:
                    font_descriptor = font_attr.get("attributes", {})
                    font_info["font_size"] = font_descriptor.get("size", 12.0)
                    font_info["font_name"] = font_descriptor.get("name", "Helvetica")
                paragraph_style = encode_attrs.get("paragraphStyle", {})
                if paragraph_style:
                    font_info["line_height"] = paragraph_style.get("maximumLineHeight", font_info["font_size"] * 1.2)
                    font_info["alignment"] = paragraph_style.get("alignment", 0)
        return font_info

    def calculate_text_size_with_wrapping(self, text_node: Node) -> Tuple[float, float, int]:
        """Compute the actual size of a text node after word wrap, plus its alignment

        Returns: (new_width, new_height, alignment); alignment is used by compute_new_x
        """
        if not text_node.original_layer or text_node.layer_class != "text":
            return text_node.width, text_node.height, 0
        layer = text_node.original_layer
        attributed_string = layer.get("attributedString", {})
        raw_text = attributed_string.get("string", "").rstrip("\n")
        if not raw_text:
            return text_node.width, text_node.height, 0

        font_info = self.get_font_info_from_layer(layer)
        font_size = font_info["font_size"]
        line_height = font_info["line_height"]
        alignment = font_info["alignment"]
        max_width = text_node.width
        if max_width <= 0:
            return text_node.width, text_node.height, alignment

        render_text = self.normalize_text_for_rendering(raw_text)
        text_width, text_height = self.render_text_size_with_pil(
            render_text, font_size=font_size, max_width=max_width, line_spacing=line_height / font_size
        )
        safety = max(1, math.ceil(font_size * 0.4))
        final_width = min(text_width + safety, text_node.width)
        final_height = min(text_height, text_node.height)
        return final_width, final_height, alignment

    def adjust_text_nodes(self, root_nodes: List[Node]) -> List[Node]:
        """Correct the size of every text node: shrink text boxes that are too large based on the actual render"""
        adjusted = 0

        def _adjust(node: Node):
            nonlocal adjusted
            if node.layer_class == "text" and node.visible:
                original_width, original_height, original_abs_x = node.width, node.height, node.abs_x
                new_width, new_height, alignment = self.calculate_text_size_with_wrapping(node)
                if new_width <= 0 or new_height <= 0:
                    return
                new_width = min(new_width, original_width)
                new_height = min(new_height, original_height)
                new_abs_x = self.compute_new_x(original_abs_x, original_width, new_width, alignment)
                if new_width > 0 and new_height > 0 and (
                    abs(new_width - original_width) > 0.1 or abs(new_height - original_height) > 0.1
                ):
                    node.width = new_width
                    node.height = new_height
                    node.abs_x = new_abs_x
                    node.right = node.abs_x + new_width
                    node.bottom = node.abs_y + new_height
                    node.update_relative_from_absolute()
                    adjusted += 1
            for child in node.children:
                _adjust(child)

        for root_node in root_nodes:
            _adjust(root_node)
        return root_nodes

    # ── Container optimization ────────────────────────────────────────────

    def optimize_node_positions(self, root_nodes: List[Node]):
        """Shrink container sizes to their child bounds, iterating up to 10 rounds until convergence

        Only non-interface nodes are shrunk; interface nodes keep their original size.
        """
        def update_node_bounds(node: Node) -> bool:
            changed = False
            for child in node.children:
                if update_node_bounds(child):
                    changed = True
            if not node.is_interface and node.update_bounds_from_children():
                changed = True
            return changed

        for i in range(10):
            changed = False
            for node in root_nodes:
                if update_node_bounds(node):
                    changed = True
            if not changed:
                break

        for node in root_nodes:
            node.update_children_relative_coords()
        return root_nodes

    # ── Interface detection ───────────────────────────────────────────────

    def get_main_interfaces(self, page_node: Node) -> List[Node]:
        """Get the main interface nodes of a page

        Prefers children with is_interface=True; if there are none, falls back to
        artboard/symbolMaster.
        """
        main_interfaces = []
        for child in page_node.children:
            if child.is_interface:
                main_interfaces.append(child)
        if not main_interfaces:
            for child in page_node.children:
                layer_class = child.original_layer.get("_class", "") if child.original_layer else ""
                if layer_class in ["artboard", "symbolMaster"]:
                    child.is_interface = True
                    child.is_protected = True
                    main_interfaces.append(child)
        return main_interfaces

    # ── Invisible and off-interface removal ────────────────────────

    def is_node_overlap_interface(self, node: Node, interface: Node) -> bool:
        if not node.visible:
            return False
        return not (
            node.abs_x + node.width <= interface.abs_x
            or node.abs_x >= interface.abs_x + interface.width
            or node.abs_y + node.height <= interface.abs_y
            or node.abs_y >= interface.abs_y + interface.height
        )

    def is_node_completely_outside_all_interfaces(self, node: Node, interfaces: List[Node]) -> bool:
        if not node.visible:
            if node.has_clipping_mask:
                return False
            return True
        for interface in interfaces:
            if self.is_node_overlap_interface(node, interface):
                return False
        return True

    def remove_invisible_and_outside_nodes(self, root_nodes: List[Node]) -> List[Node]:
        """Remove invisible nodes, off-interface nodes and empty containers, and merge single-child containers

        Processing logic:
        1. Recursively filter out invisible / off-interface leaf nodes
        2. Empty container (no children and no non-visual style): delete it, merging its name into the parent
        3. Single-child container (exactly one child): replace it with the child, keeping the name
        """
        for page_node in root_nodes:
            main_interfaces = self.get_main_interfaces(page_node)
            if not main_interfaces:
                continue

            total_deleted = 0

            def split_name(name: str):
                return re.split(r"[+/]", name)

            def can_merge_names(prefix: str, suffix: str) -> bool:
                prefix_tokens = split_name(prefix)
                suffix_tokens = split_name(suffix)
                return not (set(prefix_tokens) & set(suffix_tokens))

            def filter_nodes(node: Node, parent_has_mask: bool = False) -> bool:
                nonlocal total_deleted
                filtered_children = []
                for child in node.children:
                    if filter_nodes(child, parent_has_mask=node.has_clipping_mask):
                        filtered_children.append(child)
                node.children = filtered_children

                # Mask nodes and their children are always kept
                if node.has_clipping_mask or parent_has_mask:
                    return True

                if not node.visible:
                    total_deleted += 1
                    return False

                if not node.is_interface:
                    if self.is_node_completely_outside_all_interfaces(node, main_interfaces):
                        if not node.children:
                            total_deleted += 1
                            return False

                if not node.is_protected and not node.is_visually_visible:
                    is_container = node.layer_class in [
                        "group", "shapeGroup", "symbolMaster", "artboard", "slice", "hotspot"
                    ]
                    if is_container:
                        if not node.children:
                            if node.parent and not node.is_interface:
                                if can_merge_names(node.parent.name, node.name):
                                    node.parent.name += f"+{node.name}"
                            total_deleted += 1
                            return False

                        if len(node.children) == 1 and not node.is_interface:
                            only_child = node.children[0]
                            if only_child.is_protected or only_child.is_visually_visible:
                                return True
                            if can_merge_names(node.name, only_child.name):
                                new_name = f"{node.name}/{only_child.name}"
                            else:
                                new_name = only_child.name
                            new_original_layer = only_child.original_layer.copy()
                            new_original_layer["name"] = new_name

                            node.name = new_name
                            node.children = only_child.children
                            node.layer_class = only_child.layer_class
                            node.original_layer = new_original_layer
                            node.guid = only_child.guid
                            node.is_visually_visible = only_child.is_visually_visible
                            node.is_protected = only_child.is_protected
                            node.has_clipping_mask = only_child.has_clipping_mask
                            node.rel_x += only_child.rel_x
                            node.rel_y += only_child.rel_y
                            node.width = only_child.width
                            node.height = only_child.height
                            node.update_absolute_from_relative()
                            for grandchild in node.children:
                                grandchild.parent = node
                            total_deleted += 1
                            return True
                return True

            filtered_children = []
            for child in page_node.children:
                if filter_nodes(child):
                    filtered_children.append(child)
            page_node.children = filtered_children

        return root_nodes

    # ── Off-artboard layer reparenting ──────────────────────────────────

    def _reparent_orphan_siblings(self, page_node: Node) -> None:
        """Reparent top-level sibling layers that sit outside an artboard (interface) under the
        artboard that spatially contains them.

        Root cause: in a .sketch page, a swapped-in component (for example a "target setting"
        dialog) is often placed as a sibling layer of the artboard rather than a child (the
        artboard named "Add task (edit time)" with the dialog's "Group 1" / "Rectangle 1" /
        "Line 1/2" beside it). The single-page closed loop exports only the is_interface
        artboards, so these off-artboard sibling layers are silently dropped when
        `adjust_page_structure` exports interfaces. The target component then vanishes from
        ui_tree onward and matching cannot match any library component.

        Handling: first build spatial nesting among the off-artboard siblings (the dialog's
        background Rectangle 1 absorbs its content Group 1 and divider), mark the top-level
        nodes with no other off-artboard sibling containing them as `_is_overlay`, then attach
        them under the artboard that covers them. `_is_overlay` makes restructure_hierarchy
        treat these overlays as atomic units and keep them direct children of the artboard, so
        its spatial-containment algorithm does not absorb overlays and in-artboard elements
        into each other (otherwise the dialog background would wrongly absorb reference-page
        elements such as Type/Personal as children).
        """
        interfaces = [c for c in page_node.children if c.is_interface]
        if not interfaces:
            return
        orphans = [c for c in page_node.children if not c.is_interface]
        if not orphans:
            return
        # Keep off-artboard siblings that have a subtree or are visually visible; empty
        # containers / pure placeholders are still dropped
        orphans = [o for o in orphans if bool(o.children) or o.is_visually_visible]
        if not orphans:
            return

        # 1. Spatial nesting among off-artboard siblings: a larger container absorbs the small
        # siblings it contains, forming an overlay tree
        top_level: list[Node] = []
        for o in sorted(orphans, key=lambda n: -(n.width * n.height)):
            absorbed = False
            for cand in top_level:
                if self._contains(cand, o):
                    o.parent = cand
                    o.update_relative_from_absolute()
                    cand.children.append(o)
                    absorbed = True
                    break
            if not absorbed:
                o._is_overlay = True
                top_level.append(o)

        # 2. Attach top-level overlays under the artboard that covers them (keeping absolute coordinates)
        for overlay in top_level:
            best = None
            best_overlap = -1.0
            for itf in interfaces:
                if self._contains(itf, overlay):
                    best = itf
                    break
                ov = self._overlap_area(itf, overlay)
                if ov > best_overlap:
                    best_overlap = ov
                    best = itf
            if best is None:
                continue
            if overlay in page_node.children:
                page_node.children.remove(overlay)
            overlay.parent = best
            overlay.update_relative_from_absolute()
            best.children.append(overlay)
            print(f"[perception] 画板外图层重挂: {overlay.name} ({overlay.layer_class}) → 画板 {best.name}")

    @staticmethod
    def _overlap_area(a: Node, b: Node) -> float:
        """Rectangle intersection area of two nodes (fallback match for off-artboard layer reparenting)."""
        ox = max(0.0, min(a.right, b.right) - max(a.abs_x, b.abs_x))
        oy = max(0.0, min(a.bottom, b.bottom) - max(a.abs_y, b.abs_y))
        return ox * oy

    # ── Hierarchy restructuring ───────────────────────────────────────────

    def node_to_sketch_layer(self, node: Node) -> Dict:
        if not node.original_layer:
            raise ValueError(f"节点 {node.name} 没有原始图层数据")
        layer = node.original_layer.copy()
        if "frame" in layer:
            if not node.is_interface:
                layer["frame"]["x"] = node.rel_x
                layer["frame"]["y"] = node.rel_y
                layer["frame"]["width"] = node.width
                layer["frame"]["height"] = node.height
        if node.children:
            layer["layers"] = [self.node_to_sketch_layer(child) for child in node.children]
        return layer

    @staticmethod
    def _has_mask_child(node: Node) -> bool:
        return any(child.has_clipping_mask for child in node.children)

    @staticmethod
    def _is_valid_container(node: Node) -> bool:
        return node.layer_class not in ["text", "slice", "hotspot", "image", "bitmap", "symbolInstance"]

    @staticmethod
    def _contains(parent: Node, child: Node) -> bool:
        epsilon = 1.0
        return (
            parent.abs_x <= child.abs_x + epsilon
            and parent.abs_y <= child.abs_y + epsilon
            and parent.right >= child.right - epsilon
            and parent.bottom >= child.bottom - epsilon
        )

    def restructure_hierarchy(self, page_node: Node):
        """Restructure the hierarchy: reassign parent-child relationships by spatial containment

        Sketch layer nesting may not match the visual hierarchy (for example, siblings that are
        actually in a containment relation). Algorithm: for every node within an interface, pick
        the smallest-area container that spatially contains it as its parent. Also deletes empty
        containers produced by the restructuring and merges names.
        """
        interfaces = self.get_main_interfaces(page_node)

        def split_name(name: str):
            return re.split(r"[+/]", name)

        def can_merge_names(prefix: str, suffix: str) -> bool:
            return not (set(split_name(prefix)) & set(split_name(suffix)))

        for interface in interfaces:
            all_nodes = []
            mask_groups = set()
            overlay_nodes = set()
            node_original_children = {}

            def collect_nodes(node: Node, is_interface: bool = False):
                node_original_children[node] = list(node.children)
                if getattr(node, "_is_overlay", False) and not is_interface:
                    # Overlays reparented from outside the artboard (popups / dialogs): kept as
                    # atomic units and direct children of the artboard; their subtree is not split
                    # and they are not absorbed into or from in-artboard elements (otherwise the
                    # dialog background would wrongly absorb reference-page elements such as
                    # Type/Personal as children).
                    overlay_nodes.add(node)
                    if node != interface:
                        all_nodes.append(node)
                    return
                if self._has_mask_child(node) and not is_interface:
                    # A container with a clip-mask child participates in the restructuring as a
                    # whole unit (it may be reparented), but its subtree is not split (the clipping
                    # structure must be preserved), so children are not collected recursively.
                    # Note: the interface is exempt from this short-circuit; otherwise, when the
                    # artboard itself has a mask child (photo / avatar clipping is common), the
                    # whole collection would stop at the root and the restructuring would do
                    # nothing.
                    mask_groups.add(node)
                    if node != interface:
                        all_nodes.append(node)
                    return
                if node != interface:
                    all_nodes.append(node)
                for child in node.children:
                    collect_nodes(child)

            collect_nodes(interface, is_interface=True)

            potential_parents = [interface]
            for n in all_nodes:
                # Overlays do not take part in potential-parent selection (they neither absorb
                # in-artboard elements nor are absorbed as a parent by them); their inner nesting
                # is already built by spatial containment in _reparent_orphan_siblings and is kept
                # as is here.
                if n in overlay_nodes:
                    continue
                if self._is_valid_container(n):
                    potential_parents.append(n)

            new_parent_map = {}
            node_indices = {n: i for i, n in enumerate(all_nodes)}

            for node in all_nodes:
                # Overlays are forced to be direct children of the artboard and skip spatial reparenting
                if node in overlay_nodes:
                    new_parent_map[node] = interface
                    continue
                best_parent = interface
                min_parent_area = interface.width * interface.height
                best_parent_index = -1
                node_area = node.width * node.height

                for p in potential_parents:
                    if p == node or p in mask_groups:
                        continue
                    p_area = p.width * p.height
                    if p_area < node_area - 1.0:
                        continue
                    if p_area > min_parent_area + 1.0:
                        continue
                    if self._contains(p, node):
                        p_index = node_indices.get(p, -1)
                        if abs(p_area - node_area) < 1.0 and p_index > node_indices[node]:
                            continue
                        is_better = False
                        if p_area < min_parent_area - 1.0:
                            is_better = True
                        elif abs(p_area - min_parent_area) < 1.0 and p_index > best_parent_index:
                            is_better = True
                        if is_better:
                            best_parent = p
                            min_parent_area = p_area
                            best_parent_index = p_index

                new_parent_map[node] = best_parent

            for p in potential_parents:
                if p not in mask_groups:
                    p.children = []
            if interface not in mask_groups:
                interface.children = []

            for node in all_nodes:
                parent = new_parent_map.get(node, interface)
                parent.children.append(node)
                node.parent = parent
                node.update_relative_from_absolute()

            for p in potential_parents:
                if p not in mask_groups:
                    p.children.sort(key=lambda n: node_indices.get(n, -1))

            nodes_to_delete = []
            parent_name_append_map = {}
            for node in all_nodes:
                if node in mask_groups or node.is_protected or node.children:
                    continue
                if (
                    node.layer_class in ["group", "artboard", "symbolMaster"]
                    and not node.is_visually_visible
                ):
                    nodes_to_delete.append(node)
                    for kid in node_original_children.get(node, []):
                        current_parent = kid.parent
                        if current_parent and current_parent != node:
                            if current_parent not in parent_name_append_map:
                                parent_name_append_map[current_parent] = []
                            if node.name not in parent_name_append_map[current_parent]:
                                parent_name_append_map[current_parent].append(node.name)

            for node in nodes_to_delete:
                if node.parent and node in node.parent.children:
                    node.parent.children.remove(node)

            for parent, names in parent_name_append_map.items():
                for name in names:
                    if can_merge_names(parent.name, name):
                        parent.name += f"+{name}"

    # ── Sketch to ArkUI style conversion ────────────────────────────────

    @staticmethod
    def _sketch_color_to_hex(color: Dict) -> str:
        """Sketch color {red, green, blue, alpha} as 0-1 floats -> #RRGGBB / #AARRGGBB

        ArkUI uses the #AARRGGBB format (alpha first), unlike CSS/Sketch's #RRGGBBAA.
        """
        r = round(color.get("red", 0) * 255)
        g = round(color.get("green", 0) * 255)
        b = round(color.get("blue", 0) * 255)
        a = color.get("alpha", 1.0)
        if a < 1.0:
            return f"#{round(a * 255):02X}{r:02X}{g:02X}{b:02X}"
        return f"#{r:02X}{g:02X}{b:02X}"

    @staticmethod
    def _parse_sketch_point(val) -> list[float]:
        """Parse a Sketch gradient endpoint, accepting both a list and a '{x, y}' string"""
        if isinstance(val, (list, tuple)):
            return [float(v) for v in val]
        if isinstance(val, str):
            # Sketch serialized format: '{0.500000, 0.000000}'
            import re as _re
            nums = _re.findall(r'[-+]?[0-9]*\.?[0-9]+', val)
            return [float(n) for n in nums] if nums else [0.0, 0.0]
        return [0.0, 0.0]

    @staticmethod
    def _sketch_gradient_to_arkui(gradient: Dict) -> Dict[str, Any]:
        """Sketch gradient -> ArkUI linearGradient dict

        Output format:
        {
            "angle": 180,            # angle in degrees
            "colors": ["#FF0000", "#00FF00"]  # color of each stop
        }
        Sketch gradientType: 0=linear, 1=radial (not supported yet, emitted as a linear
        approximation), 2=conical
        """
        grad_from = SketchStructureAdjuster._parse_sketch_point(gradient.get("from", [0, 0]))
        grad_to = SketchStructureAdjuster._parse_sketch_point(gradient.get("to", [0, 1]))
        dx = grad_to[0] - grad_from[0]
        dy = grad_to[1] - grad_from[1]
        angle = math.degrees(math.atan2(dx, dy)) % 360

        stops = gradient.get("stops") or []
        colors = []
        for stop in stops:
            if not isinstance(stop, dict) or "color" not in stop:
                continue
            try:
                colors.append(SketchStructureAdjuster._sketch_color_to_hex(stop["color"]))
            except (KeyError, TypeError, ValueError):
                continue

        result: Dict[str, Any] = {"angle": round(angle, 1)}
        if colors:
            result["colors"] = colors
        return result

    def extract_fills_by_type(self, layer: Dict) -> List[Dict[str, Any]]:
        """Extract fill information from a Sketch layer's style.fills and convert it to ArkUI format

        Output format (the raw Sketch format is no longer emitted):
        - solid color fillType=0 -> {"backgroundColor": "#AARRGGBB" or "#RRGGBB"}
        - gradient fillType=1 -> {"linearGradient": {"angle": 180, "colors": [...]}}
        - image fillType=2/4 -> {"image_ref": "filename.png"}
        - noise fillType=3 -> ignored (ArkUI has no equivalent concept)
        """
        style = layer.get("style") or {}
        fills = style.get("fills") or []
        result = []
        for fill in fills:
            if not isinstance(fill, dict) or fill.get("isEnabled", True) is False:
                continue
            fill_type = fill.get("fillType", 0)
            if fill_type == 0 and "color" in fill:
                hex_color = self._sketch_color_to_hex(fill["color"])
                result.append({"backgroundColor": hex_color})
            elif fill_type == 1:
                gradient = fill.get("gradient") or {}
                arkui_grad = self._sketch_gradient_to_arkui(gradient)
                if arkui_grad:
                    result.append({"linearGradient": arkui_grad})
            elif fill_type in [2, 4]:
                image_data = fill.get("image") or {}
                ref = image_data.get("_ref", "")
                if ref:
                    filename = self._resolve_image_ref(ref)
                    if filename:
                        result.append({"image_ref": filename})
        return result

    def _resolve_image_ref(self, ref: str) -> str:
        """Map a MSJSONFileReference._ref to the actual file name

        Sketch images are stored under images/ in the extracted directory, named by a SHA hash.
        Returns the bare file name (without a path prefix); the actual copy maps it later.
        """
        # Try to find it under images/ in the extracted directory
        images_dir = self.temp_dir / "images"
        if images_dir.exists():
            # File name format: {sha_hash}.{ext}
            for f in images_dir.iterdir():
                if f.is_file() and ref in f.name:
                    return f.name
            # If images/ holds exactly one file, use it directly
            files = list(images_dir.iterdir())
            if len(files) == 1 and files[0].is_file():
                return files[0].name
        # Fallback: use the file-name part of ref itself (strip the images/ prefix)
        return Path(ref).name

    # ── Vector fragment merging ─────────────────────────────────────────

    def _is_vector_fragment(self, node: Node) -> bool:
        """Decide whether a node is a mergeable vector fragment (not a UI container)

        A vector fragment is a Sketch internal vector path (Vector / NoPath / subtract / ellipse
        and so on) under 30px in both width and height, not a meaningful UI component.
        Rectangle containers (named "Rectangle") are kept regardless of size.
        """
        if node.layer_class not in ("shapePath", "shapeGroup"):
            return False
        name = node.name.lower()
        if "rectangle" in name:
            return False
        return node.width < 30 and node.height < 30

    def _collect_fills(self, node: Node) -> list:
        """Recursively collect the fills of a node and its children (for vector fragment merging)"""
        fills = []
        if node.original_layer:
            node_fills = self.extract_fills_by_type(node.original_layer)
            if node_fills:
                fills.extend(node_fills)
        for child in node.children:
            fills.extend(self._collect_fills(child))
        return fills

    # ── JSON output ──────────────────────────────────────────────────────────

    def node_to_json(self, node: Node, reference_node: Node = None) -> Dict:
        """Convert a Node tree back to Sketch JSON format

        Args:
            node: current node
            reference_node: coordinate reference node (usually the interface node); coordinates
                are computed relative to it
        """
        if reference_node:
            rel_x = node.abs_x - reference_node.abs_x
            rel_y = node.abs_y - reference_node.abs_y
        else:
            rel_x = node.abs_x
            rel_y = node.abs_y

        if not node.original_layer:
            layer = {
                "name": node.name,
                "_class": node.layer_class or "group",
                "x": rel_x,
                "y": rel_y,
                "width": node.width,
                "height": node.height,
                "hasClippingMask": node.has_clipping_mask,
            }
        else:
            original = node.original_layer
            layer = {
                "name": original.get("name", node.name),
                "_class": original.get("_class", node.layer_class),
                "x": rel_x,
                "y": rel_y,
                "width": node.width,
                "height": node.height,
                "hasClippingMask": original.get("hasClippingMask", node.has_clipping_mask),
            }
            fills = self.extract_fills_by_type(original)
            if fills:
                layer["style"] = {"fills": fills}
            if node.layer_class == "text":
                attributed_string = original.get("attributedString")
                if attributed_string:
                    text_content = attributed_string.get("string", "")
                    if text_content is not None:
                        layer["text"] = text_content

        # The provenance field is preserved:
        # the instance tree needs a stable original-layer identity (the Sketch do_objectID) and
        # cannot rely on the layer name alone (Sketch has many duplicate names, such as
        # "Rectangle 1" and "Group 2"). The field must be preserved at the node_to_json stage;
        # when missing it is set to an empty value without changing the existing generic fields.
        layer["_source"] = {
            "guid": node.guid or "",
            "class": node.layer_class or (node.original_layer or {}).get("_class", ""),
            "parent_guid": (node.parent.guid or "") if node.parent else "",
            "symbol_id": (node.original_layer or {}).get("symbolID", "")
                         or (node.original_layer or {}).get("symbolId", ""),
            "symbol_master_id": (node.original_layer or {}).get("symbolMasterID", "")
                                or (node.original_layer or {}).get("symbolMaster", ""),
        }

        if node.children:
            # Filter out vector fragments: merge them into the parent's style.fills instead of
            # expanding them as separate children
            filtered_children = []
            merged_fills = []
            for child in node.children:
                if self._is_vector_fragment(child):
                    child_fills = self._collect_fills(child)
                    if child_fills:
                        merged_fills.extend(child_fills)
                else:
                    filtered_children.append(child)

            if filtered_children:
                layer["layers"] = [self.node_to_json(child, reference_node) for child in filtered_children]

            if merged_fills:
                # Deduplicate before merging into the parent
                existing_fills = layer.get("style", {}).get("fills", [])
                all_fills = existing_fills + merged_fills
                seen = set()
                unique_fills = []
                for f in all_fills:
                    key = json.dumps(f, sort_keys=True)
                    if key not in seen:
                        seen.add(key)
                        unique_fills.append(f)
                if unique_fills:
                    if "style" not in layer:
                        layer["style"] = {}
                    layer["style"]["fills"] = unique_fills
        return layer

    # ── Image resource collection ───────────────────────────────────────

    def _collect_image_refs(self, data: Any) -> List[str]:
        """Recursively collect every image_ref path in the JSON output"""
        refs = []
        if isinstance(data, dict):
            if "image_ref" in data:
                refs.append(data["image_ref"])
            for v in data.values():
                refs.extend(self._collect_image_refs(v))
        elif isinstance(data, list):
            for item in data:
                refs.extend(self._collect_image_refs(item))
        return refs

    def _copy_images(self, image_refs: List[str], output_dir: Path):
        """Copy the referenced image files into resources/base/media/ under the output directory"""
        if not image_refs:
            return
        images_dir = self.temp_dir / "images"
        if not images_dir.exists():
            return
        media_dir = output_dir / "resources" / "base" / "media"
        media_dir.mkdir(exist_ok=True, parents=True)

        for ref in image_refs:
            # Look for a matching file in the images/ directory
            for src_file in images_dir.iterdir():
                if src_file.is_file() and (ref == src_file.name or ref in src_file.name):
                    dst = media_dir / src_file.name
                    if not dst.exists():
                        shutil.copy2(src_file, dst)
                    break

    # ── Main flow ────────────────────────────────────────────────────────

    def adjust_page_structure(self, page_data: Dict) -> Tuple[str, List[Tuple[str, Dict]]]:
        """Full per-page pipeline: build tree, remove invisible, correct text, optimize containers,
        restructure hierarchy, emit JSON

        Returns: (page_name, [(interface_name, interface_json), ...])
        """
        page_name = page_data.get("name", "Page")
        nodes = self.build_nodes_from_page(page_data)
        if not nodes or not nodes[0].children:
            return page_name, []

        page_node = nodes[0]

        nodes = self.remove_invisible_and_outside_nodes(nodes)
        nodes = self.adjust_text_nodes(nodes)
        nodes = self.optimize_node_positions(nodes)
        # Reparent valid top-level off-artboard layers under the artboard that covers them (this
        # fixes off-artboard components being silently dropped). It must run before
        # restructure_hierarchy: only after reparenting can the restructuring nest the dialog and
        # its background rectangle correctly by spatial containment.
        self._reparent_orphan_siblings(page_node)
        self.restructure_hierarchy(page_node)
        nodes = self.optimize_node_positions(nodes)

        interfaces = []
        for child in page_node.children:
            if child.is_interface:
                interface_json = self.node_to_json(child, reference_node=child)
                interfaces.append((child.name, interface_json))
        return page_name, interfaces

    def process_all_pages(self, output_dir: str = "output_json") -> List[Tuple[str, Dict]]:
        """Process all pages and return [(interface_name, interface_json), ...]

        After processing it automatically collects image references and copies them to
        resources/base/media/.
        """
        self.extract_sketch_file()
        self.design_name = Path(self.sketch_file_path).stem

        meta_data = self.load_meta_data()
        pages_and_artboards = meta_data.get("pagesAndArtboards", {})

        # If pagesAndArtboards is empty, fall back to the pages list in document.json
        if not pages_and_artboards:
            try:
                doc_path = self.temp_dir / "document.json"
                with open(doc_path, "r", encoding="utf-8") as f:
                    doc_data = json.load(f)
                doc_pages = doc_data.get("pages", [])
                for p in doc_pages:
                    ref = p.get("_ref", "")
                    # Format: "pages/{uuid}.json"
                    page_id = ref.replace("pages/", "").replace(".json", "")
                    if page_id:
                        pages_and_artboards[page_id] = {
                            "name": p.get("name", f"Page_{page_id[:8]}")
                        }
            except Exception as e:
                print(f"从 document.json 回退读取页面失败: {e}")

        output_path = Path(output_dir)
        output_path.mkdir(exist_ok=True, parents=True)

        all_interfaces = []
        for page_id in pages_and_artboards:
            try:
                page_data = self.load_page_data(page_id)
                page_name, interfaces = self.adjust_page_structure(page_data)
                for interface_name, interface_json in interfaces:
                    safe_name = "".join(
                        c for c in f"{page_name}_{interface_name}" if c.isalnum() or c in (" ", "-", "_")
                    ).strip()
                    file_path = output_path / f"{safe_name}.json"
                    with open(file_path, "w", encoding="utf-8") as f:
                        json.dump(interface_json, f, ensure_ascii=False, indent=2)
                    all_interfaces.append((interface_name, interface_json))
            except Exception as e:
                print(f"处理页面 {page_id} 时出错: {e}")

        # Collect image references and copy assets
        all_image_refs = []
        for _, interface_json in all_interfaces:
            all_image_refs.extend(self._collect_image_refs(interface_json))
        unique_refs = list(dict.fromkeys(all_image_refs))
        if unique_refs:
            self._copy_images(unique_refs, output_path)

        return all_interfaces

    def cleanup(self):
        """Clean up the extracted temp directory"""
        if self.temp_dir.exists():
            shutil.rmtree(self.temp_dir, ignore_errors=True)