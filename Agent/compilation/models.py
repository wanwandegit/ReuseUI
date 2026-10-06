"""Data models for compilation stage."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CompileError:
    file_path: str
    line: int
    column: int
    message: str
    error_code: str = ""


@dataclass
class CompileResult:
    success: bool
    errors: list[CompileError] = field(default_factory=list)
    raw_output: str = ""
    duration_sec: float = 0.0


@dataclass
class FixResult:
    fixed: bool
    remaining_errors: list[CompileError] = field(default_factory=list)
    iterations: int = 0


@dataclass
class CompileState:
    result: CompileResult | None = None
    fix_result: FixResult | None = None
    final_code: dict[str, str] = field(default_factory=dict)
