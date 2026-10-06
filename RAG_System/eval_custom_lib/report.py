"""Report aggregation: three-layer results → JSON and Markdown."""

from __future__ import annotations

import json
from pathlib import Path

from . import dataset


def emit(report: dict, out_dir: Path | None = None) -> tuple[Path, Path]:
    """Write the JSON and Markdown reports; return (json_path, md_path)."""
    out_dir = out_dir or dataset.workdir()
    out_dir.mkdir(parents=True, exist_ok=True)
    jp = out_dir / "eval_report.json"
    mp = out_dir / "eval_report.md"
    jp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    mp.write_text(_to_markdown(report), encoding="utf-8")
    return jp, mp


def _to_markdown(report: dict) -> str:
    lines = ["# 自定义组件库 提取+注册+生成 评估报告", ""]
    meta = report.get("meta", {})
    if meta:
        for k, v in meta.items():
            lines.append(f"- **{k}**: {v}")
        lines.append("")

    for layer_key in ("extraction", "retrieval", "generation"):
        blk = report.get(layer_key)
        if not blk:
            continue
        s = blk.get("summary", {})
        lines.append(f"## {s.get('layer', layer_key).capitalize()} 层")
        lines.append("")
        lines.append("| 指标 | 值 |")
        lines.append("|---|---|")
        for k, v in s.items():
            if k in ("layer", "lib", "namespace"):
                continue
            lines.append(f"| {k} | {v} |")
        lines.append("")

        # Generation-layer detail: list the cases with hallucinated properties
        if layer_key == "generation":
            bad = [d for d in blk.get("details", []) if d.get("hallucinated_props")]
            if bad:
                lines.append("### 有幻觉属性的用例")
                lines.append("")
                lines.append("| 组件 | 幻觉属性 | 缺失必填 | API保真 |")
                lines.append("|---|---|---|---|")
                for d in bad:
                    lines.append(f"| {d['component']} | {', '.join(d['hallucinated_props'])} | "
                                 f"{', '.join(d.get('missing_required', []))} | {d['api_fidelity']} |")
                lines.append("")
    return "\n".join(lines)
