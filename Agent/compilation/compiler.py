"""Project compiler: invoke hvigorw to build an ArkUI project."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from pathlib import Path

from RAG_System.src.utils.sdk_discovery import DevEcoInfo

from Agent.compilation.models import CompileError, CompileResult

log = logging.getLogger(__name__)

# DevEco / etsdc compile-error patterns (all three formats match)
# Each entry: (pattern, file group, line group, col group, message group)
# 1. ERROR: D:\path\to\File.ets(15,5): ArkTS: Error message
# 2. ets:  file:///path/File.ets:15:5  ERROR Error message
# 3. hvigor 6.x real format (error code + description + At File:):
#    Error Message: <msg> At File: D:/path/File.ets:253:38
_ERROR_PATTERNS = [
    (re.compile(r"ERROR:\s+(.+?)\((\d+),(\d+)\):\s+(.+)", re.IGNORECASE), 1, 2, 3, 4),
    (re.compile(r"ets:\s+file:///(.+?):(\d+):(\d+)\s+ERROR\s+(.+)", re.IGNORECASE), 1, 2, 3, 4),
    (re.compile(r"Error Message:\s*(.+?)\s*At File:\s*(.+?):(\d+):(\d+)", re.IGNORECASE), 2, 3, 4, 1),
]


class ProjectCompiler:
    """Invoke hvigorw to compile an ArkUI project directory."""

    def __init__(self, deveco_info: DevEcoInfo):
        self.deveco_info = deveco_info

    def compile(self, project_dir: Path) -> CompileResult:
        """Run hvigorw assembleHap and return structured result."""
        if not project_dir.is_dir():
            return CompileResult(success=False, errors=[], raw_output=f"Project dir not found: {project_dir}")

        cmd = self._build_command()
        env = self._build_env()

        log.info("Compiling: %s", " ".join(cmd))
        start = time.monotonic()

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(project_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            return CompileResult(success=False, raw_output="Compilation timed out (180s)")
        except FileNotFoundError as e:
            return CompileResult(success=False, raw_output=f"Command not found: {e}")

        duration = time.monotonic() - start
        # With text=True subprocess normally returns str, but on hvigorw's first cold
        # start stdout/stderr can be None and concatenating raises "can only
        # concatenate str (not NoneType)"; the None fallback removes that crash.
        output = (proc.stdout or "") + (proc.stderr or "")
        errors = self._parse_errors(output, project_dir)

        # Fallback: when hvigor fails but no structured error was parsed, pull the raw
        # ERROR lines so the fixer is not handed an empty list and silently no-ops.
        if proc.returncode != 0 and not errors:
            raw_lines = [
                ln.strip() for ln in output.splitlines()
                if re.search(r"\bERROR\b", ln, re.IGNORECASE)
            ]
            if raw_lines:
                errors.append(CompileError(
                    file_path="<build>",
                    line=0,
                    column=0,
                    message=" | ".join(raw_lines[:5]),
                ))

        success = proc.returncode == 0 and not errors

        log.info("Compilation %s (%.1fs, %d errors)", "passed" if success else "failed", duration, len(errors))
        if errors:
            for err in errors[:5]:
                log.info("  %s:%d:%d %s", err.file_path, err.line, err.column, err.message)

        return CompileResult(success=success, errors=errors, raw_output=output, duration_sec=duration)

    def _build_command(self) -> list[str]:
        hvigorw = str(self.deveco_info.hvigor_path) if self.deveco_info.hvigor_path else "hvigorw"
        # On Windows hvigorw is a .bat file; run it directly (running a .bat via node fails)
        if os.name == "nt" and not hvigorw.lower().endswith((".bat", ".exe", ".cmd")):
            hvigorw += ".bat"
        return [
            hvigorw,
            "--mode", "module",
            "-p", "module=entry",
            "assembleHap",
        ]

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        if self.deveco_info.oh_sdk_path:
            env["OHOS_SDK_HOME"] = str(self.deveco_info.oh_sdk_path)
            # hvigor validates DEVECO_SDK_HOME and it must point at the SDK root
            # (the directory holding openharmony/ and hms/)
            env.setdefault("DEVECO_SDK_HOME", str(Path(self.deveco_info.oh_sdk_path).parent))
        if self.deveco_info.node_path:
            env["NODE_HOME"] = str(self.deveco_info.node_path.parent)
        # Put DevEco toolchains on PATH
        extra_paths = []
        for p in (self.deveco_info.ohpm_path, self.deveco_info.hvigor_path, self.deveco_info.node_path):
            if p and p.parent.is_dir():
                extra_paths.append(str(p.parent))
        if extra_paths:
            env["PATH"] = os.pathsep.join(extra_paths) + os.pathsep + env.get("PATH", "")
        return env

    def _parse_errors(self, output: str, project_dir: Path) -> list[CompileError]:
        errors: list[CompileError] = []
        seen: set[tuple[str, int]] = set()

        for pattern, fg, lg, cg, mg in _ERROR_PATTERNS:
            for m in pattern.finditer(output):
                file_path = m.group(fg).replace("\\", "/")
                line = int(m.group(lg))
                column = int(m.group(cg))
                message = m.group(mg).strip()

                # Normalize to relative path
                try:
                    rel = Path(file_path).relative_to(project_dir)
                    file_path = str(rel).replace("\\", "/")
                except (ValueError, OSError):
                    pass

                key = (file_path, line, column)
                if key not in seen:
                    seen.add(key)
                    errors.append(CompileError(file_path=file_path, line=line, column=column, message=message))

        return errors
