"""Data types for the perception module.

Defines the output type of State 1 (design-parsing structural repair).
SpatialState carries the cleaned UI tree JSON and an optional derived instance
tree (the instance layer is the intermediate representation that links the
parsing and matching stages, produced by local rules only). When the instance
tree is missing or None, matching falls back to node-level matching.
The design screenshot is optional; the parser accepts a user screenshot, a
Sketch preview, or a structurally synthesized image, and forwards the resulting
visual reference path along with SpatialState to the matching and generation
stages.
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SpatialState:
    """State 1 output: cleaned node tree

    Attributes:
        ui_tree: structure-repaired UI tree JSON (a dict whose keys include
            name/_class/x/y/width/height/layers/_source)
        instance_tree: optional. Instance tree derived from ui_tree
            (schema_version/instances/relations/unassigned_node_ids). None means
            the instance layer is disabled or failed to build, and matching
            falls back to node-level matching without interrupting the pipeline.
    """
    ui_tree: dict
    instance_tree: Optional[dict] = None
    page_ir: dict = field(default_factory=dict)
    design_image_path: str = ""
    design_image_source: str = ""
    design_media_dirs: list[str] = field(default_factory=list)
