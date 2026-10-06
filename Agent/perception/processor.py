"""Parsing-stage public interface: extract and repair component structure from a .sketch file.

PerceptionProcessor is the State 1 entry point; it drives SketchStructureAdjuster to:
1. unzip the .sketch file and load meta.json plus the page data;
2. build the Node tree and identify screens (artboard / symbolMaster / large group);
3. drop invisible and off-screen nodes, fix text sizes, optimize container positions,
   and rebuild the hierarchy;
4. emit the cleaned UI tree JSON.

Single-screen loop for now: only the first screen's result is kept.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from Agent.config import settings
from Agent.perception.adjuster import SketchStructureAdjuster
from Agent.perception.models import SpatialState

log = logging.getLogger(__name__)


def _select_interface(interfaces, design_image_path: str = ""):
    """Match the target artboard by design-image filename among multiple artboards.

    An artboard name (e.g. "iPhone 13 / 13 Pro - 1") and the image file stem
    (e.g. "iPhone 13 _ 13 Pro - 1") may use different separators (space, underscore,
    slash, ...), so both are normalized to plain alphanumerics before comparison.

    Match order: exact equality after normalization, then substring match, then the first
    artboard. When design_image_path is empty the first artboard is returned directly,
    which keeps single-artboard sketches working.
    """
    if not design_image_path:
        return interfaces[0]

    target = _normalize(Path(design_image_path).stem)

    # 1. exact match
    for name, interface_json in interfaces:
        if _normalize(name) == target:
            log.info("画板匹配(精确): %s", name)
            return name, interface_json

    # 2. substring match (artboard name and image stem are substrings of each other)
    for name, interface_json in interfaces:
        norm_name = _normalize(name)
        if target and norm_name and (target in norm_name or norm_name in target):
            log.info("画板匹配(包含): %s", name)
            return name, interface_json

    # 3. fall back to the first
    log.warning("未找到与 image %s 匹配的画板，回退取第一个: %s", design_image_path, interfaces[0][0])
    return interfaces[0]


def _normalize(s: str) -> str:
    """Normalize for artboard-name matching: strip separators, lower-case."""
    return "".join(c for c in s.lower() if c.isalnum())


class PerceptionProcessor:
    """State 1 public interface: extract and repair component structure from a .sketch file."""

    def __init__(self, config=None):
        self.config = config or settings

    def run(
        self,
        sketch_path: str,
        design_image_path: str = "",
        output_dir: Optional[str] = None,
    ) -> SpatialState:
        """
        Process a .sketch file and emit the cleaned UI tree JSON.

        Args:
            sketch_path: path to the .sketch file
            design_image_path: design screenshot path, used to match the target artboard
                by filename among multiple artboards
            output_dir: directory for intermediate artifacts; defaults to
                config.output_dir

        Returns:
            SpatialState(ui_tree=...)
        """
        out_dir = output_dir or self.config.output_dir
        out_path = Path(out_dir)
        out_path.mkdir(exist_ok=True, parents=True)

        adjuster = SketchStructureAdjuster(
            sketch_file_path=sketch_path,
            interface_min_width=self.config.interface_min_width,
            interface_min_height=self.config.interface_min_height,
            debug=self.config.debug_mode,
        )

        try:
            # the adjuster does it all: unzip, build the tree, drop invisible nodes,
            # fix text, rebuild the hierarchy, emit JSON
            interfaces = adjuster.process_all_pages(output_dir=str(out_path / "perception_json"))
        finally:
            adjuster.cleanup()  # clean up the unpacked temporary files

        if not interfaces:
            raise RuntimeError("未从 .sketch 文件中提取到任何界面")

        # match the target artboard by design-image filename; fall back to the first one
        # when no image is given or nothing matches (single-screen loop)
        interface_name, interface_json = _select_interface(interfaces, design_image_path)

        # The PageIR fact layer is built at the end of parsing. Construction is fully
        # local and writes a stable _page_ir_node_id back into the UI tree, so matching
        # can deep-copy it and attach semantics under the same ID, without regenerating
        # the original geometry from the abstracted code tree at the generation stage.
        from Agent.page_ir import build_source_page_ir
        page_ir = build_source_page_ir(interface_json, page_name=interface_name)

        # save the merged UI tree
        ui_tree_path = out_path / "ui_tree.json"
        with open(ui_tree_path, "w", encoding="utf-8") as f:
            json.dump(interface_json, f, ensure_ascii=False, indent=2)
        with open(out_path / "page_ir_source.json", "w", encoding="utf-8") as f:
            json.dump(page_ir, f, ensure_ascii=False, indent=2)
        with open(out_path / "page_ir.json", "w", encoding="utf-8") as f:
            json.dump(page_ir, f, ensure_ascii=False, indent=2)

        # Instance tree (see INSTANCE_TREE_IMPLEMENTATION.md): derive a visual instance
        # layer while keeping the original layer tree, for matching to consume first.
        # Pure local rules (no LLM); on failure or when disabled, instance_tree is None
        # and matching falls back to node-level matching, so the pipeline is not blocked.
        instance_tree_path = out_path / "instance_tree.json"
        instance_state: Optional[dict] = None
        if getattr(self.config, "instance_tree_enabled", True):
            from Agent.perception.instance_builder import build_instance_tree
            instance_state = build_instance_tree(
                interface_json,
                enabled=True,
                page_name=interface_name,
                debug=self.config.debug_mode,
            )
            if instance_state is not None:
                with open(instance_tree_path, "w", encoding="utf-8") as f:
                    json.dump(instance_state, f, ensure_ascii=False, indent=2)
                log.info("实例树已保存: %s (%d 实例)",
                         instance_tree_path, len(instance_state.get("instances", [])))

        # Visual reference image: a user screenshot wins; if absent, extract the Sketch
        # preview; otherwise synthesize one from the ui_tree. This lets the full pipeline
        # enter matching from a bare .sketch, and generation can use the same image as a
        # whole-page visual correction input.
        from Agent.perception.design_image import resolve_design_image
        resolved_image, image_source = resolve_design_image(
            sketch_path, design_image_path, interface_json, out_path,
        )
        design_media_dir = out_path / "perception_json" / "resources" / "base" / "media"
        return SpatialState(
            ui_tree=interface_json,
            instance_tree=instance_state,
            page_ir=page_ir,
            design_image_path=resolved_image,
            design_image_source=image_source,
            design_media_dirs=[str(design_media_dir.resolve())]
            if design_media_dir.is_dir() else [],
        )
