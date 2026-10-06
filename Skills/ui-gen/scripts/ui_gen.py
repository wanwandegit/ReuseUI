#!/usr/bin/env python3
"""ui-gen skill entry point: wraps Agent/workflow/cli.py to run the full pipeline.

Design file (.sketch plus a PNG screenshot) to ArkTS code:
    parsing → matching → tree-abstract → code-gen → compilation

Usage (from any directory):
    python ui_gen.py --sketch <design.sketch> --image <screenshot.png> [--output <dir>] [--debug]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# This script sits at <project root>/Skills/ui-gen/scripts/ui_gen.py, three levels below the root
_SCRIPT_DIR = Path(__file__).resolve().parent
_ROOT = _SCRIPT_DIR.parent.parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description="设计稿 → ArkTS 代码生成（完整流水线）")
    parser.add_argument("--sketch", required=True, help=".sketch 设计稿文件路径")
    parser.add_argument("--image", required=True, help="设计稿截图 PNG 路径")
    parser.add_argument("--output", default="output", help="输出目录（默认 output）")
    parser.add_argument("--debug", action="store_true", help="调试模式（保存中间产物、详细日志）")
    args = parser.parse_args()

    # Validate inputs up front: fail fast instead of erroring out late in the run
    sketch = Path(args.sketch)
    image = Path(args.image)
    if not sketch.is_file():
        print(f"[ui-gen] 错误: sketch 文件不存在: {sketch}", file=sys.stderr)
        sys.exit(1)
    if not image.is_file():
        print(f"[ui-gen] 错误: image 文件不存在: {image}", file=sys.stderr)
        sys.exit(1)

    cmd = [
        sys.executable, "-m", "Agent.workflow.cli",
        "--sketch", str(sketch),
        "--image", str(image),
        "--mode", "full",
        "--output", args.output,
    ]
    if args.debug:
        cmd.append("--debug")

    print(f"[ui-gen] 项目根: {_ROOT}")
    print(f"[ui-gen] 输出目录: {args.output}")
    print(f"[ui-gen] 运行: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(_ROOT), check=True)


if __name__ == "__main__":
    main()
