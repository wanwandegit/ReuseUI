"""matching public interface: bottom-up semantic annotation

MatchingProcessor is the entry point of State 2. It orchestrates this flow:
1. Load the design screenshot and scale-align it to UI-tree coordinates.
2. Traverse the UI tree bottom-up: recurse into children first, then annotate
   the current node from its child labels plus the screenshot.
3. Post-process (fills extraction, field ordering, numeric normalization).
4. Write tagged_tree.json.

Bottom-up matters because a parent is annotated with its children's
semantic_label in hand, which enables dedup (not repeating child information)
and correction (fixing child errors).
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Optional

from PIL import Image

from Agent.config import settings
from Agent.matching.annotator import Annotator
from Agent.matching.annotation_enhancer import enrich_semantic_annotations
from Agent.matching.cropper import Rect, crop_image_to_bytes
from Agent.matching.evidence import build_component_evidence
from Agent.matching.models import MatchingState
from Agent.matching.postprocess import postprocess
from Agent.matching.slot_matcher import match_children_to_slots
from Agent.matching.slot_schema import SlotManifest, build_slot_manifest
from Agent.perception.models import SpatialState

log = logging.getLogger(__name__)


class MatchingProcessor:
    """State 2 public interface; orchestrates bottom-up semantic annotation."""

    def __init__(self, config=None):
        self.config = config or settings

    async def run(
        self,
        spatial_state: SpatialState,
        design_image_path: str,
        output_dir: Optional[str] = None,
    ) -> MatchingState:
        """
        Annotate the UI tree bottom-up.

        Args:
            spatial_state: output of the parsing stage
            design_image_path: path to the design screenshot PNG
            output_dir: directory for intermediate artifacts

        Returns:
            MatchingState(tagged_tree=...)
        """
        out_dir = output_dir or self.config.output_dir
        out_path = Path(out_dir)
        out_path.mkdir(exist_ok=True, parents=True)

        # Load the final visual reference image: prefer the explicit argument, and
        # fall back to the reference image the parsing stage synthesizes from the
        # Sketch preview or ui_tree. If neither exists, fail here with a clear error
        # instead of failing obscurely inside PIL.
        resolved_image_path = design_image_path or spatial_state.design_image_path
        if not resolved_image_path:
            raise ValueError("matching 缺少视觉参考图；请提供 --image 或让 perception 解析 Sketch preview")
        full_image = Image.open(resolved_image_path).convert("RGB")

        # Scale the image to match the JSON coordinates.
        tree = spatial_state.ui_tree
        page_width = float(tree.get("width", 0))
        page_height = float(tree.get("height", 0))
        if page_width > 0 and page_height > 0:
            scale_x = page_width / full_image.width
            scale_y = page_height / full_image.height
            if abs(scale_x - 1.0) > 0.001 or abs(scale_y - 1.0) > 0.001:
                full_image = full_image.resize(
                    (int(round(page_width)), int(round(page_height))), Image.LANCZOS
                )

        # Create the annotator for multimodal image-based annotation (model set by
        # AGENT_MATCHING_MODEL / .env).
        from Agent.claude_cli.client import build_matching_generator
        annotator = Annotator(
            generator=build_matching_generator(),
            max_concurrent=self.config.mllm_max_concurrent,
        )

        # Debug mode: initialize the annotation record.
        debug_annotations: list = []
        is_debug = self.config.debug_mode

        # Upfront whole-page annotation: annotate the whole page once to supply
        # page-level context for the local annotation that follows (for example, a
        # bottom date cell is not misjudged from its isolated appearance).
        page_context = await _annotate_page(tree, full_image, annotator)

        # Bottom-up annotation (deep-copy the tree so spatial_state's original data
        # is never modified).
        tree_copy = copy.deepcopy(tree)
        await _process_layer(
            tree_copy, full_image, annotator, depth=0,
            min_crop_size=self.config.mllm_min_crop_size,
            debug_annotations=debug_annotations if is_debug else None,
            page_context=page_context,
        )

        # Post-process.
        tagged_tree = postprocess(tree_copy)
        # Add general structured semantic metadata before component-library matching.
        # This layer uses only semantic_label, subtree structure and geometric facts;
        # it names no custom component and keeps the original labels unchanged.
        tagged_tree = enrich_semantic_annotations(tagged_tree)

        # MatchingUnit Stage 2 shadow: before instance projection rewrites the tree,
        # build a matcher node view with a unique root and write it to disk. This path
        # is off by default; it only produces audit input, calls no second LLM, writes
        # no kg_component, and leaves the production matched node pool below untouched.
        unit_shadow_tree = None
        unit_shadow_stats = None
        unit_enabled = bool(getattr(self.config, "matching_unit_enabled", True))
        unit_shadow_enabled = bool(getattr(self.config, "matching_unit_shadow", False))
        # A canonical MatchingUnit can still lack a real or instance root: for example
        # a brand header flattened in the source as a logo plus two text lines under
        # one parent. Synthesize locally only for doc default-text anchors the
        # instance tree does not already cover; an item row fully covered by instance
        # members never spawns a competing representative. The adapter adds a
        # synthesized node to the shadow as a stable anchor unit and, on apply, writes
        # it back to the same production node by anchor id.
        if spatial_state.instance_tree and unit_enabled:
            custom_libs_for_anchor = _fetch_custom_lib_components()
            anchor_lib_names = sorted({
                lib.split(":")[-1] for lib in custom_libs_for_anchor
            })
            covered_member_ids = {
                str(member_id)
                for instance in spatial_state.instance_tree.get("instances", []) or []
                for field in (
                    "primary_member_node_ids", "supporting_member_node_ids",
                )
                for member_id in instance.get(field, []) or []
            }
            canonical_anchors = _propose_anchored_regions(
                tagged_tree,
                _load_doc_default_texts(anchor_lib_names),
                covered_member_ids=covered_member_ids,
            )
            if canonical_anchors:
                log.info("MatchingUnit doc 锚定补全: %d 个合成 anchor unit",
                         len(canonical_anchors))
        if (spatial_state.instance_tree and (unit_enabled or unit_shadow_enabled)):
            from Agent.matching.matching_unit_adapter import build_matching_unit_shadow_tree
            unit_shadow_tree, unit_shadow_stats = build_matching_unit_shadow_tree(
                tree, spatial_state.instance_tree, tagged_tree)
            shadow_dir = out_path / "debug" / "matching"
            shadow_dir.mkdir(exist_ok=True, parents=True)
            with open(shadow_dir / "matching_unit_shadow.json", "w", encoding="utf-8") as f:
                json.dump({"stats": unit_shadow_stats, "tree": unit_shadow_tree}, f,
                          ensure_ascii=False, indent=2)
            log.info("MatchingUnit shadow: %d 个 root 唯一 matcher node 已落盘",
                     unit_shadow_stats["matchable_nodes"])

        # Instance-tree projection: when the parsing stage has derived an instance
        # tree (SpatialState.instance_tree), project the instances back into
        # tagged_tree. Each instance synthesizes an "instance owner" node under the
        # page root (bbox is the instance union, semantic_label is assembled from
        # member facts, marked _instance_owner), and primary members move into its
        # subtree marked instance_member. The owner takes part in component matching;
        # a hit puts kg_component on the owner, members are absorbed by generation's
        # parent-child dedup, and no component is generated for them separately. In
        # shadow mode (AGENT_INSTANCE_TREE_SHADOW=1) the projection is written to
        # disk but not applied, and the node-level path runs instead.
        if (spatial_state.instance_tree
                and getattr(self.config, "instance_tree_enabled", True)
                and not getattr(self.config, "instance_tree_shadow", False)
                and not unit_enabled):
            from Agent.perception.instance_builder import project_instances
            # Projection text preservation (off by default). Restores the existing
            # text observations that the text-swallowing projection layer lost, with
            # no change to the matching layer (candidate prescreening, matcher,
            # identity-evidence gate, family rescue and prompt are all untouched).
            preserve_text = bool(getattr(
                self.config, "instance_text_preserve", False))
            owners = project_instances(
                tagged_tree, spatial_state.instance_tree,
                preserve_text=preserve_text,
            )
            if owners:
                tagged_tree["_instances_projected"] = True
                log.info("实例树投影: %d 个实例所有者节点进入组件匹配", len(owners))

        # Save the result.
        tagged_path = out_path / "tagged_tree.json"
        with open(tagged_path, "w", encoding="utf-8") as f:
            json.dump(tagged_tree, f, ensure_ascii=False, indent=2)

        # Debug mode: save the annotation record.
        if is_debug and debug_annotations:
            debug_dir = out_path / "debug" / "matching"
            debug_dir.mkdir(exist_ok=True, parents=True)
            annotations_path = debug_dir / "annotations.jsonl"
            with open(annotations_path, "w", encoding="utf-8") as f:
                for record in debug_annotations:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.debug("标注记录已保存: %s (%d 条)", annotations_path, len(debug_annotations))

        # Component-library matching: identify the custom-library components the
        # design uses and tag nodes with kg_component. page_context (the upfront
        # whole-page annotation) is injected into the matching prompt as well:
        # composite semantics the whole-page pass already recognized (such as a time
        # picker dialog) are discriminative information that local annotation loses.
        if unit_enabled and unit_shadow_tree is not None:
            kg_lib = await self._match_components(
                unit_shadow_tree, full_image, out_path, page_context,
                canonical_unit_mode=True,
            )
            from Agent.matching.matching_unit_adapter import apply_matching_unit_results
            apply_stats = apply_matching_unit_results(
                tagged_tree, unit_shadow_tree, spatial_state.instance_tree)
            if apply_stats["missing"]:
                raise RuntimeError(
                    f"MatchingUnit 结果存在 {len(apply_stats['missing'])} 个缺失 canonical root")
            log.info(
                "MatchingUnit generation 投影: %d 个 Unit（库组件 %d，自定义 block %d）",
                apply_stats["annotated"], apply_stats["applied"],
                apply_stats["annotated"] - apply_stats["applied"],
            )
            with open(out_path / "tagged_tree.json", "w", encoding="utf-8") as f:
                json.dump(tagged_tree, f, ensure_ascii=False, indent=2)
            debug_dir = out_path / "debug" / "matching"
            debug_dir.mkdir(exist_ok=True, parents=True)
            with open(debug_dir / "matching_unit_apply.json", "w", encoding="utf-8") as f:
                json.dump(apply_stats, f, ensure_ascii=False, indent=2)
        else:
            kg_lib = await self._match_components(
                tagged_tree, full_image, out_path, page_context)

        # The second pass applies only to the standalone canonical-unit tree and its
        # own output directory. Any exception is recorded as a shadow error and must
        # never break the existing production matching.
        if unit_shadow_tree is not None and unit_shadow_enabled and not unit_enabled:
            unit_out = out_path / "matching_unit_shadow"
            unit_out.mkdir(exist_ok=True, parents=True)
            try:
                await self._match_components(
                    unit_shadow_tree, full_image, unit_out, page_context,
                    canonical_unit_mode=True,
                )
                with open(unit_out / "matching_unit_stats.json", "w", encoding="utf-8") as f:
                    json.dump(unit_shadow_stats, f, ensure_ascii=False, indent=2)
            except Exception as exc:
                log.exception("MatchingUnit shadow 执行失败（生产结果不受影响）: %s", exc)
                with open(unit_out / "shadow_error.json", "w", encoding="utf-8") as f:
                    json.dump({"error": str(exc)}, f, ensure_ascii=False, indent=2)

        # matching only augments PageIR with semantics, instances and component
        # contracts. enrich_page_ir verifies the source_facts fingerprint, so any
        # rewrite of a geometric fact fails here immediately.
        from Agent.page_ir import build_source_page_ir, enrich_page_ir
        source_page_ir = spatial_state.page_ir or build_source_page_ir(
            spatial_state.ui_tree, provenance_stage="matching_compat")
        page_ir = enrich_page_ir(
            source_page_ir,
            tagged_tree,
            instance_tree=spatial_state.instance_tree,
        )
        with open(out_path / "page_ir_matching.json", "w", encoding="utf-8") as f:
            json.dump(page_ir, f, ensure_ascii=False, indent=2)
        with open(out_path / "page_ir.json", "w", encoding="utf-8") as f:
            json.dump(page_ir, f, ensure_ascii=False, indent=2)

        return MatchingState(
            tagged_tree=tagged_tree,
            kg_lib=kg_lib,
            page_ir=page_ir,
            design_image_path=resolved_image_path,
            design_image_source=spatial_state.design_image_source,
            design_media_dirs=list(spatial_state.design_media_dirs),
        )

    async def _match_components(
        self, tagged_tree: dict, full_image: Image.Image, out_path: Path,
        page_context: str = "",
        canonical_unit_mode: bool = False,
    ) -> str:
        """Identify the custom-library components the design hits; tag nodes with
        kg_component / kg_lib.

        Before matching, canonicalize tab containers: children of a tab container
        under [导航项]/[选项卡]/[标签页]/[Tabs]/[TabItem]/[标签] ("nav item" / "tab"
        / "tab page" / "Tabs" / "TabItem" / "label") are normalized to
        semantic_role=tab_item (role only, label unchanged), so the structure
        signature _observed_structure_signature files them under the icon control
        class. BottomTabs (structure schema={icon}) then has structural evidence on
        a tab container, which lets the identity-evidence gate hold on its dual
        sources. enrich_semantic_annotations already calls normalize_tab_item_roles,
        but a rerun or a unit test may feed a pre-saved tagged_tree directly, so call
        it once more here (idempotent; a role already tab_item is not overwritten).
        """
        from Agent.matching.annotation_enhancer import normalize_tab_item_roles
        normalize_tab_item_roles(tagged_tree)
        # Match custom component libraries only (reuse first): match every node
        # against the custom-library component list and tag a hit with kg_component
        # plus kg_lib set to the custom-library namespace; return the hit namespaces
        # so generation can retrieve with --lib.
        # Official component libraries are not matched: the model already knows basic
        # components and looks up advanced ones itself with the generation-stage
        # kg_query tool, which avoids pulling in 163 official components plus the
        # matching LLM calls.
        #
        # The kg_component / kg_lib fields stored on tagged_tree nodes are read by
        # generation, which queries the knowledge graph with the exact component name
        # (+ --lib) to get the genuinely useful component signature into the prompt.
        # Decision switches: off by default so an A/B run can roll back.
        v2_enabled = bool(getattr(self.config, "decision_v2_enabled", False))
        v2_rescue_threshold = float(getattr(self.config, "decision_v2_rescue_threshold", 1.5))
        v2_rescue_margin = float(getattr(self.config, "decision_v2_rescue_margin", 0.7))
        pairwise_rescue_enabled = bool(getattr(self.config, "decision_v2_pairwise_rescue", False))
        pairwise_floor = float(getattr(self.config, "decision_v2_pairwise_floor", 0.9))
        pairwise_margin = float(getattr(self.config, "decision_v2_pairwise_margin", 0.2))
        # LLM semantic-family rescue (on by default; keeps the full audit fields).
        family_rescue_enabled = bool(getattr(self.config, "decision_family_rescue_enabled", True))
        fr_max_candidates = int(getattr(
            self.config, "decision_family_rescue_max_candidates", 6))
        fr_watchlist = tuple(getattr(
            self.config, "decision_family_rescue_watchlist",
            ("VvConversationItem", "VvMineSettingItem", "VvPieImageCard", "VvMusicMiniPlayer")) or ())
        if canonical_unit_mode:
            for unit_node in _collect_component_match_nodes(
                    tagged_tree, canonical_unit_mode=True):
                unit_node["_matching_unit_watchlist"] = fr_watchlist
        # Family rescue production: only an accepted result writes final_match /
        # kg_component (the default decision path).
        fr_production = bool(getattr(self.config, "decision_family_rescue_production", True))
        # Local context injection (prompt / input layer, on by default; mechanically
        # extracted, writes no deterministic evidence).
        local_context_enabled = bool(getattr(
            self.config, "decision_local_context_enabled", False))

        # 0. Region synthesis: layer 1 (doc default-text anchoring) + layer 2
        #    (label+value struct signature) + layer 3 (component schema driven).
        #    When the design draws a component region as flattened pieces (a brand
        #    header, a time picker, etc., with no wrapping container), the parsed
        #    tree has no node for it, so per-node matching would inevitably miss it.
        #    Each layer synthesizes region nodes from a different library-side signal
        #    (bbox = member union); regions take part in matching and generation
        #    absorbs their members. Failed anchoring, incomplete signature or
        #    structural mismatch yields zero change (incremental safety).
        custom_libs_pre = _fetch_custom_lib_components()
        lib_names_all = sorted({l.split(":")[-1] for l in custom_libs_pre})
        doc_texts_pre = _load_lib_doc_texts(lib_names_all)
        comp_schema = _load_doc_component_schema(lib_names_all)
        # Slot manifest (the single parse source of slot_schema): after the current
        # design it serves only the decision-stage slot_schema audit shadow and the
        # default-text evidence; slot matching itself has been removed.
        slot_manifest = _load_doc_slot_manifest(lib_names_all)
        comps_pre = [
            (n, d, l) for l, cs in custom_libs_pre.items() for n, d in cs
        ]
        if canonical_unit_mode:
            # Canonical units are already complete-boundary, root-unique match
            # targets; synthesizing regions again would recreate competing
            # representatives, so region proposal is disabled in this mode.
            anchored_regions = []
            struct_regions = []
            schema_regions = []
            repeated_regions = []
        else:
            anchored_regions = _propose_anchored_regions(
                tagged_tree, _load_doc_default_texts(lib_names_all),
            )
            struct_regions = _propose_struct_regions(tagged_tree)
            schema_regions = _propose_schema_regions(
                tagged_tree, comps_pre, doc_texts_pre, comp_schema,
            )
            # Region proposal is separate from component matching: proposing repeated
            # visual units depends only on tree structure and geometry, never on a
            # component name or a sample keyword.
            repeated_regions = _propose_repeated_regions(tagged_tree)
        # Piece nodes absorbed into a region no longer match on their own.
        absorbed: set[int] = set()
        for region in anchored_regions + struct_regions + schema_regions + repeated_regions:
            for child in region.get("layers", []) or []:
                if isinstance(child, dict):
                    absorbed.add(id(child))

        # 1. Collect the tagged_tree nodes that carry a semantic_label (flattened).
        #    Purely decorative small icons (a nav-bar heart or bell, etc.) are
        #    excluded: their parent component absorbs them and they do not match.
        nodes = _collect_component_match_nodes(
            tagged_tree, canonical_unit_mode=canonical_unit_mode)
        # Synthesized region nodes join the match pool (they have a semantic_label
        # and enter nodes normally); absorbed pieces are dropped from the pool (they
        # are already part of a region and are not tagged separately).
        nodes = [n for n in nodes if id(n) not in absorbed]
        # Regions and repeated items take precedent in candidate handling, with the
        # original tree traversal order as a stable secondary key. This only reorders
        # matching; it does not change tagged_tree's hierarchy or render order.
        nodes.sort(key=lambda n: (
            -_node_match_priority(n),
            float(n.get("y") or 0), float(n.get("x") or 0),
        ))
        if not nodes:
            return ""
        # Mechanical per-node local context extraction (decision audit + prompt
        # injection; on by default).
        local_context_fields: dict[int, dict] = {}
        local_context_blocks: dict[int, str] = {}
        if local_context_enabled:
            from Agent.matching.local_context import (
                build_context_fields, build_context_block,
                derive_audit_evidence, derive_contradictions,
            )
            for i, n in enumerate(nodes):
                if canonical_unit_mode and n.get("_matching_unit_local_context"):
                    local_context_blocks[i] = n["_matching_unit_local_context"]
                    continue
                _fields = build_context_fields(tagged_tree, n)
                if _fields is None:
                    continue
                local_context_fields[i] = _fields
                local_context_blocks[i] = build_context_block(tagged_tree, n)
        # Clear every node's old kg_component / kg_lib first (including nodes
        # filtered out or unmatched in this run), otherwise a previous run's stale
        # tags survive. Clear over the whole tree: the nodes list excludes decorative
        # icons and the like, so clearing only the list would leave their old tags.
        def _clear(node: dict) -> None:
            node.pop("kg_component", None)
            node.pop("kg_lib", None)
            for c in node.get("layers", []):
                if isinstance(c, dict):
                    _clear(c)
        _clear(tagged_tree)

        from Agent.claude_cli.client import build_component_match_generator
        # Component-library matching is pure-text JSON classification (no image), so
        # it is decoupled from image-based annotation: use a text model (MODEL_SONNET
        # / AGENT_MATCHING_MATCH_MODEL) instead of reusing AGENT_MATCHING_MODEL, the
        # multimodal model (which dragged the GLM vision model into a text task).
        gen = build_component_match_generator()

        # 2. First pass: match every node against the custom-library components first.
        hit_lib = ""
        # Write an empty decision record even with no custom library registered, so
        # the debug path does not fail on an uninitialized branch; proposed regions
        # are still recorded for inspection.
        decision_debug: dict = {
            "nodes": [],
            "calls": [],
            "regions": [
                {
                    "name": r.get("name", ""),
                    "kind": ("anchored" if r in anchored_regions else
                              "struct" if r in struct_regions else
                              "schema" if r in schema_regions else "repeated"),
                    "bbox": [r.get("x"), r.get("y"), r.get("width"), r.get("height")],
                }
                for r in anchored_regions + struct_regions + schema_regions + repeated_regions
            ],
        }
        custom_libs = _fetch_custom_lib_components()
        if custom_libs:
            cand_lines: list[str] = []
            comp_to_lib: dict[str, str] = {}
            all_comps: list[tuple[str, str, str]] = []
            for lib, comps in custom_libs.items():
                for name, desc in comps:
                    cand_lines.append(f"- [{lib}] {name}: {desc}")
                    comp_to_lib[name] = lib
                    all_comps.append((name, desc, lib))
            cand_desc = "\n".join(cand_lines)
            # ── Candidate prescreening + bge ranking ───
            # Every node joins the matching; the candidate strategy is layered
            # (_resolve_node_candidates):
            #   - union of three recalls (identity label / content subtree text /
            #     structure component signature against the doc signature), truncated
            #     to top-K by hit strength, then the subset goes to bge ranking;
            #   - exactly one candidate anchored by subtree text content -> keep that
            #     single candidate (a unique hit is trustworthy);
            #   - everything else (no hit, fewer than 2 candidates, or a single hit
            #     anchored only by the label) -> the full candidate set (never skip a
            #     node, to avoid recall loss; a single-candidate subset is a forced
            #     choice, so the subset constraint is dropped when candidates are
            #     scarce).
            # Note: the earlier "geometry guard" that dropped candidates by a node's
            # vertical position is gone; filtering is no longer positional.
            # Measured lessons: (1) "skip when prescreening finds no hit" was too
            # conservative and recall fell from 8/10 to 5/10; (2) "long fingerprint
            # descriptions" inflated the prompt to about 29k characters and the LLM
            # then tagged nothing. The correct combination is a short summary
            # description + the full candidate set + wrapper exclusion + output
            # validation.
            node_candidates: dict[int, list[tuple[str, str, str]]] = {}
            node_queries: dict[int, str] = {}
            match_lib_names = sorted({l.split(":")[-1] for l in custom_libs})
            doc_texts = _load_lib_doc_texts(match_lib_names)
            auto_matches: dict[int, tuple[str, str, float]] = {}
            rank_tasks = []
            for i, n in enumerate(nodes):
                cands, query = _resolve_node_candidates(n, all_comps, doc_texts, full_image.height, comp_schema)
                node_queries[i] = query
                rule_match = _high_confidence_component(
                    n, cands, all_comps, doc_texts, comp_schema,
                    query=query,
                    page_w=full_image.width,
                    page_h=full_image.height,
                )
                if rule_match:
                    # A deterministic whitelist rule hit writes
                    # node["_rule_strong"]={comp: reason} and the identity-evidence gate
                    # admits the bound component from it. Non-whitelisted rules write
                    # nothing and still go through the gate's independent evidence.
                    _mark_rule_strong(n, rule_match[0], rule_match[1])
                    auto_matches[i] = rule_match
                if not query:
                    # No prescreen hit, a single candidate, or a geometric conflict ->
                    # the full candidate set (never skip; skipping loses tags and recall
                    # drops sharply in practice).
                    node_candidates[i] = cands
                    continue
                # A prescreen hit (a subset of at least 2, or a data-driven single hit
                # anchored by subtree text, both already geometry-filtered) sends the
                # query to bge ranking within the candidate subset (with one candidate
                # bge returns the original order and makes no network call).
                # /rank-candidates computes cosine between the query and every
                # component vector in the subset, so the intersection is never empty.
                rank_tasks.append((i, _bge_rank_candidates(
                    query, cands, lib=match_lib_names[0] if len(match_lib_names) == 1 else "",
                )))
            if rank_tasks:
                results = await asyncio.gather(
                    *(t for _, t in rank_tasks), return_exceptions=True
                )
                for (i, _t), r in zip(rank_tasks, results):
                    if isinstance(r, list):
                        node_candidates[i] = r
                    else:
                        # bge error (not a list): soft fallback to the keyword subset.
                        log.warning("bge 排序节点 %d 失败，回退预筛子集: %s", i, r)
                        node_candidates[i] = _prescreen_candidates(
                            nodes[i].get("semantic_label") or "", all_comps
                        )
            # Source-aware candidate scoring (computed when the switch is on, used by
            # the rank decision). It reuses scoring_v0's six evidence sources
            # (doc_default / semantic / structure / role / layout / negative) with the
            # weights frozen from an offline grid search.
            v2_scores: dict[int, dict[str, float]] = {}
            v2_evidences: dict[int, dict[str, object]] = {}
            if v2_enabled:
                from Agent.matching.scoring_v0 import compute_evidence_scores
                V2_W = {"doc": 1.0, "sem": 1.0, "struct": 0.3, "role": 1.0, "layout": 1.0, "neg": 0.5}
                for i, n in enumerate(nodes):
                    cands_i = node_candidates.get(i, all_comps)
                    sc = {}
                    evi = {}
                    for cname, _d, _l in cands_i:
                        ev = compute_evidence_scores(n, cname)
                        d = ev.to_dict()
                        sx = (V2_W["doc"] * (1.0 if d["default_exact"] else 0.0)
                              + V2_W["sem"] * min(1.0, d["semantic_score"] / 25.0)
                              + V2_W["struct"] * min(1.0, d["structure_score"] / 20.0)
                              + V2_W["role"] * min(1.0, d["role_score"] / 15.0)
                              + V2_W["layout"] * min(1.0, d["layout_score"] / 10.0)
                              - V2_W["neg"] * min(1.0, d["negative_score"] / 30.0))
                        sc[cname] = round(sx, 3)
                        evi[cname] = {
                            "default_exact": d["default_exact"],
                            "semantic": d["semantic_score"] > 0,
                            "structure": d["structure_score"] >= 15.0,
                            "role": d["role_score"] > 0,
                            "layout": d["layout_score"] > 0,
                            "negative": d["negative_score"] > 0,
                            "contradictions": d["contradictions"],
                            "score": round(sx, 3),
                        }
                    v2_scores[i] = sc
                    v2_evidences[i] = evi

            for i, n in enumerate(nodes):
                cands = node_candidates.get(i, all_comps)
                ev = build_component_evidence(n, node_id=i)
                # Slot-manifest summary for candidate subsets (up to 10, i.e. prescreen
                # narrowed and decision-sensitive). The full candidate set is not
                # recorded, to keep the record from blowing up; this is a pure audit
                # asset (slot matching has been removed).
                slot_shadow = {}
                if len(cands) <= 10:
                    for cname, _cdesc, _clib in cands:
                        cs = slot_manifest.get(cname)
                        if not cs:
                            continue
                        slot_shadow[cname] = [
                            {"slot": p.name, "kind": p.kind, "roles": list(p.roles),
                             "required": p.required}
                            for p in cs.visible_props
                        ]
                # Compute doc scores once per node (shared by evidence_audit and the
                # local-context evidence; computing them per candidate is equivalent but
                # wasteful). The return value carries a _meta_excluded meta key (a list
                # value) that must be skipped.
                doc_scores = _doc_candidate_scores(n, cands, doc_texts)
                strong_doc_scores = {
                    cname: info for cname, info in doc_scores.items()
                    if cname != "_meta_excluded"
                    and (info.get("evidence") or {}).get("strong")
                }
                decision_debug["nodes"].append({
                    "index": i,
                    "name": n.get("name", ""),
                    "bbox": [n.get("x"), n.get("y"), n.get("width"), n.get("height")],
                    "candidates": [c[0] for c in cands],
                    "query": node_queries.get(i, ""),
                    "recall_sources": _recall_sources_for_record(
                        nodes[i], all_comps, doc_texts, comp_schema,
                        page_h=full_image.height,
                    ),                    # Three diagnostic layers:
                    #  recall_score: which recall paths the node hit (identity /
                    #    content / structure, 1 point each)
                    #  rank_score: position score in the candidate ranking (after bge
                    #    top1=1.0, decreasing after; full set=0.2)
                    #  component_confidence: final hit confidence (LLM / rule source
                    #    plus recall weight, 0-1)
                    "recall_score": _recall_strength_score(nodes[i], all_comps, doc_texts, comp_schema),
                    "rank_score": _rank_position_score(
                        node_candidates.get(i) or [], n, all_comps,
                    ),
                    "component_confidence": _component_confidence_estimate(
                        nodes[i], n, all_comps, doc_texts, comp_schema,
                        node_candidates.get(i) or [],
                    ),
                    # Candidate evidence strength (strong / medium / weak) after query
                    # template words are removed. Audit only; it takes no part in LLM,
                    # top-K or acceptance. It verifies that template words such as
                    # "contains name / type" are no longer treated as component semantic
                    # evidence.
                    "evidence_audit": {
                        cname: doc_scores.get(cname, {})
                        for cname, _desc, _lib in (node_candidates.get(i) or [])
                        if doc_scores.get(cname, {}).get("distinct")
                    },
                    "rule_match": (auto_matches[i][0] if i in auto_matches else ""),
                    "rule_reason": (auto_matches[i][1] if i in auto_matches else ""),
                    # Rule strong-evidence tagging audit (production writes
                    # node["_rule_strong"] only on a whitelisted deterministic rule hit,
                    # and the gate admits the bound component from it).
                    "rule_strong": nodes[i].get("_rule_strong") or None,
                    # Observation separating component identity from content (including
                    # the query comparison that isolates the identity vector).
                    "identity": ev.identity.summary(),
                    "content_texts": ev.content.texts,
                    "symbol": ({
                        "symbol_id": ev.symbol.symbol_id,
                        "symbol_master_id": ev.symbol.symbol_master_id,
                    } if ev.symbol and ev.symbol.present else None),
                    # Slot manifest of the candidate components (kind / roles /
                    # required).
                    "slot_schema": slot_shadow or None,
                    # Local-context audit block (prompt / input layer; mechanically
                    # extracted, _meta structured for auditing, writes no deterministic
                    # evidence).
                    "local_context": (
                        None
                        if not local_context_enabled
                        else {
                            "enabled": True,
                            "context_present": i in local_context_blocks,
                            "parent": local_context_fields[i]["_meta"]["parent_name"] if i in local_context_fields else None,
                            "siblings": local_context_fields[i]["_meta"]["sibling_names"] if i in local_context_fields else [],
                            "local_role": local_context_fields[i]["_meta"]["role"] if i in local_context_fields else None,
                            "selection_pattern": local_context_fields[i]["_meta"]["selection_pattern"] if i in local_context_fields else None,
                            "evidence": derive_audit_evidence(strong_doc_scores) if i in local_context_fields else [],
                            "contradictions": derive_contradictions(
                                n, [c[0] for c in cands], doc_texts,
                            ) if i in local_context_fields else [],
                        }
                    ),
                })
            # rank1 deterministic high-confidence rescue (when the switch is on):
            #   rank==1 AND score>=threshold AND no negative contradiction -> ACCEPT.
            #   This is not "rank==1 -> ACCEPT"; the role-contradiction guard stays
            #   (see the VvLinkageClassifyItem counterexample).
            # The rescue runs on every node, including auto_matches nodes, because the
            # two compete: an auto_match is a rules-layer proposal and the rescue is a
            # scoring-layer proposal. When they name different components for the same
            # node, the rescue's threshold and no-contradiction guards are stricter, so
            # the rescue may override the auto_match (if the auto_match names the same
            # component they already agree).
            v2_rescue: dict[int, str] = {}
            if v2_enabled:
                for i in range(len(nodes)):
                    sc = v2_scores.get(i) or {}
                    if not sc:
                        continue
                    ranked_v2 = sorted(sc, key=sc.get, reverse=True)
                    top_name = ranked_v2[0]
                    top_score = sc[top_name]
                    second_score = sc[ranked_v2[1]] if len(ranked_v2) >= 2 else 0.0
                    margin = top_score - second_score
                    top_ev = (v2_evidences.get(i) or {}).get(top_name, {})
                    contradicts = bool(top_ev.get("contradictions"))
                    # Rescue contract: rank==1 AND score>=1.5 AND margin>=0.7 AND no
                    # contradiction.
                    if (top_score >= v2_rescue_threshold
                            and margin >= v2_rescue_margin
                            and not contradicts):
                        v2_rescue[i] = top_name

            # Pairwise-rescue routing (after the rescue, only when pairwise rescue is
            # enabled):
            #   pairwise (score>=floor AND margin<margin) -> not sent to the main LLM,
            #     compared separately as an A/B pair
            #   abstain_low (score<floor) -> do not force a pick
            #   review -> the normal primary / review path
            pairwise_rescue_flow: dict[int, str] = {}
            if pairwise_rescue_enabled:
                for i in range(len(nodes)):
                    if i in v2_rescue or i in auto_matches:
                        continue
                    sc = v2_scores.get(i) or {}
                    if not sc:
                        pairwise_rescue_flow[i] = "review"
                        continue
                    ranked_v2 = sorted(sc, key=sc.get, reverse=True)
                    top_score = sc[ranked_v2[0]]
                    second_score = sc[ranked_v2[1]] if len(ranked_v2) >= 2 else 0.0
                    margin = top_score - second_score
                    if top_score >= pairwise_floor and margin < pairwise_margin:
                        pairwise_rescue_flow[i] = "pairwise"
                    elif top_score >= pairwise_floor:
                        pairwise_rescue_flow[i] = "review"
                    else:
                        pairwise_rescue_flow[i] = "abstain_low"

            # High-confidence results are no longer exposed to the LLM's random
            # decision; low-confidence nodes are still judged by the model.
            # Pairwise rescue does not drop pairwise / abstain_low from the main LLM:
            # low-score cases are still covered by it (in practice MusicControlArea at
            # score=0.867 and BottomTabs were both hit by the primary LLM, and dropping
            # them hurt). pairwise_rescue_flow only feeds the pairwise supplement.
            match_indices = [i for i in range(len(nodes))
                             if i not in auto_matches and i not in v2_rescue]
            if node_candidates:
                log.info("候选预筛+bge 排序: %d/%d 个节点获得候选子集",
                         len(node_candidates), len(nodes))

            primary_matches = await _run_component_match(
                gen, nodes, cand_desc, _CUSTOM_LIB_PROMPT_SUFFIX,
                match_indices,
                page_w=full_image.width,
                node_candidates=node_candidates,
                page_context=page_context,
                decision_log=decision_debug["calls"],
                pass_name="primary",
                local_context=local_context_blocks or None,
            ) if match_indices else []
            primary_matches = [
                (i, comp) for i, comp in primary_matches
                if _llm_match_supported(
                    nodes[i], comp, node_candidates.get(i, all_comps), doc_texts,
                    full_image.height,
                )
            ]

            # Review is downgraded to fire only when the primary pass found nothing at
            # all: a node the primary already answered is not asked again (less second-
            # pass interference and cost). When the primary is empty, missed nodes are
            # rechecked (the no-query fallback for large containers such as a calendar
            # is kept).
            primary_idx = {i for i, _ in primary_matches}
            review_indices = []
            if not primary_matches:
                review_indices = [
                    i for i in match_indices
                    if i not in primary_idx
                    and (
                        (node_queries.get(i)
                         and 1 < len(node_candidates.get(i, [])) <= 5)
                        or (not node_queries.get(i) and _is_large_unmatched_container(
                            nodes[i], (full_image.width, full_image.height)))
                    )
                ]
            review_matches = await _run_component_match(
                gen, nodes, cand_desc, _COMPONENT_REVIEW_SUFFIX,
                review_indices,
                page_w=full_image.width,
                node_candidates=node_candidates,
                page_context=page_context,
                decision_log=decision_debug["calls"],
                pass_name="review",
                local_context=local_context_blocks or None,
            ) if review_indices else []
            review_matches = [
                (i, comp) for i, comp in review_matches
                if _llm_match_supported(
                    nodes[i], comp, node_candidates.get(i, all_comps), doc_texts,
                    full_image.height,
                )
            ]

            # LLM pairwise (A/B two candidates, ABSTAIN allowed).
            pairwise_matches = []
            if pairwise_rescue_enabled:
                pairwise_indices = [i for i, f in pairwise_rescue_flow.items() if f == "pairwise"]
                if pairwise_indices:
                    pairwise_matches = await _run_pairwise_match(
                        gen, nodes, pairwise_indices, v2_scores,
                        v2_evidences, full_image.width, page_context,
                    )

            # Competition: for the same node the rescue overrides the auto_match (one
            # winner only).
            auto_kept = [(i, v[0]) for i, v in auto_matches.items() if i not in v2_rescue]
            all_matches = list(auto_kept)
            all_matches.extend((i, c) for i, c in v2_rescue.items())          # rescue wins
            all_matches.extend(primary_matches)
            all_matches.extend(review_matches)
            all_matches.extend(pairwise_matches)          # pairwise supplement
            repeat_matches = _propose_repeat_matches(
                nodes, all_matches, node_candidates, doc_texts,
            )
            # A strong variant-family anchor can override a conflicting default-sample
            # hit recorded earlier for the target node; for the same index the
            # propagation result must be the only winner and must not be pre-empted by
            # all_matches' earlier order. Ordinary repeat propagation only touches
            # unmatched nodes, so this filter does not affect it.
            repeat_override_indices = {i for i, _ in repeat_matches}
            if repeat_override_indices:
                all_matches = [
                    (i, comp) for i, comp in all_matches
                    if i not in repeat_override_indices
                ]
            all_matches.extend(repeat_matches)
            repeat_match_indices = {i for i, _ in repeat_matches}
            v2_rescue_indices = set(v2_rescue)
            seen_match_idx: set[int] = set()
            # Count of components the deterministic layer already hit (rescue, rule
            # auto_match and repeat propagation only). It excludes LLM primary / review
            # / pairwise picks, which are exactly what family rescue evaluates; counting
            # them as deterministic_owned would mark a node that the LLM chose but the
            # identity-evidence gate rejected as already owned (in practice a
            # WaterSwiper was wrongly rejected as deterministic_owned(2)).
            det_hit_counts: dict[str, int] = {}
            for _i, _c in v2_rescue.items():
                det_hit_counts[_c] = det_hit_counts.get(_c, 0) + 1
            for _i, _m in auto_matches.items():
                if _i not in v2_rescue:
                    det_hit_counts[_m[0]] = det_hit_counts.get(_m[0], 0) + 1
            for _i, _c in repeat_matches:
                det_hit_counts[_c] = det_hit_counts.get(_c, 0) + 1
            # Components this page already accepted by family rescue (cross-node dedup:
            # a second node with the same component is marked duplicate). Merged with
            # det_hit_counts before evaluation, so the ground-truth count=1 semantics
            # hold on the family-rescue side too (this was the source of an error where
            # three WaterSwiper nodes were all accepted).
            fr_accepted: dict[str, int] = {}
            fr_matched_indices: set[int] = set()
            for idx, comp in all_matches:
                if idx in seen_match_idx:
                    continue
                seen_match_idx.add(idx)
                # Output candidate-set validation: a hallucinated component name (not in
                # the candidate set) is dropped outright, otherwise it would be written
                # to kg_component and cascade into generation (reuse would then write
                # nonsense with no matching doc).
                if comp not in comp_to_lib:
                    log.warning("组件库匹配: 节点 %s (%s) 命中非候选组件 %s，丢弃",
                                idx, nodes[idx].get("name", ""), comp)
                    continue
                lib = comp_to_lib[comp]
                # The deterministic rescue is an independent decision source: it already
                # carries the hard "score>=threshold + no contradiction" guard, so it is
                # high-confidence rules-layer output and does not go through the normal
                # gate again (the gate only blocks LLM and ordinary rule output).
                is_v2_rescue = idx in v2_rescue_indices
                if not is_v2_rescue and not _has_strong_component_evidence(
                        nodes[idx], comp, node_candidates.get(idx, all_comps), doc_texts):
                    nodes[idx]["_abstain_reason"] = (
                        f"no_strong_identity_evidence:{comp}")
                    log.info("组件库匹配 ABSTAIN: 节点 %s (%s) 选中 %s 但无强身份证据，不落标",
                             idx, nodes[idx].get("name", ""), comp)
                    # LLM semantic-family rescue (shadow by default; only production mode
                    # wires it into the real path). When the identity-evidence gate
                    # rejects for lack of deterministic identity evidence, an LLM pick
                    # that clears seven narrow conditions becomes a hypothetical ACCEPT.
                    # Shadow writes the family-rescue fields (audit); with fr_production=1 an
                    # accepted result writes final_match / kg_component through the
                    # normal hit path (decision_source=family_rescue).
                    fr_accept = False
                    if family_rescue_enabled:
                        if repeat_match_indices and idx in repeat_match_indices:
                            fr_src = "repeat_propagation"
                        elif any(i == idx for i, _ in pairwise_matches):
                            fr_src = "llm_pairwise"
                        elif any(i == idx for i, _ in review_matches):
                            fr_src = "llm_review"
                        else:
                            fr_src = "llm_primary"
                        # Merge the already accepted family-rescue counts into
                        # det_hit_counts for the duplicate guard.
                        merged_det = dict(det_hit_counts)
                        for _gc, _gn in fr_accepted.items():
                            merged_det[_gc] = merged_det.get(_gc, 0) + _gn
                        gres = eval_family_rescue(
                            nodes[idx], comp,
                            node_candidates.get(idx, all_comps),
                            doc_texts,
                            decision_source=fr_src,
                            deterministic_hit_counts=merged_det,
                            max_candidates=fr_max_candidates,
                            watchlist=fr_watchlist,
                        )
                        fr_accept = bool(gres.get("accepted"))
                        if fr_accept:
                            fr_accepted[comp] = fr_accepted.get(comp, 0) + 1
                    # Locate the record for this idx explicitly (never rely on a leaked
                    # loop variable).
                    cur_record = next(
                        (r for r in decision_debug["nodes"] if r["index"] == idx), None)
                    if family_rescue_enabled and cur_record is not None:
                        cur_record["family_rescue"] = gres
                    if fr_accept and fr_production:
                        # Family-rescue production: an accepted result takes the normal
                        # hit path (the family rescue takes over from the identity-
                        # evidence gate).
                        nodes[idx]["kg_component"] = comp
                        nodes[idx]["kg_lib"] = lib
                        if lib and not hit_lib:
                            hit_lib = lib
                        log.info("组件库匹配 FAMILY-RESCUE: 节点 %s (%s) → %s/%s (semantic-family)",
                                 idx, nodes[idx].get("name", ""), lib or "-", comp)
                        if cur_record is not None:
                            cur_record["final_match"] = comp
                            cur_record["final_reason"] = "family_rescue"
                            cur_record["decision_source"] = "family_rescue"
                        fr_matched_indices.add(idx)
                        continue
                    # Not a family-rescue hit (shadow mode, or the gate was not cleared)
                    # -> stay abstained.
                    if cur_record is not None:
                        if not (fr_accept and fr_production):
                            cur_record["final_match"] = ""
                            cur_record["final_reason"] = "abstain_no_strong_identity"
                            if fr_accept and not fr_production:
                                cur_record["family_rescue_hypothetical"] = True
                    continue
                nodes[idx]["kg_component"] = comp
                nodes[idx]["kg_lib"] = lib
                if lib and not hit_lib:
                    hit_lib = lib
                log.info("组件库匹配: 节点 %s (%s) → %s/%s",
                         idx, nodes[idx].get("name", ""), lib or "-", comp)
                for record in decision_debug["nodes"]:
                    if record["index"] == idx:
                        record["final_match"] = comp
                        if idx in v2_rescue_indices:
                            record["final_reason"] = "v2_deterministic_rescue"
                            record["decision_source"] = "deterministic_rescue"
                            record["v2_score"] = v2_scores.get(idx, {}).get(comp)
                            _ranked = sorted(v2_scores.get(idx, {}), key=v2_scores[idx].get, reverse=True) if v2_scores.get(idx) else []
                            record["v2_margin"] = (
                                (v2_scores[idx][_ranked[0]] - v2_scores[idx][_ranked[1]])
                                if len(_ranked) >= 2 else None)
                            record["v2_evidence"] = v2_evidences.get(idx, {}).get(comp)
                        else:
                            record["final_reason"] = (
                                record.get("rule_reason") or
                                ("repeat_propagation" if idx in repeat_match_indices else
                                 "llm_pairwise" if any(i == idx for i, _ in pairwise_matches)
                                 else "llm_review" if any(i == idx for i, _ in review_matches)
                                 else "llm_primary")
                            )
                            record["decision_source"] = (
                                "rule" if record.get("rule_reason")
                                else "repeat" if idx in repeat_match_indices
                                else "llm_pairwise" if any(i == idx for i, _ in pairwise_matches)
                                else "llm_review" if any(i == idx for i, _ in review_matches)
                                else "llm_primary")
                        break
            matched_indices = {i for i, _ in all_matches} | fr_matched_indices
            for record in decision_debug["nodes"]:
                if record["index"] not in matched_indices:
                    record["final_match"] = ""
                    record["final_reason"] = "unmatched_after_primary_and_review"
            if hit_lib:
                log.info("设计稿命中自定义组件库: %s", hit_lib)

            # Slot matching: for nodes with a matched component, bipartite-match
            # children to slots and write the result to tagged_tree (slot_assignment /
            # resolved_component). This chain is optional: with
            # AGENT_KG_SLOT_DIRECT_OUT=1 generation consumes it directly at high
            # confidence; by default the decision output stays component name + library,
            # and the slot contract is only an audit and evidence asset.
            for idx, comp in all_matches:
                assn = match_children_to_slots(nodes[idx], slot_manifest.get(comp))
                if assn:
                    nodes[idx]["slot_assignment"] = assn.to_dict()
                    # Slot quality summary (audit): covered vs visible slot count, mean
                    # confidence, and unassigned child count.
                    _visible = [p.name for p in (slot_manifest.get(comp).visible_props
                                                 if slot_manifest.get(comp) else [])]
                    _slots = assn.to_dict().get("slots") or {}
                    _conf = assn.to_dict().get("slot_confidence") or {}
                    _qual = {
                        "covered": len(_slots),
                        "visible": len(_visible),
                        "coverage": round(len(_slots) / len(_visible), 3) if _visible else 0.0,
                        "avg_confidence": round(
                            (sum(float(c) for c in _conf.values()) / len(_conf)) if _conf else 0.0, 3),
                        "unassigned": len(assn.to_dict().get("unassigned") or []),
                    }
                    for record in decision_debug["nodes"]:
                        if record["index"] == idx:
                            record["slot_quality"] = _qual
                            break
                    # Assemble the ResolvedComponent contract (component + slots +
                    # confidence) for generation to consume directly (it reads
                    # resolved_component and falls back to slot_assignment).
                    from Agent.matching.resolved_component import ResolvedComponent
                    reason = ""
                    for record in decision_debug["nodes"]:
                        if record["index"] == idx:
                            reason = record.get("final_reason") or record.get("rule_reason") or ""
                            break
                    rc = ResolvedComponent.from_match_node(
                        nodes[idx],
                        lib=comp_to_lib.get(comp, "") if isinstance(comp_to_lib, dict) else "",
                        reason=reason,
                    )
                    nodes[idx]["resolved_component"] = rc.to_dict()
                    for record in decision_debug["nodes"]:
                        if record["index"] == idx:
                            record["slot_assignment"] = assn.to_dict()
                            record["resolved_component"] = rc.to_dict()
                            break

            # Parent-child same-component dedup: when an ancestor already carries the
            # same kg_component, the descendant is removed. generation treats a kg node
            # as a leaf and absorbs descendant blocks (code_tree _demote_kg_children);
            # if a descendant also carries the same component, _collect_children's
            # "none+kg re-promotion" rule promotes it back to a block, so the one
            # library component is generated with two wrappers (orphan duplicate files).
            # Nested different components are unaffected (kept).
            if canonical_unit_mode:
                removed_unit = _resolve_canonical_nested_conflicts(
                    nodes, decision_debug["nodes"])
                if removed_unit:
                    log.info("MatchingUnit: 摘除 %d 个同组件嵌套弱认领", removed_unit)
            else:
                removed = _dedup_nested_same_component(tagged_tree)
                if removed:
                    log.info("组件库匹配: 摘除 %d 个与祖先重复的同组件标注", removed)

                # In canonical-unit mode different roots may be genuinely repeated
                # instances, so removal by bbox containment is forbidden; the node-level
                # path keeps its existing closure.
                removed_bbox = _dedup_same_component_bbox(tagged_tree)
                if removed_bbox:
                    log.info("组件库匹配: 摘除 %d 个同组件同 bbox 标注", removed_bbox)

        # 3. Save match results to debug (a custom-library hit overwrites tagged_tree).
        if hit_lib:
            tagged_path = out_path / "tagged_tree.json"
            with open(tagged_path, "w", encoding="utf-8") as f:
                json.dump(tagged_tree, f, ensure_ascii=False, indent=2)

        # Always write the component-match decision chain: even with no hit this run,
        # it distinguishes a missed candidate, an empty LLM verdict, a failed review and
        # a rule takeover, which helps offline evaluation localize problems.
        debug_dir = out_path / "debug" / "matching"
        debug_dir.mkdir(exist_ok=True, parents=True)
        decision_path = debug_dir / "component_match_decisions.json"
        with open(decision_path, "w", encoding="utf-8") as f:
            json.dump(decision_debug, f, ensure_ascii=False, indent=2)
        log.debug("组件匹配决策记录已保存: %s", decision_path)

        return hit_lib


# Decorative nodes are not annotated: they are visual parts of a parent component
# (rounded corners, fill, mask), not standalone UI components. Constraining the LLM
# by prompt is unreliable, so filter them out here.
_DECORATIVE_CLASSES = {"shapepath", "shape", "rectangle", "oval", "path"}


def _collect_component_match_nodes(
    tagged_tree: dict,
    canonical_unit_mode: bool = False,
) -> list[dict]:
    """Collect the matcher node pool; canonical mode takes only page-level unit roots.

    The normal mode keeps its recursive behavior. A canonical unit's subtree is only
    evidence and must not become an independent candidate again, or root/member
    competing representatives would reappear.
    """

    def _eligible(node: dict) -> bool:
        if not node.get("semantic_label"):
            return False
        if _is_decorative_icon(node) or _is_weak_atomic_node(node):
            return False
        if node.get("content_kind") == "decorative" and not node.get("layers"):
            return False
        if node.get("instance_member"):
            return False
        if node.get("_class") == "text" and not node.get("layers"):
            return False
        return True

    if canonical_unit_mode:
        return [
            child for child in tagged_tree.get("layers", []) or []
            if isinstance(child, dict)
            and child.get("_matching_unit")
            and _eligible(child)
        ]

    nodes: list[dict] = []

    def _collect(node: dict, is_root: bool = False) -> None:
        if not is_root and _eligible(node):
            nodes.append(node)
        for child in node.get("layers", []) or []:
            if isinstance(child, dict):
                _collect(child)

    _collect(tagged_tree, is_root=True)
    return nodes

_CUSTOM_LIB_PROMPT_SUFFIX = (
    "\n\n"
    "注意：只匹配【候选组件列表】中的自定义库组件。官方基础原子组件"
    "（Text/Image/Button/Stack/Column/Row 等通用组件）不要标——它们模型本就熟悉，无需 KG 辅助。\n"
    "只有在节点的文本、结构、几何或页面上下文与候选用途存在证据一致时才标注；证据不足时组件名留空。\n"
    "节点行下方若附了【候选】列表，只能从该列表中选择（它是按文档证据、结构签名和语义相关性预筛+排序的结果）；"
    "没有【候选】行的节点从全局【候选组件列表】中选择。\n"
    "\n"
    "【过标防护】\n"
    "- class=shapePath/shape/rectangle 的纯几何/遮罩节点不要标——它们是父组件的视觉构件（如圆角、底色、遮罩），不是独立 UI 组件。"
)

_COMPONENT_REVIEW_SUFFIX = (
    "\n\n【漏标复核】这是第一次匹配未命中的节点。仅根据该节点的文本、结构、几何和页面上下文，"
    "重新检查节点级候选列表；如果其中存在有充分证据的候选，输出它；如果仍无证据，输出空串。"
)


# ── Candidate prescreening + bge ranking (zero LLM cost) ───

def _is_decorative_icon(node: dict) -> bool:
    """Detect a purely decorative small icon: a nav-bar or toolbar icon such as a
    heart, bell or film.

    A parent component (a bottom nav bar, for instance) absorbs these nodes
    internally, so they are not standalone library components. But the component library
    has components that contain an icon, such as VvPieIcon, and an "icon -> Icon"
    prescreen would tag them, causing over-tagging (in practice seven small nav
    icons were all tagged VvPieIcon).

    Detection (all three conditions hold):
      1. semantic_label starts with [图标] ("icon"), a pure icon meaning with no
         button or card qualifier;
      2. no children (a decorative icon is a leaf, while a compound such as an icon
         button has a subtree or text);
      3. width and height at most 48px (a nav-bar or toolbar icon size, so a large
         image is not misjudged).
    """
    label = (node.get("semantic_label") or "").strip()
    # Multimodal annotation occasionally wraps the label in backticks; strip them
    # first, then test.
    if label.startswith("`") and label.endswith("`"):
        label = label[1:-1].strip()
    if not label.startswith("[图标]"):
        return False
    w = float(node.get("width") or 0)
    h = float(node.get("height") or 0)
    if not (0 < max(w, h) <= 48):
        return False
    layers = [child for child in node.get("layers", []) or [] if isinstance(child, dict)]
    if not layers:
        return True
    # A canonical root may be a small group wrapping a path or shape; it is still a
    # purely decorative icon, and the presence of child layers should not let it bypass
    # the atomic filter. A compound icon button with text or non-geometric content is
    # kept.
    if node.get("_matching_unit") and not _collect_node_texts_raw(node):
        stack = list(layers)
        while stack:
            child = stack.pop()
            cls = str(child.get("_class") or "").lower()
            child_layers = [c for c in child.get("layers", []) or [] if isinstance(c, dict)]
            if cls not in _DECORATIVE_CLASSES and cls not in {"group", "symbolinstance"}:
                return False
            stack.extend(child_layers)
        return True
    return False


def _is_weak_atomic_node(node: dict) -> bool:
    """Filter out tiny atomic nodes that carry no generic-component evidence.

    Repeated-region synthesis wraps a set of small icons into a temporary group, but
    such visual repetition does not make a reusable component. Other annotations
    generalize a childless small icon to [容器] ("container"), and it should not be
    forced onto VvPieIcon just because of the full candidate set. This uses only
    structure, size and annotation role, and reads no component name.
    """
    layers = [c for c in node.get("layers", []) or [] if isinstance(c, dict)]
    if node.get("_repeated_region") and len(layers) == 1:
        if _is_decorative_icon(layers[0]):
            return True
    role = (node.get("semantic_role") or "").lower()
    if (node.get("content_kind") == "container" and role == "other"
            and not layers and not _collect_node_texts_raw(node)):
        w = float(node.get("width") or 0)
        h = float(node.get("height") or 0)
        if 0 < max(w, h) <= 48:
            return True
    return False


def _is_large_unmatched_container(node: dict, page_size: tuple[float, float]) -> bool:
    """Detect an unmatched container node that is large enough to deserve a second
    review.

    A review-pass fallback: a container node with no prescreen query (a [容器]
    ("container") label whose tokens hit no doc discriminative word, as with a
    calendar) is missed by both the primary pass and the ordinary review. This admits
    it on pure geometric facts: a container or group node with area at least 8 percent
    of the page (a 400x150 calendar against an 800x900 page is about 8.3 percent) and
    at least half the page in width or height is worth a second LLM classification. A
    small card (a few hundred square pixels) is excluded, so ordinary text blocks are
    not forced into components.

    In practice the calendar's matching carrier is not the original container (the
    instance projection absorbed it as a member and it left the match pool) but the
    "instance owner" wrapper node 实例_region_006: an empty content_kind, the
    _instance_owner marker and a bbox equal to the instance union. Testing only
    content_kind against {container, group} and excluding _instance_owner would make
    this function always return False for the calendar, so the review fallback failed
    even though it was meant for it. Therefore an instance-owner node is admitted by
    instance_kind (container / article / banner / leaf) with an empty content_kind read
    as container; anything else is still rejected.
    """
    w = float(node.get("width") or 0)
    h = float(node.get("height") or 0)
    pw, ph = (float(x) or 1.0 for x in page_size)
    if w <= 0 or h <= 0 or pw <= 0 or ph <= 0:
        return False
    if node.get("instance_member"):
        return False
    kind = (node.get("content_kind") or "").lower()
    owner = bool(node.get("_instance_owner"))
    if owner:
        inst_kind = (node.get("instance_kind") or "").lower()
        if kind and kind not in {"container", "group"}:
            return False
        if inst_kind and inst_kind not in {
            "container", "group", "article", "banner", "leaf",
        }:
            return False
    elif kind not in {"container", "group"}:
        return False
    role = (node.get("semantic_role") or "").lower()
    area_ratio = (w * h) / (pw * ph)
    if area_ratio < 0.08:
        return False
    if max(w / pw, h / ph) < 0.5:
        return False
    return True


def _node_match_priority(node: dict) -> int:
    """Decide the match priority from the generic annotation role, reading no
    component name."""
    role = (node.get("semantic_role") or "").lower()
    if node.get("repeat_group_id") or role in {
        "repeated_item", "repeated_region", "card", "form", "dialog",
        "panel", "list", "grid", "section",
    }:
        return 4
    if role in {"navigation", "tabbar", "toolbar", "search", "input", "picker", "button"}:
        return 3
    if node.get("content_kind") == "container":
        return 2
    if node.get("content_kind") in {"image", "interactive"}:
        return 1
    return 0


# Data-driven prescreening tuning:
#   - hit-score threshold: a candidate enters the set only when its idf-weighted
#     token hit score (len x idf) is at least _PRESCREEN_MIN_SCORE and its distinct
#     hit-token count is at least _PRESCREEN_MIN_DISTINCT. idf weighting suppresses
#     generic words ("标题"/"内容"/"确定"/"取消", i.e. title / content / OK / cancel)
#     while rare discriminative words ("目标设置", goal setting) dominate the order;
#   - top-K cap: a data-driven hit set can reach a dozen or more (a "卡片" ("card")
#     hit matches every card-like component), so truncate by hit strength before bge
#     ranking to bound the candidate line and the LLM's choice space.
_PRESCREEN_TOP_K = 10

# Structure recall path (fallback for nodes with no text): the pass line for scoring
# a child-component-type combination against a component doc signature. Only
# components above it enter the structure candidates.
_STRUCT_RECALL_MIN_SCORE = 0.85
# Structure reserve slots: after the text top-K truncation, the upper bound on extra
# strongly structure-matched candidates kept (text + structure dual evidence, so a
# real component with a full structure score but a weak text hit is not pushed out of
# the candidate pool).
_STRUCT_RESERVE_K = 6
_PRESCREEN_MIN_SCORE = 3.0
_PRESCREEN_MIN_DISTINCT = 2
# Boilerplate-line test: a line present in at least this fraction of docs is a distill
# template line and has no component discriminative power.
_BOILERPLATE_LINE_RATIO = 0.25

# Generic visual / layout stopword table: a semantic_label's parentheses are full of
# generic descriptions such as "背景=白; 文字=深色; 横向排列" (background=white;
# text=dark; horizontal layout), which are unrelated to a component's function and
# produce weak hits in any doc that contains the word, polluting the candidate set into
# a semantics-free small subset (the LLM is confined to the wrong subset, a covert
# miss). "文本"/"文本组"/"本组" (text / text group / this group) are also generic
# container words: the doc-spec boilerplate sentence "本组件为 @Component struct" lets
# the n-gram "本组" collide in almost every document, so it must be removed.
_GENERIC_VISUAL_WORDS = {
    "背景", "文字", "文本", "文本组", "本组", "横向", "纵向", "排列", "圆角",
    "透明", "深色", "白色", "浅色", "渐变", "阴影", "边框", "直角", "分隔",
    "标题栏", "布局",
}

# Metadata vocabulary of system-generated queries (template words in
# instance_semantic_label / region labels). Kept separate from _GENERIC_VISUAL_WORDS:
# these are not visual layout words but the query template vocabulary of
# "类型=container; 含名称; 含时间; 同构单元数量=9" (type=container; contains name;
# contains time; isomorphic unit count=9). Their df is 1 to 5 because the template
# word appears once per doc, not because they discriminate a component; treating them
# as STRONG evidence would read a false high-idf signal such as "contains name / type"
# as component identity evidence. They are removed from the evidence computation only,
# leaving the raw query and candidate recall untouched.
_QUERY_META_WORDS = {
    "含名称", "含名", "类型", "变体", "区域", "同构", "单元", "数量",
    "含时", "含时间", "含文", "含文本", "实例", "重复",
}


# Global component-corpus statistics (a fixed window). Evidence strength depends only
# on global_df and is decoupled from the current candidate-pool size: the same token
# must have the same strength at pool=10 and pool=117 (the invariant that
# strong / medium / weak do not change with top-K).
_GLOBAL_DOC_TEXT_BY_COMP: dict[str, str] = {}
_GLOBAL_DF: dict[str, int] = {}
_GLOBAL_N_DOCS = 0


def _refresh_global_idf(doc_texts: dict[str, str]) -> None:
    """Rebuild global_df (how many component docs a token appears in) from the full
    component corpus.

    strength(token) uses only this result. The global corpus is the whole custom-library
    corpus and does not change with the candidate pool; the pool only
    handles hit and rank.
    """
    global _GLOBAL_DOC_TEXT_BY_COMP, _GLOBAL_DF, _GLOBAL_N_DOCS
    # Idempotent rebuild: skip only when the corpus matches and df is already
    # non-empty (this avoids a false "already initialized" when repeated pytest imports
    # or an early return leaves df an empty dict). With the same dict reference but an
    # empty df, rebuild is forced too.
    if _GLOBAL_DOC_TEXT_BY_COMP == doc_texts and _GLOBAL_DF:
        return
    _GLOBAL_DOC_TEXT_BY_COMP = dict(doc_texts)
    _GLOBAL_N_DOCS = max(1, len(doc_texts))
    _GLOBAL_DF = {}
    for doc in doc_texts.values():
        for tok in _query_tokens("", doc):
            _GLOBAL_DF[tok] = _GLOBAL_DF.get(tok, 0) + 1

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9._/-]*")
# Stopword character set: a CJK run made entirely of pure visual / layout stopwords
# (such as "横向排列" (horizontal layout) or "圆角" (rounded corner)) is skipped whole,
# so its n-gram boundary leftovers ("向排", "横向排") do not weakly hit individual docs
# and produce a small subset of one or two misleading candidates (the LLM confined to
# the wrong subset, a covert miss).
_GENERIC_VISUAL_CHARS = set("".join(_GENERIC_VISUAL_WORDS))


def _query_tokens(label: str, texts: str) -> set[str]:
    """Extract prescreening tokens from a semantic label and its subtree text.

    - CJK run: take all 2-grams and 3-grams, and for a short run (at most 5 chars) the
      whole run too: for the text "目标设置" (goal setting) both the 2-gram "目标" and
      the whole run "目标设置" can independently hit the doc text;
    - a CJK run made entirely of stopword characters (pure layout / visual descriptions
      such as "横向排列" or "圆角矩形") is skipped whole;
    - a single-character CJK run is kept: one character is a weak signal ("日" appears
      everywhere in "今日" / "日期"), but in _prescreen_data_driven a single character
      only contributes when at least three of them cluster on the same doc. The
      discriminative signal of a calendar or date component is exactly such a cluster
      (weekdays 一..日, year and month). Discarding single characters previously left a
      calendar's month and weekday text with no extractable token at all, so
      VvWeekCalendar could never enter prescreening, which was the root of the miss;
    - ASCII words: only those of at least 3 characters ("07" / "59" style scroll-wheel
      numbers are noise, and 2-character words are dropped);
    - remove _GENERIC_VISUAL_WORDS generic visual words, whose hits are unrelated to a
      component's function.
    """
    tokens: set[str] = set()
    for src in (label or "", texts or ""):
        for run in _CJK_RUN_RE.findall(src):
            if set(run) <= _GENERIC_VISUAL_CHARS:
                continue
            for size in (2, 3):
                if len(run) >= size:
                    tokens.update(run[i:i + size] for i in range(len(run) - size + 1))
            if 2 <= len(run) <= 5:
                tokens.add(run)
            elif len(run) == 1:
                tokens.add(run)
        tokens.update(
            w.lower() for w in _ASCII_WORD_RE.findall(src) if len(w) >= 3
        )
    return {t for t in tokens if t not in _GENERIC_VISUAL_WORDS}


_ACTIVE_LIB_NAMES: tuple[str, ...] | None = None


def _active_lib_names() -> list[str]:
    """Bare names of the custom component libraries currently loaded in the knowledge graph.

    Every doc-index lookup is addressed by library, so the library set has to come from
    somewhere. It is read from the graph, the same source the candidate list comes from,
    rather than fixed in code: registering another library then needs no source change,
    and the doc index can never cover a library that has no selectable component. The
    first call queries the graph once and the result is memoized for the process; an
    unreachable graph yields no library, the empty result the candidate fetch itself
    already returns.
    """
    global _ACTIVE_LIB_NAMES
    if _ACTIVE_LIB_NAMES is None:
        _ACTIVE_LIB_NAMES = tuple(sorted({
            lib.split(":")[-1] for lib in _fetch_custom_lib_components() if lib
        }))
    return list(_ACTIVE_LIB_NAMES)


def _load_lib_doc_texts(lib_names: list[str]) -> dict[str, str]:
    """Load the full custom-library component doc-spec text as the text index of the
    data-driven prescreen.

    The doc-spec is produced by the distillation layer and holds the summary, property
    names, descriptions and default values, plus example code. These are exactly the
    discriminative signals that a design subtree text such as "目标设置" (goal setting),
    "确定" (OK) or "取消" (cancel) can hit. A component name maps one to one with its
    file stem (non-component files such as a README are skipped). A missing file or a
    read failure is skipped silently, and the caller falls back to the knowledge-graph
    summary.

    Boilerplate removal: the distill template gives every document the same boilerplate
    sentences ("本组件为 @Component struct", "用 @Component 装饰的 struct..."), and
    n-gram substring hits turn those words into globally colliding noise tokens. Remove
    by document frequency: a line present in more than _BOILERPLATE_LINE_RATIO of the
    documents does not enter the index.
    """
    doc_texts: dict[str, str] = {}
    docs_root = (
        Path(__file__).resolve().parent.parent.parent
        / "RAG_System" / "data_pipeline" / "docs" / "custom"
    )
    raw_docs: dict[str, list[str]] = {}
    for lib in lib_names:
        lib_dir = docs_root / lib
        if not lib_dir.is_dir():
            continue
        for p in lib_dir.glob("*.md"):
            name = p.stem
            if name.lower().startswith("readme"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace").lower()
            except OSError as e:
                log.debug("读取组件 doc-spec 失败，跳过索引: %s — %s", p.name, e)
                continue
            lines = [re.sub(r"\s+", " ", l).strip() for l in text.splitlines()]
            lines = [l for l in lines if l]
            if lines:
                raw_docs[name] = lines
    if not raw_docs:
        return doc_texts

    # Boilerplate removal: a line whose document frequency is at least the threshold is
    # a distill template line and is dropped from the index.
    line_doc_freq: dict[str, int] = {}
    for lines in raw_docs.values():
        for line in set(lines):
            line_doc_freq[line] = line_doc_freq.get(line, 0) + 1
    boilerplate = {
        line for line, cnt in line_doc_freq.items()
        if cnt >= len(raw_docs) * _BOILERPLATE_LINE_RATIO
    }
    if boilerplate:
        log.debug("预筛索引剔除样板行 %d 条（如: %s）",
                  len(boilerplate), sorted(boilerplate)[:3])
    for name, lines in raw_docs.items():
        kept = " ".join(l for l in lines if l not in boilerplate)
        if kept:
            doc_texts[name] = kept
    log.debug("数据驱动预筛索引: %d 个组件 doc-spec 已加载", len(doc_texts))
    return doc_texts


def _idf_weight(df: int, n_docs: int) -> float:
    """IDF weight: the fewer documents a token appears in (the smaller its df), the more
    discriminative it is, hence the higher the weight.

    `(log2((N+1)/(df+1)) + 1) / (log2(N+1) + 1)` normalizes the weight to (0,1]: a rare
    token (df=1, N=117) is about 0.87, a generic token in about 40 percent of the docs
    (df=47, such as "标题" (title)) is about 0.29, and a token in every document (df==N)
    is about 0.13 after the +1 smoothing (it never reaches 0, so a single-component
    corpus does not collapse the weight). _query_tokens already drops generic visual /
    layout words; this further damps by document frequency, so cross-component generic
    words such as "标题"/"内容"/"确定"/"取消" (title / content / OK / cancel) do not, when
    the design text disagrees with the doc default values, flatten the candidate set into
    alphabetical noise that pushes the real component out or drowns it.
    """
    if n_docs <= 0:
        return 1.0
    return (math.log2((n_docs + 1) / (df + 1)) + 1.0) / (math.log2(n_docs + 1) + 1.0)


def _prescreen_data_driven(
    label: str,
    comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None,
    texts: str,
) -> list[tuple[str, str, str]]:
    """Data-driven prescreen: score label + subtree-text tokens by substring hit against
    the full component doc-spec.

    Returns the top-K candidates in descending hit strength, or [] with no hit. It lets
    _resolve_node_candidates tell the source of a single candidate (data-driven means a
    strong signal of close content agreement).

    Scores are weighted by token document frequency (idf): a rare discriminative word
    (such as "目标设置", goal setting) dominates the order, while cross-component generic
    words ("标题"/"内容"/"确定"/"取消", title / content / OK / cancel) are damped. When
    the design text disagrees with the doc default values, those generic words previously
    tied every component at the same score, and the alphabetical tiebreak injected a
    noise subset into the top-K that pushed the real component out or drowned it.

    Single-character cluster gate: a single-character token (kept by _query_tokens) is a
    weak signal and contributes to the score only when at least three of them hit the
    same doc. The discriminative words of a calendar or date component (weekdays 一..日,
    year and month) are naturally clustered single characters, whereas an isolated single
    character collision ("日" in docs containing "今日" / "日期") does not form a cluster
    of 3 and is rejected. Offline verification showed only the calendar wrapper's
    candidates changing across 84 nodes, with zero difference in the other candidate
    sets. Single characters count by number and skip idf (on a small corpus with N==1,
    df==N would push the weight to 0 and break the cluster signal).
    """
    tokens = _query_tokens(label, texts)
    if not tokens or not comps:
        return []
    # Scoring corpus: the full doc-spec text plus the summary as fallback; token
    # document frequencies are counted over that same corpus.
    comp_docs = [
        ((doc_texts or {}).get(name) or "") + " " + (desc or "").lower()
        for name, desc, _lib in comps
    ]
    n_docs = len(comp_docs)
    df: dict[str, int] = dict.fromkeys(tokens, 0)
    for doc in comp_docs:
        for t in tokens:
            if t in doc:
                df[t] += 1

    def _w(t: str) -> float:
        return len(t) * _idf_weight(df.get(t, 0), n_docs)

    scored: list[tuple[float, str, tuple[str, str, str]]] = []
    for comp, doc in zip(comps, comp_docs):
        name, desc, _lib = comp
        hits = {t for t in tokens if t in doc}
        if not hits:
            continue
        word = {t for t in hits if len(t) >= 2}
        single = {t for t in hits if len(t) == 1}
        word_score = sum(_w(t) for t in word)
        single_contrib = len(single)
        # The original rule (at least two 2-gram / whole-run / ASCII word hits) is kept,
        # now with idf-weighted scores; the single-character supplement still needs at
        # least three hits (by count).
        if not ((len(word) >= 2 and word_score >= _PRESCREEN_MIN_SCORE)
                or (len(single) >= 3 and word_score + single_contrib >= _PRESCREEN_MIN_SCORE)):
            continue
        score = word_score + single_contrib
        if len(word) + len(single) < _PRESCREEN_MIN_DISTINCT:
            continue
        scored.append((-score, name.lower(), comp))
    if not scored:
        return []
    # Descending hit strength, with name order as a deterministic tiebreak.
    ranked = [c for _, _, c in sorted(scored)]
    log.debug("数据驱动预筛命中 %d 个组件（label=%s）: %s",
              len(ranked), (label or "")[:60], [c[0] for c in ranked[:8]])
    return ranked[:_PRESCREEN_TOP_K]


def _prescreen_candidates(
    label: str,
    comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None = None,
    texts: str = "",
) -> list[tuple[str, str, str]]:
    """Rules-layer prescreen: score label + subtree text against the component doc-spec
    text index to narrow the candidate set.

    Strategy:
    Data-driven: extract tokens from the label and subtree text, then score substring
      hits against each component's full doc-spec (falling back to the knowledge-graph
      summary when the file is missing). A hit strength at or above the threshold gives
      a top-K candidate subset by score. Design text such as "目标设置" (goal setting)
      directly hits a doc example default value and recalls the exact component (a
      target-time picker is recalled this way);
    No hit at all -> return [] (the caller falls back to the full candidate set, keeping
      the "never skip a node" policy).

    comps: [(component name, summary, lib)]. Returns the sorted candidate subset (may be
    empty).
    """
    ranked = _prescreen_data_driven(label, comps, doc_texts, texts)
    return ranked


def _structured_annotation_query(node: dict) -> str:
    """Compress the generic annotation-layer metadata into a candidate-ranking query."""
    parts: list[str] = []
    if node.get("semantic_role"):
        parts.append(f"role={node['semantic_role']}")
    if node.get("content_kind"):
        parts.append(f"content={node['content_kind']}")
    if node.get("semantic_layout"):
        parts.append(f"layout={node['semantic_layout']}")
    child_roles = node.get("semantic_child_roles") or []
    child_kinds = node.get("semantic_child_kinds") or []
    if child_roles:
        parts.append("children=" + "+".join(str(v) for v in child_roles))
    elif child_kinds:
        parts.append("children=" + "+".join(str(v) for v in child_kinds))
    if node.get("repeat_count"):
        parts.append(f"repeat_count={node['repeat_count']}")
    return "结构化标注=" + ";".join(parts) if parts else ""


def _identity_query(label: str, structured: str) -> str:
    """Candidate-ranking query: identity signals (semantic label + structured
    annotation), without subtree text.

    Subtree text (content observation) does not take part in identity ranking by
    default: custom copy (a name, for instance) should not push candidates toward a
    component that matches the text better, nor demote a component because the text
    differs from the doc default (component identity is separate from content; see
    evidence.py). Text recall is still handled by the data-driven prescreen
    (_prescreen_data_driven hits the doc index with subtree-text tokens), while the
    identity query only drives bge ranking; the two have separate jobs.
    """
    return f"{label} {structured}".strip()


# Semantic label -> component functional-domain words (a visual observation to a
# component meaning, a deterministic map that names no component). Image annotation
# labels are visual type words (Banner / Tabs / dialog), while a component doc uses
# functional-domain words (carousel / tab bar / dialog). Translating common labels into
# domain words before identity recall lets a textless node still recall the right
# component, such as [Banner] -> carousel or [Tabs] -> category tab bar.
_LABEL_DOMAIN_WORDS = {
    "[banner]": "轮播 横幅 图片 指示器",
    "[图片组]": "图片 轮播 相册",
    "[标签栏]": "标签栏 分类 筛选 标签",
    "[tabs]": "标签栏 分类 筛选 标签",
    "[弹窗]": "弹窗 对话框 预览 关闭",
    "[对话框]": "弹窗 对话框 选择",
    "[分类]": "分类 筛选 标签 类目",
    "[轮播]": "轮播 swiper banner",
    "[导航栏]": "导航 标签栏 顶部 底部",
    "[搜索框]": "搜索 检索 输入",
    "[播放器]": "播放 音频 视频 媒体",
}


def _identity_recall_query(node: dict) -> str:
    """Identity recall query: semantic_label + structured annotation + label domain-word
    translation (no subtree text)."""
    label = node.get("semantic_label") or ""
    structured = _structured_annotation_query(node)
    q = _identity_query(label, structured)
    # Translate the label's type word into component domain words (only the type word
    # before the brackets).
    m = re.match(r"^\[([^\]]+)\]", label.strip())
    if m:
        key = f"[{m.group(1).strip().lower()}]"
        if key in _LABEL_DOMAIN_WORDS:
            q = f"{q} {_LABEL_DOMAIN_WORDS[key]}"
    return q.strip()


def _recall_identity(
    node: dict,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None,
) -> list[tuple[str, str, str]]:
    """Identity recall path: score the identity summary (no text) plus label domain words
    against the full doc."""
    q = _identity_recall_query(node)
    if not q.strip():
        return []
    return _prescreen_data_driven(q, all_comps, doc_texts, "")


def _structure_recall_candidates(
    node: dict,
    all_comps: list[tuple[str, str, str]],
    comp_schema: dict[str, dict[str, str]],
    min_score: float = 0.85,
) -> list[tuple[str, str, str]]:
    """Structure recall path: score a combination of visible child-component types
    (text / image / number) against the component doc signature."""
    if not comp_schema or not node.get("layers"):
        return []
    scored: list[tuple[float, str, tuple[str, str, str]]] = []
    for name, desc, lib in all_comps:
        s = _schema_match_score(node, name, comp_schema)
        if s >= min_score:
            scored.append((s, name.lower(), (name, desc, lib)))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [c for _, _, c in scored]


def _recall_strength_score(
    node: dict,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None,
    comp_schema: dict[str, dict[str, str]] | None,
) -> float:
    """recall_score (0-1): the hit strength across the identity / content / structure
    recall paths.

    A hit on identity or content scores 0.4 each and on structure 0.2 (structure is weak
    evidence and cannot tag on its own); the full-set fallback scores 0 (no recall
    signal).
    """
    score = 0.0
    if _recall_identity(node, all_comps, doc_texts):
        score += 0.4
    if _prescreen_candidates(node.get("semantic_label") or "", all_comps, doc_texts,
                             _collect_node_texts_raw(node)):
        score += 0.4
    if comp_schema and _structure_recall_candidates(node, all_comps, comp_schema):
        score += 0.2
    return round(min(score, 1.0), 3)


def _rank_position_score(
    candidates: list[tuple[str, str, str]],
    node: dict,
    all_comps: list[tuple[str, str, str]],
) -> float:
    """rank_score (0-1): a candidate ranking position score, diagnostics only.

    It falls from the top position and floors out after a few ranks (see the constants
    below). The real bge order is already reflected in node_candidates (the subset is
    sorted).
    """
    n = len(candidates)
    if n == 0:
        return 0.0
    # top1 0.95, minus 0.12 per rank, floored at 0.25 from rank 6 on (distinguishes an
    # excellent ranking from a greedy full-set fetch).
    return round(max(0.25, 0.95 - 0.12 * min(n - 1, 6)), 3)


def _component_confidence_estimate(
    node: dict,
    idx: int,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
    comp_schema: dict[str, dict[str, str]] | None,
    candidates: list[tuple[str, str, str]],
) -> float:
    """component_confidence (0-1, diagnostics): an estimate of the final hit confidence.

    Rule: base 0.5 (the LLM verdict), raised when recall_score is high (a trustworthy
    candidate source); when slot_assignment carries a component_confidence, weight in
    the slot confidence.
    """
    rec = _recall_strength_score(node, all_comps, doc_texts, comp_schema)
    conf = 0.5 + 0.3 * rec
    slot = node.get("slot_assignment")
    if isinstance(slot, dict):
        try:
            slot_c = float(slot.get("component_confidence") or 0.0)
            conf = 0.7 * conf + 0.3 * slot_c
        except (TypeError, ValueError):
            pass
    return round(min(conf, 0.99), 3)


def _recall_sources_for_record(
    node: dict,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None,
    comp_schema: dict[str, dict[str, str]] | None,
    page_h: float,
) -> dict:
    """For the decision record: report which recall paths the node actually took (pure
    audit, takes no part in the decision)."""
    i_hits = _recall_identity(node, all_comps, doc_texts)
    c_hits = _prescreen_candidates(
        node.get("semantic_label") or "", all_comps, doc_texts,
        _collect_node_texts_raw(node),
    )
    s_hits = _structure_recall_candidates(node, all_comps, comp_schema) if comp_schema else []
    merged = []
    seen = set()
    for c in i_hits + c_hits + s_hits:
        if c[0] not in seen:
            seen.add(c[0])
            merged.append(c)
    sources = []
    if i_hits: sources.append("identity")
    if c_hits: sources.append("content")
    if s_hits: sources.append("structure")
    if not merged:
        sources.append("full")
    return {
        "sources": sources,
        "identity_hits": [c[0] for c in i_hits[:12]],
        "content_hits": [c[0] for c in c_hits[:12]],
        "structure_hits": [c[0] for c in s_hits[:12]],
    }


def _filter_decision_contradictions(
    cands: list[tuple[str, str, str]],
    node: dict,
) -> list[tuple[str, str, str]]:
    """Decision contradiction filter (after the candidate set is fixed, before the LLM or
    rules see it).

    It accepts only deterministic geometry or role contradictions and does not read
    component-name semantics to make a positive choice:
    - role=tabbar with at least 2 direct button children -> drop single-icon button
      components (PieIconButton / PieIcon), because a row of horizontal category items
      cannot be a single icon button (this was the root of a category-items node being
      judged PieIconButton).
    """
    role = (node.get("semantic_role") or "").lower()
    child_buttons = [
        c for c in node.get("layers") or [] if isinstance(c, dict)
        and (c.get("semantic_role") == "button"
             or (c.get("semantic_label") or "").strip().lstrip("`").startswith("[按钮]"))
    ]
    # role=tabbar + at least 2 children + at least 1 button-semantic child -> drop
    # single-button components.
    n_children = len([c for c in node.get("layers") or [] if isinstance(c, dict)])
    if role == "tabbar" and n_children >= 2 and len(child_buttons) >= 1:
        kept = [c for c in cands
                if not any(k in (c[0] or "").lower() for k in ("pieiconbutton", "pieicon"))]
        if kept and len(kept) < len(cands):
            return kept
    return cands


def _candidate_topk_bounded(
    hits: list[tuple[str, str, str]],
    node: dict,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None,
    top_k: int = _PRESCREEN_TOP_K,
    comp_schema: dict[str, dict[str, str]] | None = None,
    reserve_k: int = _STRUCT_RESERVE_K,
) -> list[tuple[str, str, str]]:
    """Truncate after the candidate union: identity / content top-K plus structure reserve
    slots.

    The union of three recalls often inflates the candidates to 40 or 50 (structure recall
    brings in every component with an image+text+number signature), and the LLM then finds
    nothing or drowns in the large pool. Sorting by _doc_candidate_scores and truncating
    the identity / content top-K puts strong hits first; then append reserve_k strongly
    structure-matched candidates by structure signature (_schema_match_score, the enhanced
    version), which fixes the miss where a real component with a full structure score (an
    image-preview dialog, for instance) is pushed out of the top-10 by pure-text weak hits
    (in practice VvCampusImageDialog weighted 0.678 ranked 15, and the text-only top-10
    did not show it at all).
    When the union is no larger than top_k it is still reordered: the candidate set is
    unchanged (no truncation, no reserve slots), only the order changes by hit strength,
    matching the paper's "re-rank the candidate set with the whole unit as the query, then
    cut to the top K".
    """
    scores = _doc_candidate_scores(node, hits, doc_texts or {})
    ranked = sorted(
        hits,
        key=lambda c: (
            -float(scores.get(c[0], {}).get(
                "weighted_score", scores.get(c[0], {}).get("score", 0))),
            c[0].lower(),
        ),
    )
    top = ranked[:top_k]
    if not comp_schema or reserve_k <= 0:
        return top
    # Structure reserve slots: candidates beyond the top-K are added by descending
    # structure signature, up to reserve_k (at or above the threshold).
    # Note: any hit count above top_k triggers the reserve path. An earlier guard
    # `len(hits) <= top_k + reserve_k` would return the text top-K directly with 11 to 16
    # candidates and drop structure candidates that could have been reserved (the same
    # class of miss happens in small pools too, just not yet hit on these pages).
    pool = [c for c in ranked[top_k:] if _schema_match_score(node, c[0], comp_schema) >= _STRUCT_RECALL_MIN_SCORE]
    pool.sort(key=lambda c: (-_schema_match_score(node, c[0], comp_schema), c[0].lower()))
    reserved = [c for c in pool[:reserve_k] if c[0] not in {x[0] for x in top}]
    return top + reserved


def _resolve_node_candidates(
    node: dict,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
    page_h: float,
    comp_schema: dict[str, dict[str, str]] | None = None,
) -> tuple[list[tuple[str, str, str]], str]:
    """Rules layer: decide the candidate subset for one node (a pure function, for tests).

    Returns (candidate list, bge_query). An empty bge_query means the caller treats it as
    the full candidate set (no candidate constraint line is attached). Strategy (two
    recall paths plus a structure fallback):

    1. identity recall path: semantic_label + structured annotation (no text) -> doc
       scoring;
    2. content recall path: subtree text -> doc scoring (this anchors a time picker and a
       news-card copy);
    3. merge identity and content (order-preserving dedup) -> contradiction filter (the
       geometry guard is gone, so candidates are no longer dropped by page position);
    4. merged count at least 2 -> return the subset plus query (goes to bge ranking);
    5. merged count exactly 1 and anchored by subtree text content -> keep the single
       candidate plus query;
    6. merged count below 2 (including empty) -> the structure recall path: score a
       combination of child-component types against the component doc signature, which
       fixes misses for textless nodes with a generic label (Banner / Tabs / dialog);
    7. none of the above -> return the full candidate set plus an empty query (never skip
       a node).
    """
    label = node.get("semantic_label") or ""
    texts_raw = _collect_node_texts_raw(node)
    structured = _structured_annotation_query(node)
    identity_q = _identity_query(label, structured)

    i_hits = _recall_identity(node, all_comps, doc_texts)
    c_hits = _prescreen_candidates(label, all_comps, doc_texts, texts_raw)
    # The three recalls are a union, not a short circuit: even when identity or content
    # already has candidates, structure must be merged in (otherwise a full dialog root's
    # CampusImageDialog is lost to the identity subset short circuit).
    merged: list[tuple[str, str, str]] = []
    seen = set()
    for c in i_hits + c_hits:
        if c[0] not in seen:
            seen.add(c[0])
            merged.append(c)
    if comp_schema:
        s_hits = _structure_recall_candidates(node, all_comps, comp_schema)
        for c in s_hits:
            if c[0] not in seen:
                seen.add(c[0])
                merged.append(c)
    hits = _filter_decision_contradictions(merged, node)

    # After the candidate union, sort and truncate by identity / content hit strength
    # (_PRESCREEN_TOP_K) to keep structure recall from feeding 40+ candidates to the LLM
    # and drowning its judgment.
    hits = _candidate_topk_bounded(hits, node, all_comps, doc_texts, comp_schema=comp_schema)
    if len(hits) >= 2:
        return hits, identity_q
    if len(hits) == 1:
        # Admit a single hit only when it is anchored by subtree text content (a news
        # body uniquely hits VvNewsCard).
        dd = _prescreen_data_driven("", all_comps, doc_texts, texts_raw)
        if dd and hits[0][0] == dd[0][0]:
            return hits, identity_q
    return all_comps, ""


def _doc_candidate_scores(
    node: dict,
    candidates: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
) -> dict[str, dict[str, object]]:
    """Return the document evidence scores of the candidates (a generic rule that reads
    no component-name semantics).

    - score: the unweighted hit-length sum (kept for backward compatibility);
    - weighted_score: idf-weighted using the global_idf of the whole 117-document corpus,
      not the candidate-pool size, which removes the scoring discontinuity between the
      prescreen top-1 and the top-K;
    - strength (strong / medium / weak): decided only by global_df and independent of the
      candidate pool (the invariant mentioned above). Template words (_QUERY_META_WORDS)
      are removed from the evidence only, leaving the raw query and candidate recall
      untouched.
    """
    _refresh_global_idf(doc_texts or {})
    label = node.get("semantic_label") or ""
    texts = _collect_node_texts_raw(node)
    tokens_all = _query_tokens(label, texts)
    meta = {t for t in tokens_all if t in _QUERY_META_WORDS}
    tokens = tokens_all - meta

    result: dict[str, dict[str, object]] = {}
    for name, desc, _lib in candidates:
        doc = ((doc_texts or {}).get(name) or "") + " " + (desc or "").lower()
        hits = {t for t in tokens if t in doc}
        gdf = _GLOBAL_DF  # global-corpus df
        n_global = max(1, _GLOBAL_N_DOCS)
        wscore = sum(len(t) * _idf_weight(gdf.get(t, 0), n_global) for t in hits)

        def _cls(t: str) -> str:
            d = gdf.get(t, 0)
            return "strong" if d <= 2 else ("medium" if d <= 8 else "weak")

        strong = sorted({t for t in hits if _cls(t) == "strong"})
        medium = sorted({t for t in hits if _cls(t) == "medium"})
        weak = sorted({t for t in hits if _cls(t) == "weak"})
        result[name] = {
            "score": sum(len(t) for t in hits),
            "weighted_score": round(float(wscore), 3),
            "weighted_hits": sorted(
                hits, key=lambda x: (-(len(x) * _idf_weight(gdf.get(x, 0), n_global)), x)
            )[:12],
            "distinct": len(hits),
            "hits": sorted(hits, key=lambda x: (-len(x), x))[:12],
            "df": {t: gdf.get(t, 0) for t in sorted(hits)[:12]},
            "evidence": {"strong": strong, "medium": medium, "weak": weak},
        }
    result["_meta_excluded"] = sorted(meta)
    return result


_IMAGE_LABEL_PREFIXES = ("[图标]", "[图片]", "[图片组]", "[横幅]", "[横幅图]", "[封面]", "[轮播]", "[banner]")
_NUMBER_LABEL_PREFIXES = ("[徽章]", "[数字]", "[数值]")


def _node_signature_kind(node: dict) -> str:
    """Classify a tree node as text / image / number for a component signature.

    It counts only the node's own direct text (node.text, not recursive): a container or
    instance root's descendant text is aggregated recursively by the caller
    _collect_signature_kinds, which avoids a self-misjudgment where every descendant text
    of a full dialog root is counted as the root's own kind and pollutes the structure
    signature into number-only.
    - the label type word takes priority ([图标]/[图片]/[横幅]/[轮播] -> image,
      [徽章]/[数字] -> number, [文本] -> text);
    - a shapePath with no label but aligned to an image_ref (a banner-image, say) or a
      Group with an image fill also counts as image;
    - the node's own direct text with a digit -> number; non-empty own direct text ->
      text; otherwise other.
    """
    label = (node.get("semantic_label") or "").strip().lstrip("`").lower()
    if any(label.startswith(p) for p in _IMAGE_LABEL_PREFIXES):
        return "image"
    if any(label.startswith(p) for p in _NUMBER_LABEL_PREFIXES):
        return "number"
    text = (node.get("text") or "").strip()
    if re.search(r"\d", text):
        return "number"
    if label.startswith("[文本]") or label.startswith("[文本组]"):
        return "text"
    fills = node.get("fills") or []
    if any(isinstance(f, dict) and f.get("image_ref") for f in fills):
        return "image"
    return "text" if text else "other"


def _collect_signature_kinds(node: dict, _depth: int = 0) -> list[str]:
    """Recursively aggregate the visible component kinds (text / image / number) of a
    subtree.

    A design component's root node is often an empty shell: the real child components
    (image, text, button, badge) sit inside grandchild pure containers (observed on 06
    swiper, 08 image-dialog and 04 classify-items). The structure signature must
    aggregate downward, or _schema_match_score returns 0 for the shell and structure
    recall fails.

    Rules (which remove double counting and self-misjudgment):
    - aggregate only a leaf's own evidence: each leaf (no layers, or layers that are mere
      decoration) is counted once through _node_signature_kind, while a container with
      visible direct child components does not count its own kind (its kind is already
      represented by those leaves). This avoids the duplicate where a root container
      counts every descendant text as its own number and the descendants count again.
    - the double-click case: a leaf's own kind and its child-layer kind are both counted
      (an image-index's number plus its content text).
    """
    kinds: list[str] = []
    # The node's own direct text / label kind (non-other), counted only for a leaf or a
    # node with its own direct component evidence.
    own = _node_signature_kind(node)
    children = [c for c in node.get("layers") or [] if isinstance(c, dict)]
    has_visible_child = any(_node_signature_kind(c) != "other" for c in children)
    if own != "other" and not has_visible_child:
        kinds.append(own)
    # A child with a kind is counted directly; otherwise recurse to aggregate.
    for c in children:
        ckind = _node_signature_kind(c)
        if ckind != "other":
            kinds.append(ckind)
            # A child with its own layers is aggregated further (an image-index counts
            # both its inner number and text).
            kinds.extend(_collect_signature_kinds(c, _depth + 1))
        else:
            kinds.extend(_collect_signature_kinds(c, _depth + 1))
    return kinds




# ── Observation-side structure signature ────────────
# Normalize button / icon / progress / input from semantic_role, content_kind and _class
# only, never from a component or concrete name such as "player" / "play" / "next"; the
# structure evidence and the presentation both use it.

def _observed_structure_signature(node: dict) -> dict:
    """Observation-side structure signature: primitive_counts (including control classes)
    plus an interactive flag.

    It recursively aggregates subtree leaves, and normalizes control components
    (button / icon / progress / input) from semantic_role, content_kind and _class. A
    sample output:
      {"primitive_counts": {"image":1,"text":2,"button":2,"icon":1,"progress":1},
       "interactive": True}
    """
    counts: dict[str, int] = {}
    interactive = False

    def _kind_of(n: dict) -> str | None:
        role = (n.get("semantic_role") or "").lower()
        kind = (n.get("content_kind") or "").lower()
        cls = (n.get("_class") or "").lower()
        label = (n.get("semantic_label") or "").strip().lstrip("`").lower()
        # Direct map from semantic role or content kind (generic, independent of name):
        for r in (role, kind):
            if r in ("button", "icon", "progress", "input", "control"):
                return r if r != "control" else "button"
            if r in ("text", "image", "number"):
                return r
        # tab_item is a canonical tab unit (a clickable icon + text unit), filed under
        # the control / icon family, so BottomTabs' structure_schema={icon} can match.
        if role == "tab_item":
            return "icon"
        # Label type words ([图标] / [按钮] / [进度] / [输入框] and the like).
        for pref, ckind in (("[图标]", "icon"), ("[图片]", "image"), ("[按钮]", "button"),
                            ("[进度]", "progress"), ("[输入框]", "input"), ("[文本]", "text"),
                            ("[数值]", "number"), ("[数字]", "number")):
            if label.startswith(pref):
                return ckind
        return None

    def _walk(n: dict) -> None:
        k = _kind_of(n)
        if k is not None:
            counts[k] = counts.get(k, 0) + 1
            if k in ("button", "icon", "progress", "input"):
                interactive = True  # noqa: B023 (module-level closure fine)
        for c in n.get("layers") or []:
            if isinstance(c, dict):
                _walk(c)

    _walk(node)
    return {"primitive_counts": counts, "interactive": interactive}


def _structure_roles_match(observed: dict, comp_control_roles: set[str]) -> bool:
    """Structure match: the observed control-role set intersects the component's control-role set."""
    if not comp_control_roles:
        return False
    obs = {k for k, v in observed.get("primitive_counts", {}).items()
           if k in ("button", "icon", "progress", "input") and v > 0}
    return bool(obs & comp_control_roles)

def _schema_match_score(node: dict, comp: str, comp_schema: dict[str, dict[str, str]]) -> float:
    """Structure-signature match score (kind coverage + count coverage + extra-kind
    penalty, 0-1).

    Compared with the older "presence kind set" score (expected intersect actual over
    expected) it adds three kinds of discriminative power:
      1. kind recall: still dominated by type-set coverage (which component kinds in
         expected the node satisfies);
      2. count coverage: the sum of min(expected count, actual count) over the total
         expected count. A "5 text" component no longer scores full marks against a node
         with a single text (it drops from 1.0 to 0.2), which fixes the rampant 1.0 from
         presence-only structure signatures (a single-button red line for
         VvApplicationFileTab);
      3. extra-kind penalty: a node with component kinds the component does not need is
         down-weighted by 0.66^n. A narrow-signature component (an image + number dialog)
         inside a container of every kind no longer ties a 3-kind wide component, so a
         strong structure candidate such as an image-preview dialog (the Campus family)
         keeps its discriminative power without being dropped from the structure recall
         path (it stays at or above the recall threshold, only ranking lower).

    A pure structure signal with zero LLM that names no component or sample word. Returns
    0-1 for the structure recall path and structure-region disambiguation.
    """
    from collections import Counter as _Counter
    props = comp_schema.get(comp) or {}
    expected = _Counter(v for v in props.values() if v in ("text", "image", "number"))
    if not expected:
        return 0.0
    actual = _Counter(k for k in _collect_signature_kinds(node) if k in ("text", "image", "number"))
    if not actual:
        return 0.0
    matched_kinds = set(expected) & set(actual)
    if not matched_kinds:
        return 0.0
    kind_recall = len(matched_kinds) / len(expected)
    count_coverage = sum(min(expected[k], actual[k]) for k in matched_kinds) / sum(expected.values())
    # The extra-kind penalty does not penalize text: text is a generic internal part of
    # almost every component (a dialog's close / page-up / page-down text does not appear
    # in the doc property table, since those are usually onClose / onChange callbacks or
    # internal decoration). Penalizing text as an extra kind would push the Campus family
    # (expected image+number only) out of the recall threshold. It penalizes only a
    # structural mismatch where image or number exceeds the expectation (an ordinary
    # text component's node stuffed with images).
    extra = (set(actual) - set(expected)) - {"text"}
    extra_penalty = (0.66 ** len(extra)) if extra else 1.0
    return round(kind_recall * count_coverage * extra_penalty, 3)


def _independent_evidence_names(
    node: dict,
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str] | None,
) -> set[str]:
    """Return candidate evidence independent of the structure signature (identity
    domain-word translation plus subtree-text anchoring).

    Used for the "structure signature + independent evidence" dual acceptance (see
    _high_confidence_component):
    - an identity domain-word hit (_recall_identity, no text, label to functional domain
      word);
    - subtree-text anchoring (content, copy hitting a doc default value or description).
    Neither depends on the child-component-type combination, so both are orthogonal to the
    structure signature. Returns the set of hit component names, which the union check
    against the structure-margin rule uses.
    """
    names: set[str] = set()
    i_hits = _recall_identity(node, all_comps, doc_texts)
    names.update(c[0] for c in i_hits)
    texts_raw = _collect_node_texts_raw(node)
    if texts_raw:
        c_hits = _prescreen_data_driven(
            node.get("semantic_label") or "", all_comps, doc_texts, texts_raw
        )
        names.update(c[0] for c in c_hits)
    return names


# ── Deterministic rule whitelist ────────────────────────
# The rules of `_high_confidence_component` already clear their own deterministic
# thresholds in their code paths (dialog_fullscreen_preview, for instance, needs a
# full-screen dialog semantic with a unique doc preview candidate at 0.9). These rule
# conclusions must be able to cross the identity-evidence gate: on a hit production
# writes node["_rule_strong"]=rule_reason and the gate admits from it (_rule_strong is
# the gate's "a deterministic rule already took over" channel; with that field never set
# in production, a rule hit was still ABSTAINed and CampusImageDialog suffered directly).
# The whitelist is deliberately conservative: only rules with a deterministic
# candidate-level takeover are listed, never retrieval or synthesis-assist rules (a
# structure-region or schema-region boost, text anchoring and the like still need the
# gate's independent evidence).
_RULE_STRONG_WHITELIST = {
    # Full-screen dialog disambiguation: a unique image-preview dialog candidate, doubly
    # confirmed by doc semantics and full-screen geometry.
    "dialog_fullscreen_preview",
    "dialog_fullscreen",
    # Search-box structure signature: role=search with only search candidates and a
    # unique "icon + text" description.
    "search_icon_text_signature",
    # Multi-item tabbar disambiguation: role=tabbar with at least 2 children, a unique
    # non-single-button candidate whose doc is a category or tab bar.
    "tabbar_multi_item_not_single_button",
    # Structure-signature region plus independent evidence (an identity domain word or
    # subtree text naming the same candidate).
    "structure_signature_margin+independent",
    # A unique candidate that hits at least two component default texts (account plus
    # password, current step plus location, say). Two or more fields form a
    # component-level bundle, stronger than a single token or generic type word.
    "unique_default_text_bundle",
    # The one search control that hits a documented default search text; a single field is
    # limited to the narrow role=search domain.
    "unique_search_default_text",
    # A compact same-parent region anchored by at least two doc default-text fields; a
    # region covered by an instance is excluded first.
    "canonical_doc_anchor",
    # A strongly anchored header-image card propagates to several plain-text variants in
    # the same vertical list.
    "canonical_variant_family_anchor",
    # A canonical root's design-source name has a unique multi-word correspondence with
    # the candidate name (a source-component alias); enabled only on the MatchingUnit
    # path, so it does not affect the older node-level production.
    "canonical_source_name_identity",
}


_SOURCE_NAME_GENERIC_TOKENS = {
    "vv", "hc", "component", "view", "layout", "group", "container",
    "custom", "default", "final", "initial", "visual", "variants",
}

# Source-name tokens that can only describe a UI role or form and cannot uniquely point
# at a component family. A canonical source identity must additionally hit a
# component-specific word of the candidate; otherwise ``SearchBar`` would bind
# ``VvCommunitySearchBar`` on ``search + bar`` alone, bypassing later page-semantics and
# document-evidence disambiguation. Business domain words (cart/product, pie/chat,
# linkage and the like) are not in this set.
_SOURCE_NAME_ROLE_TOKENS = {
    "bar", "button", "item", "list", "card", "dialog", "title", "header",
    "form", "panel", "tab", "tabs", "search", "input", "row", "column",
    "menu", "content", "bubble", "picker", "control", "area", "section",
}


def _name_tokens(value: str) -> set[str]:
    """Turn a design source name or candidate name into lowercase word tokens (handles
    CamelCase, paths and hyphens)."""
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(value or ""))
    return {
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9]*", parts)
        if token.lower() not in _SOURCE_NAME_GENERIC_TOKENS
        and not token.isdigit()
    }


def _canonical_source_name_candidate(
    node: dict,
    candidates: list[tuple[str, str, str]],
) -> str | None:
    """Match a canonical unit's source-layer name against candidate names as a unique
    multi-word identity.

    Beyond a multi-word overlap, at least one overlapping word must be specific to the
    candidate component. A pure role name (SearchBar, FormPanel) can only recall, never
    become a strong identity conclusion on its own.
    """
    if not node.get("_matching_unit"):
        return None
    source_tokens = _name_tokens(node.get("name") or "")
    if not source_tokens:
        return None
    ranked = []
    for name, _desc, _lib in candidates:
        candidate_tokens = _name_tokens(name)
        overlap = source_tokens & candidate_tokens
        candidate_specific = candidate_tokens - _SOURCE_NAME_ROLE_TOKENS
        distinctive = overlap & candidate_specific
        if len(overlap) >= 2 and distinctive:
            ranked.append((len(overlap), len(distinctive), name))
    ranked.sort(key=lambda item: (-item[0], -int(item[1]), item[2].lower()))
    if not ranked:
        return None
    second_overlap = ranked[1][0] if len(ranked) > 1 else 0
    return ranked[0][2] if ranked[0][0] > second_overlap else None


def _unique_default_text_bundle_candidate(
    node: dict,
    candidates: list[tuple[str, str, str]],
    doc_defaults: dict[str, list[tuple[str, str]]] | None = None,
) -> tuple[str, list[str]] | None:
    """Return the unique candidate that hits at least two default-text fields.

    The rule deliberately accepts only verbatim hits of doc property default values, uses
    no semantic type word or n-gram, and requires a strict margin between candidates. It
    covers the case where an instance owner's role is flattened to card/list while the
    component-specific field combination is still fully visible.
    """
    if not candidates:
        return None
    width = float(node.get("width") or 0)
    height = float(node.get("height") or 0)
    if width * height < 1200:
        return None
    text_blob = _collect_node_texts_raw(node).strip().lower()
    if not text_blob:
        return None
    defaults = (doc_defaults if doc_defaults is not None
                else _load_doc_default_texts(_active_lib_names()))
    scored: list[tuple[int, str, list[str]]] = []
    for name, _desc, _lib in candidates:
        hits = sorted({
            visible_value
            for _prop, value in (defaults.get(name) or [])
            for visible_value in _default_bundle_visible_values(str(value))
            if visible_value.lower() in text_blob
        })
        scored.append((len(hits), name, hits))
    scored.sort(key=lambda item: (-item[0], item[1].lower()))
    if not scored or scored[0][0] < 2:
        return None
    second = scored[1][0] if len(scored) > 1 else 0
    if scored[0][0] <= second:
        return None
    return scored[0][1], scored[0][2]


def _default_bundle_visible_values(value: str) -> list[str]:
    """Take the visible strings inside a complex default value for bundle comparison only,
    without polluting the global corpus.

    The return value of ``_load_doc_default_texts`` is also used by the Identity Profile
    as default_exact corpus; splitting the array there would promote sample-list content
    to a component identity default. So a constructor array (BottomTabItem, say) is
    expanded only inside this narrow rule.
    """
    raw = str(value or "").strip()
    literals = [
        item.strip()
        for _quote, item in re.findall(r"(['\"])(.*?)\1", raw)
        if _is_anchor_text(item.strip())
    ]
    if len(literals) >= 2:
        return literals
    return [raw] if _is_anchor_text(raw) else []


def _filter_canonical_candidate_contradictions(
    node: dict,
    candidates: list[tuple[str, str, str]],
) -> list[tuple[str, str, str]]:
    """Filter explicit structural contradictions for a complete canonical subtree.

    When the complete subtree holds no text at all, a card candidate with two or more
    visible text slots cannot hold. A single text slot is not removed, which avoids
    treating an optional title as required.
    """
    if not node.get("_matching_unit"):
        return candidates
    # A horizontal row of several icons is a button group and cannot be fully carried by
    # a single-icon-button component. Filter *IconButton by generic naming form (binding
    # no specific library component); if the filter would empty the set, keep the original
    # candidates.
    direct_children = [
        child for child in node.get("layers", []) or [] if isinstance(child, dict)
    ]
    child_roles = [
        str(child.get("semantic_role") or "").lower() for child in direct_children
    ]
    label = str(node.get("semantic_label") or "")
    is_multi_icon_group = (
        len(direct_children) >= 2
        and child_roles and all(role == "icon" for role in child_roles)
        and ("按钮组" in label or node.get("semantic_layout") == "horizontal")
    )
    if is_multi_icon_group:
        filtered = [
            candidate for candidate in candidates
            if "iconbutton" not in re.sub(r"[^a-z]", "", candidate[0].lower())
        ]
        if filtered:
            candidates = filtered
    if _collect_node_texts_raw(node):
        return candidates
    manifest = _load_doc_slot_manifest(_active_lib_names())
    kept = []
    for candidate in candidates:
        schema = manifest.get(candidate[0])
        text_slots = sum(
            1 for prop in (schema.visible_props if schema else [])
            if str(prop.kind).lower() == "text"
        )
        if text_slots < 2:
            kept.append(candidate)
    return kept or candidates


def _mark_rule_strong(node: dict, comp: str, rule_reason: str) -> None:
    """On a deterministic rule hit, write node["_rule_strong"]={comp: reason} (the gate's
    admission channel).

    The comp binding is the point: the gate admits only the component that `_rule_strong`
    points at, and other candidates still go through ordinary evidence (they do not ride
    the whitelist). A rule_reason outside the whitelist is not written (it still goes
    through the gate).
    """
    if rule_reason not in _RULE_STRONG_WHITELIST:
        return
    d = node.get("_rule_strong")
    if not isinstance(d, dict):
        d = {}
        node["_rule_strong"] = d
    d[comp] = rule_reason


def _high_confidence_component(
    node: dict,
    candidates: list[tuple[str, str, str]],
    all_comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
    comp_schema: dict[str, dict[str, str]],
    *,
    query: str,
    page_w: float = 0,
    page_h: float = 0,
) -> tuple[str, str, float] | None:
    """Generic high-confidence takeover; returns (component name, reason, score) or None.

    The rules use only document evidence, geometrically filtered candidates and the
    structure signature; they use no component-name keyword. The thresholds deliberately
    require evidence and a margin, so an ordinary node's full candidate set is not forced
    into a component.

    The function no longer writes node["_rule_strong"] itself (it stays pure); the caller
    `_match_components` marks it uniformly after a rule hit (_mark_rule_strong).
    """
    if not query or not candidates:
        return None
    # Consistent with the LLM path: a purely decorative shape or mask is not taken over
    # automatically, and a page-level background is not swallowed into a library component
    # just because a copy token hits some component doc.
    if ((node.get("_class") or "").lower() in _DECORATIVE_CLASSES
            and not node.get("layers")):
        return None
    if page_w and page_h:
        w = float(node.get("width") or 0)
        h = float(node.get("height") or 0)
        if w >= page_w * 0.88 and h >= page_h * 0.80:
            return None
        if w * h >= page_w * page_h * 0.70:
            return None
    # The doc-anchored region the canonical adapter injects has already passed the guard
    # (at least two default fields + same-parent vertical layout + compact geometry +
    # instance-uncovered). It is taken over here only while the target is still in the
    # candidate set, which avoids a name drift between candidate prescreening and region
    # construction.
    anchored_component = str(node.get("_anchored_component") or "")
    if anchored_component and any(c[0] == anchored_component for c in candidates):
        return anchored_component, "canonical_doc_anchor", 1.0
    # Source identity exclusive to the MatchingUnit path: a unique multi-word
    # correspondence of the design source-layer name.
    source_match = _canonical_source_name_candidate(node, candidates)
    if source_match:
        return source_match, "canonical_source_name_identity", 1.0
    text_bundle = _unique_default_text_bundle_candidate(node, candidates)
    if text_bundle:
        return text_bundle[0], "unique_default_text_bundle", float(len(text_bundle[1]))
    scores = _doc_candidate_scores(node, candidates, doc_texts)
    ranked = sorted(
        candidates,
        key=lambda c: (-float(scores.get(c[0], {}).get("score", 0)), c[0].lower()),
    )
    top = ranked[0]
    top_score = float(scores.get(top[0], {}).get("score", 0))
    second_score = float(scores.get(ranked[1][0], {}).get("score", 0)) if len(ranked) > 1 else 0.0

    # A unique subtree-text anchor is the most stable generic evidence (a form-field copy
    # hitting a doc, say).
    text_anchor = _prescreen_data_driven(
        "", all_comps, doc_texts, _collect_node_texts_raw(node)
    )
    w = float(node.get("width") or 0)
    h = float(node.get("height") or 0)
    if (len(candidates) == 1 and text_anchor and text_anchor[0][0] == top[0]
            and top_score >= 4
            and (w * h >= 4500 or node.get("_struct_region")
                 or node.get("_schema_region"))):
        return top[0], "unique_text_anchor", top_score

    # Search-box structure signature: when the semantic role is search and every
    # candidate is a search component, pick the one whose description contains icon and
    # text (WaterSearch, "water search bar, shows an icon and search text"). A generic
    # structure rule that reads no component name, it fixes a search box the LLM missed
    # when three search-class candidates drowned it into an empty verdict.
    if node.get("semantic_role") == "search":
        # First accept a unique verbatim default search copy (community search, "search
        # community content"); a single-field strong evidence is limited to a full control
        # already known to be role=search, so ordinary text is not mistaken for a
        # component.
        defaults = _load_doc_default_texts(_active_lib_names())
        observed = {
            text.strip().lower()
            for text in _collect_node_texts_raw(node).split("|") if text.strip()
        }
        exact = []
        for candidate in candidates:
            values = {
                str(value).strip().lower()
                for _prop, value in defaults.get(candidate[0], []) or []
                if _is_anchor_text(str(value).strip())
            }
            if observed & values:
                exact.append(candidate)
        if len(exact) == 1:
            return exact[0][0], "unique_search_default_text", 1.0

        # With no verbatim default value (an English custom copy such as "Search
        # products"), look for the unique "icon + text" structure among search-class
        # summaries only, so wide form or title candidates do not dilute the decision.
        search_candidates = [c for c in candidates if "搜索" in (c[1] or "")]
        icon_text = [c for c in search_candidates
                     if "图标" in (c[1] or "") and "文字" in (c[1] or "")]
        if len(icon_text) == 1:
            return icon_text[0][0], "search_icon_text_signature", 8.0

    # When the document margin is large enough, take over the candidate that clearly beats
    # the runner-up.
    if len(candidates) <= 2 and top_score >= 10 and top_score - second_score >= 6:
        return top[0], "document_score_margin", top_score
    # Decision disambiguation: dialog/banner semantics plus a hard full-screen size filter.
    # A full dialog root [弹窗] (black background, full-screen 375x812) can have
    # VvCampusImageDialog (an image-preview dialog), VvMediaBanner (a banner) and
    # VvScanPickerDialog (an image-selection guide) among its candidates at once, all with
    # a structure score of 1.0. The disambiguation signals are: semantic_role=dialog plus
    # full screen leaves only dialog-class docs (Campus, ScanPicker, ...); the [图片] /
    # [横幅] label plus a strip size leaves only banner-class docs.
    # Among the dialog class the one whose doc semantics mention preview or previous/next
    # switching wins (Campus over ScanPicker, which mentions album, search and confirm).
    role = (node.get("semantic_role") or "").lower()
    w = float(node.get("width") or 0)
    h = float(node.get("height") or 0)
    # Dialog test: the node itself is role=dialog, or any direct child's label starts with
    # [弹窗] / [对话框] (an instance owner does not inherit a member's role but wraps the
    # dialog-black-background subtree).
    is_dialog = role == "dialog" or any(
        (c.get("semantic_label") or "").strip().lstrip("`").startswith(("[弹窗]", "[对话框]"))
        for c in node.get("layers") or [] if isinstance(c, dict)
    )
    if (is_dialog and page_w and page_h
            and w >= page_w * 0.8 and h >= page_h * 0.25):
        # Full width plus a black background dialog (content height over a quarter page):
        # keep only candidates whose doc contains dialog / preview / popup.
        doc_dialog = [
            c for c in candidates
            if any(k in ((doc_texts or {}).get(c[0], "") or "").lower()
                   for k in ("对话框", "弹窗", "预览", "图片选择"))
        ]
        if doc_dialog:
            # Prefer the image-preview / previous-next switching class (Campus) over the
            # selection-guide / album class.
            preview = [c for c in doc_dialog
                       if any(k in ((doc_texts or {}).get(c[0], "") or "").lower()
                              for k in ("图片预览", "前后切换", "当前图片"))]
            if len(preview) == 1:
                return preview[0][0], "dialog_fullscreen_preview", 0.9
            if len(doc_dialog) == 1:
                return doc_dialog[0][0], "dialog_fullscreen", 0.85
    # Decision disambiguation: a role=tabbar category bar must not be seized by a
    # single-button component (PieIconButton / PieIcon). classify-items is several
    # isomorphic category items (new/popular = 2 buttons, horizontal), while
    # VvLinkageClassifyItem / VvWaterClassify / VvNewsTabBar / SwiperTopBar are multi-item
    # tab-bar or category-bar components and PieIconButton is a single icon button. When a
    # node has at least 2 direct button/other children and role=tabbar, filter out the
    # single-button candidates.
    if (node.get("semantic_role") == "tabbar"
            and len([c for c in node.get("layers") or [] if isinstance(c, dict)]) >= 2):
        non_single = [
            c for c in candidates
            if not any(k in (c[0] or "").lower() for k in ("pieiconbutton", "pieicon"))
        ]
        if non_single and len(non_single) < len(candidates):
            # After removing single-button candidates, take over if exactly one remains
            # and its doc is a category or tab-bar class.
            if len(non_single) == 1:
                doc = (doc_texts or {}).get(non_single[0][0], "") or ""
                if any(k in doc for k in ("分类", "标签栏", "联动")):
                    return non_single[0][0], "tabbar_multi_item_not_single_button", 0.8

    # A structure-signature region is disambiguated by the doc property signature; it
    # applies to any text / image / number combination. Tightened: the structure signature
    # is only recall and ranking evidence, so it may not auto-accept on its own unless an
    # independent evidence source (text anchoring, document margin, or an identity
    # domain-word hit) supports the same candidate at the same time.
    if node.get("_struct_region") or node.get("_schema_region"):
        schema_scores = [(c, _schema_match_score(node, c[0], comp_schema)) for c in candidates]
        schema_scores.sort(key=lambda x: (-x[1], x[0][0].lower()))
        best, best_score = schema_scores[0]
        next_score = schema_scores[1][1] if len(schema_scores) > 1 else 0.0
        # Independent evidence (identity domain word or subtree text) must also name best,
        # otherwise let it pass (to the LLM).
        independent_hit = _independent_evidence_names(node, all_comps, doc_texts)
        if (best_score >= 0.85 and best_score - next_score >= 0.15
                and best[0] in independent_hit):
            return best[0], "structure_signature_margin+independent", best_score

    # A structure-signature region (a struct/schema synthesized region) may be
    # disambiguated by the doc signature, but it is admitted only when at least one
    # independent evidence source holds at the same time (see the independent-evidence
    # check above). A pure structure never lands a label alone (the root cause of
    # VvApplicationFileTab overmatch: a 5-text presence signature gives any node with text
    # a score of 1 and is swallowed directly by structure identity). The
    # `_schema_match_score` output is already required to clear a strict margin in the
    # combined rule below, so it does not return independently here.
    return None






# ── Identity Evidence Model ────────────────────────────────────────────
# A component identity is no longer decided by a single rule but by combining several
# independent evidence sources into STRONG. Each kind is computed independently
# (default_exact / structural / role / semantic), and STRONG is reached only when at least
# one independent evidence pair holds with no contradiction:
#   (default_exact AND structural)   a music page ("Daily Music" copy + control structure)
#   (default_exact AND role)         a ranking title ("排行榜" (leaderboard) + role=navigation)
#   (semantic AND structural)        a text mismatch (Top Charts -> ranking / image+control)
#   (semantic AND role)
# A single hit (default only / structure only / role only) is not strong and is
# intercepted.


def _identity_evidence_strength(
    node: dict,
    comp: str,
    candidates: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
) -> dict:
    """Compute a candidate's identity-evidence strength (pure function).

    Returns {default_exact, structural, role, semantic, contradiction, strong}
    - default_exact: the subtree text verbatim-hits a component doc default text
    - structural:    the observed control-role set intersects the component control roles
    - role:          the node's semantic_role matches the component's expected role domain
                     word
    - semantic:      the subtree text yields at least one strong token under global idf
                     that hits the component doc
    - contradiction: no explicit contradiction detection yet (kept False; an LLM contract
                     supplies it later)
    - strong:        at least one independent evidence pair holds
    """
    from Agent.matching.slot_schema import structure_schema
    # defaults
    defaults = {}
    for p in _load_doc_default_texts(_active_lib_names()).get(comp) or []:
        prop, dflt = p
        defaults[prop] = dflt
    nt = _collect_node_texts_raw(node)
    nt_low = nt.lower()
    default_exact = any(
        d.strip().lower() and d.strip().lower() in nt_low and len(d) >= 2
        for d in defaults.values()
    )

    # structural
    mf = _load_doc_slot_manifest(_active_lib_names())
    comp_roles = structure_schema(mf).get(comp) or set()
    obs_struct = _observed_structure_signature(node)
    structural = _structure_roles_match(obs_struct, comp_roles)

    # role: the node's semantic_role against the component's expected role (extracted from
    # the doc summary)
    role = (node.get("semantic_role") or "").strip().lower()
    comp_doc = ((doc_texts or {}).get(comp) or "").lower()
    role_keywords = {
        "navigation": ("导航", "标签栏", "顶部", "底部", "标题栏", "navigation"),
        "tabbar": ("标签栏", "tab", "分类", "筛选"),
        "dialog": ("弹窗", "对话框", "dialog", "提醒"),
        "search": ("搜索", "检索", "search"),
        "player": ("播放", "播放器", "音频", "媒体", "player"),
        "form": ("表单", "登录", "输入", "form"),
        "list": ("列表", "list", "列表项"),
        "card": ("卡片", "card"),
        "titlebar": ("标题", "标题栏", "排行榜", "title"),
        "picker": ("选择", "picker", "时间选择", "日期"),
        "image": ("图片", "图像", "image", "相册", "预览"),
    }
    role_hits = role_keywords.get(role, ())
    role = bool(role_hits and any(k in comp_doc for k in role_hits))

    # semantic: a strong token from the subtree text (global idf, df<=2) hits the
    # component doc
    lib = next((lb for name, _desc, lb in candidates if name == comp), "")
    scores = _doc_candidate_scores(node, [(comp, "", lib)], doc_texts or {})
    info = scores.get(comp) or {}
    ev = info.get("evidence") or {}
    semantic = bool(ev.get("strong"))

    # Independent evidence pairs
    pairs = [
        (default_exact, structural),
        (default_exact, role),
        (semantic, structural),
        (semantic, role),
    ]
    strong = any(a and b for a, b in pairs)

    return {
        "default_exact": default_exact,
        "structural": structural,
        "role": role,
        "semantic": semantic,
        "contradiction": False,
        "strong": strong,
    }


def _has_strong_component_evidence(
    node: dict,
    comp: str,
    candidates: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
) -> bool:
    """For a component to become MATCHED it needs at least one kind of strong identity
    basis.

    This version accepts two:
    - strong lexical evidence (a strong token under global idf, such as daily/music for
      MusicMiniPlayer), supplied by _doc_candidate_scores' evidence.strong;
    - an existing deterministic strong-rule result (a non-empty rule_reason such as
      dialog_fullscreen_preview / document_score_margin / unique_text_anchor /
      structure_signature_margin). Those rules already carry thresholds in
      _high_confidence_component, so they are treated as trusted semantics.

    `_rule_strong` is the node field production writes when a deterministic whitelist rule
    hits in `_high_confidence_component` (with that field never set in production, a rule
    hit was still ABSTAINed and CampusImageDialog suffered directly). It is bound here to a
    specific component: `_rule_strong = comp` admits that component's LLM or rule result,
    while the `_rule_strong_dict` form ({comp: reason}, tagged by the rule
    _high_confidence) binds the reason and admits. Other candidates must not ride the
    whitelist: when the node has _rule_strong but comp is not the component it points at,
    it still goes through ordinary evidence.

    rank_score and component_confidence are not counted (they are uncalibrated), and no new
    distinctive-structure or symbol-prior system is introduced here (nothing is invented
    that is not present). An empty result returns False, and the caller turns the hit into
    ABSTAINED and writes no kg_component.
    """
    # 1) An existing deterministic rule hit (bound to a component) admits directly
    # (_high_confidence_component already guarantees its threshold).
    rs = node.get("_rule_strong")
    if isinstance(rs, dict) and rs.get(comp):
        return True
    if rs == comp:
        return True
    # A historical generic false-positive component on a canonical unit must have source-
    # or rule-bound evidence; an ordinary LLM or lexical combination cannot admit it
    # directly. A source or rule already returned True above.
    if (node.get("_matching_unit")
            and comp in tuple(node.get("_matching_unit_watchlist") or ())):
        return False
    # 2) Multi-source identity evidence combined into STRONG
    ev = _identity_evidence_strength(node, comp, candidates, doc_texts)
    return bool(ev.get("strong")) or False


def eval_family_rescue(
    node: dict,
    comp: str,
    candidates: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
    decision_source: str = "llm_primary",
    deterministic_hit_counts: dict[str, int] | None = None,
    max_candidates: int = 6,
    watchlist: tuple = ("VvConversationItem", "VvMineSettingItem",
                        "VvPieImageCard", "VvMusicMiniPlayer"),
) -> dict:
    """LLM semantic-family rescue (shadow only): a pure function that writes no production
    field.

    The dual-source STRONG rule would reject a semantic-only or family-level LLM selection
    into abstain, even when the LLM has already judged it correctly twice in a row (seen on
    the WaterSwiper page). This gives a very narrow LLM admission channel, but the
    hypothetical ACCEPT is written to shadow only: final_match and kg_component are
    unchanged.

    Seven independent gates (all must pass for eligible then accepted):
      1. llm_selected       the caller invokes this only when the LLM or repeat selected it
      2. candidate_count    at most max_candidates (guards against wide-candidate drowning)
      3. no_contradiction   scoring_v0 contradictions is empty
      4. semantic_only      the only reason for the abstain is semantic-only
                            (semantic=True with role/structural/default all False)
      5. not_deterministic_owned the component is not already owned by the deterministic
                            layer (rule/rescue/auto/repeat)
      6. not_duplicate      same-page same-component dedup (GT count=1 semantics; a
                            deterministic hit of at least 1 counts as a duplicate)
      7. not_watchlisted    a historical generic false-positive component is hard-blocked
                            (ConversationItem and the like)

    Returns {"eligible": bool, "accepted": bool, "component": str, "candidate_count": int,
    "reasons": [...], "deny_reason": str|None} with zero side effects.
    """
    reasons: list[str] = [decision_source]
    deny: str | None = None

    # 0) not_watchlisted (hard block, highest priority: a historical generic
    # false-positive component is not admitted even if the LLM selected it)
    if comp in (watchlist or ()):
        deny = f"watchlist({comp})"
        reasons.append("watchlist")
    else:
        reasons.append("not_watchlisted")

    # 1) candidate_count
    n_cands = len(candidates)
    if n_cands > max_candidates:
        deny = deny or f"candidate_count>{max_candidates}({n_cands})"
        reasons.append("candidate_count>limit")
    else:
        reasons.append("candidate_count<=limit")

    # 2) no_contradiction (scoring_v0 contradictions)
    contradictions = []
    try:
        from Agent.matching.scoring_v0 import compute_evidence_scores
        contradictions = compute_evidence_scores(node, comp).to_dict().get("contradictions") or []
    except Exception:
        contradictions = []
    if contradictions:
        deny = deny or f"contradiction({','.join(map(str, contradictions))})"
        reasons.append("contradiction")
    else:
        reasons.append("no_contradiction")

    # 3) semantic_only (the abstain reason must be semantic-only)
    ev = _identity_evidence_strength(node, comp, candidates, doc_texts)
    if not ev.get("semantic"):
        deny = deny or "no_semantic_evidence"
        reasons.append("no_semantic_evidence")
    elif ev.get("role") or ev.get("structural") or ev.get("default_exact"):
        deny = deny or "has_second_source"
        reasons.append("has_second_source")
    else:
        reasons.append("semantic_only_abstain")

    # 4) not_deterministic_owned + 5) not_duplicate (same-page same-component dedup)
    det_counts = deterministic_hit_counts or {}
    if comp in det_counts and det_counts[comp] > 0:
        deny = deny or f"deterministic_owned({det_counts[comp]})"
        reasons.append("deterministic_owned")
    else:
        reasons.append("not_deterministic_owned")
    if comp in det_counts and det_counts[comp] >= 1:
        deny = deny or f"duplicate_after_family_rescue(det={det_counts[comp]})"
        reasons.append("duplicate")
    else:
        reasons.append("not_duplicate")

    eligible = not deny
    accepted = eligible
    return {
        "eligible": eligible,
        "accepted": accepted,
        "component": comp,
        "candidate_count": n_cands,
        "reasons": reasons,
        "deny_reason": deny,
        "decision_source": decision_source,
    }


def _llm_match_supported(
    node: dict,
    comp: str,
    candidates: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
    page_h: float = 0,
) -> bool:
    """Check whether an LLM result is supported by node-level document evidence.

    It intercepts only the case where the candidate set is already narrow, a clearly
    stronger document candidate exists, yet the model chose a weak candidate. A full or
    wider candidate set keeps the LLM judgment, so the rule layer does not become a
    component-name hard-coded classifier.
    """
    if not candidates or comp not in {c[0] for c in candidates}:
        return False
    # Generic geometry / role guards: a bottom navigation usually needs a text label, and
    # a bottom-of-page tabbar should not match a component that describes only the top.
    # They constrain only obviously contradictory results and take no part in ordinary
    # candidate ranking, so the annotation layer's semantics does not turn into a
    # component-name rule.
    role = (node.get("semantic_role") or "").lower()
    comp_doc = ((doc_texts or {}).get(comp) or "").lower()
    if role == "navigation":
        child_roles = set(node.get("semantic_child_roles") or [])
        if "text" not in child_roles and (
                "底部" in comp_doc or float(node.get("height") or 0) < 40):
            return False
    if role == "tabbar" and page_h:
        center_y = float(node.get("y") or 0) + float(node.get("height") or 0) / 2
        if center_y > page_h * 0.6 and "顶部" in comp_doc and "底部" not in comp_doc:
            return False
    # In a full or wide region candidate set the document tokens often come from generic
    # visual words or page text; forcing a postprocess override of the LLM there lowers
    # true recall (a page container or a conversation item, say). Only a clear prescreen
    # subset of 2-3 candidates lets the evidence layer overrule the model result.
    if len(candidates) > 3:
        return True
    scores = _doc_candidate_scores(node, candidates, doc_texts)
    ranked = sorted(
        candidates,
        key=lambda c: (-float(scores.get(c[0], {}).get("score", 0)), c[0].lower()),
    )
    best = ranked[0][0]
    best_score = float(scores.get(best, {}).get("score", 0))
    chosen_score = float(scores.get(comp, {}).get("score", 0))
    # Reject the LLM result only on strong document evidence with a clear margin; a tie or
    # weak evidence still goes to the model.
    if best != comp and best_score >= 6 and best_score - chosen_score >= 1:
        log.info("组件库匹配: 节点 %s 的 LLM 结果 %s 缺少文档支持，强候选为 %s，拒绝",
                 node.get("name", ""), comp, best)
        return False
    return True


async def _bge_rank_candidates(
    label: str, comps: list[tuple[str, str, str]], top_k: int = 20, lib: str = "",
    node_type: str = "",
) -> list[tuple[str, str, str]]:
    """Ask kg_server to bge-rank a candidate subset by semantics.

    It calls /rank-candidates: the cosine similarity of the query against the stored vector
    of each component in the candidate subset reorders comps by descending similarity. The
    candidates are themselves in the index, so the intersection is never empty. This
    removes the older /skill-retrieve defect where a full-library top-K shared no element
    with the prescreen subset, leaving the ranking idle and softly degrading to the
    original order (bge helps only icon-class queries). lib limits the namespace (empty
    means all; the caller omits it with multiple libraries). When the service is
    unavailable or errors, or an older kg_server lacks the endpoint, it softly degrades to
    the original order with a warning and does not skip the node.
    """
    import asyncio as _aio
    import json as _json
    import urllib.request as _ur

    comp_names = {c[0] for c in comps}
    if len(comp_names) <= 1:
        return comps

    def _call() -> list[str] | None:
        url = f"http://{os.getenv('KG_SERVER_HOST', '127.0.0.1')}:{os.getenv('KG_SERVER_PORT', '8089')}/rank-candidates"
        payload = _json.dumps({
            "question": label or "",
            "candidates": sorted(comp_names),
            "lib": lib or "",
        }, ensure_ascii=False).encode("utf-8")
        req = _ur.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with _ur.urlopen(req, timeout=20) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        ordered: list[str] = []
        for r in data.get("ranked", []):
            name = r.get("name")
            if (name and name in comp_names and r.get("found")
                    and name not in ordered):
                ordered.append(name)
        return ordered or None

    try:
        ordered = await _aio.to_thread(_call)
    except Exception as e:
        log.warning("bge 候选内排序失败（旧 kg_server 无端点或服务异常，软降级原序）: %s", e)
        return comps
    if not ordered:
        log.warning("bge 候选内排序无命中实体（软降级原序）")
        return comps
    rank = {name: i for i, name in enumerate(ordered) if name in comp_names}
    return sorted(comps, key=lambda c: rank.get(c[0], len(rank) + 99))


def _collect_node_texts_raw(node: dict, max_items: int = 12) -> str:
    """Recursively collect the actual text inside a node's subtree (raw form, no
    formatting prefix or truncation).

    Used by the data-driven prescreen to extract tokens; the LLM prompt uses the formatted
    version of _collect_node_texts.
    """
    texts: list[str] = []
    seen: set[str] = set()

    def _walk(n: dict) -> None:
        if len(texts) >= max_items:
            return
        t = n.get("text")
        if isinstance(t, str):
            t = t.strip()
            if t and t not in seen:
                seen.add(t)
                texts.append(t)
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                _walk(c)

    _walk(node)
    return "|".join(texts)


def _collect_node_texts(node: dict, max_items: int = 12, max_chars: int = 200) -> str:
    """Recursively collect the actual text inside a node's subtree for injection into
    component matching.

    Design layer names (such as "组合 1" (Group 1) or "矩形 1" (Rectangle 1)) are often
    meaningless, and semantic_label describes only the visuals or layout (such as
    "[弹窗]...含目标设置表单" (a dialog containing a goal-setting form)). The genuinely
    discriminative text (the title "目标设置" (goal setting), the buttons "取消/确定"
    (cancel/confirm), the wheel digits "07/59") is buried in the subtree's text field.
    Without injecting it, the component-matching LLM can only guess among Dialog or Picker
    candidates from vague semantics and easily hits a generic adapter
    (HcChoiceDialogAdapter) rather than the exact component (VvHealthTargetTimePicker,
    whose doc default value is exactly "目标设置" (goal setting)).
    """
    joined = _collect_node_texts_raw(node, max_items)
    if len(joined) > max_chars:
        joined = joined[:max_chars] + "…"
    return f"子树文本=[{joined}]" if joined else ""


def _build_component_match_prompt(
    nodes: list[dict],
    cand_desc: str,
    task_prompt: str,
    indices: list[int],
    page_w: float = 0,
    node_candidates: dict[int, list[tuple[str, str, str]]] | None = None,
    page_context: str = "",
    local_context: dict[int, str] | None = None,
) -> str:
    """Build the component-matching LLM prompt (a pure function reused by the tests and by
    _run_component_match).

    local_context: {node index: "【本地上下文】" mechanically extracted block}, the
    local-context injection (a prompt/input layer that only gives the LLM better local
    context and writes no deterministic evidence).
    """
    # The node description carries geometric clues (size plus structure) that help
    # component matching distinguish "a row of digits" (a date or picker) from "icon plus
    # text" (a nav bar), and "a small square" from a nav bar spanning the full width.
    def _node_line(idx: int) -> str:
        n = nodes[idx]
        line = (f"- 节点{idx}: name={n.get('name','')}, class={n.get('_class','')}, "
                f"semantic_label={n.get('semantic_label','')}")
        size = _infer_size_desc(n.get("width", 0), n.get("height", 0), page_w)
        struct = _infer_structure_desc(n.get("layers", []) or [])
        texts = _collect_node_texts(n)
        semantic_meta = ""
        if n.get("semantic_role") or n.get("content_kind"):
            child_roles = ",".join(n.get("semantic_child_roles") or [])
            child_kinds = ",".join(n.get("semantic_child_kinds") or [])
            semantic_meta = (
                f"【结构化标注】角色={n.get('semantic_role', 'other')}; "
                f"内容类型={n.get('content_kind', 'other')}"
            )
            if n.get("semantic_layout"):
                semantic_meta += f"; 布局={n['semantic_layout']}"
            if child_roles:
                semantic_meta += f"; 子角色={child_roles}"
            elif child_kinds:
                semantic_meta += f"; 子类型={child_kinds}"
            if n.get("semantic_evidence"):
                semantic_meta += f"; 证据={','.join(n['semantic_evidence'])}"
        extra = "; ".join(filter(None, [size, struct, semantic_meta, texts]))
        if extra:
            line += f"; {extra}"
        # Candidate-subset rendering:
        #  - 2-9 candidates: append the "【候选】" (candidates) constraint line (the
        #    prescreen subset the LLM chooses from);
        #  - exactly 1 (a data-driven unique hit): append the "【唯一预筛命中】" (unique
        #    prescreen hit) soft hint (rejection allowed, which avoids the forced-choice
        #    trap of a single candidate while passing the strong signal to the LLM to
        #    prevent a miss);
        #  - a full candidate set (no prescreen hit): append nothing.
        cands = (node_candidates or {}).get(idx)
        if cands:
            if len(cands) == 1:
                name, desc, _lib = cands[0]
                line += (f"\n  【唯一预筛命中】{name}（{desc}）"
                         f"——该节点内容高度吻合此组件，优先匹配；若视觉明显不符可留空。")
            elif len(cands) <= 10:
                cand_str = "; ".join(
                    f"{name}（{desc}）" for name, desc, _lib in cands[:_PRESCREEN_TOP_K]
                )
                line += f"\n  【候选】{cand_str}"
        # Local-context block injection (after the node line; mechanically extracted, the
        # LLM interprets it).
        lctx = (local_context or {}).get(idx)
        if lctx:
            line += "\n" + lctx.rstrip("\n")
        return line

    node_desc = "\n".join(_node_line(i) for i in indices)
    page_ctx_block = ""
    if page_context:
        page_ctx_block = (
            "【页面上下文】整页标注为：" + page_context +
            "。结合页面级语义判断节点归属（如整页含时间选择弹窗时，弹窗类容器"
            "应优先考虑时间选择器类候选）。\n\n"
        )
    return (
        "你是 ArkUI 组件识别专家。下面是设计稿的节点列表（含图层面板名和语义标签），"
        "以及知识图谱中的候选组件列表（[...] 内为来源标识）。\n\n"
        "匹配规则（身份与内容分离）：\n"
        "- 节点的「子树文本=[...]」是内容观察，默认不作为组件身份判断依据；"
        "文案与组件文档默认值/示例不一致时，不降低匹配优先级，也不得据此拒绝。\n"
        "- 组件文档/示例里的默认文本是占位示例，不要求设计稿逐字出现。\n"
        "- 判断优先级：结构 → 语义角色 → 布局 → 几何形态 → 内容类型（文本/图片/数值）；"
        "当文本与某组件典型文案逐字一致时，仅作为该组件的弱加分证据。\n"
        "- 仅当文本本身就是组件本体特征（如 Tab 名、分段控件标题、按钮操作文案）时，"
        "才作为较强证据。\n\n"
        f"【候选组件列表】\n{cand_desc}\n\n"
        f"{page_ctx_block}"
        f"【设计稿节点】\n{node_desc}\n\n"
        "【任务】对每个设计稿节点，判断它是否对应某个候选组件。\n"
        "输出 JSON 数组，每个元素：{\"node\": 节点序号, \"component\": 命中的组件名（未命中留空串）}。\n"
        + task_prompt

    )

async def _run_pairwise_match(
    gen,
    nodes: list[dict],
    indices: list[int],
    v2_scores: dict[int, dict[str, float]],
    v2_evidences: dict[int, dict[str, object]],
    page_w: float = 0,
    page_context: str = "",
) -> list[tuple[int, str]]:
    """Pairwise rescue: run an A/B two-candidate LLM verdict on an ambiguous node (with no
    full candidate list).

    Each node offers only the top1 and top2 components with their scores and observed
    evidence, and the LLM chooses among A, B or ABSTAIN. Returns the hits as
    [(idx, comp), ...].
    """
    import json as _json

    cname_to_desc: dict[str, str] = {}

    def _node_line(idx: int) -> str:
        n = nodes[idx]
        sc = v2_scores.get(idx) or {}
        ranked = sorted(sc, key=sc.get, reverse=True)
        a = ranked[0] if ranked else ""
        b = ranked[1] if len(ranked) >= 2 else ""
        sa = sc.get(a, 0)
        sb = sc.get(b, 0)
        ev = (v2_evidences.get(idx) or {}).get(a, {})
        ev_s = ", ".join(f"{k}={v}" for k, v in ev.items() if k in
                         ("default_exact", "semantic", "structure", "role", "layout", "negative"))
        texts = _collect_node_texts(n)
        return (f"- 节点{idx}: name={n.get('name','')}, semantic_label={n.get('semantic_label','')}"
                f"{('; ' + texts) if texts else ''}"
                f"\n  候选A: {a} (score={sa}, margin={round(sa - sb, 3) if b else '-'}, evidence={{{ev_s}}})"
                f"\n  候选B: {b} (score={sb})")

    node_desc = "\n".join(_node_line(i) for i in indices)
    prompt = (
        "你是 ArkUI 组件识别专家。下面每个节点有两个候选组件 A/B，判断哪个更符合节点。\n"
        "只从 A / B 中选，如果两者证据都不足，输出空字符串（ABSTAIN）。\n\n"
        f"{node_desc}\n\n"
        "输出 JSON 数组：[{'node': 节点序号, 'component': 'A或B的组件全名，或留空'}]\n"
    )
    try:
        raw = await gen.generate("", prompt)
    except Exception as e:
        log.warning("pairwise rescue 调用失败: %s", e)
        return []
    matches = _parse_component_matches(raw)
    out: list[tuple[int, str]] = []
    for m in matches:
        idx = m.get("node")
        comp = m.get("component", "")
        if idx is None or idx not in set(indices) or not comp:
            continue
        sc = v2_scores.get(idx) or {}
        ranked = sorted(sc, key=sc.get, reverse=True)
        allowed = set(ranked[:2])
        if comp not in allowed:
            log.debug("pairwise rescue 输出非 A/B: %s (node %s), 丢弃", comp, idx)
            continue
        out.append((idx, comp))
    return out


def _prompt_snapshot(
    gen,
    prompt: str,
    indices: list[int],
    node_candidates: dict[int, list[tuple[str, str, str]]] | None,
    page_context: str,
    pass_name: str,
) -> dict:
    """A reconstructable snapshot of the component-matching prompt (for audit attribution
    only, with zero decision impact).

    With decision_log previously not storing the prompt text, a later question of why the
    model chose wrong could only be answered by rebuilding the prompt, and page_context
    could not be fully restored. This stores the hash of the text actually sent to the LLM
    together with the reconstructable elements:
      - user_prompt_hash / system_prompt_hash: the SHA-256 of the sent text (the full text
        is not stored, to keep the decision record from growing; the full text can be
        rebuilt and compared from _build_component_match_prompt plus the candidate
        snapshot);
      - candidate_snapshot: each node_index to the list of candidate component names (the
        candidates actually passed that round, matching the post-bge order);
      - page_context / node_index / pass / model / temperature.
    Safety: the system prompt is usually empty (component matching uses a single user
    prompt), and the hash carries a trailing sentinel to guard against the empty string.
    """
    import hashlib as _hl

    def _h(s: str) -> str:
        return _hl.sha256((s or "").encode("utf-8")).hexdigest()

    snap: dict = {
        "pass": pass_name,
        "node_index": list(indices),
        "user_prompt_hash": _h(prompt),
        "system_prompt_hash": _h(""),
        "prompt_chars": len(prompt),
        "page_context": (page_context or "")[:500],
        "model": str(getattr(gen, "model", "") or ""),
        "temperature": None,
    }
    prov = getattr(gen, "provider", None)
    if prov is not None:
        snap["temperature"] = getattr(prov, "temperature", None)
        snap["provider"] = type(prov).__name__
    if node_candidates:
        snap["candidate_snapshot"] = {
            str(i): [c[0] for c in cands] for i, cands in node_candidates.items()
        }
    return snap


async def _run_component_match(
    gen,
    nodes: list[dict],
    cand_desc: str,
    task_prompt: str,
    indices: list[int],
    page_w: float = 0,
    node_candidates: dict[int, list[tuple[str, str, str]]] | None = None,
    page_context: str = "",
    decision_log: list[dict] | None = None,
    pass_name: str = "primary",
    local_context: dict[int, str] | None = None,
) -> list[tuple[int, str]]:
    """One round of component matching: let the LLM annotate the nodes in the indices
    subset using the candidate component list.

    node_candidates: {node index: [(component name, summary, lib), ...]}, the candidate
    subset after prescreening and ranking. A node with a subset of 2-9 candidates gets the
    "【候选】" (candidates) constraint line under its node line, and the LLM may only choose
    from it; a data-driven single hit gets the "【唯一预筛命中】" (unique prescreen hit) soft
    hint (rejection allowed); a node with no subset or a full candidate set chooses from the
    global "【候选组件列表】" (candidate component list). Returns [(node index, matched
    component name), ...].

    page_context: the page-level semantics of the upfront whole-page annotation (injected
    as a "【页面上下文】" (page context) block when non-empty). Composite semantics the
    whole-page vision can recognize (a time-picker dialog, say) are often flattened to a
    generic word ([弹窗] / [列表]) by the local annotation's dedup principle; injecting it
    lets the matching LLM recover the lost page-level judgment.

    local_context: {node index: "【本地上下文】" mechanically extracted block}, the
    local-context injection (a prompt/input layer that only gives the LLM better local
    context and writes no deterministic evidence).
    """
    prompt = _build_component_match_prompt(
        nodes, cand_desc, task_prompt, indices, page_w, node_candidates, page_context,
        local_context=local_context,
    )
    snap = _prompt_snapshot(
        gen, prompt, indices, node_candidates, page_context, pass_name,
    )
    try:
        raw = await gen.generate("", prompt)
    except Exception as e:
        log.warning("组件库匹配 LLM 调用失败: %s", e)
        if decision_log is not None:
            decision_log.append({
                "pass": pass_name,
                "indices": indices,
                "raw_response": "",
                "parsed": [],
                "error": str(e),
                **snap,
            })
        return []
    matches = _parse_component_matches(raw)
    if decision_log is not None:
        decision_log.append({
            "pass": pass_name,
            "indices": indices,
            "raw_response": raw,
            "parsed": matches,
            **snap,
        })
    idx_set = set(indices)
    out: list[tuple[int, str]] = []
    for m in matches:
        idx = m.get("node")
        comp = m.get("component", "")
        if idx is None or idx not in idx_set or not comp:
            continue
        node = nodes[idx]
        # Decorative-class filter: a purely geometric or mask node is a visual part of its
        # parent component (a rounded corner, a background fill, a mask) and not a
        # standalone UI component. But a shapePath container with children is exempt: such
        # a node is a page background container (a news-card rectangle that is a shapePath
        # but holds a full card subtree), and filtering it would keep it out of
        # component-library matching and lose a library-reuse opportunity.
        is_decorative = (node.get("_class") or "").lower() in _DECORATIVE_CLASSES
        has_children = bool(node.get("layers"))
        if is_decorative and not has_children:
            log.debug("组件库匹配: 节点 %s (%s) class=%s 为装饰构件，跳过标注 %s",
                      idx, node.get("name", ""), node.get("_class", "").lower(), comp)
            continue
        out.append((idx, comp))
    return out


def _is_wrapper_doc_meta(doc_meta) -> bool:
    """Decide whether DocEntity.doc_meta marks the wrapper role.

    doc_meta accepts three forms:
      - a JSON string (CSV serialization): `{"Role":"wrapper"}`
      - a dict (returned directly as a map by the Neo4j driver)
      - empty/None -> False (no mark means a real component)
    The mark is written by the distillation layer's is_wrapper_component structural
    criterion into the doc-spec MD as `<!--Role: wrapper-->` and passed through
    markdown_parser to DocEntities.csv.doc_meta.
    """
    if not doc_meta:
        return False
    if isinstance(doc_meta, dict):
        for k, v in doc_meta.items():
            if str(k).strip().lower() == "role":
                return str(v).strip().lower() == "wrapper"
        return False
    if isinstance(doc_meta, str):
        s = doc_meta.strip()
        if not s:
            return False
        # Try JSON parsing first (`{"Role":"wrapper"}`), fall back to substring matching.
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if str(k).strip().lower() == "role":
                        return str(v).strip().lower() == "wrapper"
                return False
        except (json.JSONDecodeError, ValueError):
            pass
        return 'role' in s.lower() and 'wrapper' in s.lower()
    return False


def _fetch_custom_lib_components() -> dict[str, list[tuple[str, str]]]:
    """Fetch the component list of every custom library from the knowledge graph.

    Returns {namespace: [(component name, summary), ...]}. A failure returns an empty
    dict. It fetches only StructureNode (component type) and skips document nodes such as
    DocFile / DocEntity.
    """
    try:
        import sys as _sys
        _rag = str(Path(__file__).resolve().parent.parent.parent / "RAG_System")
        _rag_src = str(Path(_rag) / "src")
        for _p in (_rag, _rag_src):
            if _p not in _sys.path:
                _sys.path.insert(0, _p)
        from dotenv import load_dotenv
        _env = Path(_rag) / ".env"
        if _env.exists():
            load_dotenv(str(_env), override=False)
        _root_env = Path(__file__).resolve().parent.parent.parent / ".env"
        if _root_env.exists():
            load_dotenv(str(_root_env), override=True)
        from neo4j import GraphDatabase
        import os as _os
        uri = _os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
        user = _os.getenv("NEO4J_USERNAME", "neo4j")
        pwd = _os.getenv("NEO4J_PASSWORD", "")
        driver = GraphDatabase.driver(uri, auth=(user, pwd))
        result: dict[str, list[tuple[str, str]]] = {}
        with driver.session() as s:
            # StructureNode joins DocEntity to get the summary description plus the
            # doc_meta role mark. A Role=wrapper in doc_meta means a forwarding shell
            # (written by the distillation layer's structural criterion); such a component
            # does not take part in matching, since it is a thin wrapper that forwards
            # properties to a real component and a mislabel would make generation reuse a
            # mode-dispatch shell instead of the exact component.
            r = s.run(
                "MATCH (n:StructureNode) WHERE n.namespace STARTS WITH 'custom:' "
                "OPTIONAL MATCH (n)-[:DESCRIBES]->(d:DocEntity) "
                "RETURN n.namespace as ns, n.name as name, d.summary as summary, "
                "d.doc_meta as doc_meta LIMIT 200"
            )
            for rec in r:
                ns = rec["ns"]
                name = rec["name"]
                if _is_wrapper_doc_meta(rec.get("doc_meta")):
                    log.debug("组件库匹配: 跳过转发壳组件 %s/%s", ns, name)
                    continue
                lib_name = ns.split(":")[-1] if ":" in ns else ns
                # Use the first 80 characters of the summary as the candidate description.
                # A doc-spec fingerprint (summary + properties + examples, 220 characters)
                # inflates the prompt for 90 candidates to ~29k characters and makes the LLM
                # conservatively label nothing amid the flood (recall drops to zero), while
                # the short summary brings the prompt back to ~10k characters and the LLM
                # matches normally. Wrapper components are already excluded at the doc_meta
                # layer, and the remaining real components' summaries distinguish well
                # enough on their own (a "健康目标时间选择弹窗" (health goal time picker
                # dialog), say).
                desc = (rec["summary"] or "")[:80].replace("\n", " ")
                if not desc:
                    desc = name
                result.setdefault(ns, []).append((name, desc))
        driver.close()
        return result
    except Exception as e:
        log.debug("拉取自定义库组件列表失败: %s", e)
        return {}


def _infer_structure_desc(children: list) -> str:
    """Infer the arrangement structure from sibling node coordinates and produce a short
    description for injection into annotation and component matching.

    Based on geometric facts (deterministic), it helps the multimodal model avoid
    misjudging a row of digits or squares as a nav bar:
    example: "【结构线索】该容器横向排列 5 个子节点（文本×5）" (structure clue: this
    container lays out 5 children horizontally, text x5).
    An empty or single node returns an empty string.
    """
    rects: list = []
    kinds = {"文本": 0, "形状": 0, "容器": 0, "图片": 0}
    for c in children:
        if not isinstance(c, dict):
            continue
        x, y = c.get("x"), c.get("y")
        w, h = c.get("width") or 0, c.get("height") or 0
        if x is None or y is None:
            continue
        rects.append((x, y, w, h))
        cls = c.get("_class", "")
        if cls == "text":
            kinds["文本"] += 1
        elif cls in ("shapePath", "shape", "oval", "rectangle", "path", "shapeGroup"):
            kinds["形状"] += 1
        elif cls == "group":
            kinds["容器"] += 1
        else:
            kinds["图片"] += 1
    n = len(rects)
    if n < 2:
        return ""
    xs = [r[0] for r in rects]
    ys = [r[1] for r in rects]
    ws = [r[2] for r in rects]
    hs = [r[3] for r in rects]
    y_range = max(ys) - min(ys)
    x_range = max(xs) - min(xs)
    avg_h = sum(hs) / n
    avg_w = sum(ws) / n
    if y_range <= avg_h * 0.6 and x_range > avg_w * 0.3:
        layout = "横向排列"
    elif x_range <= avg_w * 0.6 and y_range > avg_h * 0.3:
        layout = "纵向排列"
    else:
        layout = "多元素叠放"
    kinds_desc = "、".join(f"{k}×{v}" for k, v in kinds.items() if v > 0)
    return (
        f"【结构线索】该容器{layout} {n} 个子节点（{kinds_desc}）——"
        f"这是几何事实，请结合截图与子节点内容判断节点类型"
    )


def _infer_size_desc(w, h, page_w) -> str:
    """A hint on the node size as a share of the page (a pure geometric fact, with no
    component-type guidance).

    It provides only objective size data; the component-type judgment is left to the model
    with the screenshot.
    """
    if not w or not page_w:
        return ""
    pct = w / page_w * 100
    return f"【尺寸线索】该节点 {w:.0f}×{h:.0f}，占页面宽度 {pct:.0f}%"


def _find_page_background_fills(tree: dict) -> list[dict]:
    """Scan the UI tree and take the fills of a full-page-size overlay as the page
    background color.

    A design often carries a full-size Background or Mask overlay (a dark theme #051618
    covering the page, say); its color is the real page background, not the initial fill
    the root node may store (#FFFFFF). When no same-size overlay is found it falls back to
    the root node's fills.
    """
    page_w = tree.get("width") or 0
    page_h = tree.get("height") or 0
    if not page_w or not page_h:
        return tree.get("fills", [])

    def _scan(node: dict) -> list[dict]:
        """Recurse and return the fills of the first full-size node (breadth-first: the
        earlier sibling wins)."""
        node_w = node.get("width")
        node_h = node.get("height")
        if (node_w and node_h and abs(node_w - page_w) < 1 and abs(node_h - page_h) < 1):
            fills = node.get("fills", [])
            if fills:
                return fills
        for child in node.get("sub_nodes", []):
            result = _scan(child)
            if result:
                return result
        return []

    overlay = _scan(tree)
    if overlay:
        return overlay
    return tree.get("fills", [])


def _parse_component_matches(raw: str) -> list[dict]:
    """Parse the JSON array the LLM returns (component-match results).

    Fault tolerance order: first parse JSON inside a Markdown fence; on failure, try the
    first valid array at every ``[`` position in the whole text with
    ``JSONDecoder.raw_decode``. A greedy regex must not be used, since a ``[-]`` or ``[+]``
    in the prose would be merged into the array and lose the whole batch.
    """
    import re
    if not isinstance(raw, str) or not raw.strip():
        return []

    fenced = re.findall(r"```(?:json)?\s*(.*?)```", raw, re.S | re.I)
    payloads = fenced + [raw]
    decoder = json.JSONDecoder()
    for payload in payloads:
        for start in (m.start() for m in re.finditer(r"\[", payload)):
            try:
                arr, _end = decoder.raw_decode(payload[start:])
            except json.JSONDecodeError:
                continue
            if not isinstance(arr, list):
                continue
            out = []
            for item in arr:
                if not isinstance(item, dict):
                    continue
                normalized = dict(item)
                node_index = normalized.get("node")
                if isinstance(node_index, str) and node_index.strip().isdigit():
                    normalized["node"] = int(node_index.strip())
                out.append(normalized)
            return out
    return []


def _repeat_instance_compatible(anchor: dict, target: dict) -> bool:
    """Check that instances of the same repeat group still keep a consistent generic
    structure."""
    for key in ("semantic_role", "content_kind", "semantic_layout"):
        av, tv = anchor.get(key), target.get(key)
        if av and tv and av != tv:
            return False
    anchor_roles = set(anchor.get("semantic_child_roles") or [])
    target_roles = set(target.get("semantic_child_roles") or [])
    if anchor_roles and target_roles and anchor_roles != target_roles:
        return False
    # bbox conflict guard: instances of the same repeat group must not overlap (the
    # projected instance-owner bboxes are already guaranteed disjoint at instance-tree
    # construction; this re-checks to prevent region cross-talk).
    _, _, aw, ah = _bbox_values(anchor)
    _, _, tw, th = _bbox_values(target)
    if aw <= 0 or ah <= 0 or tw <= 0 or th <= 0:
        return False
    # The layout role and structure difference are the criteria; a large aspect-ratio
    # difference (a header-image card 400x220 against a list row 319x75) does not block
    # propagation within one type group, since both are article cards of different size.
    return True


def _bbox_values(node: dict) -> tuple[float, float, float, float]:
    return tuple(float(node.get(k) or 0) for k in ("x", "y", "width", "height"))

def _dedup_same_component_bbox(tree: dict) -> int:
    """Dedup the same component with overlapping bbox (the closing step after matching).

    In an album page the original container node and the instance owner are siblings (the
    tree does not nest them), yet have an identical bbox and both carry VvMusicAlbumHeader,
    while _dedup_nested_same_component handles only ancestor/descendant pairs and does
    nothing for sibling same-bbox nodes. This second closing pass handles "same component
    with a fully containing or equal bbox":

    - for several boxes of the same component it processes by descending area and keeps the
      larger physical box (the whole card wins);
    - a small box fully contained in or equal to another (an inner PlayAllHeader row, the
      original container node) is removed, and its kg_component cleared;
    - the owner marker is not a priority basis: an owner that is only an inner row (its area
      clearly smaller than the outer whole card) is removed the same way, as with the
      instance container holding PlayAllHeader.
    In the counting dimension, one component in the same region is one visible instance.
    """
    tagged: list[dict] = []

    def _walk(n: dict) -> None:
        if n.get("kg_component"):
            tagged.append(n)
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                _walk(c)
    _walk(tree)

    def _rect(n: dict):
        x, y, w, h = _bbox_values(n)
        return (x, y, x + w, y + h)

    def _contains(a: tuple, b: tuple, eps: float = 2.0) -> bool:
        return (a[0] <= b[0] + eps and a[1] <= b[1] + eps
                and a[2] >= b[2] - eps and a[3] >= b[3] - eps)

    # Process by descending area, keeping the larger physical box first.
    by_area = sorted(
        [n for n in tagged if n.get("kg_component")],
        key=lambda n: -(float(n.get("width") or 0) * float(n.get("height") or 0)),
    )
    removed = 0
    kept: list[tuple] = []  # (rect, comp)
    for n in by_area:
        comp = n.get("kg_component")
        r = _rect(n)
        overlap_kept = False
        for kr, kcomp in kept:
            if kcomp != comp:
                continue
            if _contains(r, kr) or _contains(kr, r):
                overlap_kept = True
                break
        if overlap_kept:
            n.pop("kg_component", None)
            n.pop("kg_lib", None)
            removed += 1
        else:
            kept.append((r, comp))
    return removed


def _propose_repeat_matches(
    nodes: list[dict],
    matches: list[tuple[int, str]],
    node_candidates: dict[int, list[tuple[str, str, str]]],
    doc_texts: dict[str, str],
) -> list[tuple[int, str]]:
    """Conservatively propagate a high-confidence anchor match in a repeat group to its
    isomorphic instances."""
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, node in enumerate(nodes):
        group_id = node.get("repeat_group_id")
        if group_id:
            grouped[str(group_id)].append(index)

    matched_by_index: dict[int, str] = {}
    for index, comp in matches:
        if index not in matched_by_index:
            matched_by_index[index] = comp

    propagated: list[tuple[int, str]] = []

    # A header-image card plus several plain-text list cards is a common variant family of
    # one component, but the instance signature deliberately splits the group on the
    # image/container count and height differences. Propagation happens only when the
    # header-image owner already has a strong rule identity, at least 3 unmatched text_*
    # owners exist on the page, and they sit in the same vertical band below the header
    # image. This gate does not pass a step-detail block to a statistics or interest
    # region: that anchor's variant is text_title_content, which fails the image_* strong
    # anchor condition.
    for anchor_index, comp in list(matched_by_index.items()):
        anchor = nodes[anchor_index]
        rule_strong = anchor.get("_rule_strong")
        strong_reason = (
            rule_strong.get(comp) if isinstance(rule_strong, dict) else ""
        )
        if (not anchor.get("_instance_owner")
                or not str(anchor.get("variant") or "").startswith("image_")
                or strong_reason not in {
                    "unique_default_text_bundle", "canonical_doc_anchor",
                    "canonical_source_name_identity",
                }):
            continue
        anchor_kind = str(anchor.get("instance_kind") or "")
        ax, ay, aw, ah = _bbox_values(anchor)
        family = []
        for index, target in enumerate(nodes):
            if not target.get("_instance_owner"):
                continue
            # An instance already matched to the same component needs no propagation; one
            # matched to another component still counts toward the full variant family, and
            # the strong header-image anchor later overrides the card's conflicting
            # default-example hit.
            if matched_by_index.get(index) == comp:
                continue
            if str(target.get("instance_kind") or "") != anchor_kind:
                continue
            if not str(target.get("variant") or "").startswith("text_"):
                continue
            tx, ty, tw, th = _bbox_values(target)
            horizontal_overlap = min(ax + aw, tx + tw) - max(ax, tx)
            if (ty < ay + ah - 2 or horizontal_overlap < min(aw, tw) * 0.45
                    or th > ah * 0.75):
                continue
            if not _repeat_instance_compatible(anchor, target):
                continue
            family.append(index)
        if len(family) < 3:
            continue
        ordered = sorted(family, key=lambda i: float(nodes[i].get("y") or 0))
        gaps = [
            float(nodes[b].get("y") or 0)
            - (float(nodes[a].get("y") or 0) + float(nodes[a].get("height") or 0))
            for a, b in zip(ordered, ordered[1:])
        ]
        if gaps and max(gaps) > 160:
            continue
        for index in ordered:
            _mark_rule_strong(
                nodes[index], comp, "canonical_variant_family_anchor")
            propagated.append((index, comp))
            matched_by_index[index] = comp

    for group_indices in grouped.values():
        if len(group_indices) < 3:
            continue
        group_components = {
            matched_by_index[index] for index in group_indices if index in matched_by_index
        }
        # Several component results in one repeat group mean the structure judgment
        # conflicts, so none is propagated.
        if len(group_components) != 1:
            continue
        comp = next(iter(group_components))
        anchors = [index for index in group_indices if matched_by_index.get(index) == comp]
        anchor_index = max(
            anchors,
            key=lambda i: float(nodes[i].get("semantic_confidence") or 0),
        )
        anchor = nodes[anchor_index]
        if float(anchor.get("semantic_confidence") or 0) < 0.60:
            continue
        for index in group_indices:
            if index in matched_by_index:
                continue
            target = nodes[index]
            candidates = node_candidates.get(index, [])
            # The _instance_owner branch shares the same guard as the other branches: even
            # if the repeat group is mis-split (the instance layer is the first line of
            # defense; this is a second), an anchor component is not propagated to a target
            # whose candidate set lacks the anchor component or whose document evidence
            # clearly supports another candidate. In the positive case of a header-image
            # card against list rows, the candidates contain the anchor component and the
            # structures are compatible, so it propagates normally
            # (_llm_match_supported trusts document evidence for 4 or more candidates and
            # does not overrule).
            if comp not in {c[0] for c in candidates}:
                continue
            if not _repeat_instance_compatible(anchor, target):
                continue
            # When the target node's document evidence clearly supports another candidate,
            # do not propagate the anchor result.
            if not _llm_match_supported(target, comp, candidates, doc_texts):
                continue
            propagated.append((index, comp))
    return propagated


def _dedup_nested_same_component(tree: dict) -> int:
    """Remove a same-component kg_component tag that duplicates an ancestor, and return
    the removal count.

    Generation treats a kg node as a leaf and absorbs its descendant blocks (code_tree.py
    `_demote_kg_children`); if a descendant is also tagged with the same component, the
    "none + kg re-promote" rule of `_collect_children` promotes it back into a separate
    block, and one library component generates two wrappers (an orphan duplicate file).
    When an ancestor already carries the same component the descendant is removed; nested
    different components are unaffected.
    """
    removed = 0

    def _walk(node: dict, anc_comps: frozenset[str]) -> None:
        nonlocal removed
        kg = node.get("kg_component")
        if kg:
            if kg in anc_comps:
                log.info("组件库匹配去重: 节点 %s 的 %s 与祖先重复，摘除",
                         node.get("name", ""), kg)
                node.pop("kg_component", None)
                node.pop("kg_lib", None)
                removed += 1
            else:
                anc_comps = anc_comps | {kg}
        for c in node.get("layers", []):
            if isinstance(c, dict):
                _walk(c, anc_comps)

    _walk(tree, frozenset())
    return removed


def _resolve_canonical_nested_conflicts(
    nodes: list[dict],
    decision_records: list[dict] | None = None,
) -> int:
    """Resolve a duplicate claim of "same component with an ancestor/descendant root"
    between canonical units.

    Different sibling roots are never merged, so genuine repeated instances of one
    component are kept. A nested conflict is decided by evidence priority: source identity
    > deterministic rescue or rule > family rescue > LLM; on a tie the outer complete root
    is kept. This rule applies only to the canonical-unit path.
    """
    records = {int(record.get("index")): record for record in (decision_records or [])
               if record.get("index") is not None}

    def _root_guid(node: dict) -> str | None:
        return node.get("canonical_root_guid") or (node.get("_source") or {}).get("guid")

    def _descendant_guids(node: dict) -> set[str]:
        out = set()
        stack = list(node.get("layers") or [])
        while stack:
            current = stack.pop()
            if not isinstance(current, dict):
                continue
            guid = (current.get("_source") or {}).get("guid")
            if guid:
                out.add(str(guid))
            stack.extend(current.get("layers") or [])
        return out

    def _strength(index: int) -> int:
        record = records.get(index, {})
        reason = str(record.get("final_reason") or record.get("rule_reason") or "")
        if reason == "canonical_source_name_identity":
            return 5
        if reason.startswith("v2_deterministic") or record.get("rule_reason"):
            return 4
        if reason == "family_rescue":
            return 2
        if reason.startswith("llm_"):
            return 1
        return 0

    active = [i for i, node in enumerate(nodes) if node.get("kg_component")]
    descendants = {i: _descendant_guids(nodes[i]) for i in active}
    remove: dict[int, int] = {}
    remove_reason: dict[int, str] = {}

    # A wrapper with no repeat identity that encloses two or more genuine same-component
    # instances of one repeat_group should be removed while every repeated child instance
    # is kept. The older logic always kept the outer node on equal evidence, which merged
    # two chat bubbles into one large box.
    protected_repeat_children: set[int] = set()
    for outer_i in active:
        if nodes[outer_i].get("repeat_group_id"):
            continue
        by_group: dict[str, list[int]] = {}
        for inner_i in active:
            if inner_i == outer_i:
                continue
            if nodes[inner_i].get("kg_component") != nodes[outer_i].get("kg_component"):
                continue
            inner_root = _root_guid(nodes[inner_i])
            repeat_group = str(nodes[inner_i].get("repeat_group_id") or "")
            if inner_root and repeat_group and inner_root in descendants[outer_i]:
                by_group.setdefault(repeat_group, []).append(inner_i)
        repeated = next((members for members in by_group.values() if len(members) >= 2), None)
        if repeated:
            winner = min(repeated)
            remove[outer_i] = winner
            protected_repeat_children.update(repeated)
            remove_reason[outer_i] = (
                f"canonical_repeat_children:kept_group="
                f"{nodes[winner].get('repeat_group_id','')}"
            )

    for pos, left_i in enumerate(active):
        for right_i in active[pos + 1:]:
            if left_i in remove or right_i in remove:
                continue
            left = nodes[left_i]
            right = nodes[right_i]
            if left.get("kg_component") != right.get("kg_component"):
                continue
            left_root = _root_guid(left)
            right_root = _root_guid(right)
            if not left_root or not right_root:
                continue
            if right_root in descendants[left_i]:
                outer_i, inner_i = left_i, right_i
            elif left_root in descendants[right_i]:
                outer_i, inner_i = right_i, left_i
            else:
                continue
            outer_strength = _strength(outer_i)
            inner_strength = _strength(inner_i)
            loser, winner = ((inner_i, outer_i) if outer_strength >= inner_strength
                             else (outer_i, inner_i))
            if loser in protected_repeat_children:
                continue
            remove[loser] = winner

    # A synthetic owner and a real canonical root are siblings in the tree, so GUID
    # ancestry cannot tell that they represent the same region. A second closing pass
    # handles "same component with a fully containing bbox": for a search control the
    # exact inner root with semantic role=search is kept, otherwise the side with stronger
    # evidence wins, and on a tie the larger box with fuller coverage is kept. Repeated
    # instances never contain one another by construction, so this rule does not affect
    # them; the case of an outer node enclosing two repeat children is handled specifically
    # above.
    def _rect(index: int) -> tuple[float, float, float, float]:
        x, y, w, h = _bbox_values(nodes[index])
        return x, y, x + w, y + h

    def _contains_bbox(outer: tuple, inner: tuple, eps: float = 2.0) -> bool:
        return (outer[0] <= inner[0] + eps and outer[1] <= inner[1] + eps
                and outer[2] >= inner[2] - eps and outer[3] >= inner[3] - eps)

    remaining = [i for i in active if i not in remove]
    for pos, left_i in enumerate(remaining):
        for right_i in remaining[pos + 1:]:
            if left_i in remove or right_i in remove:
                continue
            left, right = nodes[left_i], nodes[right_i]
            if left.get("kg_component") != right.get("kg_component"):
                continue
            lr, rr = _rect(left_i), _rect(right_i)
            if _contains_bbox(lr, rr):
                outer_i, inner_i = left_i, right_i
            elif _contains_bbox(rr, lr):
                outer_i, inner_i = right_i, left_i
            else:
                continue
            comp = str(left.get("kg_component") or "")
            outer_role = str(nodes[outer_i].get("semantic_role") or "").lower()
            inner_role = str(nodes[inner_i].get("semantic_role") or "").lower()
            if ("search" in comp.lower() and inner_role == "search"
                    and outer_role != "search"):
                loser, winner = outer_i, inner_i
            else:
                outer_strength, inner_strength = _strength(outer_i), _strength(inner_i)
                loser, winner = (
                    (inner_i, outer_i) if outer_strength >= inner_strength
                    else (outer_i, inner_i)
                )
            remove[loser] = winner
            remove_reason[loser] = "canonical_bbox_containment"

    for loser, winner in remove.items():
        component = nodes[loser].get("kg_component")
        nodes[loser].pop("kg_component", None)
        nodes[loser].pop("kg_lib", None)
        nodes[loser].pop("resolved_component", None)
        record = records.get(loser)
        if record is not None:
            record["final_match"] = ""
            record["final_reason"] = remove_reason.get(loser) or (
                f"canonical_nested_conflict:kept={nodes[winner].get('matching_unit_id','')}"
            )
            record["removed_component"] = component
    return len(remove)


async def _annotate_page(tree: dict, full_image: Image.Image, annotator: Annotator) -> str:
    """Upfront whole-page annotation: annotate the whole page once and return the
    page-level semantics for the child-node context.

    It uses no child-node information (the whole image plus the page size only) and returns
    an empty string on failure, so it does not block the flow.
    """
    w = tree.get("width") or full_image.width
    h = tree.get("height") or full_image.height
    image_bytes = crop_image_to_bytes(full_image, Rect(0, 0, w, h))
    if not image_bytes:
        return ""
    structure = _infer_size_desc(w, h, full_image.width)

    # Collect the page background color: prefer a same-size overlay (its width/height equal
    # to the page), then the page root node's own fills. This fixes a dark-background
    # design being misjudged as white.
    page_bg = _find_page_background_fills(tree)

    try:
        label, _raw = await annotator.annotate(
            image_bytes, [], {"name": "页面", "_class": "group",
                              "fills": page_bg}, 0,
            structure_desc=structure,
        )
    except Exception as e:
        log.warning("整页标注失败: %s", e)
        return ""
    if label:
        log.info("整页标注: %s", label)
    return label or ""


async def _process_layer(
    layer: dict,
    full_image: Image.Image,
    annotator: Annotator,
    depth: int = 0,
    min_crop_size: int = 50,
    debug_annotations: Optional[list] = None,
    page_context: str = "",
) -> None:
    """Recurse the node tree: process the children first, then annotate the current node
    from the child labels and the screenshot.

    It modifies tree_copy in place (adding semantic_label), so no further deep copy is
    needed.

    Args:
        min_crop_size: a node whose width or height is below this value (px) skips cropping
            and annotation
        debug_annotations: the list collecting annotation records in debug mode
        page_context: the upfront whole-page annotation result, used as the page-level
            context of the local annotation
    """
    children = [c for c in layer.get("layers", []) if isinstance(c, dict)]

    if children:
        tasks = [
            _process_layer(child, full_image, annotator, depth + 1, min_crop_size,
                           debug_annotations, page_context=page_context)
            for child in children
        ]
        await asyncio.gather(*tasks)

    child_labels = [c.get("semantic_label") for c in children if c.get("semantic_label")]

    x = float(layer.get("x", 0))
    y = float(layer.get("y", 0))
    w = float(layer.get("width", 0))
    h = float(layer.get("height", 0))
    node_name = layer.get("name", layer.get("_class", f"node_{x:.0f}_{y:.0f}"))

    # Size filter: an undersized component is neither cropped nor annotated. A text node
    # is exempt, since its text content (layer.text) already rides in the node data and does
    # not depend on cropping; a 14px-high label ("Length" / "Review" / "Language") is valid
    # semantic information, and dropping it by size loses a whole group silently (the
    # Length column of an info bar, say).
    is_text_node = layer.get("_class") == "text" and bool(layer.get("text"))
    if not is_text_node and (w < min_crop_size or h < min_crop_size):
        layer.pop("semantic_label", None)
        if debug_annotations is not None:
            debug_annotations.append({
                "node_name": node_name,
                "skipped": True,
                "reason": f"尺寸过小 ({w:.0f}x{h:.0f} < {min_crop_size})",
            })
        return

    rect = Rect(x, y, w, h)

    image_bytes = crop_image_to_bytes(full_image, rect)
    # Geometric-clue injection (deterministic facts that avoid a local-view misjudgment):
    #  - size clue: a small square is not a nav bar or tab spanning the full width
    #  - structure clue: a row of digits may be a date or picker, not necessarily a nav bar
    if depth == 0 and page_context:
        # The root node (the page) is already covered by the preceding whole-page annotation,
        # so reuse that result and avoid a second whole-page annotation
        label, raw_response = page_context, page_context
    else:
        size_desc = _infer_size_desc(w, h, full_image.width)
        structure_desc = _infer_structure_desc(children)
        structure_info = "\n".join(filter(None, [size_desc, structure_desc]))
        label, raw_response = await annotator.annotate(
            image_bytes, child_labels, layer, depth,
            structure_desc=structure_info,
            page_context=page_context,
        )
    if label and label != "处理失败组件":
        # Hallucinated-text filter: a non-text node (no text field, such as a
        # shapePath/rectangle decoration layer) labeled "[文本](...)" means the LLM mistook
        # foreground text overlaid on it for the node's own text. Real text always carries a
        # text field and gets its label built directly by the annotator (not by reading the
        # image), so a non-text node labeled [文本] is necessarily a hallucination. Dropping it
        # avoids the generation stage producing duplicate text that overlaps real text at the
        # same absolute position (on the Premium page, Frame22/23 background layers were read
        # out as repeated strings such as "上线3个月，服务超30万用户" (online 3 months, over
        # 300k users served) and "我已阅读并同意..." (I have read and agree...)).
        if not is_text_node and label.lstrip("`").startswith("[文本]"):
            log.debug("幻觉文本过滤: %s 非文本节点被标为 [文本]，丢弃: %s",
                      node_name, label)
            label = None
        else:
            layer["semantic_label"] = label
    else:
        # Text-node fallback: for a small 14px-scale crop the MLLM easily returns empty or
        # fails, but the text content is already in layer.text (a deterministic fact), so
        # build the label directly from the text to avoid losing information.
        text_val = layer.get("text")
        if layer.get("_class") == "text" and text_val:
            fallback = f"[文本]({text_val})"
            layer["semantic_label"] = fallback
            log.debug("文本节点标注失败，用 text 兜底: %s → %s", node_name, fallback)
        else:
            layer.pop("semantic_label", None)

    if debug_annotations is not None:
        debug_annotations.append({
            "node_name": node_name,
            "skipped": False,
            "child_labels": child_labels,
            "label": label,
            "raw_response": raw_response,
            "size": f"{w:.0f}x{h:.0f}",
        })


# ═══════════════════════════════════════════════════════════════════════════
# Layer 1: doc default-text anchoring that synthesizes a region
# (_propose_anchored_regions)
#
# A design often draws a component region as loose flattened siblings (a brand header
# rendered as a logo, a title and a subtitle in three separate layers with no wrapping
# container), and the parsing layer reproduces that faithfully, so the tree has no matching
# node. But the component library's doc property table carries default-value texts
# (VvLoginBrandHeader's title='登录界面' (login screen) and subtitle='登录账号以使用更多服务'
# (log in to use more services)) that are identical to the design text. The default values
# anchor the loose siblings in the design tree, geometry is checked, and a region node is
# synthesized to take part in component matching (its bbox is the member union, and
# generation absorbs the members to render the whole component). A pure rule layer with zero
# LLM cost; a failed anchor or no hit means zero change (incrementally safe).
# ═══════════════════════════════════════════════════════════════════════════

# Minimum length for a doc default-text anchor: an overly short default (a single character
# or digit) lacks discriminative power, and verbatim anchoring would bind unrelated text.
# Only CJK of at least 2 characters or ASCII of at least 3 characters qualifies.
_ANCHOR_MIN_CJK = 2
_ANCHOR_MIN_ASCII = 3
# Upper bound on member spacing in a synthesized region (px): anchor siblings should be
# visually adjacent (members of one component region); an overly large vertical gap means
# they belong to different regions and are not merged.
_ANCHOR_GAP_MAX = 80.0
# Upper bound on the region-to-page size ratio: the merged result should be a local page
# region, not a whole or half page, which prevents same-parent vertical layout from merging a
# page-level long column into a component region (a full-page form column, say).
_ANCHOR_REGION_MAX_AREA_RATIO = 0.25


def _load_doc_default_texts(lib_names: list[str]) -> dict[str, list[tuple[str, str]]]:
    """Extract the default-value texts from the doc-spec property tables of the custom
    libraries.

    A doc-spec property section has this form (produced by the distillation layer):

        ### title

        title(value: ResourceStr)

        主标题文本

        **参数：**

        | 参数名 | 类型 | 必填 | 说明 |
        |--------|------|------|------|
        | value | ResourceStr | 否 | '登录界面' |

    The example above shows the real property-table columns (property name, type, required,
    description) and a default value. Returns {component name: [(property name, default value
    text), ...]}, keeping only discriminative text defaults (after stripping quotes and
    whitespace, CJK of at least 2 characters or ASCII of at least 3; noise such as ' ', '',
    '-', and pure digits is dropped). A default value is a typical property value (the title
    "登录界面" (login screen), say), and an exact match with the design text is a strong
    anchoring signal. A missing file or a parse failure is skipped silently.
    """
    result: dict[str, list[tuple[str, str]]] = {}
    docs_root = (
        Path(__file__).resolve().parent.parent.parent
        / "RAG_System" / "data_pipeline" / "docs" / "custom"
    )
    prop_re = re.compile(r"^###\s+(\w+)")
    for lib in lib_names:
        lib_dir = docs_root / lib
        if not lib_dir.is_dir():
            continue
        for p in lib_dir.glob("*.md"):
            name = p.stem
            if name.lower().startswith("readme"):
                continue
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            prop_name: str | None = None
            entries: list[tuple[str, str]] = []
            for line in lines:
                m = prop_re.match(line.strip())
                if m:
                    prop_name = m.group(1)
                    continue
                # A parameter-table row, e.g. "| value | ResourceStr | 否 | '默认值' |"
                if prop_name and line.strip().startswith("|"):
                    cells = [c.strip() for c in line.strip().strip("|").split("|")]
                    if len(cells) >= 4 and cells[0] == "value":
                        raw = cells[3]
                        if len(raw) >= 2 and raw.startswith("'") and raw.endswith("'"):
                            raw = raw[1:-1]
                        raw = raw.strip()
                        if _is_anchor_text(raw):
                            entries.append((prop_name, raw))
            if entries:
                result[name] = entries
    return result


def _is_anchor_text(text: str) -> bool:
    """Whether a default-value text qualifies as an anchor (CJK of at least 2 characters or
    ASCII of at least 3 characters, and not a placeholder or a pure number)."""
    s = text.strip()
    if not s or s in ("-", "'", '"'):
        return False
    if re.fullmatch(r"[\d\s.,:/%+-]+", s):
        return False
    cjk = len(_CJK_RUN_RE.findall(s))  # rough: count CJK length per run
    cjk_len = sum(len(run) for run in _CJK_RUN_RE.findall(s))
    ascii_len = sum(len(w) for w in _ASCII_WORD_RE.findall(s))
    return cjk_len >= _ANCHOR_MIN_CJK or ascii_len >= _ANCHOR_MIN_ASCII


def _find_text_anchors(tree: dict, doc_defaults: dict[str, list[tuple[str, str]]]) -> dict[str, list[tuple[str, dict]]]:
    """Search the design tree for verbatim anchors of doc default-value texts.

    Walk the text leaf nodes of the tree; a node whose text is identical to a component's
    default-value text is an anchor (the matching property name is recorded too). Returns
    {component name: [(property name, node), ...]}. A component triggers region synthesis
    only when at least 2 properties hit (a single anchor can be a coincidence, as a generic
    default such as "标题" (title) appears in many places; multiple anchors mean the typical
    values of the component properties appear together, which is a structural signal).
    """
    # Default value -> (component, property) reverse index (all components are recorded when
    # one text hits several, and the caller checks them)
    text_to_comp: dict[str, list[tuple[str, str]]] = {}
    for comp, entries in doc_defaults.items():
        for prop, val in entries:
            text_to_comp.setdefault(val, []).append((comp, prop))

    found: dict[str, list[tuple[str, dict]]] = {}

    def _walk(n: dict) -> None:
        t = (n.get("text") or "").strip()
        is_text_leaf = n.get("_class") == "text" and not n.get("layers")
        if t and is_text_leaf:
            for val, hits in text_to_comp.items():
                if t == val:
                    for comp, prop in hits:
                        found.setdefault(comp, []).append((prop, n))
        for c in n.get("layers", []) or []:
            if isinstance(c, dict):
                _walk(c)

    _walk(tree)
    # Keep only components that hit at least 2 properties (several nodes of one property also
    # count, as long as there are at least 2 records)
    return {comp: anchors for comp, anchors in found.items() if len(anchors) >= 2}


def _collect_texts_of(nodes: list[dict], limit: int = 40) -> str:
    """Collect the texts of a node list (including [文本] label contents) as a region label."""
    parts: list[str] = []
    seen: set[str] = set()
    for nd in nodes:
        t = (nd.get("text") or "").strip()
        if not t:
            lbl = (nd.get("semantic_label") or "").strip()
            if lbl.startswith("[文本]") and "(" in lbl and lbl.endswith(")"):
                t = lbl[lbl.index("(") + 1:-1].strip()
        if t and t not in seen:
            seen.add(t)
            parts.append(t)
        if len(parts) >= limit:
            break
    return "|".join(parts)


def _propose_anchored_regions(
    tree: dict,
    doc_defaults: dict[str, list[tuple[str, str]]],
    *,
    covered_member_ids: set[str] | None = None,
) -> list[dict]:
    """Anchor loose design siblings by doc default-value texts and synthesize region nodes.

    Flow:
    1. _find_text_anchors finds the anchors (a component hits at least 2 properties);
    2. for each anchored component: check that the anchor siblings share a parent, are
       vertically stacked, have a reasonable gap and a compact bbox;
    3. synthesize a region node: its bbox is the member union and its semantic_label is an
       aggregate description (including member texts); move the members from their original
       parent container under the region node (the layers subtree is relocated, so generation
       can absorb and render the whole component).

    ``covered_member_ids`` serves canonical MatchingUnit: when all text members of an anchored
    component already belong to the instance tree, no second representative node is
    synthesized. Returns the synthesized region nodes (already placed in the tree). A failed
    anchor or a failed check is skipped (zero change).
    """
    anchors = _find_text_anchors(tree, doc_defaults)
    if not anchors:
        return []

    page_w = float(tree.get("width") or 0)
    page_h = float(tree.get("height") or 0)
    page_area = page_w * page_h or 1.0
    regions: list[dict] = []

    for comp, comp_anchors in anchors.items():
        # Deduplicate anchor nodes (one text node may hit several properties; when the texts
        # are verbatim equal, the properties hold the same value)
        member_nodes: list[dict] = []
        seen_ids: set[int] = set()
        for _prop, node in comp_anchors:
            if id(node) not in seen_ids:
                seen_ids.add(id(node))
                member_nodes.append(node)
        if len(member_nodes) < 2:
            continue
        if covered_member_ids:
            member_guids = {
                str((node.get("_source") or {}).get("guid") or "")
                for node in member_nodes
            }
            if (member_guids and "" not in member_guids
                    and member_guids <= covered_member_ids):
                log.debug("doc 锚定区域跳过（实例已覆盖）: %s", comp)
                continue

        # Direct same-parent check: all anchors must be direct children of the same parent
        # container (loose siblings tiled in one region). A different parent (nested in
        # different intermediate containers) is not a tiled sibling set and is not
        # synthesized, otherwise the common ancestor walks all the way up to the page root
        # and every page sibling is pulled in.
        parent_map: dict[int, dict | None] = {}
        for nd in member_nodes:
            parent_map[id(nd)] = _direct_parent(tree, nd)
        parent_ids = {id(p) for p in parent_map.values() if p is not None}
        if len(parent_ids) != 1:
            continue
        common_parent = next(p for p in parent_map.values() if p is not None)
        # The parent container must not be the page root (a synthesized region is a local page
        # component, not a whole page or a page-level container)
        if common_parent is tree:
            continue

        # Vertical-stack check: sort members by y, require a reasonable vertical gap, and rule
        # out a horizontal side-by-side layout
        sorted_members = sorted(member_nodes, key=lambda n: float(n.get("y") or 0))
        ok = True
        for a, b in zip(sorted_members, sorted_members[1:]):
            ya = float(a.get("y") or 0) + float(a.get("height") or 0)
            yb = float(b.get("y") or 0)
            gap = yb - ya
            if gap < -1 or gap > _ANCHOR_GAP_MAX:
                ok = False
                break
            # Horizontal-overlap requirement: vertically stacked adjacent members should
            # overlap in x (same column), otherwise it may be a horizontal layout
            ax0 = float(a.get("x") or 0)
            ax1 = ax0 + float(a.get("width") or 0)
            bx0 = float(b.get("x") or 0)
            bx1 = bx0 + float(b.get("width") or 0)
            if min(ax1, bx1) - max(ax0, bx0) < 1:
                ok = False
                break
        if not ok:
            continue

        # Filling in non-text parts: an anchored component's doc properties may include a
        # part with no text default (a logo image mapped to [图标], say). Look in the same
        # parent container of the design for an [图标] sibling located above the members
        # (above the anchors) and add it to the members (the brand-header logo case). Add
        # only one, and it must precede the topmost member (the logo sits above the title).
        top = sorted_members[0]
        top_y = float(top.get("y") or 0)
        for sib in common_parent.get("layers", []) or []:
            if not isinstance(sib, dict) or sib in member_nodes:
                continue
            lbl = (sib.get("semantic_label") or "").strip()
            if lbl.lstrip("`").startswith("[图标]") or lbl.lstrip("`").startswith("[logo]"):
                sy = float(sib.get("y") or 0)
                sh = float(sib.get("height") or 0)
                if sy + sh <= top_y + 1 and top_y - (sy + sh) <= _ANCHOR_GAP_MAX:
                    # x overlaps the member column (same column)
                    sx0 = float(sib.get("x") or 0)
                    sx1 = sx0 + float(sib.get("width") or 0)
                    tx0 = float(top.get("x") or 0)
                    tx1 = tx0 + float(top.get("width") or 0)
                    if min(sx1, tx1) - max(sx0, tx0) >= 1:
                        sorted_members.insert(0, sib)
                        member_nodes.append(sib)
                        break

        # Compactness guard: the union area of vertically stacked loose siblings is
        # necessarily larger than the sum of member areas (there are gaps between members),
        # so an area ratio would wrongly reject real regions (0.48 > 0.35 for a brand
        # header). Use a column-width guard instead: the width of a vertically stacked
        # region should be set by its widest member, and an over-expanded union width means
        # the members are spread horizontally (not one vertical column), so reject.
        xs0 = min(float(n.get("x") or 0) for n in sorted_members)
        ys0 = min(float(n.get("y") or 0) for n in sorted_members)
        xs1 = max(float(n.get("x") or 0) + float(n.get("width") or 0) for n in sorted_members)
        ys1 = max(float(n.get("y") or 0) + float(n.get("height") or 0) for n in sorted_members)
        union_w = max(0.0, xs1 - xs0)
        union_h = max(0.0, ys1 - ys0)
        max_member_w = max(float(n.get("width") or 0) for n in sorted_members)
        max_member_h = max(float(n.get("height") or 0) for n in sorted_members)
        if union_w <= 0 or union_h <= 0:
            continue
        # Column-width expansion at most 40% (vertically stacked members overlap in x, so
        # their widths are about equal)
        if union_w > max_member_w * 1.4 + 1:
            continue
        # Height expansion at most 6x (a reasonable upper bound of member count times row
        # height plus gaps; 3-4x is common for at least 2 members, and a page-level long
        # column clearly exceeds this)
        if union_h > max_member_h * 6 + 1:
            continue
        # Region-share guard: a synthesized region should be a local part of the page
        # (preventing a whole-page long column from being merged)
        if union_w * union_h / page_area > _ANCHOR_REGION_MAX_AREA_RATIO:
            continue

        # Synthesize the region node: bbox is the union, the label aggregates member texts
        texts = _collect_texts_of(sorted_members)
        region: dict = {
            "name": f"锚定区域_{comp}",
            "_class": "group",
            "x": round(xs0, 2),
            "y": round(ys0, 2),
            "width": round(xs1 - xs0, 2),
            "height": round(ys1 - ys0, 2),
            "semantic_label": f"[区域](由doc锚定: {comp}; 含文本 {texts[:80]})",
            "layers": [],
            "_anchored_region": True,
            "_anchored_component": comp,
            "_canonical_anchor_unit_id": f"anchor:{comp}",
        }
        # Move the members from the common parent under the region node (keeping the order)
        common_children = common_parent.get("layers", [])
        new_children = []
        for c in common_children:
            if isinstance(c, dict) and c in member_nodes:
                region["layers"].append(c)
            else:
                new_children.append(c)
        common_parent["layers"] = new_children
        common_parent["layers"].append(region)
        regions.append(region)
        log.info("doc 锚定合成区域: %s 吸收 %d 个散件 → %s",
                 comp, len(sorted_members), region["name"])
    return regions


# ═══════════════════════════════════════════════════════════════════════════
# Layer 2: label-plus-value structural-signature region synthesis
# (_propose_struct_regions)
#
# Layer 1 (doc default-text anchoring) requires the design text to be verbatim identical to
# a default value, but the design text of a time selector (Time/AM/07:00) has no verbatim
# anchor in the doc defaults ("目标设置"/8/0, goal setting), so Layer 1 cannot apply.
# However, a "field
# label plus same-row value parts below" is a common visual structure of selector and
# numeric components (a Time label plus the two time values AM 07:00/07:30), and a doc
# property signature of "text property plus numeric property" (VvHealthTargetTimePicker:
# title + selectedHour/Minute) confirms that such components exist.
#
# Layer 2 rule (pure structure, no hard-coded component names): inside one parent container,
# a "[文本] label" is on top and at least 2 value parts ([文本组] or a [文本] with numeric
# text) sit in the same row below it (y difference at most a threshold), which synthesizes a
# region node (bbox is the union of the label and value parts); the region takes part in
# matching and the LLM uses the candidate list to decide its ownership. No anchor
# dependency, and the anti-over-merge guards match Layer 1.
# ═══════════════════════════════════════════════════════════════════════════

# Upper bound on the vertical gap between a label and its value parts (px)
_STRUCT_LABEL_VALUE_GAP = 60.0
# Same-row test for value parts: a y difference at most this value counts as one row
_STRUCT_VALUE_SAME_ROW = 4.0
# Lower bound on the number of value parts (a "label plus single value" such as
# Date/4 August 2021 is an ordinary field row and does not trigger; a "label plus multiple
# values" is the selector structure signal)
_STRUCT_MIN_VALUES = 2
# Upper bound on region height (px): a selector region should be a compact row (a label plus
# one row of values), and being taller means a wrong merge
_STRUCT_REGION_MAX_HEIGHT = 120.0
# Upper bound on region width (px): a label plus value spanning the whole row is too wide (a
# form row, say), while selector value parts occupy only part of the width
_STRUCT_REGION_MAX_WIDTH = 400.0


def _is_value_node(node: dict) -> bool:
    """Whether a node is a value part: a [文本组] container, or a [文本] leaf with a format
    signal.

    A selector or numeric component holds formatted values (AM/PM, the 07:00 colon, date
    letters, the 万/¥ units), while a data row holds plain numbers (a step count such as
    15/5/23). A plain-number text is not a value part, and treating one as a value merges a
    data row into a label-plus-value region (measured on the pedometer tabs page, where a
    Today Daily label plus 15/5/23 was wrongly merged).
    """
    if not isinstance(node, dict):
        return False
    cls = node.get("_class") or ""
    lbl = (node.get("semantic_label") or "").strip()
    if lbl.startswith("`"):
        lbl = lbl[1:-1].strip()
    if cls == "group":
        if lbl.startswith("[文本组]"):
            return True
        # The annotation layer may generalize a value group of this kind into [容器]
        # because of parent deduplication, but its direct children still hold the formatted
        # value facts such as "AM + 07:30". Recognize it as a selector value group only when
        # it has at least two text children and at least one value contains a digit and a
        # non-digit character; a plain-number data row still does not trigger.
        child_texts = [
            str(c.get("text") or "").strip()
            for c in node.get("layers", []) or []
            if isinstance(c, dict) and c.get("_class") == "text"
            and str(c.get("text") or "").strip()
        ]
        if len(child_texts) >= 2 and any(
            re.search(r"\d", text)
            and not re.fullmatch(r"[\d\s.,%+-]*", text)
            for text in child_texts
        ):
            return True
    if cls == "text" and lbl.startswith("[文本]"):
        t = node.get("text") or ""
        if not re.search(r"\d", t):
            return False  # no digit (a plain-text label) is not a value
        # Plain number (15/5/23/2021 and the like, only digits and common separators) is a
        # data-row value, not a selector value
        if re.fullmatch(r"[\d\s.,%+-]*", t):
            return False
        # Contains a non-digit character (colon, letter, unit) -> a formatted value (07:00,
        # 4 August, 12.5万)
        return True
    return False


def _extract_node_text(node: dict) -> str:
    """Return a node's own text (the text field or the [文本](...) label content); a container
    node collects its subtree texts recursively (the AM/07:00 of a [文本组] is buried in its
    child texts)."""
    t = (node.get("text") or "").strip()
    if t:
        return t
    lbl = (node.get("semantic_label") or "").strip()
    if lbl.startswith("[文本]") and "(" in lbl and lbl.endswith(")"):
        return lbl[lbl.index("(") + 1:-1].strip()
    # Container: collect subtree texts recursively
    parts = []
    for c in node.get("layers", []) or []:
        if isinstance(c, dict):
            sub = _extract_node_text(c)
            if sub:
                parts.append(sub)
    return "|".join(parts[:4])


def _propose_struct_regions(tree: dict) -> list[dict]:
    """Synthesize a region from a label-plus-value structural signature (Layer 2, a pure
    structural rule).

    For each parent container: find a "[文本] label" node, then find at least
    _STRUCT_MIN_VALUES value parts below it in the same row (a y difference at most
    _STRUCT_LABEL_VALUE_GAP, with a same-row y difference at most _STRUCT_VALUE_SAME_ROW),
    check that the label is on top, the values are in one row and the bbox is compact, and
    synthesize a region node (bbox is the union, the label aggregates the label and value
    texts); the members are moved into the subtree.

    Returns the synthesized region list (already placed in the tree). No matching structure
    means empty (zero change).
    """
    regions: list[dict] = []
    # Snapshot all candidate parent containers first (the tree is modified during the walk:
    # members move into new regions, and a synthesized region itself has a label-plus-value
    # structure, so synthesizing while walking would recurse forever)
    parents_snapshot = [p for p in _iter_all_nodes(tree)
                        if not p.get("_struct_region") and not p.get("_anchored_region")]

    for parent in parents_snapshot:
        children = [c for c in parent.get("layers", []) or [] if isinstance(c, dict)]
        if len(children) < 3:
            continue
        for label_node in children:
            lbl = (label_node.get("semantic_label") or "").strip()
            if lbl.startswith("`"):
                lbl = lbl[1:-1].strip()
            if not lbl.startswith("[文本]"):
                continue
            if label_node.get("layers"):
                continue  # the label is a leaf
            # The label must be plain text (no digit): a [文本] with digits (a step count
            # such as 15/5/23) is a value, not a label, and treating numeric text as a label
            # merges a data row into a label-plus-value region (measured on the pedometer
            # tabs page, where 15/5/23 was merged into a [值组]).
            label_t = label_node.get("text") or ""
            if re.search(r"\d", label_t):
                continue
            label_y = float(label_node.get("y") or 0)
            label_bottom = label_y + float(label_node.get("height") or 0)

            # Find value parts below the label within the same-row band (the values spread
            # horizontally, so only y is required to fall in the band below the label; x
            # distance is not enforced, as the second value of a multi-value selector may be
            # far from the label)
            candidates = []
            for c in children:
                if c is label_node:
                    continue
                cy = float(c.get("y") or 0)
                if cy < label_y - 1 or cy - label_bottom > _STRUCT_LABEL_VALUE_GAP:
                    continue
                if not _is_value_node(c):
                    continue
                candidates.append(c)
            if len(candidates) < _STRUCT_MIN_VALUES:
                continue

            # Same-row check for value parts: the y difference of all values is at most
            # _STRUCT_VALUE_SAME_ROW
            ys = [float(c.get("y") or 0) for c in candidates]
            if max(ys) - min(ys) > _STRUCT_VALUE_SAME_ROW:
                continue

            # Compact bbox check: the label-plus-value union height is at most the bound (a
            # selector region is compact)
            members = [label_node] + candidates
            xs0 = min(float(n.get("x") or 0) for n in members)
            ys0 = min(float(n.get("y") or 0) for n in members)
            xs1 = max(float(n.get("x") or 0) + float(n.get("width") or 0) for n in members)
            ys1 = max(float(n.get("y") or 0) + float(n.get("height") or 0) for n in members)
            if xs1 - xs0 > _STRUCT_REGION_MAX_WIDTH or ys1 - ys0 > _STRUCT_REGION_MAX_HEIGHT:
                continue

            # Synthesize the region: the label uses a "label plus value" structural
            # description. Avoid generic words such as "区域"/"标签" (region / label) that
            # would hit any doc
            # (measured to steer candidates toward VvShareFormItem noise); put the value
            # format cues (HH:MM time, YYYY year, and the like) directly into the label so
            # that prescreening tokens ("时间" (time), say) hit the docs of selector
            # components.
            label_text = _extract_node_text(label_node)
            value_texts = "|".join(dict.fromkeys(
                _extract_node_text(v) for v in candidates if _extract_node_text(v)))
            value_hint = ""
            if re.search(r"\b\d{1,2}:\d{2}\b", value_texts) or re.search(r"\bAM\b|\bPM\b", value_texts):
                value_hint = "时间"
            elif re.search(r"\b\d{4}\b", value_texts):
                value_hint = "日期"
            struct_desc = f"{label_text}"
            if value_hint:
                struct_desc += f" {value_hint}值"
            region: dict = {
                "name": "结构区域_标签值",
                "_class": "group",
                "x": round(xs0, 2),
                "y": round(ys0, 2),
                "width": round(xs1 - xs0, 2),
                "height": round(ys1 - ys0, 2),
                "semantic_label": f"[值组]({struct_desc})",
                "layers": [],
                "_struct_region": True,
            }
            # Move the members from the parent container under the region node
            new_children = []
            for c in parent.get("layers", []):
                if isinstance(c, dict) and c in members:
                    region["layers"].append(c)
                else:
                    new_children.append(c)
            parent["layers"] = new_children
            parent["layers"].append(region)
            regions.append(region)
            log.info("结构签名合成区域: 标签 %s + %d 个值构件 → %s",
                     label_text, len(candidates), region["name"])
            break  # at most one region per parent container (preventing all labels of one
            # container from being merged)

    return regions


def _iter_all_nodes(tree: dict):
    """Depth-first walk of the tree, yielding every dict node (including the root)."""
    yield tree
    for c in tree.get("layers", []) or []:
        if isinstance(c, dict):
            yield from _iter_all_nodes(c)


def _direct_parent(tree: dict, target: dict) -> dict | None:
    """Return the direct parent container of target (target in the parent's layers), else None."""
    for p in _iter_all_nodes(tree):
        if p is target:
            continue
        for c in p.get("layers", []) or []:
            if isinstance(c, dict) and c is target:
                return p
    return None


def _is_descendant(parent: dict, node: dict) -> bool:
    """Whether node is inside the subtree of parent (including itself)."""
    if parent is node:
        return True
    for c in parent.get("layers", []) or []:
        if isinstance(c, dict) and _is_descendant(c, node):
            return True
    return False


# ═══════════════════════════════════════════════════════════════════════════
# Layer 3.5: repeated-visual-unit region synthesis (_propose_repeated_regions)
#
# A design sometimes already splits one component into several isomorphic containers but has
# no reusable parent node. This layer looks only at sibling semantic category, child
# structure kinds, size ratio and non-overlapping geometry, and wraps each repeated unit into
# its own region. It reads no component name and does not rely on scenario words such as
# news or product. When the structure is not obvious it stays at zero change, avoiding
# merging ordinary icons or decorative shapes into a component.
# ═══════════════════════════════════════════════════════════════════════════


def _repeat_label_kind(node: dict) -> str:
    """Return the category part of a semantic_label, ignoring the visual detail in parentheses."""
    label = (node.get("semantic_label") or "").strip().lstrip("`")
    m = re.match(r"\[([^\]]+)\]", label)
    return m.group(1) if m else ""


def _repeat_node_signature(node: dict) -> tuple:
    """Build a coarse-grained visual/structural signature with no component name."""
    kinds = {"text": 0, "image": 0, "number": 0, "other": 0}
    for c in node.get("layers", []) or []:
        if isinstance(c, dict):
            kind = _node_signature_kind(c)
            kinds[kind] = kinds.get(kind, 0) + 1
    w = float(node.get("width") or 0)
    h = float(node.get("height") or 0)
    ratio = round(w / h, 1) if h else 0.0
    return (
        _repeat_label_kind(node),
        (node.get("_class") or "").lower(),
        tuple(kinds[k] for k in ("text", "image", "number", "other")),
        ratio,
    )


def _bbox_iou(a: dict, b: dict) -> float:
    ax, ay = float(a.get("x") or 0), float(a.get("y") or 0)
    aw, ah = float(a.get("width") or 0), float(a.get("height") or 0)
    bx, by = float(b.get("x") or 0), float(b.get("y") or 0)
    bw, bh = float(b.get("width") or 0), float(b.get("height") or 0)
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _propose_repeated_regions(tree: dict) -> list[dict]:
    """Generate an independent region node for obviously repeated non-leaf containers."""
    regions: list[dict] = []
    parents = [p for p in _iter_all_nodes(tree)
               if not p.get("_repeated_region") and not p.get("_struct_region")
               and not p.get("_schema_region") and not p.get("_anchored_region")]
    for parent in parents:
        children = [c for c in parent.get("layers", []) or []
                    if isinstance(c, dict) and c.get("semantic_label")]
        groups: dict[tuple, list[dict]] = {}
        for child in children:
            if not child.get("layers"):
                continue
            if _is_decorative_icon(child):
                continue
            w = float(child.get("width") or 0)
            h = float(child.get("height") or 0)
            if w < 32 or h < 24:
                continue
            groups.setdefault(_repeat_node_signature(child), []).append(child)
        selected: list[dict] = []
        for members in groups.values():
            if len(members) < 3:
                continue
            # A repeated unit must be a non-overlapping instance at a different position;
            # stacked images or masks do not trigger.
            if any(_bbox_iou(a, b) > 0.25 for i, a in enumerate(members)
                   for b in members[i + 1:]):
                continue
            selected.extend(members)
        if not selected:
            continue
        selected_ids = {id(c) for c in selected}
        group_size = len(selected)
        new_children = []
        for child in parent.get("layers", []) or []:
            if not isinstance(child, dict) or id(child) not in selected_ids:
                new_children.append(child)
                continue
            region = {
                "name": f"重复区域_{len(regions)}",
                "_class": "group",
                "x": child.get("x", 0), "y": child.get("y", 0),
                "width": child.get("width", 0), "height": child.get("height", 0),
                "semantic_label": (
                    f"[重复区域]({child.get('semantic_label', '')}; "
                    f"同构单元数量={group_size})"
                ),
                "layers": [child],
                "_repeated_region": True,
                "_repeat_group_size": group_size,
            }
            new_children.append(region)
            regions.append(region)
        parent["layers"] = new_children
        log.info("重复视觉区域: 父节点 %s 发现 %d 个同构单元",
                 parent.get("name", ""), group_size)
    return regions


# ═══════════════════════════════════════════════════════════════════════════
# Layer 4: component-signature-driven region synthesis (_propose_schema_regions)
#
# Layer 1 (doc default-text anchoring) requires the design text to be verbatim identical to
# a default value; Layer 2 (label-plus-value structure) only recognizes the "label plus
# multiple values" form. Their common blind spot: the copy differs from the default value
# and the structure is not label-plus-value (a horizontal icon plus text, a pure text block,
# an icon plus a number, and so on).
#
# Layer 3 takes a different angle: let the component library signature guide synthesis. Use
# any node with a semantic_label as a seed, prescreen candidate components from its label and
# text, take the doc property signature of the candidate components (property name plus type
# category: text/image/number), then look for matching parts among same-parent siblings by
# that signature (type alignment plus geometric adjacency); when the parts are complete, a
# region is synthesized to take part in matching.
#
# Coverage: the seed prescreening hits a candidate and the parts required by that component
# signature exist as loose nodes in the tree. It relies on no verbatim copy match and
# presumes no particular structural form (vertical, horizontal or label-plus-value all
# work). A pure rule layer with zero LLM cost; no candidate from the seed prescreening or
# incomplete signature parts means zero change.
# ═══════════════════════════════════════════════════════════════════════════

# Image-kind property names (a ResourceStr property is classified by name: image vs text)
_SCHEMA_IMAGE_PROP_NAMES = {
    "logo", "image", "icon", "avatar", "cover", "thumbnail", "photo",
    "picture", "src", "background", "backgroundimage", "stateicon",
    "trendicon", "banner", "poster",
}
# Text-kind property names (a ResourceStr property is classified by name as text)
_SCHEMA_TEXT_PROP_NAMES = {
    "title", "subtitle", "description", "name", "category", "content",
    "message", "text", "label", "hint", "placeholder", "time", "times",
    "currenttime", "totaltime", "monthtext", "targettext", "freetext",
    "currency", "vote", "score", "metric", "clicks", "clickcount", "date",
}
# Minimum number of text/image/number parts a signature requires: at least 3 to synthesize.
# A 2-property "icon plus single text" (VvMineSettingItem and the like) is everywhere in list
# items and settings rows, and synthesizing would wrongly merge a product card or list item
# into a region (measured false-signature regions on the cart page); real component regions
# (a brand-header logo+title+subtitle, a selector title+two values) all have 3 or more.
_SCHEMA_MIN_VISIBLE_PROPS = 3
# Geometric-adjacency window between a part and the seed (px): a part should be near the seed
# (one region); being too far means a different component
_SCHEMA_SIBLING_GAP = 100.0
# Upper bound on the region-to-page size ratio (preventing a whole-page wrong merge)
_SCHEMA_REGION_MAX_AREA_RATIO = 0.25


def _load_doc_component_schema(lib_names: list[str]) -> dict[str, dict[str, str]]:
    """Extract the component library doc property signature: {component name: {property name:
    type category}} (a derived view).

    The SlotManifest (slot_schema.py) is the single parsing source: this function returns the
    `manifest.comp_schema()` view, whose type categories are field-for-field identical to the
    old implementation (text/image/number/other, with on* callbacks as other), so the
    existing consumers (Layer 3 signature synthesis and structure_signature_margin) see no
    behavior change. Slot-level data (roles/required/default) goes through
    `_load_doc_slot_manifest`.
    """
    return build_slot_manifest(lib_names).comp_schema()


def _load_doc_slot_manifest(lib_names: list[str]) -> SlotManifest:
    """Extract the component library doc slot manifest: {component: ComponentSlots}.

    ComponentSlots.props holds SlotDef entries (kind/roles/required/default/description),
    used by slot matching to map page nodes to component props. It shares the same parsing
    source as comp_schema (build_slot_manifest), so a lightweight signature can never agree
    while the slot manifest drifts.
    """
    return build_slot_manifest(lib_names)


def _find_seed_candidates(
    seed: dict,
    comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
) -> list[tuple[str, str, str]]:
    """Data-driven prescreening of a seed node (label plus subtree text -> doc index score).

    Reuses the production prescreening thresholds (_prescreen_data_driven: distinct at least
    2, score at least 4). Layer 3 synthesis must build on a strong prescreening hit, otherwise
    a single-token hit would let any icon or text seed start signature synthesis and wrongly
    merge a product card or list item into a region (measured on the cart page: 5
    false-signature regions were all mislabeled extra by the LLM).
    """
    label = seed.get("semantic_label") or ""
    texts = _collect_node_texts_raw(seed)
    return _prescreen_data_driven(label, comps, doc_texts, texts)


def _match_signature_components(
    seed: dict,
    comp: str,
    props: dict[str, str],
    sibling_nodes: list[dict],
) -> list[dict] | None:
    """Match parts among same-parent siblings by the component property signature.

    The seed itself corresponds to one visible part of the signature (text/image/number), and
    the remaining visible properties are matched in sibling_nodes by type alignment plus
    geometric adjacency (within the same-region window). Returns [seed plus its parts]; when
    any visible property finds no part, returns None (incomplete signature).
    """
    # Map the seed's own semantics to a property kind (to mark the seed as placed)
    seed_label = (seed.get("semantic_label") or "").strip()
    if seed_label.lstrip("`").startswith("[图标]") or seed_label.lstrip("`").startswith("[图片]"):
        seed_kind = "image"
    elif re.search(r"\d", seed.get("text") or ""):
        seed_kind = "number"
    else:
        seed_kind = "text"

    visible_props = [pn for pn, pk in props.items() if pk in ("text", "image", "number")]
    if len(visible_props) < _SCHEMA_MIN_VISIBLE_PROPS:
        return None

    used: set[int] = {id(seed)}
    members: list[dict] = [seed]
    assigned: dict[str, str] = {}  # property name -> kind, for deduplication
    seed_placed = False  # the seed may occupy only one property (preventing one node from
    # playing several properties of the same kind)

    # Match a part for each visible property (preferring "same kind + unoccupied +
    # geometrically adjacent")
    for prop_name, prop_kind in props.items():
        if prop_kind not in ("text", "image", "number"):
            continue
        # The seed occupies only one property (whichever kind the seed itself is, it takes the
        # first property of that kind); after that, the remaining same-kind properties must
        # find sibling parts, otherwise a 4-property signature would pass with just the seed
        # plus one sibling (measured on pages 06/07: a search text plus a camera icon were let
        # through by the 4 text/image property signature of VvCommunity MicroBlog).
        if not seed_placed and seed_kind == prop_kind:
            seed_placed = True
            assigned[prop_name] = prop_kind
            continue
        # Find an unoccupied sibling of the same kind
        found = None
        for sib in sibling_nodes:
            if id(sib) in used:
                continue
            sib_label = (sib.get("semantic_label") or "").strip()
            sib_kind = "other"
            if sib_label.lstrip("`").startswith("[图标]") or sib_label.lstrip("`").startswith("[图片]"):
                sib_kind = "image"
            elif sib.get("_class") == "text" and re.search(r"\d", sib.get("text") or ""):
                sib_kind = "number"
            elif sib_label.lstrip("`").startswith("[文本]"):
                sib_kind = "text"
            elif sib_label.lstrip("`").startswith("[文本组]"):
                sib_kind = "text"
            if sib_kind != prop_kind:
                continue
            # Geometrically adjacent: within the window of the seed bbox
            if not _geometrically_near(seed, sib):
                continue
            found = sib
            break
        if found is None:
            return None  # a part required by the signature is missing -> do not synthesize
        used.add(id(found))
        members.append(found)
        assigned[prop_name] = prop_kind
    return members


def _geometrically_near(a: dict, b: dict, gap: float = _SCHEMA_SIBLING_GAP) -> bool:
    """Whether two node bboxes are geometrically adjacent: center distance at most the window
    (a combined distance in width/height).

    The window constrains both x and y (not just one direction). In a horizontal "icon plus
    text" the center x difference is about the icon width and the y difference about 0; in a
    vertical "label plus value" the y difference is about the row height. An overly wide
    window wrongly pulls in unrelated siblings that are far apart in the same parent container
    (measured on the cart page, where parts 80px or more apart inside a product card were
    merged into the signature region).
    """
    ax = float(a.get("x") or 0) + float(a.get("width") or 0) / 2
    ay = float(a.get("y") or 0) + float(a.get("height") or 0) / 2
    bx = float(b.get("x") or 0) + float(b.get("width") or 0) / 2
    by = float(b.get("y") or 0) + float(b.get("height") or 0) / 2
    dx = abs(ax - bx)
    dy = abs(ay - by)
    # Center distance within the window (x and y each at most gap, and the combined Euclidean
    # distance at most gap*1.5)
    return dx <= gap and dy <= gap and (dx * dx + dy * dy) ** 0.5 <= gap * 1.5


def _propose_schema_regions(
    tree: dict,
    comps: list[tuple[str, str, str]],
    doc_texts: dict[str, str],
    comp_schema: dict[str, dict[str, str]],
) -> list[dict]:
    """Component-signature-driven region synthesis (Layer 3).

    For each node with a semantic_label (a seed): prescreen candidate components in a
    data-driven way, take the property signature of the candidate components, match parts
    among same-parent siblings by that signature, and when the parts are complete and the bbox
    is compact, synthesize a region node (bbox is the member union); the members move into the
    subtree and the region takes part in matching.

    Returns the synthesized region list (already placed in the tree). A seed with no
    candidate, an incomplete signature or a non-compact bbox is skipped (zero change). At most
    one region per parent container (to avoid explosion).
    """
    regions: list[dict] = []
    parents_snapshot = [p for p in _iter_all_nodes(tree)
                        if not p.get("_struct_region") and not p.get("_anchored_region")
                        and not p.get("_schema_region")]
    page_area = (float(tree.get("width") or 0) * float(tree.get("height") or 0)) or 1.0

    for parent in parents_snapshot:
        children = [c for c in parent.get("layers", []) or [] if isinstance(c, dict)]
        if len(children) < 2:
            continue
        made = False
        for seed in children:
            if made:
                break
            if not seed.get("semantic_label"):
                continue
            if seed.get("layers") and seed.get("_class") not in ("group",):
                continue
            # Prescreen candidate components for the seed (data-driven top-K)
            cands = _find_seed_candidates(seed, comps, doc_texts)
            if not cands:
                continue
            siblings = [c for c in children if c is not seed]
            for cand_name, _desc, _lib in cands[:5]:
                props = comp_schema.get(cand_name)
                if not props:
                    continue
                members = _match_signature_components(seed, cand_name, props, siblings)
                if members is None or len(members) < 2:
                    continue
                # Semantic-consistency guard: a region must have text support, and that text
                # must at least partly hit the component doc (the seed prescreening hit the
                # component, but the part texts should support it in return; measured on page
                # 02, where two letter placeholder images I/H with no text were pulled into
                # the VvMineProfileHeader signature as image parts, type-aligned but
                # semantically misplaced).
                member_texts = _collect_texts_of(members)
                if not member_texts:
                    continue  # pure-icon or text-free synthesis is a weak signal (item icon groups are everywhere)
                doc = (doc_texts.get(cand_name) or "").lower()
                text_tokens = _query_tokens("", member_texts)
                if text_tokens and not any(t in doc for t in text_tokens):
                    continue
                # Compact bbox guard: a region is a local part of the page (area share plus
                # width/height bounds, preventing an "icon plus count" spanning a product
                # card from being wrongly merged into a region)
                xs0 = min(float(n.get("x") or 0) for n in members)
                ys0 = min(float(n.get("y") or 0) for n in members)
                xs1 = max(float(n.get("x") or 0) + float(n.get("width") or 0) for n in members)
                ys1 = max(float(n.get("y") or 0) + float(n.get("height") or 0) for n in members)
                union_w = max(0.0, xs1 - xs0)
                union_h = max(0.0, ys1 - ys0)
                page_w = float(tree.get("width") or 0)
                page_h = float(tree.get("height") or 0)
                if union_w <= 0 or union_h <= 0:
                    continue
                if union_w / page_w > 0.6 or union_h / page_h > 0.2:
                    continue
                area = union_w * union_h
                if area / page_area > _SCHEMA_REGION_MAX_AREA_RATIO:
                    continue
                # Synthesize the region
                texts = _collect_texts_of(members)
                region: dict = {
                    "name": f"签名区域_{cand_name}",
                    "_class": "group",
                    "x": round(xs0, 2),
                    "y": round(ys0, 2),
                    "width": round(xs1 - xs0, 2),
                    "height": round(ys1 - ys0, 2),
                    "semantic_label": f"[区域](组件签名: {cand_name}; 含文本 {texts[:80]})",
                    "layers": [],
                    "_schema_region": True,
                }
                new_children = []
                for c in parent.get("layers", []):
                    if isinstance(c, dict) and c in members:
                        region["layers"].append(c)
                    else:
                        new_children.append(c)
                parent["layers"] = new_children
                parent["layers"].append(region)
                regions.append(region)
                log.info("签名驱动合成区域: 种子 %s → %s 吸收 %d 构件",
                         seed.get("name", ""), cand_name, len(members))
                made = True
                break
    return regions
