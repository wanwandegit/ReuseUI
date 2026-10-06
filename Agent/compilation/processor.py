"""CompilationProcessor: the public interface of State 4.

Orchestrates the Compile → Fix → Re-compile loop:
  1. Read the project output path from GenerationState
  2. Compile with hvigorw through the toolchain derived from DevEcoInfo
  3. On a compile failure, let the Claude Code CLI run a project repair
  4. Return a CompileState
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from RAG_System.src.utils.sdk_discovery import discover_from_deveco_home

from Agent.compilation.compiler import ProjectCompiler
from Agent.compilation.fixer import CompileFixer
from Agent.compilation.models import CompileResult, CompileState
from Agent.generation.models import GenerationState

log = logging.getLogger(__name__)


class CompilationProcessor:
    """State 4: compile the generated project and fix errors."""

    def __init__(self, config=None):
        self.config = config

    def run(self, generation_state: GenerationState, output_dir: str = "") -> CompileState:
        """Execute compilation and fix loop.

        Args:
            generation_state: Output from State 3 (generation).
            output_dir: Output directory containing ArkUI_Project/.
        """
        deveco_home = os.getenv("DEVECO_HOME")
        if not deveco_home:
            log.warning("DEVECO_HOME 未配置，跳过编译验证")
            return CompileState()

        # Derive SDK/toolchain info
        try:
            deveco_info = discover_from_deveco_home(deveco_home)
        except ValueError as e:
            log.error("DevEco SDK 推导失败: %s", e)
            return CompileState()

        # Locate project directory
        out_path = Path(output_dir) if output_dir else Path(self.config.output_dir if self.config else "output")
        project_dir = out_path / "ArkUI_Project"
        if not project_dir.is_dir():
            log.error("项目目录不存在: %s", project_dir)
            return CompileState()

        # Verify toolchain
        if not deveco_info.node_path or not deveco_info.hvigor_path:
            log.error("DevEco 工具链不完整 (node=%s, hvigor=%s)，无法编译",
                      deveco_info.node_path, deveco_info.hvigor_path)
            return CompileState()

        # Compile
        compiler = ProjectCompiler(deveco_info)
        result = compiler.compile(project_dir)

        if result.success:
            log.info("编译通过，无需修复")
            return CompileState(result=result, fix_result=None)

        # Fix loop
        log.info("编译失败 (%d errors)，启动自动修复", len(result.errors))
        fixer = CompileFixer(compiler, sdk_version=deveco_info.oh_sdk_version)
        fix_result = fixer.run(project_dir, initial_result=result)

        # Collect final code state
        final_code = {}
        if fix_result.fixed:
            for ets_path in project_dir.rglob("*.ets"):
                try:
                    rel = ets_path.relative_to(project_dir)
                    final_code[str(rel).replace("\\", "/")] = ets_path.read_text(encoding="utf-8")
                except OSError:
                    pass

        return CompileState(
            result=result,
            fix_result=fix_result,
            final_code=final_code,
        )
