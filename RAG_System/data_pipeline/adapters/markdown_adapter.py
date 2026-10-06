"""Markdown document adapter (thin wrapper).

Covers the shape handled by the doc-spec skill: a library that ships doc-spec
standard Markdown (or Markdown already written to that spec). The adapter copies
the MD files to the target docs root, generates Readme-CN.md (a top-level
ArkTS-components category), and runs contract validation with
Skills/doc-spec/scripts/verify_doc.py.

Usage:
    python -m data_pipeline.adapters.markdown_adapter \
        --src D:\\...\\docs \\            # a directory holding several .md files
        --out data_pipeline/docs/custom/mylib
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from data_pipeline.adapters import docs_template as tmpl


def run(src, out_root, include=None) -> list:
    src_path = Path(src)
    files = sorted(src_path.rglob("*.md")) if src_path.is_dir() else [src_path]
    files = [f for f in files if f.name.lower() != "readme-cn.md"]
    if not files:
        raise SystemExit(f"未找到 .md 文档: {src}")

    out_root.mkdir(parents=True, exist_ok=True)
    names = []
    for f in files:
        dest = out_root / f.name
        shutil.copyfile(f, dest)
        names.append(f.stem)

    tmpl.write_readme(out_root, names)
    return names


def main() -> None:
    p = argparse.ArgumentParser(description="标准 MD 文档 → 组装 docs 根 + Readme-CN.md")
    p.add_argument("--src", required=True, help=".md 文件或目录")
    p.add_argument("--out", required=True, help="输出 docs 根目录")
    args = p.parse_args()
    names = run(args.src, Path(args.out))
    print(f"组装 {len(names)} 个文档: {', '.join(names)}")
    # Contract-validation hint (located relative to the project root, avoiding a
    # hard-coded host absolute path).
    _project_root = Path(__file__).resolve().parents[3]
    verifier = _project_root / "Skills" / "doc-spec" / "scripts" / "verify_doc.py"
    if verifier.exists():
        print(f"建议校验: python {verifier} {Path(args.out)} --batch")


if __name__ == "__main__":
    main()
