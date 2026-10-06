"""Agent CLI entry point.

The command-line interface supports two run modes:
- full: run the whole pipeline from a .sketch file
- from_tagged: start from an already tagged JSON and skip parsing and matching

Examples:
  python -m Agent.workflow.cli --sketch xxx.sketch --image xxx.png --mode full --output ./output
  python -m Agent.workflow.cli --mode from_tagged --tagged-json tagged_tree.json --output ./output
  python -m Agent.workflow.cli --sketch xxx.sketch --mode full --output ./output

Debug logging, canonical matching units and family rescue in production mode are on
by default; the same-named flags keep older scripts working.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from Agent.config import settings
from Agent.utils.logger import setup_logging
from Agent.workflow.engine import UIWorkflow


def main():
    parser = argparse.ArgumentParser(description="HarmonyOS ArkUI Agent 引擎")
    parser.add_argument("--sketch", type=str, help=".sketch 文件路径")
    parser.add_argument("--image", type=str, help="可选设计稿截图；缺失时使用 Sketch preview 或结构合成图")
    parser.add_argument(
        "--mode",
        type=str,
        default="full",
        choices=["full", "from_tagged"],
        help="运行模式：full（从 sketch 开始）| from_tagged（从已标注 JSON 开始）",
    )
    parser.add_argument("--tagged-json", type=str, help="已标注的 JSON 路径（from_tagged 模式）")
    parser.add_argument("--output", type=str, default="output", help="输出目录")
    parser.add_argument("--debug", action="store_true", help="调试模式（保存中间产物、详细日志）")
    parser.add_argument(
        "--matching-unit",
        action="store_true",
        help="full 模式启用 canonical MatchingUnit：实例级组件匹配 + 实例级 generation",
    )
    parser.add_argument(
        "--family-rescue-production",
        action="store_true",
        help="force the LLM semantic-family rescue on and write accepted results into the official matching output",
    )
    parser.add_argument(
        "--generation-mode",
        choices=["page", "node", "hybrid"],
        help="生成模式：page 整页 | node 节点分治（默认）| hybrid 整页优先自动回退",
    )

    args = parser.parse_args()

    # --debug overrides settings.debug_mode
    if args.debug:
        settings.debug_mode = True
    if args.matching_unit:
        settings.matching_unit_enabled = True
    if args.family_rescue_production:
        settings.decision_family_rescue_enabled = True
        settings.decision_family_rescue_production = True
    if args.generation_mode:
        settings.generation_mode = args.generation_mode

    # Set up logging: write to a file in debug mode
    log_file = ""
    if settings.debug_mode:
        from pathlib import Path
        log_path = Path(args.output) / "agent.log"
        log_path.parent.mkdir(exist_ok=True, parents=True)
        log_file = str(log_path)

    setup_logging(log_file=log_file, debug=settings.debug_mode)
    log = logging.getLogger(__name__)

    if args.mode == "full" and not args.sketch:
        parser.error("full 模式需要 --sketch 参数；--image 可选")
    if args.mode == "from_tagged" and not args.tagged_json:
        parser.error("from_tagged 模式需要 --tagged-json 参数")

    workflow = UIWorkflow(config=settings)

    try:
        result = asyncio.run(
            workflow.run(
                sketch_path=args.sketch or "",
                design_image_path=args.image or "",
                mode=args.mode,
                tagged_json_path=args.tagged_json or "",
                output_dir=args.output,
            )
        )
    except Exception as e:
        log.error("工作流执行失败: %s", e, exc_info=True)
        print(f"工作流执行失败: {e}", file=sys.stderr)
        sys.exit(1)

    if result.generated_code:
        print(f"\n代码生成完成！输出目录: {args.output}")
        if result.generation_mode_used:
            print(f"实际生成模式: {result.generation_mode_used}")
        print(f"生成代码长度: {len(result.generated_code)} 字符")
        if result.errors.has_errors():
            print(f"警告: {result.errors.to_dict()}")
    else:
        print("代码生成失败", file=sys.stderr)
        if result.errors.has_errors():
            for category, msgs in result.errors.to_dict().items():
                for msg in msgs:
                    print(f"  - [{category}] {msg}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
