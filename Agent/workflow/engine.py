"""DAG workflow engine that orchestrates the 4-state pipeline.

UIWorkflow is the Agent's top-level orchestrator. It runs four states in DAG order:
  State 1: Parsing      -> SpatialState (UI tree + screenshot path)
  State 2: Matching     -> MatchingState (tree with semantic_label)
  State 3: Generation   -> GenerationState (code tree + .ets files)
  State 4: Compilation  -> CompileState (compile verification + automatic repair)

Two run modes are supported:
- full: start from a .sketch file and run the whole pipeline
- from_tagged: start from an already-labeled JSON, skipping parsing and matching

State 4 runs only when DEVECO_HOME is configured.

The states form a linear DAG with no loops or branches, so no framework such as
LangGraph is needed.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Optional

from Agent.config import settings
from Agent.compilation.models import CompileState
from Agent.compilation.processor import CompilationProcessor
from Agent.generation.models import GenerationState
from Agent.generation.processor import GenerationProcessor
from Agent.matching.models import MatchingState
from Agent.matching.processor import MatchingProcessor
from Agent.perception.models import SpatialState
from Agent.perception.processor import PerceptionProcessor

log = logging.getLogger(__name__)


def _scan_matched_lib(tree: dict) -> str:
    """Walk tagged_tree and return the first non-empty kg_lib (the namespace of a matched custom component library).

    The from_tagged mode skips the matching stage, so MatchingState.kg_lib is empty;
    recovering it from the existing labels keeps the component-library pre-retrieval
    behavior of the generation stage the same.
    """
    if isinstance(tree, dict):
        lib = tree.get("kg_lib") or ""
        if lib:
            return lib
        for c in tree.get("layers", []):
            lib = _scan_matched_lib(c)
            if lib:
                return lib
    return ""


class UIWorkflow:
    """Orchestrator for the 4-state DAG workflow.

    Holds one Processor per state, calls them in DAG order, and retries a failed
    state automatically up to workflow_max_retries times.
    """

    def __init__(self, config=None):
        self.config = config or settings
        self.perception = PerceptionProcessor(self.config)
        self.matching = MatchingProcessor(self.config)
        self.generation = GenerationProcessor(self.config)
        self.compilation = CompilationProcessor(self.config)

    async def run(
        self,
        sketch_path: str = "",
        design_image_path: str = "",
        mode: str = "full",
        tagged_json_path: str = "",
        output_dir: Optional[str] = None,
    ) -> GenerationState:
        """
        Run the full DAG pipeline.

        Args:
            sketch_path: path to the .sketch file
            design_image_path: optional path to a design mockup screenshot; when absent,
                               parsing extracts it from the Sketch preview or synthesizes
                               a reference image from the ui_tree
            mode: full | from_tagged
            tagged_json_path: path to the already-labeled JSON (from_tagged mode)
            output_dir: output directory
        """
        out_dir = output_dir or self.config.output_dir
        out_path = Path(out_dir)
        out_path.mkdir(exist_ok=True, parents=True)

        max_retries = self.config.workflow_max_retries
        is_debug = self.config.debug_mode
        stage_times: dict[str, float] = {}
        total_start = time.monotonic()

        spatial_state: Optional[SpatialState] = None
        matching_state: Optional[MatchingState] = None

        if mode == "full":
            # State 1: parsing
            t0 = time.monotonic()
            spatial_state = await self._run_with_retry(
                "perception",
                lambda: self.perception.run(sketch_path, design_image_path=design_image_path, output_dir=out_dir),
                max_retries,
            )
            stage_times["perception"] = time.monotonic() - t0
            # Visual reference resolved by the parsing stage (user image / Sketch preview / synthesized image).
            design_image_path = spatial_state.design_image_path or design_image_path

            # State 1.5: environment check and dependency-service prelaunch, moved ahead of matching.
            # The matching stage's bge candidate ranking (_bge_rank_candidates) also depends on
            # kg_server (port 8089), so it must be up before matching, not only before generation.
            # Neo4j must be ready first (kg_server connects to it internally), then kg_server starts.
            from Agent.workflow.env_check import ensure_environment
            ensure_environment()
            self._ensure_kg_server()
            log.info("kg_server 就绪，进入 matching 阶段")

            # State 2: matching
            t0 = time.monotonic()
            matching_state = await self._run_with_retry(
                "matching",
                lambda: self.matching.run(spatial_state, design_image_path, output_dir=out_dir),
                max_retries,
            )
            stage_times["matching"] = time.monotonic() - t0

        elif mode == "from_tagged":
            if not tagged_json_path:
                raise ValueError("from_tagged 模式需要指定 tagged_json_path")
            with open(tagged_json_path, "r", encoding="utf-8") as f:
                tagged_tree = json.load(f)
            # Scan the tagged_tree for a matched custom component library (kg_lib), so the
            # generation stage can set AGENT_KG_LIB and component-library pre-retrieval exactly
            # as in full mode.
            kg_lib = _scan_matched_lib(tagged_tree)
            tagged_parent = Path(tagged_json_path).resolve().parent
            tagged_media = tagged_parent / "perception_json" / "resources" / "base" / "media"
            # Prefer a PageIR persisted by the same pipeline run; when an older tagged_tree has
            # none, build the facts layer locally and merge in the existing matching fields to
            # keep from_tagged compatible.
            from Agent.page_ir import (
                build_source_page_ir,
                enrich_page_ir,
                is_page_ir_v2,
            )
            page_ir = {}
            for candidate in (
                tagged_parent / "page_ir_matching.json",
                tagged_parent / "page_ir.json",
                tagged_parent / "page_ir_source.json",
            ):
                if not candidate.is_file():
                    continue
                try:
                    loaded = json.loads(candidate.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if is_page_ir_v2(loaded):
                    page_ir = loaded
                    break
            if page_ir:
                # Even when the candidate file is only the parsing stage's source version, rebuild
                # the matching enrichment from the current tagged_tree; enriching twice is idempotent.
                page_ir = enrich_page_ir(page_ir, tagged_tree)
            else:
                source_page_ir = build_source_page_ir(
                    tagged_tree, provenance_stage="from_tagged_compat")
                page_ir = enrich_page_ir(source_page_ir, tagged_tree)
            matching_state = MatchingState(
                tagged_tree=tagged_tree,
                kg_lib=kg_lib,
                page_ir=page_ir,
                design_image_path=design_image_path,
                design_image_source="supplied" if design_image_path else "",
                design_media_dirs=[str(tagged_media)] if tagged_media.is_dir() else [],
            )

        else:
            raise ValueError(f"不支持的模式: {mode}，可选: full | from_tagged")

        # State 2.5: environment check and dependency-service prelaunch (from_tagged mode only).
        # full mode already started kg_server in State 1.5, before matching, because matching's
        # bge candidate ranking also depends on it. from_tagged skips matching, so start it here.
        if mode != "full":
            from Agent.workflow.env_check import ensure_environment
            ensure_environment()
            self._ensure_kg_server()
            log.info("kg_server 就绪，进入 generation 阶段")

        # State 3: generation
        t0 = time.monotonic()
        generation_state = await self._run_with_retry(
            "generation",
            lambda: self.generation.run(
                matching_state,
                output_dir=out_dir,
                design_image_path=matching_state.design_image_path or design_image_path,
            ),
            max_retries,
        )
        stage_times["generation"] = time.monotonic() - t0

        # State 4: compilation (only when DEVECO_HOME is configured)
        compile_state: Optional[CompileState] = None
        if os.getenv("DEVECO_HOME"):
            try:
                t0 = time.monotonic()
                compile_state = await self._run_with_retry(
                    "compilation",
                    lambda: self.compilation.run(generation_state, output_dir=out_dir),
                    max_retries,
                )
                stage_times["compilation"] = time.monotonic() - t0
            except RuntimeError as e:
                stage_times["compilation"] = time.monotonic() - t0
                log.warning("State 'compilation' 失败: %s", e)
                compile_state = CompileState()
        else:
            log.info("DEVECO_HOME 未配置，跳过 State 4 (编译验证)")

        generation_state.compile_state = compile_state

        # Timing summary: total time plus per-stage time, written to the log and debug/timing.json
        total_elapsed = time.monotonic() - total_start
        self._report_timing(stage_times, total_elapsed, out_path, is_debug)

        return generation_state

    def _report_timing(self, stage_times: dict, total: float, out_path: Path, is_debug: bool) -> None:
        """Log the total and per-stage times (writing timing.json in debug mode).

        Also accumulates into the report module, which prints a combined run report
        when the process exits.
        """
        try:
            from Agent.claude_cli import report
            report.record_timing(stage_times, total)
        except Exception:
            pass

        def _fmt(s: float) -> str:
            if s >= 60:
                return f"{s/60:.1f}min ({s:.1f}s)"
            return f"{s:.1f}s"

        lines = [f"[计时] 总用时: {_fmt(total)}"]
        for stage, t in stage_times.items():
            pct = t / total * 100 if total > 0 else 0
            lines.append(f"  - {stage:12s}: {_fmt(t)} ({pct:.0f}%)")
        summary = "\n".join(lines)
        # The report module prints the timing with the run report at process exit, so this does
        # not also write agent.log (which would duplicate it); it only shows live on the console.
        print(f"\n{summary}", flush=True)

        if is_debug:
            debug_dir = out_path / "debug"
            debug_dir.mkdir(exist_ok=True, parents=True)
            timing_path = debug_dir / "timing.json"
            with open(timing_path, "w", encoding="utf-8") as f:
                json.dump({
                    "total_seconds": round(total, 1),
                    "stages": {k: round(v, 1) for k, v in stage_times.items()},
                }, f, indent=2, ensure_ascii=False)
            log.debug("计时信息已保存: %s", timing_path)

    @staticmethod
    def _ensure_kg_server(timeout: int = 300) -> None:
        """Prelaunch kg_server and wait until it is ready before continuing the pipeline.

        Without this, every kg_query subprocess in _enrich_api_context would trigger its own
        cold start (loading the bge model takes 2-5 minutes), and the 30s timeouts would all fail.
        """
        import urllib.request
        import subprocess as _sp
        from pathlib import Path

        port = os.getenv("KG_SERVER_PORT", "8089")
        host = os.getenv("KG_SERVER_HOST", "127.0.0.1")
        url = f"http://{host}:{port}/health"

        # Quick health probe
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                import json as _json
                d = _json.loads(resp.read().decode("utf-8"))
                if d.get("status") == "healthy":
                    log.debug("kg_server 已在运行")
                    return
        except Exception:
            pass

        log.info("kg_server 未运行，启动中（首次 bge 加载约 2-5 分钟）...")

        # Check the PID file
        pid_file = Path.home() / ".kg_server.pid"
        alive = False
        if pid_file.exists():
            try:
                pid_str = pid_file.read_text(encoding="utf-8").strip().split(":")[0]
                pid = int(pid_str)
                import sys as _sys
                if _sys.platform == "win32":
                    r = _sp.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                                capture_output=True, text=True, timeout=5)
                    alive = str(pid) in r.stdout
                else:
                    os.kill(pid, 0)
                    alive = True
            except Exception:
                pass

        if not alive:
            # spawn kg_server
            kg_script = Path(__file__).resolve().parent.parent.parent / "RAG_System" / "scripts" / "kg_server.py"
            if not kg_script.is_file():
                log.warning("kg_server.py 未找到: %s，跳过预启动", kg_script)
                return
            env = os.environ.copy()
            env.setdefault("KG_SERVER_PORT", port)
            env.setdefault("HF_HUB_OFFLINE", "1")
            env.setdefault("TRANSFORMERS_OFFLINE", "1")
            kwargs = dict(stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, env=env)
            if _sp.sys.platform == "win32":
                kwargs["creationflags"] = 0x00000008 | 0x00000200
                kwargs["close_fds"] = True
            else:
                kwargs["start_new_session"] = True
                kwargs["close_fds"] = True
            try:
                proc = _sp.Popen([_sp.sys.executable, str(kg_script)], **kwargs)
                pid_file.write_text(f"{proc.pid}:{port}", encoding="utf-8")
                log.info("kg_server 已后台启动（PID %d, port %s）", proc.pid, port)
            except OSError as e:
                log.warning("kg_server 启动失败: %s", e)
                return

        # Poll until healthy
        deadline = time.monotonic() + timeout
        last_log = 0.0
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=5) as resp:
                    import json as _json
                    d = _json.loads(resp.read().decode("utf-8"))
                    if d.get("status") == "healthy":
                        log.info("kg_server 就绪（%ds）", int(time.monotonic() - (deadline - timeout)))
                        return
            except Exception:
                pass
            elapsed = int(time.monotonic() - (deadline - timeout))
            if elapsed - last_log >= 30:
                log.info("等待 kg_server 就绪...（%ds）", elapsed)
                last_log = elapsed
            time.sleep(3)

        log.warning("kg_server 启动超时（%ds）", timeout)

    async def _run_with_retry(self, state_name: str, fn, max_retries: int):
        """Run a state with retries, attempting at most max_retries + 1 times

        Handles both synchronous and asynchronous functions by checking the return value
        for __await__. Retries use exponential backoff so a rate-limited or not-yet-ready
        service is not hit again immediately: the LLM client already retries at the network
        and rate-limit layer internally, while state-level retries target deterministic
        stage failures, and the backoff leaves time for dependency services to recover.
        """
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                result = fn()
                if hasattr(result, "__await__"):
                    result = await result
                log.info(f"State '{state_name}' 完成")
                return result
            except Exception as e:
                last_error = e
                log.warning(f"State '{state_name}' 失败（第 {attempt + 1} 次）: {e}")
                if attempt >= max_retries:
                    raise RuntimeError(f"State '{state_name}' 在 {max_retries + 1} 次尝试后仍失败: {last_error}")
                # Exponential backoff: 5s * 2^attempt (5s, 10s, ...), giving dependency services (Neo4j, kg_server, rate limiting) time to recover
                delay = 5 * (2 ** attempt)
                log.info(f"State '{state_name}' 等待 {delay}s 后重试...")
                await asyncio.sleep(delay)
        raise RuntimeError(f"State '{state_name}' 意外退出")
