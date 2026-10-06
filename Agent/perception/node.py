"""Node class: records the coordinates, hierarchy level and raw layer data of a UI tree node

Node is the core data structure of the parsing module, used by
SketchStructureAdjuster to build and manipulate the UI tree. Each Node
maintains two coordinate systems:
- absolute coordinates (abs_x, abs_y): relative to the page origin
- relative coordinates (rel_x, rel_y): relative to the parent node

The two systems are converted via update_absolute_from_relative /
update_relative_from_absolute. After restructuring the hierarchy these
methods must be called to recompute coordinates.
"""

from typing import Dict, List, Optional, Tuple


class Node:
    """A UI tree node maintaining both absolute and relative coordinates,
    used for structural repair in the parsing stage"""

    def __init__(
        self,
        data: dict,
        parent=None,
        parent_abs_coords: Tuple[float, float] = (0, 0),
        original_layer: Optional[Dict] = None,
        interface_min_width: int = 200,
        interface_min_height: int = 200,
    ):
        """Initialize a node

        Args:
            data: node attribute dict (name, guid, rel_x, rel_y, width, height, visible)
            parent: parent node
            parent_abs_coords: absolute coordinates of the parent, used to compute
                this node's absolute coordinates
            original_layer: raw Sketch layer data, retained for later style extraction
            interface_min_width: minimum width threshold for interface detection
            interface_min_height: minimum height threshold for interface detection
        """
        self.name = data.get("name", "")
        self.guid = data.get("guid", "")

        # Relative coordinates (relative to the parent node)
        self.rel_x = data.get("rel_x", data.get("x", 0))
        self.rel_y = data.get("rel_y", data.get("y", 0))

        # Absolute coordinates (relative to the page origin) = parent absolute + current relative
        self.abs_x = parent_abs_coords[0] + self.rel_x
        self.abs_y = parent_abs_coords[1] + self.rel_y

        self.width = data.get("width", 0)
        self.height = data.get("height", 0)
        self.visible = data.get("visible", True)
        self.children: List[Node] = []
        self.parent = parent

        # Raw layer data (keeps the original Sketch info, used for style extraction and JSON output)
        self.original_layer = original_layer
        self.layer_class = original_layer.get("_class", "") if original_layer else ""
        self.has_clipping_mask = (
            original_layer.get("hasClippingMask", False) if original_layer else False
        )

        # Interface flag (set by SketchStructureAdjuster)
        self.is_interface = False
        # Overlay reparented from outside the artboard (dialog/popup assets): kept as a
        # direct child of the artboard during restructure so it neither absorbs nor is
        # absorbed by elements outside its subtree (see adjuster._reparent_orphan_siblings)
        self._is_overlay = False
        # Visual visibility: whether the layer has visual styles such as fills/borders/shadows
        self.is_visually_visible = self._check_visual_visibility(original_layer)
        # Protected node: an interface node or a visually visible node, never removed
        # by the optimizations
        self.is_protected = self.is_interface or self.is_visually_visible

        # Boundary helper attributes
        self.right = self.abs_x + self.width
        self.bottom = self.abs_y + self.height
        self.processed = False  # Restructure flag preventing repeated processing

        self._interface_min_width = interface_min_width
        self._interface_min_height = interface_min_height

    @staticmethod
    def _check_visual_visibility(layer: Optional[Dict]) -> bool:
        """Check the visual visibility of a layer (whether it has enabled
        fills/borders/shadows/innerShadows/blurs)"""
        if not layer or "style" not in layer:
            return False
        style = layer.get("style", {})
        for key in ["fills", "borders", "shadows", "innerShadows", "blurs"]:
            for item in style.get(key, []):
                if item.get("isEnabled", True):
                    return True
        return False

    def update_absolute_from_relative(self):
        """Recompute absolute coordinates from relative coordinates (recursively
        updates all children)

        Used after restructuring the hierarchy when rel_x/rel_y have changed and the
        abs coordinates must be re-derived.
        """
        if self.parent:
            self.abs_x = self.parent.abs_x + self.rel_x
            self.abs_y = self.parent.abs_y + self.rel_y
        else:
            self.abs_x = self.rel_x
            self.abs_y = self.rel_y
        self.right = self.abs_x + self.width
        self.bottom = self.abs_y + self.height
        for child in self.children:
            child.update_absolute_from_relative()

    def update_relative_from_absolute(self):
        """Recompute relative coordinates from absolute coordinates (not recursive)

        Used after the parent changes, to update this node's offset relative to the parent.
        """
        if self.parent:
            self.rel_x = self.abs_x - self.parent.abs_x
            self.rel_y = self.abs_y - self.parent.abs_y
        else:
            self.rel_x = self.abs_x
            self.rel_y = self.abs_y

    def update_bounds_from_children(self) -> bool:
        """Shrink this node's size to its children's bounds (for container optimization)

        Only non-protected nodes are shrunk (nodes with is_protected=True keep their original size).
        Returns: whether the position changed (abs_x or abs_y changed)
        """
        if not self.children or self.is_protected:
            return False
        min_x = float("inf")
        min_y = float("inf")
        max_right = float("-inf")
        max_bottom = float("-inf")
        for child in self.children:
            if child.visible:
                min_x = min(min_x, child.abs_x)
                min_y = min(min_y, child.abs_y)
                max_right = max(max_right, child.abs_x + child.width)
                max_bottom = max(max_bottom, child.abs_y + child.height)
        if min_x == float("inf"):
            return False
        old_abs_x, old_abs_y = self.abs_x, self.abs_y
        self.abs_x = min_x
        self.abs_y = min_y
        self.width = max_right - min_x
        self.height = max_bottom - min_y
        self.right = self.abs_x + self.width
        self.bottom = self.abs_y + self.height
        self.update_relative_from_absolute()
        return old_abs_x != self.abs_x or old_abs_y != self.abs_y

    def update_children_relative_coords(self):
        """Recursively update the relative coordinates of all descendant nodes"""
        for child in self.children:
            child.update_relative_from_absolute()
            child.update_children_relative_coords()
