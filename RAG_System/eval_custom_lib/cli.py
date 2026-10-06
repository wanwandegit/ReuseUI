"""CLI entry point.

Subcommands:
  dataset     list evaluation cases (no LLM or network; verifies dataset completeness)
  prepare     prepare the source tree and print the registration command (run once)
  extraction  Layer 1: doc-spec MD vs source API (needs the library registered)
  retrieval   Layer 2: kg_query --lib hit rate (needs kg_server and a registered library)
  generation  Layer 3: score code from retrieval info (needs LLM, kg_server, registered lib)
  all         run all three layers and aggregate the report
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import dataset, eval_extraction, eval_retrieval, eval_generation, report


def _cmd_dataset(args) -> None:
    cases = dataset.load_cases(group=args.group, limit=args.limit)
    print(f"共 {len(cases)} 个用例（来自 {dataset._CATALOG}）")
    for c in cases:
        print(f"  - {c.component:28s} [{c.group}/{c.category}]  src={'Y' if c.source_path else 'N'}"
              f" preview={len(c.preview_paths)}")


def _cmd_prepare(args) -> None:
    src_dir = dataset.prepare_source(lib_name=args.lib)
    print(f"[OK] 源码预备完成：{src_dir}/source/")
    print("\n注册命令（在 RAG_System/ 下执行）：")
    print(f"  python data_pipeline/register_lib.py --source {src_dir} "
          f"--name {args.lib} --type arkts --reset --override-check")
    print("\n注册后再跑 extraction / retrieval / generation。")


def _cmd(args, runner, name: str) -> dict:
    return runner(lib_name=args.lib, group=args.group, limit=args.limit)


def _cmd_all(args) -> dict:
    out_dir = dataset.workdir() / f"out_{args.lib}"
    out_dir.mkdir(parents=True, exist_ok=True)
    rep = {"meta": {"lib": args.lib, "group": args.group or "all", "limit": args.limit}}
    if not args.skip_extraction:
        rep["extraction"] = eval_extraction.run(args.lib, args.group, args.limit)
    if not args.skip_retrieval:
        rep["retrieval"] = eval_retrieval.run(args.lib, args.group, args.limit)
    if not args.skip_generation:
        rep["generation"] = eval_generation.run(args.lib, args.group, args.limit, out_dir=out_dir)
    jp, mp = report.emit(rep, out_dir)
    print(f"\n[OK] 报告：{mp}\n        JSON：{jp}")
    _print_summary(rep)
    return rep


def _print_summary(rep: dict) -> None:
    for k in ("extraction", "retrieval", "generation"):
        blk = rep.get(k)
        if not blk:
            continue
        s = blk.get("summary", {})
        print(f"\n== {k} ==")
        for kk, vv in s.items():
            if kk not in ("layer", "lib", "namespace"):
                print(f"   {kk}: {vv}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m RAG_System.eval_custom_lib",
                                description="自定义组件库 提取+注册+生成 评估")
    # Global filter arguments: a parent parser inherited by each subcommand, so they
    # may appear on either side of it.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--lib", default=None,
                        help="库名（namespace=custom:<lib>）；缺省取 custom_libs.json 中登记的第一个库")
    common.add_argument("--group", default=None, help="按分组过滤（如 navigation）")
    common.add_argument("--limit", type=int, default=None, help="限制用例数（取前 N）")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("dataset", parents=[common], help="列出评估用例").set_defaults(func=_cmd_dataset)
    sub.add_parser("prepare", parents=[common], help="预备源码 + 给注册命令").set_defaults(func=_cmd_prepare)

    pe = sub.add_parser("extraction", parents=[common], help="Layer 1：提取质量")
    pe.set_defaults(func=lambda a: _cmd(a, eval_extraction.run, "extraction"))

    pr = sub.add_parser("retrieval", parents=[common], help="Layer 2：检索命中率")
    pr.add_argument("--use-llm", dest="use_llm", action="store_true",
                    help="关掉 KG_QUERY_NO_LLM，用 LLM 意图理解（更准但 ~30s/次，默认开规则层）")
    pr.set_defaults(use_llm=False)
    pr.set_defaults(func=lambda a: _cmd(a, lambda lib_name, group, limit: eval_retrieval.run(
        lib_name=lib_name, group=group, limit=limit, offline_no_llm=not a.use_llm), "retrieval"))

    pg = sub.add_parser("generation", parents=[common], help="Layer 3：生成代码评分")
    pg.set_defaults(func=lambda a: _cmd(a, lambda **kw: eval_generation.run(out_dir=dataset.workdir()/f"out_{a.lib}", **kw), "generation"))

    pa = sub.add_parser("all", parents=[common], help="跑全部三层并出报告")
    pa.add_argument("--skip-extraction", action="store_true")
    pa.add_argument("--skip-retrieval", action="store_true")
    pa.add_argument("--skip-generation", action="store_true")
    pa.set_defaults(func=_cmd_all)

    args = p.parse_args(argv)
    if not args.lib:
        args.lib = dataset.default_lib_name()
        if not args.lib:
            print("custom_libs.json 中没有已登记的组件库：先跑 prepare 并用 register_lib 注册，"
                  "或用 --lib 指定库名。", file=sys.stderr)
            return 2
    res = args.func(args)
    if isinstance(res, dict) and "summary" in res:
        # Single-layer commands also write a report.
        jp, mp = report.emit({res.get("summary", {}).get("layer", "result"): res},
                             dataset.workdir())
        print(f"\n[OK] 报告：{mp}")
        _print_summary({res.get("summary", {}).get("layer", "result"): res})
    return 0


if __name__ == "__main__":
    sys.exit(main())
