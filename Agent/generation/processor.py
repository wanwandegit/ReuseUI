"""Public interface of the generation stage: tree abstraction -> PageIR/code tree -> whole-page-first generation

GenerationProcessor is the entry point of State 3; it orchestrates a three-phase pipeline:

Phase 1: tree abstraction (abstraction.py)
    tagged_tree -> abstracted_tree
    annotates every node bottom-up with code_block_type / code_block_name

Phase 2: code tree construction (code_tree.py)
    abstracted_tree -> CodeBlockNode tree
    binds file paths and visual attributes; none nodes are flattened

Phase 3: page/node/hybrid
    page: PageIR plus an optional whole-page image generate the page and component files in one pass
    node: keep the original bottom-up divide-and-conquer generation
    hybrid: whole page first, falling back to node automatically when the output is missing, truncated or invalid

Output:
    - GenerationState(code_tree, generated_code, errors)
    - .ets files written to output_dir/ArkUI_Project/
    - main_pages.json configuration file
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import time
import asyncio
from pathlib import Path
from typing import Optional

from PIL import Image

from Agent.config import settings
from Agent.claude_cli.client import (
    build_abstraction_generator,
    build_generation_generator,
    build_page_generation_generator,
)
from Agent.generation.abstraction import TreeAbstracter
from Agent.generation.code_tree import CodeTreeBuilder, _file_path
from Agent.generation.models import CodeBlockNode, GenerationState, ValidationErrors
from Agent.generation.page_ir import (
    build_page_ir,
    build_whole_page_prompt,
    collect_image_assets,
)
from Agent.generation.prompt_builder import (
    SYSTEM_PROMPT,
    _build_unified_prompt,
    _safe_filename,
)
from Agent.generation.component_usage import track_component_usage
from Agent.matching.models import MatchingState
from Agent.arkts_sanitize import escape_multiline_string_literals
from Agent.page_ir import (
    bind_generation_page_ir,
    build_source_page_ir,
    enrich_page_ir,
    is_page_ir_v2,
    validate_generated_resource_coverage,
)
from RAG_System.src.utils.sdk_discovery import discover_from_deveco_home

log = logging.getLogger(__name__)

_NAMING_SYSTEM = "你是UI组件命名专家。只输出英文PascalCase名称，不解释。"
_NAMING_PROMPT = "将以下中文UI组件名转为英文PascalCase: {name}"


class GenerationProcessor:
    """Public interface of State 3; orchestrates the three-phase tree-abstraction, code-tree and divide-and-conquer generation pipeline"""

    def __init__(self, config=None):
        self.config = config or settings
        # LLM concurrency cap: limit simultaneous LLM calls during Phase 3 parallel generation to avoid endpoint rate limiting
        self._gen_sem = asyncio.Semaphore(self.config.gen_max_concurrent)

    async def run(
        self,
        matching_state: MatchingState,
        output_dir: Optional[str] = None,
        design_image_path: str = "",
    ) -> GenerationState:
        """
        Three-phase generation:
          Phase 1: tree abstraction, tagged_tree -> abstracted_tree
          Phase 2: code tree construction, abstracted_tree -> CodeBlockNode tree
          Phase 3: whole-page-first generation; falls back to the original divide-and-conquer generation when hybrid fails
        """
        out_dir = output_dir or self.config.output_dir
        out_path = Path(out_dir)
        out_path.mkdir(exist_ok=True, parents=True)

        errors = ValidationErrors()

        # PageIR v2 normally arrives from perception via matching. In unit tests, older
        # callers, or when legacy from_tagged data is missing, build it locally before
        # abstraction and write stable node_ids so CodeBlockNode can still bind the original
        # facts; this compatibility path also calls no LLM.
        source_page_ir = matching_state.page_ir
        if not is_page_ir_v2(source_page_ir):
            source_page_ir = build_source_page_ir(
                matching_state.tagged_tree,
                provenance_stage="generation_compat",
            )
            source_page_ir = enrich_page_ir(source_page_ir, matching_state.tagged_tree)

        # LLM calls go through the Claude CLI (local model deepseek-v4-flash)
        # Tree abstraction: max_turns=1 (pure text classification, no tools)
        # Phase 3 generation: higher max_turns plus access to the knowledge-graph query
        # skill for looking up ArkUI component APIs
        abstracter_gen = build_abstraction_generator()
        generation_gen = build_generation_generator()

        # debug mode: initialize the LLM call log
        debug_llm_calls: list = []
        is_debug = self.config.debug_mode

        # Phase 1: tree abstraction
        try:
            abstracter = TreeAbstracter(abstracter_gen, max_concurrent=self.config.mllm_max_concurrent)
            abstracted_tree = await abstracter.run(matching_state.tagged_tree)
            log.info("Phase 1 树抽象完成")
        except Exception as e:
            errors.other_errors.append(f"树抽象失败: {e}")
            return GenerationState(errors=errors)

        _save_json(out_path / "abstracted_tree.json", abstracted_tree)

        # Phase 2: code tree construction
        try:
            builder = CodeTreeBuilder()
            code_tree = builder.build(abstracted_tree)
            log.info("Phase 2 代码树构建完成，摘要: %s", _tree_summary(code_tree))
        except Exception as e:
            errors.other_errors.append(f"代码树构建失败: {e}")
            return GenerationState(errors=errors)

        # Phase 2.5: name normalization (non-ASCII names -> LLM transcription to PascalCase)
        await self._normalize_names(code_tree, generation_gen)

        # Phase 2.6: PageIR is only bound and written to disk for auditing; it neither
        # overrides CodeTreeBuilder's existing block-layout inference nor rewrites the final
        # page code.
        _save_json(out_path / "code_tree.json", code_tree.to_prompt_dict())
        page_ir = bind_generation_page_ir(source_page_ir, code_tree)
        _save_json(out_path / "page_ir.json", page_ir)

        # Phase 2.7: knowledge-graph API context injection.
        # The matching stage already identified each node's kg_component (the exact component
        # name) and kg_lib; here the exact component name plus --lib query the knowledge graph,
        # injecting a prompt with the genuinely useful component signatures it hits.
        # (An earlier version queried by semantic_label and got generic-attribute noise; only
        # nodes with kg_component are queried now.)
        self._matched_kg_lib = getattr(matching_state, "kg_lib", "") or ""
        if self._matched_kg_lib:
            log.info("matching 识别自定义组件库: %s", self._matched_kg_lib)
            # write the env var so the fixer's pre-retrieval passes --lib (generation -> compilation cross-stage handoff)
            os.environ["AGENT_KG_LIB"] = self._matched_kg_lib
        # Phase 3: whole page first or node divide-and-conquer. The whole-page path
        # pre-injects component APIs and does not rely on tools; the node path keeps the
        # original kg_query tool behaviour as the automatic hybrid fallback.
        requested_mode = str(getattr(self.config, "generation_mode", "node") or "node").lower()
        if requested_mode not in {"page", "node", "hybrid"}:
            log.warning("未知 generation_mode=%r，回退 node", requested_mode)
            requested_mode = "node"
        total_nodes = _count_generation_nodes(code_tree)
        used_mode = ""
        page_max_units = int(getattr(self.config, "generation_page_max_units", 12) or 12)
        page_allowed = requested_mode == "page" or len(code_tree.children) <= page_max_units

        if requested_mode in {"page", "hybrid"} and page_allowed:
            try:
                log.info("Phase 3 整页生成开始：%d 个直接区块，模式=%s",
                         len(code_tree.children), requested_mode)
                await self._generate_whole_page(
                    code_tree, page_ir, generation_gen,
                    design_image_path=design_image_path or matching_state.design_image_path,
                    debug_llm_calls=debug_llm_calls if is_debug else None,
                )
                used_mode = "page"
                log.info("Phase 3 整页生成完成：页面 %d 字符，组件文件 %d 个",
                         len(code_tree.generated_code), len(code_tree.component_files))
            except Exception as exc:
                if requested_mode == "page":
                    log.error("[gen] 整页生成失败: %s", exc)
                    errors.other_errors.append(f"整页代码生成失败: {exc}")
                else:
                    log.warning("[gen] 整页生成未通过完整性门，自动回退节点分治: %s", exc)
                    if is_debug:
                        debug_llm_calls.append({
                            "mode": "page_fallback", "error": str(exc),
                            "node_name": code_tree.name,
                        })
        elif requested_mode == "hybrid":
            log.info("整页区块数 %d > 上限 %d，hybrid 直接走节点分治",
                     len(code_tree.children), page_max_units)

        if not used_mode and requested_mode != "page":
            # clear any half-finished output a failed whole-page response may have left, then run node generation
            code_tree.generated_code = ""
            code_tree.component_files = {}
            progress = [0]
            log.info("Phase 3 节点分治开始，共 %d 个节点（自底向上并行）", total_nodes)
            try:
                await self._generate_bottom_up(
                    code_tree, generation_gen,
                    progress=progress, total=total_nodes,
                    debug_llm_calls=debug_llm_calls if is_debug else None,
                    errors=errors.other_errors,
                )
                _auto_assemble_page(code_tree)
                used_mode = "node"
                log.info("Phase 3 节点分治完成")
            except Exception as e:
                log.error("[gen] Phase 3 节点分治中断: %s（尝试兜底组装）", e)
                errors.other_errors.append(f"代码生成失败: {e}")
                try:
                    _auto_assemble_page(code_tree)
                except Exception as ae:
                    log.error("[gen] page 兜底组装也失败: %s", ae)

        if code_tree.generated_code:
            all_generated_files: dict[str, str] = {}
            _collect_component_files(code_tree, all_generated_files)
            resource_errors = validate_generated_resource_coverage(
                page_ir,
                "\n".join([code_tree.generated_code, *all_generated_files.values()]),
            )
            for resource_error in resource_errors:
                if resource_error not in errors.property_errors:
                    errors.property_errors.append(resource_error)
            comp_report = track_component_usage(code_tree)
            try:
                from Agent.claude_cli import report as _report
                _report.record_components(comp_report.to_dict())
            except Exception:
                pass

        # write files
        self._write_files(
            code_tree,
            out_path,
            media_source_dirs=matching_state.design_media_dirs,
        )

        # debug mode: save the LLM call log
        if is_debug and debug_llm_calls:
            debug_dir = out_path / "debug" / "generation"
            debug_dir.mkdir(exist_ok=True, parents=True)
            llm_calls_path = debug_dir / "llm_calls.jsonl"
            with open(llm_calls_path, "w", encoding="utf-8") as f:
                for record in debug_llm_calls:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.debug("LLM 调用记录已保存: %s (%d 条)", llm_calls_path, len(debug_llm_calls))

        return GenerationState(
            code_tree=code_tree,
            generated_code=code_tree.generated_code,
            errors=errors,
            generation_mode_used=used_mode,
        )

    # --------------------------------------------------

    async def _generate_whole_page(
        self,
        root: CodeBlockNode,
        page_ir: dict,
        text_generator,
        *,
        design_image_path: str = "",
        debug_llm_calls: list | None = None,
    ) -> None:
        """Generate the page and all direct component files in one pass; any incomplete output raises so hybrid can fall back."""
        image_path = Path(design_image_path) if design_image_path else None
        use_image = bool(
            getattr(self.config, "generation_page_use_image", True)
            and image_path and image_path.is_file()
        )
        prompt = build_whole_page_prompt(root, page_ir, has_image=use_image)
        started = time.monotonic()
        if use_image:
            page_generator = build_page_generation_generator()
            # The provider's multimodal protocol always declares image/png; normalize the
            # input here so a user-supplied JPG/WebP does not mismatch MIME and bytes and get
            # rejected by the endpoint.
            with Image.open(image_path) as image:
                image_buffer = io.BytesIO()
                image.convert("RGB").save(image_buffer, format="PNG")
                image_bytes = image_buffer.getvalue()
            raw = await asyncio.to_thread(
                page_generator.generate_with_image, prompt, image_bytes,
            )
        else:
            raw = await text_generator.generate(
                SYSTEM_PROMPT, prompt, node_name=f"{root.name}:whole-page",
            )

        main_code = _extract_code(raw)
        component_files = _extract_component_files(raw)
        _validate_whole_page_output(root, main_code, component_files)
        resource_errors = validate_generated_resource_coverage(
            page_ir, "\n".join([main_code, *component_files.values()]))
        if resource_errors:
            raise ValueError("; ".join(resource_errors))
        root.generated_code = main_code
        root.component_files = component_files

        if debug_llm_calls is not None:
            debug_llm_calls.append({
                "mode": "page",
                "node_name": root.name,
                "type": root.code_block_type,
                "used_image": use_image,
                "image_path": str(image_path) if use_image else "",
                "prompt_length": len(prompt),
                "raw_response_length": len(raw),
                "extracted_code_length": len(main_code),
                "component_files": sorted(component_files),
                "elapsed_seconds": round(time.monotonic() - started, 2),
                "raw_response": raw,
                "prompt": prompt,
            })

    def _try_kg_direct_out(self, node: CodeBlockNode) -> str | None:
        """High-confidence direct output for a reused component: return rule-synthesized wrapper code, or None (fall through to the LLM) when unreliable.

        Optional and gated by AGENT_KG_SLOT_DIRECT_OUT=1 (default off, meaning unified LLM
        semantic generation); when enabled and the slot mapping is high-confidence, the
        rule-synthesized wrapper skips the LLM.

        - Only attempted for reused components (non-empty kg_component) that already have a
          slot_assignment;
        - Direct-output criteria (direct_out_ready): a non-empty slot mapping, average
          confidence >= 0.7, all required slots filled, and coverage >= 1/3 of visible slots.
          Low confidence is blocked by `_slot_assignment->direct_out_ready`; it is better to
          let the LLM read the image and fill in details than to emit a possibly wrong structure.
        """
        if os.environ.get("AGENT_KG_SLOT_DIRECT_OUT", "0") != "1":
            return None
        if not node.kg_component:
            return None
        try:
            from Agent.generation.kg_direct_out import (
                build_kg_direct_out,
                get_component_slots,
            )
            lib = (node.kg_lib or "").split(":")[-1]
            slots = get_component_slots(lib, node.kg_component)
            if slots is None or not slots.visible_props:
                return None
            # Prefer the ResolvedComponent contract (component + slot_assignment); fall back
            # to the legacy slot_assignment field for older tagged_tree data.
            assignment = None
            rc = getattr(node, "resolved_component", None)
            if isinstance(rc, dict) and rc.get("slot_assignment"):
                assignment = rc.get("slot_assignment")
            elif rc is not None and hasattr(rc, "slot_assignment") and rc.slot_assignment:
                assignment = rc.slot_assignment
            elif node.slot_assignment:
                assignment = node.slot_assignment
            if not assignment:
                return None
            # dict form (what matching writes into the tagged_tree to_dict output)
            if isinstance(assignment, dict):
                assigned: dict = assignment.get("slots") or {}
                if not assigned:
                    return None
                conf = assignment.get("slot_confidence") or {}
                avg = (sum(float(c) for c in conf.values()) / len(conf)) if conf else 0.0
                if avg < 0.7:
                    return None
                visible = slots.visible_props
                required = [p.name for p in visible if p.required]
                if any(r not in assigned for r in required):
                    return None
                if len(assigned) / len(visible) < 1 / 3:
                    return None
            elif not assignment.direct_out_ready(slots):
                return None
            return build_kg_direct_out(
                node.kg_lib or f"custom:{lib}",
                node.kg_component,
                node,
                slots,
                assignment,
                wrapper_name=node.name,
            )
        except Exception as e:
            # direct output is an optimization path: any exception degrades to the LLM and never breaks generation
            log.warning("[gen] kg 直出失败降级 LLM: %s (%s)", node.kg_component, e)
            return None

    async def _normalize_names(self, root: CodeBlockNode, generator: Generator) -> None:
        """Walk page nodes; when a name has no ASCII letter, transcribe it via the LLM and update only file_path.

        The name keeps its original value (shown in prompts); the file name in file_path uses the transcribed PascalCase.
        """
        to_rename: list[CodeBlockNode] = []

        def _collect(node: CodeBlockNode) -> None:
            if node.code_block_type == "page":
                if not any(c.isascii() and c.isalpha() for c in node.name):
                    to_rename.append(node)
            for child in node.children:
                _collect(child)

        _collect(root)

        if not to_rename:
            return

        log.info("命名规范化: %d 个 page 需要文件名转写", len(to_rename))
        for node in to_rename:
            prompt = _NAMING_PROMPT.format(name=node.name)
            try:
                raw = await generator.generate(_NAMING_SYSTEM, prompt)
                new_name = raw.strip().replace(" ", "").replace("-", "").replace("_", "")
                if new_name and any(c.isascii() and c.isalpha() for c in new_name) and new_name.isascii():
                    log.info("文件名转写: %s -> %s", node.name, new_name)
                    node.file_path = _file_path(new_name, node.code_block_type)
                else:
                    log.warning("文件名转写结果不合法: %s -> %s, 跳过", node.name, raw.strip()[:50])
            except Exception as e:
                log.warning("文件名转写失败: %s, 原因: %s", node.name, e)

    async def _generate_bottom_up(
        self, node: CodeBlockNode, generator: Generator,
        progress: list = None, total: int = 0,
        debug_llm_calls: Optional[list] = None,
        errors: Optional[list] = None,
    ) -> None:
        """Bottom-up divide-and-conquer generation: recursively generate all children first, then the current node.

        Child code is produced inside the recursive calls and written to child.generated_code;
        when the current node is generated, _inject_child_code injects the child code automatically.
        progress: a mutable counter in list[0], shared across recursive calls
        total: the total number of nodes to generate
        errors: collects single-node failures (usually errors.other_errors); a failed node is
                skipped without interrupting the whole tree, and page-level fallback still runs.
        """

        # 1. Generate children in parallel (gather is a barrier: the current node is generated
        #    only after all children finish, preserving bottom-up order). LLM calls are
        #    throttled by _gen_sem, so they run in parallel but never exceed the cap. Single-node
        #    failures are absorbed inside the node-level try/except and do not propagate to gather.
        if node.children:
            await asyncio.gather(
                *(self._generate_bottom_up(child, generator,
                   progress=progress, total=total,
                   debug_llm_calls=debug_llm_calls,
                   errors=errors)
                  for child in node.children)
            )

        # 2. Generate the current node (child code is already injected into
        #    visual_props.sub_nodes via _inject_child_code). The whole block sits in a
        #    node-level try/except: an exception in prompt build, LLM call or code extraction
        #    degrades to "this node failed" instead of breaking asyncio.gather and interrupting
        #    the whole subtree (which would otherwise skip the page and intermediate nodes and
        #    silently produce empty code for compilation).
        _t0 = time.monotonic()
        # Direct output (optional): with AGENT_KG_SLOT_DIRECT_OUT=1, a reused component with a
        # high-confidence slot_assignment gets rule-synthesized instantiation code and skips the
        # LLM; off by default (unified LLM semantic generation). If direct output fails or is
        # disabled, generation continues through the LLM. Direct-output code in
        # node.component_files is written to disk by _collect_component_files and consumed by
        # the parent's import mechanism, in the same shape as an LLM-produced component_file.
        direct_out_code = self._try_kg_direct_out(node)
        if direct_out_code is not None:
            node.generated_code = direct_out_code
            node.component_files = {
                f"{_safe_filename(node.name or node.kg_component)}.ets": direct_out_code,
            }
            _elapsed = time.monotonic() - _t0
            if debug_llm_calls is not None:
                debug_llm_calls.append({
                    "node_name": node.name, "type": node.code_block_type,
                    "kg_direct_out": True, "component": node.kg_component,
                    "prompt_length": 0, "raw_response_length": len(direct_out_code),
                    "extracted_code_length": len(direct_out_code),
                })
        else:
            try:
                prompt = _build_unified_prompt(node)
                log.debug("prompt 长度: %d (%s)", len(prompt), node.name)
                async with self._gen_sem:
                    # The system prompt is the code-gen.md body. For a reused component, the
                    # library component API doc is pre-retrieved by _build_unified_prompt and
                    # injected into the component-API section (import paths, declaration form,
                    # properties, examples) for the model to use directly; only when no doc is
                    # hit does it fall back to querying via the kg_query tool.
                    # node_name is passed to the usage log to track token cost per node.
                    raw = await generator.generate(SYSTEM_PROMPT, prompt, node_name=node.name)
                node.generated_code = _extract_code(raw)
                node.interface_desc = _extract_interface_desc(raw)
                node.component_files = _extract_component_files(raw)
                _elapsed = time.monotonic() - _t0
            except Exception as e:
                _elapsed = time.monotonic() - _t0
                log.error("[gen] 节点 %s [%s] 生成失败（%.1fs），跳过该节点: %s",
                          node.name, node.code_block_type, _elapsed, e)
                if errors is not None:
                    errors.append(f"节点 {node.name} [{node.code_block_type}] 生成失败: {e}")
                if debug_llm_calls is not None:
                    debug_llm_calls.append({
                        "node_name": node.name, "type": node.code_block_type,
                        "prompt_length": len(prompt) if 'prompt' in locals() else 0,
                        "raw_response_length": 0,
                        "extracted_code_length": 0, "has_interface_desc": False,
                        "error": str(e), "prompt": prompt if 'prompt' in locals() else "",
                    })
                # A single-node failure does not interrupt the whole tree: other nodes keep
                # generating, and if the page fails the outer _auto_assemble_page performs
                # fallback assembly.
                return
            if debug_llm_calls is not None:
                debug_llm_calls.append({
                    "node_name": node.name, "type": node.code_block_type,
                    "prompt_length": len(prompt), "raw_response_length": len(raw),
                    "extracted_code_length": len(node.generated_code),
                    "has_interface_desc": bool(node.interface_desc),
                    "raw_response": raw,
                    "prompt": prompt,
                })

        # Progress display: completion count + percentage + per-node elapsed time (via the
        # logger, written to agent.log). The count increments after generation finishes,
        # reflecting actual output progress rather than the number of concurrent starts.
        if progress is not None and total > 0:
            progress[0] += 1
            pct = progress[0] * 100 // total
            log.info("[gen] 进度 %d/%d (%d%%) | %s [%s] %.1fs, %d 字符",
                     progress[0], total, pct, node.name, node.code_block_type,
                     _elapsed, len(node.generated_code))
        else:
            log.info("[gen] 完成 %s [%s] %.1fs, %d 字符",
                     node.name, node.code_block_type, _elapsed, len(node.generated_code))

    def _write_files(
        self,
        root: CodeBlockNode,
        out_path: Path,
        *,
        media_source_dirs: list[str] | None = None,
    ) -> None:
        """Write files: only the root page file is written; child component code is already inlined in its parent.

        Copies the DevEco Studio project template, writes the main page's generated_code, and
        updates the main_pages.json route configuration.
        """
        arkui_root = out_path / "ArkUI_Project"

        # 1. Copy the DevEco Studio project template
        _template_dir = _get_template_dir()
        if _template_dir is None:
            log.warning("未找到 DevEco Studio 项目模板目录，输出将缺少工程文件")
        else:
            copied = _copy_project_template(_template_dir, arkui_root)
            if copied:
                log.info("DevEco Studio 项目模板已复制: %s -> %s", _template_dir, arkui_root)

        # 1.1 Patch project config dynamically (SDK path, version)
        _patch_project_config(arkui_root)

        # 1.5 Clear old generated code to avoid leftovers
        for old_dir in [
            arkui_root / "entry" / "src" / "main" / "ets" / "pages",
            arkui_root / "entry" / "src" / "main" / "ets" / "components",
        ]:
            if old_dir.exists():
                for old_file in old_dir.iterdir():
                    if old_file.is_file() and old_file.suffix == ".ets":
                        old_file.unlink()

        # 2. Write the main page code plus collected component files
        if root.generated_code and root.file_path:
            # collect the standalone component files the LLM decided to extract, from the whole tree
            all_component_files: dict[str, str] = {}
            _collect_component_files(root, all_component_files)
            # deterministic rename: when a struct/file stem collides with an ArkUI reserved name, rename to XxxView
            all_component_files, rename_map = _deconflict_reserved_stems(all_component_files)
            comp_dir = arkui_root / "entry" / "src" / "main" / "ets" / "components"
            comp_dir.mkdir(exist_ok=True, parents=True)
            for filename, code in all_component_files.items():
                cpath = comp_dir / filename
                # Deterministic safety net: ensure the component struct is exported, otherwise
                # the page import reports "File ... is not a module" (does not rely on the LLM
                # remembering to do it).
                fixed_code = _ensure_export(code)
                if fixed_code != code:
                    log.info("组件 %s 补充 export 关键字", filename)
                fixed_code = _align_struct_name(fixed_code, filename)
                # apply the same reserved-name renames (inter-component import references must match too)
                fixed_code = _apply_component_renames(fixed_code, rename_map)
                # rewrite library import paths (@ohos.movieapp.X -> ../movieapp/X)
                fixed_code = _rewrite_library_imports(fixed_code)
                fixed_code = escape_multiline_string_literals(fixed_code)
                cpath.write_text(fixed_code, encoding="utf-8")
                log.info("写入: %s", cpath)

            # write components first, then the page (page import paths are corrected to ../components/ to match actual component location)
            fpath = arkui_root / root.file_path
            fpath.parent.mkdir(exist_ok=True, parents=True)
            page_code = _apply_component_renames(root.generated_code, rename_map)
            page_code = _fix_component_imports(page_code, all_component_files)
            page_code = _map_same_name_instances(page_code, all_component_files)
            page_code = _rewrite_library_imports(page_code)
            page_code = escape_multiline_string_literals(page_code)
            fpath.write_text(page_code, encoding="utf-8")
            log.info("写入: %s", fpath)
        else:
            # The page root code is empty: Phase 3 was interrupted and fallback assembly also
            # failed. This must be reported loudly: main_pages.json registers MainPage but the
            # .ets file does not exist, so compilation reports "Page does not exist" and the
            # fixer cannot create the page from nothing.
            log.error("[gen] page 根节点 generated_code 为空（file_path=%s）！"
                      "不会写出页面 .ets，编译将失败。"
                      "原因：Phase 3 分治生成中断或 page 节点生成失败，"
                      "检查上方日志的 [gen] 节点失败记录与 'Phase 3 分治生成中断'。",
                      getattr(root, 'file_path', None))

        # 2.5 Copy custom component library sources (so imports of real components injected by retrieval resolve)
        _copy_library_sources(arkui_root)

        # 3. Copy sketch image assets
        # Asset sources: out_path/perception_json/media is preferred (full mode); from_tagged
        # mode skips perception, so image_refs are collected from the code tree and matched to
        # same-named assets.
        _project_media = arkui_root / "entry" / "src" / "main" / "resources" / "base" / "media"
        _project_media.mkdir(exist_ok=True, parents=True)
        import shutil

        # Candidate source directories: this output directory, other output*/perception_json/media
        # under the project root, and output*/agent_out* at each level up the out_path parent
        # chain (in from_tagged mode the design images usually sit in the same directory as the
        # tagged_json/output, for example <test_root>/output).
        _perception_media = out_path / "perception_json" / "resources" / "base" / "media"
        candidate_dirs: list[Path] = []
        seen: set[Path] = set()

        def _add_media_dir(value: str | Path) -> None:
            path = Path(value)
            try:
                key = path.resolve()
            except OSError:
                key = path
            if key not in seen and path.is_dir():
                candidate_dirs.append(path)
                seen.add(key)

        # explicitly passed source directories take priority, especially when from_tagged separates old and new output directories
        for explicit_dir in media_source_dirs or []:
            _add_media_dir(explicit_dir)
        _add_media_dir(_perception_media)
        _roots = [Path(__file__).resolve().parent.parent.parent]  # ReuseUI/
        # out_path and each parent level (including itself); design images and output usually share one test directory
        for ancestor in [out_path, *out_path.parents]:
            _roots.append(ancestor)
        # Note: the loop variable is named search_root to avoid shadowing the outer parameter
        # root (a CodeBlockNode), or the later root.code_block_type at the end of _write_files
        # would receive a Path and crash.
        for search_root in _roots:
            if not search_root.is_dir():
                continue
            try:
                entries = list(search_root.iterdir())
            except OSError:
                continue
            for d in entries:
                if d.is_dir():
                    # Handle the two-level output_runs/<run>/perception_json layout; explicit
                    # paths still take priority and this scan is only a fallback for older callers.
                    _add_media_dir(d / "perception_json" / "resources" / "base" / "media")

        # collect referenced asset names from the code tree
        img_names: set[str] = set()

        def _collect_imgs(node: CodeBlockNode) -> None:
            _collect_refs_from_props(node.visual_props, img_names)
            for child in node.children:
                _collect_imgs(child)

        def _collect_refs_from_props(props, out: set[str]) -> None:
            if isinstance(props, dict):
                for k, v in props.items():
                    if k == "fills" and isinstance(v, list):
                        for f in v:
                            if isinstance(f, dict) and f.get("image_ref"):
                                out.add(Path(f["image_ref"]).name)
                    elif isinstance(v, (dict, list)):
                        _collect_refs_from_props(v, out)
            elif isinstance(props, list):
                for x in props:
                    _collect_refs_from_props(x, out)

        _collect_imgs(root)

        # Direct-output increment: inside component code produced by high-confidence direct
        # output (component_files), images are hardcoded as `$r('app.media.9eb77...')` rather
        # than appearing in visual_props.fills, so asset names must be recovered from the
        # direct-output text; otherwise the project media directory lacks the file and
        # compilation reports "Unknown resource".
        for child in _iter_component_nodes(root):
            for code in (child.component_files or {}).values():
                img_names.update(
                    m for m in re.findall(r"\$r\('app\.media\.([^']+)'\)", code)
                )

        # also scan image_ref in the tagged_tree/code_tree JSON as a fallback
        for json_file in ("code_tree.json", "abstracted_tree.json", "tagged_tree.json"):
            jp = out_path / json_file
            if jp.is_file():
                try:
                    txt = jp.read_text(encoding="utf-8")
                    img_names.update(
                        Path(m).name for m in re.findall(r'"image_ref":\s*"([^"]+)"', txt)
                    )
                    # slot_assignment.resource is a $r('app.media.X') string
                    img_names.update(
                        m for m in re.findall(r"\$r\('app\.media\.([^']+)'\)", txt)
                    )
                except OSError:
                    pass

        copied = 0
        for name in sorted(img_names):
            for src_dir in candidate_dirs:
                src = src_dir / name
                if src.is_file():
                    dst = _project_media / name
                    if not dst.exists():
                        shutil.copy2(src, dst)
                    copied += 1
                    break
        if copied:
            log.info("图片资源已复制 %d 个，源目录 %d 个 -> %s",
                     copied, len(candidate_dirs), _project_media)
        elif img_names:
            log.warning("代码树引用 %d 个设计图片，但候选媒体目录中均未找到: %s",
                        len(img_names), sorted(img_names))

        # 4. Update main_pages.json and fix the EntryAbility entry page
        if root.code_block_type == "page":
            pages_dir = arkui_root / "entry/src/main/resources/base/profile"
            pages_dir.mkdir(exist_ok=True, parents=True)
            pages_file = pages_dir / "main_pages.json"
            page_src = root.file_path.replace("entry/src/main/ets/", "").replace(".ets", "")
            _save_json(pages_file, {"src": [page_src]})

            # The template loads 'pages/Index' by default and must point at the actually generated page, or DevEco renders blank
            _patch_entry_ability(arkui_root, page_src)


def _get_template_dir() -> Path | None:
    """Find the DevEco Studio project template directory"""
    candidate = Path(__file__).resolve().parent.parent.parent / "ArkUI_Project"
    if candidate.exists():
        return candidate
    return None


def _patch_project_config(arkui_root: Path) -> None:
    """After copying the template, patch config files using SDK info derived from DEVECO_HOME.

    Changes:
      - local.properties: write sdk.dir / hwsdk.dir
      - build-profile.json5: update targetSdkVersion / compileSdkVersion / compatibleSdkVersion
    """
    deveco_home = os.getenv("DEVECO_HOME")
    if not deveco_home:
        log.debug("DEVECO_HOME 未配置，跳过项目配置动态修改")
        return

    try:
        info = discover_from_deveco_home(deveco_home)
    except ValueError as e:
        log.warning("DevEco SDK 推导失败，跳过配置修改: %s", e)
        return

    sdk_path_str = str(info.oh_sdk_path).replace("\\", "/")

    # 1. Write local.properties
    props_file = arkui_root / "local.properties"
    props_file.write_text(
        f"sdk.dir={sdk_path_str}\nhwsdk.dir={sdk_path_str}\n",
        encoding="utf-8",
    )
    log.info("已写入 local.properties: sdk.dir=%s", sdk_path_str)

    # 2. Update the SDK version in build-profile.json5
    if info.oh_sdk_version:
        _patch_sdk_version(arkui_root / "build-profile.json5", info.oh_sdk_version)
        _patch_sdk_version(arkui_root / "entry" / "build-profile.json5", info.oh_sdk_version)


def _patch_sdk_version(json5_path: Path, version: str) -> None:
    """Replace the SDK version fields in a JSON5 file."""
    if not json5_path.is_file():
        return

    content = json5_path.read_text(encoding="utf-8")
    for field in ("targetSdkVersion", "compileSdkVersion", "compatibleSdkVersion"):
        content = re.sub(
            rf'"{field}"\s*:\s*"\d+"',
            f'"{field}": "{version}"',
            content,
        )
    json5_path.write_text(content, encoding="utf-8")
    log.info("已更新 %s 中的 SDK 版本为 API %s", json5_path.name, version)


def _patch_entry_ability(arkui_root: Path, page_src: str) -> None:
    """Point EntryAbility.ets loadContent at the actually generated page.

    The template EntryAbility loads 'pages/Index' by default, while the generated page file
    name is decided by the code tree (for example pages/Page); when the two disagree, DevEco
    opens the project and renders blank.
    """
    ability = arkui_root / "entry" / "src" / "main" / "ets" / "entryability" / "EntryAbility.ets"
    if not ability.is_file():
        log.warning("EntryAbility.ets 未找到，跳过入口页面修正")
        return

    content = ability.read_text(encoding="utf-8")
    # handle single or double quotes: loadContent('pages/Index' or loadContent("pages/Index")
    new_content, n = re.subn(
        r"loadContent\(\s*(['\"])[^'\"]*\1\s*,",
        f"loadContent('{page_src}',",
        content,
    )
    if n:
        ability.write_text(new_content, encoding="utf-8")
        log.info("EntryAbility 入口已修正: loadContent('%s')", page_src)
    else:
        log.warning("EntryAbility.ets 中未找到 loadContent 调用，跳过入口修正")


def _copy_project_template(template_dir: Path, dest_dir: Path) -> bool:
    """Copy the DevEco Studio project template into the output directory.

    entry/src/main/ets/pages/ and components/ are skipped (they get overwritten by generated code).
    Returns: True when a copy was performed.
    """
    import shutil

    if dest_dir.exists():
        key_files = ["build-profile.json5", "AppScope/app.json5", "entry/src/main/module.json5"]
        missing = [f for f in key_files if not (dest_dir / f).exists()]
        if missing:
            log.warning("输出目录已存在但缺少关键工程文件 %s，将重新复制模板", missing)
        else:
            log.info("输出目录 %s 已存在完整工程结构，跳过模板复制", dest_dir)
            return False

    skip_dirs = {"__pycache__", "node_modules", "oh_modules", ".git", ".idea", ".hvigor", "build"}
    skip_copy_ets_dirs = {"pages", "components"}

    def _ignore_func(directory: str, files: list[str]) -> list[str]:
        ignored = []
        dir_name = Path(directory).name
        if dir_name in skip_dirs:
            ignored.extend(files)
            return ignored
        ets_root = (template_dir / "entry/src/main/ets").resolve()
        try:
            Path(directory).resolve().relative_to(ets_root)
            if dir_name in skip_copy_ets_dirs:
                ignored.extend(files)
        except ValueError:
            pass
        return ignored

    shutil.copytree(str(template_dir), str(dest_dir), ignore=_ignore_func, dirs_exist_ok=True)
    return True


def _write_node(node: CodeBlockNode, arkui_root: Path) -> None:
    """Recursively write page/component nodes"""
    if node.generated_code and node.file_path:
        fpath = arkui_root / node.file_path
        fpath.parent.mkdir(exist_ok=True, parents=True)
        fpath.write_text(node.generated_code, encoding="utf-8")
        log.info("写入: %s", fpath)

    for child in node.children:
        _write_node(child, arkui_root)


def _fix_component_imports(page_code: str, component_files: dict[str, str]) -> str:
    """Fix import paths and struct names for extracted component files referenced in page code.

    Pages live under entry/.../ets/pages/ and components under entry/.../ets/components/, so a
    page should import a component as ../components/Name. The LLM may emit ./Name or ../Name or
    other prefixes; here they are normalized to the actual component file names.

    Struct name alignment: _align_struct_name guarantees that the export struct name inside a
    component file equals the file stem. So `{ XxxName }` in a page import should also be the
    stem, and is corrected to it when it differs, avoiding a 'no exported member' compile error.
    SDK modules (such as @kit.ArkUI) are unaffected.

    Auto-adding imports: the model may emit only the component call (`StatusBar()`) and omit the
    import statement; this scans PascalCase component names called in the page code, and for any
    that hit component_files and are not imported by the page, adds
    `import { Name } from '../components/Name'`.
    """
    known = {Path(fn).stem for fn in component_files}
    if not known:
        return page_code

    # fix the path and names in import { Name1, Name2 } from 'path'
    def _repl_import(m):
        names_part = m.group(1)  # { A, B }
        mod = m.group(2)
        base = mod.split("/")[-1]
        stem = base[:-4] if base.endswith(".ets") else base
        if stem in known:
            # normalize the import name to the stem (the struct name was aligned to the stem)
            return f"import {{ {stem} }} from '../components/{stem}'"
        return m.group(0)

    page_code = re.sub(
        r"import\s*\{([^}]+)\}\s*from\s*['\"]([^'\"]+)['\"]",
        _repl_import, page_code,
    )

    # ── Auto-add missing imports ──────────────────────────────
    # already imported component names (collected from existing import statements)
    imported = set()
    for m in re.finditer(r"import\s*\{([^}]+)\}\s*from", page_code):
        for name in m.group(1).split(","):
            name = name.strip()
            if name:
                imported.add(name)
    # explicitly declared struct names (defined in this file; should not be imported)
    declared = {m.group(1) for m in re.finditer(r"\b(?:export\s+)?struct\s+(\w+)", page_code)}

    # scan PascalCase component names called in the code (Name( or Name ()
    used = {m.group(1) for m in re.finditer(r"\b([A-Z][A-Za-z0-9_]*)\s*\(", page_code)}

    # for components that hit component_files but are not imported, add an import statement
    missing = sorted(
        name for name in (used - imported - declared)
        if name in known
    )
    if missing:
        new_imports = "\n".join(
            f"import {{ {name} }} from '../components/{name}'" for name in missing
        )
        # insert at the top of the file (after the leading import lines)
        lines = page_code.split("\n")
        insert_idx = 0
        while insert_idx < len(lines) and lines[insert_idx].strip().startswith("import "):
            insert_idx += 1
        lines[insert_idx:insert_idx] = [new_imports]
        page_code = "\n".join(lines)
        log.info("页面自动补充 import: %s", ", ".join(missing))

    return page_code


def _map_same_name_instances(page_code: str, component_files: dict[str, str]) -> str:
    """Multi-instance mapping for same-named page components: replace repeated no-arg calls of the same name with numbered components.

    Background: several sibling nodes in the design that share a structure but differ in content
    (for example three movie cards) all get the same component_file name from the LLM
    (MovieCard.ets), and the collection layer _collect_component_files has already numbered them
    MovieCard.ets / MovieCard2.ets / MovieCard3.ets. But the page code is generated by the LLM
    from a unified import hint, so it only writes three no-arg `MovieCard()` calls (all rendering
    the first card). This function replaces the Nth same-named component call in the page with the
    Nth numbered component and adds the import, so each card renders its own data.

    It takes effect only when numbered components exist (Name2.ets/Name3.ets...) and the page has
    multiple same-named calls.
    """
    # find every base component name that has numbered variants -> [base file, numbered files...]
    stems = sorted({Path(fn).stem for fn in component_files})
    groups: dict[str, list[str]] = {}
    for stem in stems:
        base = re.sub(r"\d+$", "", stem)
        groups.setdefault(base, []).append(stem)

    for base, variants in groups.items():
        if len(variants) < 2:
            continue
        # variants are already sorted by number (MovieCard, MovieCard2, MovieCard3...)
        variants_sorted = sorted(variants, key=lambda s: (
            int(re.search(r"(\d+)$", s).group(1)) if re.search(r"(\d+)$", s) else 0))
        # calls to this component in the page (Name( or Name ()
        pattern = re.compile(rf"\b{re.escape(base)}\s*\(")
        calls = list(pattern.finditer(page_code))
        if len(calls) < 2:
            continue

        # already imported component names
        imported = set()
        for m in re.finditer(r"import\s*\{([^}]+)\}\s*from", page_code):
            for name in m.group(1).split(","):
                imported.add(name.strip())

        # replace one by one: the i-th call -> variants_sorted[i] (clamp to the last when out of range)
        new_imports: list[str] = []
        # replace from last to first so indices do not shift
        for i in range(len(calls) - 1, -1, -1):
            variant = variants_sorted[min(i, len(variants_sorted) - 1)]
            if variant == base:
                continue
            start, end = calls[i].span()
            page_code = page_code[:start] + variant + "(" + page_code[end:]
            if variant not in imported:
                new_imports.append(variant)
                imported.add(variant)
                log.info("页面同名组件映射: 第 %d 次 %s() → %s()", i + 1, base, variant)

        if new_imports:
            imp_lines = "\n".join(
                f"import {{ {v} }} from '../components/{v}'" for v in sorted(new_imports))
            lines = page_code.split("\n")
            insert_idx = 0
            while insert_idx < len(lines) and lines[insert_idx].strip().startswith("import "):
                insert_idx += 1
            lines[insert_idx:insert_idx] = [imp_lines]
            page_code = "\n".join(lines)
            log.info("页面同名组件映射补充 import: %s", ", ".join(sorted(new_imports)))

    return page_code


# Custom component library import prefix and project directory name convention (matching how
# data_pipeline registers them).
# The source directory is read from custom_libs.json (the source field; relative paths are based
# on the RAG_System root).
# Default fallback (inside _load_custom_lib_config): an @ohos.<libname>. prefix and a <libname>
# directory.
_CUSTOM_LIB_IMPORT_PREFIX: dict[str, tuple[str, str]] = {}


def _load_custom_lib_config() -> dict[str, dict]:
    """Read custom_libs.json and build the custom component library configuration.

    Returns {namespace: {"import_prefix": str, "src": Path, "dir_name": str}}.
    Multi-library: the import prefix and directory name follow each library's convention (the
    format is not uniform), and the source directory comes from custom_libs.json.
    """
    import json as _json

    _root = Path(__file__).resolve().parent.parent.parent
    _rag = _root / "RAG_System"
    cfg: dict[str, dict] = {}
    libs_file = _rag / "data_pipeline" / "custom_libs.json"
    if not libs_file.exists():
        return cfg
    try:
        data = _json.loads(libs_file.read_text(encoding="utf-8"))
    except Exception as e:
        log.debug("读取 custom_libs.json 失败: %s", e)
        return cfg
    for lib in data.get("libraries", []):
        ns = lib.get("namespace", "")
        name = lib.get("name", "")
        if not ns:
            continue
        prefix, dir_name = _CUSTOM_LIB_IMPORT_PREFIX.get(ns, (f"@ohos.{name}.", name))
        # support ${VAR} expansion (external repository source paths come from env vars, avoiding a hardcoded host absolute path)
        raw_source = lib.get("source", "")
        expanded = os.path.expandvars(raw_source)
        # expandvars keeps the ${VAR} literal for an undefined variable; do not join it under
        # the project directory then (it would become a phantom RAG_System/${VAR}/... path).
        # Keep the literal so the downstream is_dir() check skips that library, and log an
        # actionable hint.
        if "${" in expanded:
            log.warning("自定义组件库 %s 的 source 引用了未定义的环境变量: %s "
                        "（请在 .env 配置该变量，否则该库源码不会被拷贝）", name, raw_source)
            src = Path(expanded)
        else:
            src = Path(expanded)
            if not src.is_absolute():
                src = _rag / src
        cfg[ns] = {"import_prefix": prefix, "src": src, "dir_name": dir_name}
    return cfg


def _derive_lib_resources_dir(src_dir: Path) -> Optional[Path]:
    """Derive a library's media resource directory from its source directory.

    Common shape: <lib>/entry/src/main/ets/.../variants
            -> <lib>/entry/src/main/resources/base/media
    Rule 1: when the path contains a src/main anchor (src immediately followed by main), take
            <anchor>/resources/base/media (resources sits under src/main);
    Rule 2: walk up the directory (up to 6 levels), checking in turn
            <cur>/src/main/resources/base/media and <cur>/resources/base/media.
    """
    parts = list(src_dir.parts)
    try:
        i_src = parts.index("src")
        if i_src + 1 < len(parts) and parts[i_src + 1] == "main":
            cand = Path(*parts[: i_src + 2]) / "resources" / "base" / "media"
            if cand.is_dir():
                return cand
    except ValueError:
        pass
    cur = src_dir
    for _ in range(6):
        for cand in (
            cur / "src" / "main" / "resources" / "base" / "media",
            cur / "resources" / "base" / "media",
        ):
            if cand.is_dir():
                return cand
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def _collect_lib_resource_refs(lib_dir: Path) -> set[str]:
    """Scan the copied library sources for $r('app.media.X') / $r("app.media.X") references and
    return the set of asset names (without extension)."""
    pattern = re.compile(r"\$r\(\s*['\"]app\.media\.([A-Za-z0-9_]+)['\"]\s*\)")
    refs: set[str] = set()
    for ets in lib_dir.glob("*.ets"):
        try:
            text = ets.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        refs.update(pattern.findall(text))
    return refs


# Member names on the ArkUI base classes (CommonMethod/CustomComponent/CommonAttribute). When a
# custom library's @Component struct declares a member with the same name (such as onClick,
# enabled or backgroundColor), the compiler reports
# 10505001 "Property 'xxx' in type 'Comp' is not assignable to the same property in base
# type 'CustomComponent'". The library sources are LLM-distilled at registration time and are not
# guaranteed to avoid reserved names (the shipped library's
# HcNewsCardVariantAdapter.onClick triggers this error). When copying sources into the project,
# rename deterministically against the full reserved-name set (the set and the rename target come
# from RAG_System.src.utils.reserved_names, shared by distillation, copying and repair, so the
# knowledge-graph documents, the copied sources and the fixer fallback stay consistent).
def _sanitize_reserved_members(code: str) -> str:
    """Rename @Component members in .ets source that collide with ArkUI base-class names (see comment above)."""
    from RAG_System.src.utils.reserved_names import sanitize_struct_members
    return sanitize_struct_members(code)


def _copy_library_sources(arkui_root: Path) -> list[str]:
    """Copy every configured custom component library source (.ets) into the project so imports resolve.

    Library source formats vary (@Builder function / @Component and so on), and the knowledge
    graph records import paths as each library's conventional prefix (such as
    @ohos.movieapp.X / @ohos.arkui.advanced.X) which the project cannot resolve. Here each
    library's sources are copied to entry/src/main/ets/<dir_name>/ and _rewrite_library_imports
    rewrites the imports to local relative paths.

    The media assets referenced by the library sources ($r('app.media.X')) are copied from the
    library resource directory into entry/src/main/resources/base/media/ as well; previously only
    the .ets files were copied, so every asset reference dangled (the first compilation reported
    "Unknown resource name" and the fixer could only delete the reference and degrade to text).

    Returns: the list of copied component names (for logging).
    """
    import shutil

    copied: list[str] = []
    for ns, lib in _load_custom_lib_config().items():
        src_dir = lib["src"]
        if not src_dir.is_dir():
            log.debug("自定义组件库 %s 源码目录不存在: %s，跳过拷贝", ns, src_dir)
            continue
        lib_dir = arkui_root / "entry" / "src" / "main" / "ets" / lib["dir_name"]
        lib_dir.mkdir(exist_ok=True, parents=True)
        for src in src_dir.glob("*.ets"):
            raw = src.read_text(encoding="utf-8")
            code = _sanitize_reserved_members(raw)
            if code != raw:
                log.info("自定义组件库 %s/%s: 保留名成员已重命名",
                         lib["dir_name"], src.name)
            (lib_dir / src.name).write_text(code, encoding="utf-8")
            copied.append(src.stem)

        # copy the media assets referenced by the library sources along with the package
        refs = _collect_lib_resource_refs(lib_dir)
        if refs:
            res_dir = _derive_lib_resources_dir(src_dir)
            project_media = (
                arkui_root / "entry" / "src" / "main"
                / "resources" / "base" / "media"
            )
            project_media.mkdir(exist_ok=True, parents=True)
            if res_dir is None or not res_dir.is_dir():
                log.warning(
                    "自定义组件库 %s 引用了 %d 个 app.media 资源，"
                    "但未找到其资源目录（推导自 %s），这些引用仍会悬空",
                    ns, len(refs), src_dir,
                )
            else:
                res_copied = 0
                missing: list[str] = []
                for name in sorted(refs):
                    hits = list(res_dir.glob(name + ".*"))
                    if not hits:
                        missing.append(name)
                        continue
                    for cand in hits:
                        shutil.copy2(cand, project_media / cand.name)
                        res_copied += 1
                log.info(
                    "自定义组件库 %s 媒体资源已拷贝 %d 个（源码引用 %d 个）",
                    ns, res_copied, len(refs),
                )
                if missing:
                    log.warning(
                        "自定义组件库 %s 有 %d 个资源在库资源目录中缺失: %s",
                        ns, len(missing), ", ".join(missing[:10]),
                    )
    if copied:
        log.info("自定义组件库源码已拷贝 %d 个", len(copied))
    return copied


def _rewrite_library_imports(code: str) -> str:
    """Rewrite every custom library import to a local relative path.

    For example @ohos.movieapp.StatusBar -> import { StatusBar } from '../movieapp/StatusBar';
    @ohos.arkui.advanced.AlertDialog -> import { AlertDialog } from '../advanced_ui/AlertDialog'.
    The LLM writes the import path injected by the knowledge graph, which the project cannot
    resolve (the library sources have been copied into the <dir_name>/ directory). Pages live in
    pages/ and components in components/, both one level below ets/, so all are rewritten to
    ../<dir_name>/<ComponentName>. Other imports (such as @kit.ArkUI) are left alone.
    """
    for _ns, lib in _load_custom_lib_config().items():
        prefix = lib["import_prefix"]
        dir_name = lib["dir_name"]
        root_prefix = prefix.rstrip("./")
        slash_prefix = root_prefix.replace(".", "/")
        aliases = tuple(dict.fromkeys((
            prefix,
            root_prefix + "/",
            slash_prefix + "/",
            slash_prefix + ".",
        )))
        pattern = re.compile(
            r"import\s*\{([^}]+)\}\s*from\s*['\"]((?:"
            + "|".join(re.escape(alias) for alias in aliases)
            + r")[^'\"]+)['\"]"
        )

        def _repl(m: re.Match, _dir=dir_name, _aliases=aliases) -> str:
            module = m.group(2)
            matched_prefix = next(
                (alias for alias in _aliases if module.startswith(alias)), "")
            comp = module[len(matched_prefix):]
            return f"import {{ {m.group(1).strip()} }} from '../{_dir}/{comp}'"

        code = pattern.sub(_repl, code)
    return code


_EXPORT_STRUCT_RE = re.compile(
    r'(@Component\b[^\n]*\n(?:[ \t]*\n)*[ \t]*)(?!export\b)struct\b'
)


def _ensure_export(code: str) -> str:
    """Ensure an @Component struct declaration carries the export keyword.

    An LLM-generated standalone component file occasionally omits export, so the page import
    fails to compile with "File ... is not a module" (observed on the first round of
    output_layout/output_layout4). Every struct decorated with @Component that lacks export gets
    one added; structs that already have export are left unchanged by the (?!export\\b)
    lookahead.

    Applies only to component files, not page files (a page's @Entry struct should not be
    exported).
    """
    return _EXPORT_STRUCT_RE.sub(r'\1export struct', code)


def _align_struct_name(code: str, filename: str) -> str:
    """Align the struct name inside a component file to the file stem so import names match.

    Problem: an LLM-generated struct name often disagrees with the node/file name (for example
    the node WebDevelopmentTag but the struct named WebDevTag), causing the parent's import to
    report 'no exported member'. Fallback: replace every export struct name in the file with the
    file stem (PascalCase).

    Note: when the stem is an ArkUI built-in reserved name (such as Badge, Navigation,
    Component), _deconflict_reserved_stems renames it first (stem -> stemView) and this function
    aligns to the new file name; the guard here (skip) stays as a defensive measure in case a
    caller has not applied deconflict yet.
    """
    from Agent.generation.prompt_builder import ARKUI_RESERVED_NAMES
    stem = Path(filename).stem
    # skip ArkUI reserved names (deconflict should have renamed them; no second pass here)
    if stem in ARKUI_RESERVED_NAMES:
        return code
    structs = re.findall(r"export\s+struct\s+(\w+)", code)
    if not structs:
        return code
    # nothing to change when a struct name already equals the stem
    if stem in structs:
        return code
    # otherwise replace the first export struct name with the stem (only the first when the file has several structs)
    first = structs[0]
    if first != stem:
        code = re.sub(r"(export\s+struct\s+)" + first + r"\b", rf"\g<1>{stem}", code, count=1)
        log.info("struct 名对齐: %s → %s（文件 %s）", first, stem, filename)
    return code


def _deconflict_reserved_stems(component_files: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Deterministic rename: rename a component file whose stem collides with an ArkUI reserved name to stem+'View'.

    Background: the LLM gives nodes names like Component/Text/Button and generates
    Component.ets + struct Component. Compilation reports:
      10505001 "Type 'typeof Component' has no call signatures"
    (the @Component decorator is parsed as a reference to struct Component). Prompt constraints
    are unreliable (the LLM is random), so a deterministic rule renames here:
      Component.ets -> ComponentView.ets, struct Component -> ComponentView.
    Returns (new file dict, old-name -> new-name map) for the page's imports/calls to rename in
    step.
    """
    from Agent.generation.prompt_builder import ARKUI_RESERVED_NAMES

    new_files: dict[str, str] = {}
    rename_map: dict[str, str] = {}
    for filename, code in component_files.items():
        stem = Path(filename).stem
        if stem not in ARKUI_RESERVED_NAMES:
            new_files[filename] = code
            continue
        new_stem = f"{stem}View"
        new_filename = f"{new_stem}.ets"
        # rename the export struct inside the file in step (struct Component -> struct ComponentView)
        code = re.sub(
            rf"(export\s+struct\s+){stem}\b",
            rf"\g<1>{new_stem}",
            code,
            count=1,
        )
        new_files[new_filename] = code
        rename_map[stem] = new_stem
        log.info("保留名冲突改名: %s → %s（struct %s → %s）",
                 filename, new_filename, stem, new_stem)
    return new_files, rename_map


def _apply_component_renames(page_code: str, rename_map: dict[str, str]) -> str:
    """Rename in step in the page code: import names and component calls (skipping the @Component decorator)."""
    for old, new in rename_map.items():
        # import { Component } from '../components/Component' -> import { ComponentView } from '../components/ComponentView'
        page_code = re.sub(
            rf"import\s*\{{([^}}]*)\b{re.escape(old)}\b([^}}]*)\}}\s*from\s*['\"]([^'\"]+)['\"]",
            lambda m: (
                f"import {{{m.group(1)}{new}{m.group(2)}}} from "
                f"'{re.sub(r'\b' + re.escape(old) + r'\b', new, m.group(3))}'"
            ),
            page_code,
        )
        # component calls Component( -> ComponentView(; (?<!@) skips the @Component decorator
        page_code = re.sub(
            rf"(?<!@)\b{re.escape(old)}\s*\(",
            f"{new}(",
            page_code,
        )
    return page_code
    """When the page generated no code, assemble the main page automatically from the extracted component files.

    Scenario: the LLM emits all child fragments as ```component_file:Name.ets``` blocks but omits
    the main page code block, leaving page.generated_code empty, the page file missing and
    compilation failing.
    Fallback: parse the export struct names in component_files and generate an @Entry page that
    imports and references them.
    """
    if node.code_block_type != "page" or node.generated_code or not node.component_files:
        return

    # parse the struct name in each component file (dedup, keep order)
    imports: list[tuple[str, list[str]]] = []
    used: list[str] = []
    for filename, code in node.component_files.items():
        structs = [m.group(1) for m in re.finditer(r"export\s+struct\s+(\w+)", code)]
        if structs:
            imports.append((Path(filename).stem, structs))
            for s in structs:
                if s not in used:
                    used.append(s)
    if not used:
        log.warning("page %s 生成代码为空，且无法从组件文件解析 struct 名，跳过自动组装", node.name)
        return

    name = Path(node.file_path).stem if node.file_path else "Page"
    lines = []
    for stem, structs in imports:
        lines.append(f"import {{ {', '.join(structs)} }} from '../components/{stem}';")
    lines.append("")
    lines.append("@Entry")
    lines.append("@Component")
    lines.append(f"struct {name} {{")
    lines.append("  build() {")
    lines.append("    Column() {")
    for s in used:
        lines.append(f"      {s}()")
    lines.append("    }")
    lines.append("    .width('100%')")
    lines.append("    .height('100%')")
    lines.append("  }")
    lines.append("}")

    node.generated_code = "\n".join(lines)
    log.info("page %s 生成代码为空，已自动组装主页面（引用 %d 个组件）", name, len(used))


def _strip_tool_xml(text: str) -> str:
    """Strip tool-use XML leaked into the text output (traces of kg_query and similar calls).

    The model sometimes emits `<tool_calls><invoke name="kg_query"><parameter ...>` as text
    output (rather than a tool_use block), which mixes into the extracted code and makes the
    .ets file start with invalid XML. Two tag prefixes are handled: the standard `<tool_calls>`
    and DeepSeek's private `<｜｜DSML｜｜tool_calls>`.
    """
    from Agent.claude_cli.providers import _strip_leaked_tool_xml
    return _strip_leaked_tool_xml(text)


def _extract_code(text: str) -> str:
    """Extract ArkTS code from the LLM output.

    Prefer a ```arkts/typescript/ts code block (skipping a component_file: prefixed block). When
    there is no bare code block but a component_file block exists, return the code inside the
    first component_file block; block nodes are output as component_file now, and their code must
    both be written to disk and be referenced by the parent in the "child node code" section, so
    the same code is reused here to avoid inconsistency.

    Defensive: model output may be truncated (unclosed fence), in which case the degraded return
    text carries a ```component_file:xxx.ets marker line. The first line marker is stripped here
    so the fence is not written into the .ets file. Also, leaked tool-use XML is stripped first to
    keep it out of the code.
    """
    text = _strip_tool_xml(text)
    # match only code blocks with no prefix or an arkts/ts prefix; exclude the component_file: prefix
    for m in re.finditer(r"```(arkts|typescript|ts)?\s*\n(.*?)```", text, re.DOTALL):
        # confirm the block prefix is not component_file (the regex above already restricts the prefix; this is a defensive skip)
        return m.group(2).strip().replace("\r", "")
    # no bare code block -> take the code inside the first component_file block
    m = re.search(r"```component_file:\S+\.ets\s*\n(.*?)```", text, re.DOTALL)
    if m:
        code = m.group(1).strip().replace("\r", "")
        # two-segment form: when the block is empty, take the first code block after it
        if not code:
            tail = text[m.end():]
            nxt = re.match(r"\s*```(?:arkts|typescript|ts)?\s*\n(.*?)```", tail, re.DOTALL)
            if nxt:
                code = nxt.group(1).strip().replace("\r", "")
        return code
    # degraded return: strip a possible leading component_file fence marker line
    stripped = text.strip().replace("\r", "")
    m2 = re.match(r"```component_file:\S+\.ets\s*\n?(.*)", stripped, re.DOTALL)
    if m2:
        stripped = m2.group(1).strip()
    return stripped


def _strip_entry_decorator(code: str) -> str:
    """Remove the @Entry decorator from a component file (including the @Entry({...}) form).

    @Entry is allowed only in page files (an @Entry struct under pages/). The LLM occasionally
    adds an extra @Entry on a component wrapper (observed on VvCommunityBottomTabs.ets); it does
    not cause a compile error but produces a spurious entry page and pollutes the previewer's
    entry list, so the rule layer strips it directly.
    """
    return re.sub(r"@Entry\b(?:\(\{[\s\S]*?\}\))?\s*\n?", "", code, count=1)


def _extract_component_files(text: str) -> dict[str, str]:
    r"""Extract standalone component files from the LLM output.

    Handles the three real output forms the LLM uses for ```` ```component_file:Name.ets ````:
    1. Single segment (canonical): ```component_file:Name.ets\n<code>\n```
    2. Nested (most common): the component_file marker is immediately followed by an ```arkts tag
       and then the code:
           ```component_file:Name.ets\n```arkts\n<code>\n```
       A non-greedy (.*?)``` stops at the ``` of ```arkts and yields empty code.
    3. Two segment: the file-name marker block is empty and the code is in the next standalone
       block:
           ```component_file:Name.ets\n```\n```arkts\n<code>\n```

    Strategy: after matching the component_file marker, skip an optional immediately-following
    language tag line (```arkts/ts/...), then capture non-greedily up to the closing ```. If still
    empty, fall back to the two-segment form (take the next code block).

    A filename that is invalid (non-ASCII, path traversal) is skipped.
    """
    result: dict[str, str] = {}
    # match the component_file marker and swallow the immediately following ```lang tag line (nested form)
    # the closing ``` is optional: model output may be truncated (no close), in which case text runs to the end
    block_re = re.compile(
        r"```component_file:(\S+\.ets)\s*\n"  # marker line
        r"(?:```(?:arkts|typescript|ts)\s*\n)?"  # optional: the immediately following ```arkts tag line
        r"(.*?)(?:```|$)",  # code up to the closing fence or end of text
        re.DOTALL,
    )
    for m in block_re.finditer(text):
        filename = m.group(1).strip()
        code = _strip_tool_xml(m.group(2)).strip().replace("\r", "")
        code = _strip_entry_decorator(code)

        # two-segment fallback: when the block is still empty (or only whitespace/only a tag), take the first standalone code block after it
        if not code:
            tail = text[m.end():]
            nxt = re.match(r"\s*```(?:arkts|typescript|ts)?\s*\n(.*?)```", tail, re.DOTALL)
            if nxt:
                code = _strip_tool_xml(nxt.group(1)).strip().replace("\r", "")

        # safety check: the filename must contain only ASCII letters, digits, . _ -
        if re.match(r"^[a-zA-Z0-9._-]+$", filename) and not filename.startswith("."):
            result[filename] = code
            log.info("提取组件文件: %s (%d chars)", filename, len(code))
    return result


def _validate_whole_page_output(
    root: CodeBlockNode,
    main_code: str,
    component_files: dict[str, str],
) -> None:
    """Completeness gate for the whole-page output; on failure hybrid falls back to node generation.

    Only deterministic structural checks happen here, with no attempt to guess at or patch a
    half-finished response: a missing main page, direct sub-block, build, or brace balance means
    the whole-page output is unreliable.
    """
    if len(main_code.strip()) < 100:
        raise ValueError("主页面代码为空或过短")
    for marker in ("@Entry", "@Component", "build"):
        if marker not in main_code:
            raise ValueError(f"主页面缺少 {marker}")
    if main_code.count("{") != main_code.count("}"):
        raise ValueError("主页面花括号不平衡，疑似输出截断")

    file_stems = {Path(name).stem for name, code in component_files.items() if code.strip()}
    missing_defs = []
    missing_refs = []
    for child in root.children:
        name = _safe_filename(child.name)
        inline_def = re.search(rf"\bstruct\s+{re.escape(name)}\b", main_code) is not None
        resolved_name = child.kg_component or ""
        direct_library_import = bool(
            resolved_name and re.search(
                rf"\bimport\s*\{{[^}}]*\b{re.escape(resolved_name)}\b[^}}]*\}}\s*from\s*['\"]",
                main_code,
                re.DOTALL,
            )
        )
        if name not in file_stems and not inline_def and not direct_library_import:
            missing_defs.append(name)
        referenced = re.search(rf"\b{re.escape(name)}\s*\(", main_code) is not None
        if direct_library_import and resolved_name != name:
            referenced = referenced or re.search(
                rf"\b{re.escape(resolved_name)}\s*\(", main_code,
            ) is not None
        if not referenced:
            missing_refs.append(name)
    if missing_defs:
        raise ValueError(f"缺少直接子区块定义: {', '.join(missing_defs)}")
    if missing_refs:
        raise ValueError(f"主页面未引用直接子区块: {', '.join(missing_refs)}")

    for filename, code in component_files.items():
        if not code.strip():
            raise ValueError(f"组件文件为空: {filename}")
        if "struct " not in code or "build" not in code:
            raise ValueError(f"组件文件结构不完整: {filename}")
        if code.count("{") != code.count("}"):
            raise ValueError(f"组件文件花括号不平衡: {filename}")

    # Image asset coverage gate: when a visual subtree declares an image_ref, the exact
    # $r('app.media.<stem>') must be used in the corresponding direct block's code or in the main
    # page's arguments. This deterministically stops a response that substitutes a gradient,
    # Emoji or solid-color avatar placeholder while still being structurally "complete".
    missing_assets: list[str] = []
    for child in root.children:
        required = {
            asset["resource_name"]
            for asset in collect_image_assets(child.visual_props or {})
            if asset.get("required") and asset.get("resource_name")
        }
        if not required:
            continue
        child_name = _safe_filename(child.name)
        scope_parts = [main_code]
        scope_parts.extend(
            code for filename, code in component_files.items()
            if Path(filename).stem == child_name
        )
        scope = "\n".join(scope_parts)
        used = set(re.findall(
            r"\$r\(\s*['\"]app\.media\.([a-zA-Z0-9_]+)['\"]\s*\)",
            scope,
        ))
        missing = sorted(required - used)
        if missing:
            missing_assets.append(f"{child_name}: {', '.join(missing)}")
    if missing_assets:
        raise ValueError("图片资源未覆盖（禁止占位替代）: " + "; ".join(missing_assets))


def _iter_component_nodes(root: CodeBlockNode):
    """DFS over the whole CodeBlockNode tree, yielding every node (including the root)."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(node.children)


def _collect_component_files(node: CodeBlockNode, out: dict[str, str]) -> None:
    """Recursively collect component_files across the whole tree, children first (a parent must not overwrite them).

    In bottom-up divide-and-conquer generation, children first generate their inner layout from
    the design's coordinates; if a parent (especially the page) rewrote a same-named component
    file, the precise position/size/color the child computed would be lost. So an existing
    same-named file keeps the child's version and the parent's same-named output is discarded.

    Same-name dedup: when several sibling nodes under one parent share a structure but differ in
    content (for example three movie cards with different content in the design) and all produce a
    same-named component_file (such as MovieCard.ets) from `_safe_filename(name)`, the LLM's
    identical file names overwrite each other and only the first survives, so the other cards
    render the first card's content. Here same-named files coming from different nodes are
    automatically numbered (MovieCard.ets / MovieCard2.ets / MovieCard3.ets) so every node's
    differentiated content is written. The parent's import fixes are handled uniformly by
    _fix_component_imports using the actual file names.

    Fallback: when a block node emits no non-empty component_file (the LLM occasionally emits a
    bare ```arkts block rather than a component_file fence) but its generated_code has content,
    a same-named component file is generated from generated_code, so the component is not lost and
    the parent's import does not dangle.
    """
    for child in node.children:
        _collect_component_files(child, out)

    # merge the node's own component_files first (non-empty ones take priority)
    own_nonempty = {fn: c for fn, c in node.component_files.items() if c.strip()}
    for filename, code in own_nonempty.items():
        # a same-named but differentiated component from a different node (sibling/cross-branch):
        # keep it under a numbered name instead of overwriting. The number uses "Name2.ets" rather
        # than "Name-2.ets" (the hyphen is invalid and the struct name could not be aligned).
        if filename in out:
            base, _, ext = filename.rpartition(".")
            ext = ext or "ets"
            stem = base or filename.rsplit(".", 1)[0]
            i = 2
            while f"{stem}{i}.{ext}" in out:
                i += 1
            new_fn = f"{stem}{i}.{ext}"
            out[new_fn] = code
            log.warning("同名组件 %s 来自不同节点 %s，编号为 %s 保留差异化版本",
                        filename, node.name, new_fn)
        else:
            out[filename] = code

    # fallback: a block node has generated_code but no non-empty component_file -> write generated_code to disk
    if node.code_block_type == "block" and node.generated_code:
        from Agent.generation.prompt_builder import _safe_filename
        fn = f"{_safe_filename(node.name)}.ets"
        # did this node already emit a non-empty same-named file via component_files?
        own_has = any(c.strip() for c in node.component_files.values())
        if not own_has:
            # same-name fallback: write under a numbered name to avoid overwriting an already-collected sibling component
            if fn not in out:
                out[fn] = _strip_entry_decorator(node.generated_code)
            else:
                base, _, ext = fn.rpartition(".")
                ext = ext or "ets"
                stem = base or fn.rsplit(".", 1)[0]
                i = 2
                while f"{stem}{i}.{ext}" in out:
                    i += 1
                new_fn = f"{stem}{i}.{ext}"
                out[new_fn] = _strip_entry_decorator(node.generated_code)
                log.info("block %s 兜底组件 %s 同名，编号 %s 落盘", node.name, fn, new_fn)
            log.info("block %s 未输出 component_file，用 generated_code 兜底落盘: %s (%d chars)",
                     node.name, fn, len(node.generated_code))


def _extract_interface_desc(text: str) -> dict:
    """Extract the interface description JSON from the LLM output.

    Three tiers of degradation:
    1. Extract the ```interface_json ... ``` marked block
    2. Extract a ```json ... ``` block (validated to contain props or functionality)
    3. Search for a valid JSON object after the last code block
    Returns {} when every path fails, without raising.
    """
    # 1. prefer the interface_json marked block
    m = re.search(r"```interface_json\s*\n(.*?)```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            pass

    # 2. fallback: extract a ```json block (the last one containing props/functionality)
    json_blocks = list(re.finditer(r"```json\s*\n(.*?)```", text, re.DOTALL))
    for m in reversed(json_blocks):
        try:
            parsed = json.loads(m.group(1).strip())
            if isinstance(parsed, dict) and ("props" in parsed or "functionality" in parsed):
                return parsed
        except json.JSONDecodeError:
            continue

    # 3. last resort: search for a valid JSON object after the last ``` block
    last_end = text.rfind("```")
    if last_end > 0:
        remainder = text[last_end + 3:]
        for m in re.finditer(r"\{[^{}]*\}", remainder):
            try:
                parsed = json.loads(m.group())
                if isinstance(parsed, dict) and ("props" in parsed or "functionality" in parsed):
                    return parsed
            except json.JSONDecodeError:
                continue

    return {}


def _save_json(path: Path, data) -> None:
    """Write a JSON file (ensure_ascii=False to preserve CJK characters)"""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _tree_summary(node: CodeBlockNode) -> str:
    """Build a brief tree summary for log output"""
    pages = []
    blocks = []

    def _collect(n: CodeBlockNode) -> None:
        if n.code_block_type == "page":
            pages.append(f"{n.name}(page)")
        elif n.code_block_type == "block":
            blocks.append(n.name)
        for c in n.children:
            _collect(c)

    _collect(node)
    return f"页面: {pages}, Block: {blocks}"


def _auto_assemble_page(node: CodeBlockNode) -> None:
    """Fallback: when the page node's generated_code is empty, assemble the main page automatically.

    Walks the child block nodes, collects their component_files and generated_code, and generates
    main page code with import statements and a Stack layout.
    """
    if node.generated_code and node.generated_code.strip():
        return  # the LLM already generated it; no fallback needed

    if node.code_block_type != "page":
        return

    from pathlib import Path

    # collect all child node information
    imports: list[str] = []
    refs: list[str] = []
    for child in node.children:
        if child.code_block_type != "block":
            continue
        # get the component name from component_files or file_path
        if child.component_files:
            for fname in child.component_files:
                struct_name = Path(fname).stem
                imports.append(f"import {{ {struct_name} }} from './{struct_name}'")
                refs.append(f"      {struct_name}()\n        .width('100%')\n        .height('auto')")
        elif child.file_path:
            struct_name = Path(child.file_path).stem
            imports.append(f"import {{ {struct_name} }} from '../components/{struct_name}'")
            refs.append(f"      {struct_name}()\n        .width('100%')\n        .height('auto')")

    if not refs:
        # no child component to reference; generate a blank placeholder
        node.generated_code = (
            "@Entry\n"
            "@Component\n"
            f"struct {Path(node.file_path).stem} {{\n"
            "  build() {\n"
            "    Stack() {\n"
            "      Text('Page Content')\n"
            "        .fontSize(16)\n"
            "        .fontColor('#333333')\n"
            "    }\n"
            "    .width('100%')\n"
            "    .height('100%')\n"
            "  }\n"
            "}\n"
        )
        return

    import_lines = "\n".join(imports)
    ref_lines = "\n\n".join(refs)
    struct_name = Path(node.file_path).stem

    node.generated_code = (
        f"{import_lines}\n\n"
        "@Entry\n"
        "@Component\n"
        f"struct {struct_name} {{\n"
        "  build() {\n"
        "    Stack() {\n"
        f"{ref_lines}\n"
        "    }\n"
        "    .width('100%')\n"
        "    .height('100%')\n"
        "    .backgroundColor('#F4F5F7')\n"
        "  }\n"
        "}\n"
    )


def _count_generation_nodes(node: CodeBlockNode) -> int:
    """Count the total nodes needing LLM generation (page plus all blocks)"""
    count = 1  # the current node
    for child in node.children:
        count += _count_generation_nodes(child)
    return count
