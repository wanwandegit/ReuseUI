"""Final run report. On process exit it writes three blocks of statistics to the end of agent.log:

1. timing (per-stage durations)
2. LLM token usage (stage x model)
3. component-library usage (official / custom library / LLM-generated)

Modules accumulate data at run time through the matching record_* functions, and
atexit triggers log_final_report() to emit it. Any entry point (workflow / rag / fix)
carries the report out automatically on exit.
"""

from __future__ import annotations

import atexit
import logging
from threading import Lock

log = logging.getLogger(__name__)

# ── Accumulated data ──────────────────────────────────────────

# usage: (label, model) -> aggregated row
_usage: dict[tuple[str, str], dict] = {}
# Claude CLI result.modelUsage: (label, actual backend model) -> totals over all internal calls.
# Kept separate from result.usage, which usually reflects only the outer / primary call.
_model_usage: dict[tuple[str, str], dict] = {}
# timing: {"total": float, "stages": {stage name: seconds}}
_timing: dict = {}
# components: {"official": {...}, "custom_lib": {...}, "generated": {...}}
_components: dict = {}
_lock = Lock()

_USAGE_KEYS = (
    "input_tokens", "output_tokens",
    "cache_read_input_tokens", "cache_creation_input_tokens", "total_tokens",
)
_MODEL_USAGE_FIELD_MAP = {
    "input_tokens": "inputTokens",
    "output_tokens": "outputTokens",
    "cache_read_input_tokens": "cacheReadInputTokens",
    "cache_creation_input_tokens": "cacheCreationInputTokens",
}


def record_usage(entry: dict) -> None:
    """Accumulate one LLM call. entry: {label, model, provider, usage, metadata}"""
    usage = entry.get("usage") or {}
    metadata = entry.get("metadata") or {}
    label = entry.get("label", "?")
    model = entry.get("model", "?")
    with _lock:
        agg = _usage.setdefault((label, model), {
            "calls": 0,
            **{k: 0 for k in _USAGE_KEYS},
            "num_turns": 0,
            "duration_ms": 0,
            "duration_api_ms": 0,
            "total_cost_usd": 0.0,
            "backend_models": set(),
        })
        agg["calls"] += 1
        for k in _USAGE_KEYS:
            agg[k] += int(usage.get(k, 0) or 0)
        for key in ("num_turns", "duration_ms", "duration_api_ms"):
            try:
                agg[key] += int(metadata.get(key, 0) or 0)
            except (TypeError, ValueError):
                pass
        try:
            agg["total_cost_usd"] += float(metadata.get("total_cost_usd", 0) or 0)
        except (TypeError, ValueError):
            pass
        backend_model = metadata.get("model")
        if backend_model:
            agg["backend_models"].add(str(backend_model))
        model_usage = metadata.get("modelUsage")
        if isinstance(model_usage, dict):
            agg["backend_models"].update(str(name) for name in model_usage)
            for backend_model, raw in model_usage.items():
                if not isinstance(raw, dict):
                    continue
                model_agg = _model_usage.setdefault((label, str(backend_model)), {
                    "outer_calls": 0,
                    **{key: 0 for key in _MODEL_USAGE_FIELD_MAP},
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                })
                model_agg["outer_calls"] += 1
                for normalized, source in _MODEL_USAGE_FIELD_MAP.items():
                    try:
                        value = int(raw.get(source, 0) or 0)
                    except (TypeError, ValueError):
                        value = 0
                    model_agg[normalized] += value
                    model_agg["total_tokens"] += value
                try:
                    model_agg["cost_usd"] += float(raw.get("costUSD", 0) or 0)
                except (TypeError, ValueError):
                    pass


def record_timing(stage_times: dict, total: float) -> None:
    """Accumulate per-stage durations. stage_times: {stage name: seconds}"""
    with _lock:
        _timing["stages"] = dict(stage_times)
        _timing["total"] = total


def record_components(component_report: dict) -> None:
    """Accumulate component-library usage. component_report: track_component_usage(...).to_dict()"""
    with _lock:
        _components.update(component_report)


# ── Summary output ────────────────────────────────────────────

def _fmt_dur(s: float) -> str:
    if s >= 60:
        return f"{s/60:.1f}min ({s:.1f}s)"
    return f"{s:.1f}s"


def _print_usage_section() -> None:
    if not _usage:
        return
    log.info("")
    log.info("  -- LLM token 消耗（阶段 × 模型） --")
    log.info(
        "  %-16s | %-28s | %s | %s | %s | %s | %s | %s | %s | %s",
        "阶段", "模型", "次数", "输入", "输出", "缓存读", "缓存写", "总计", "CLI轮次", "耗时",
    )
    log.info("  " + "-" * 132)
    grand = {
        "calls": 0,
        **{k: 0 for k in _USAGE_KEYS},
        "num_turns": 0,
        "duration_ms": 0,
        "duration_api_ms": 0,
        "total_cost_usd": 0.0,
        "backend_models": set(),
    }
    for (label, model), agg in sorted(_usage.items()):
        log.info(
            "  %-16s | %-28s | %4d | %8d | %8d | %8d | %8d | %9d | %7d | %7.1fs",
            label, model, agg["calls"], agg["input_tokens"], agg["output_tokens"],
            agg["cache_read_input_tokens"], agg["cache_creation_input_tokens"],
            agg["total_tokens"], agg["num_turns"], agg["duration_ms"] / 1000,
        )
        for key in grand:
            if key == "backend_models":
                grand[key].update(agg[key])
            else:
                grand[key] += agg[key]
    log.info("  " + "-" * 132)
    log.info(
        "  %-16s | %-28s | %4d | %8d | %8d | %8d | %8d | %9d | %7d | %7.1fs",
        "合计", "（全部模型）", grand["calls"], grand["input_tokens"],
        grand["output_tokens"], grand["cache_read_input_tokens"],
        grand["cache_creation_input_tokens"], grand["total_tokens"],
        grand["num_turns"], grand["duration_ms"] / 1000,
    )
    if grand["backend_models"]:
        log.info("  CLI 实际模型: %s", ", ".join(sorted(grand["backend_models"])))
    if grand["total_cost_usd"]:
        log.info("  CLI 报告成本: $%.6f", grand["total_cost_usd"])

    if _model_usage:
        log.info("")
        log.info("  -- CLI modelUsage（底层模型累计，含内部辅助调用） --")
        model_grand = {
            "outer_calls": 0,
            **{key: 0 for key in _MODEL_USAGE_FIELD_MAP},
            "total_tokens": 0,
            "cost_usd": 0.0,
        }
        for (label, backend_model), agg in sorted(_model_usage.items()):
            log.info(
                "  %-16s | %-28s | 出现%3d次 | 输入%8d | 输出%8d | 缓存读%8d | 总计%9d | $%.6f",
                label, backend_model, agg["outer_calls"], agg["input_tokens"],
                agg["output_tokens"], agg["cache_read_input_tokens"],
                agg["total_tokens"], agg["cost_usd"],
            )
            for key in model_grand:
                model_grand[key] += agg[key]
        log.info(
            "  %-16s | %-28s | 出现%3d次 | 输入%8d | 输出%8d | 缓存读%8d | 总计%9d | $%.6f",
            "合计", "（全部底层模型）", model_grand["outer_calls"],
            model_grand["input_tokens"], model_grand["output_tokens"],
            model_grand["cache_read_input_tokens"], model_grand["total_tokens"],
            model_grand["cost_usd"],
        )


def _count_components(cat: dict) -> tuple[int, int]:
    """Return (number of component kinds, total call count)."""
    kinds = len(cat)
    calls = sum(v.get("count", 0) for v in cat.values())
    return kinds, calls


def _print_component_section() -> None:
    if not _components:
        return
    log.info("")
    log.info("  -- 组件库使用统计 --")
    labels = {
        "official": "官方 ArkUI 组件",
        "custom_lib": "自定义库组件",
        "generated": "LLM 生成组件",
    }
    total_kinds = total_calls = 0
    for key, label in labels.items():
        kinds, calls = _count_components(_components.get(key, {}))
        total_kinds += kinds
        total_calls += calls
        log.info("  %-16s: %3d 种, %4d 次调用", label, kinds, calls)
    log.info("  %-16s: %3d 种, %4d 次调用", "合计", total_kinds, total_calls)
    # When a custom library was hit, list its library names and components
    custom = _components.get("custom_lib", {})
    if custom:
        log.info("  自定义库组件明细:")
        for name, v in sorted(custom.items()):
            log.info("    - %s ×%d", name, v.get("count", 0))


def log_final_report() -> None:
    """Emit the combined run report (at the end of agent.log)."""
    if not (_timing or _usage or _components):
        return
    log.info("")
    log.info("=" * 94)
    log.info("运行报告")
    log.info("=" * 94)

    # 1. timing
    if _timing:
        log.info("")
        log.info("  -- 时间统计 --")
        total = _timing.get("total", 0)
        log.info("  总用时: %s", _fmt_dur(total))
        for stage, t in (_timing.get("stages", {}) or {}).items():
            pct = t / total * 100 if total > 0 else 0
            log.info("    - %-14s: %s (%d%%)", stage, _fmt_dur(t), pct)

    # 2. token usage
    _print_usage_section()

    # 3. component-library usage
    _print_component_section()

    log.info("=" * 94)


# Emitted automatically on process exit (at the end of agent.log)
atexit.register(log_final_report)
