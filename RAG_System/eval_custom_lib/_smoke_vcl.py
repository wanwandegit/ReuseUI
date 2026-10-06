"""vcl_smoke: per-component vs per-file distillation of VariantAdapters.ets, one file
holding 11 components.

Runs distill_adapter.run() in its component and file modes against a real LLM and uses
tree-sitter as the ground-truth oracle (scoring only; distillation itself never goes
through tree-sitter), comparing doc count and coverage/precision/kind.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJ = Path(r"{WORKSPACE}/ReuseUI")
RAG = PROJ / "RAG_System"
for p in (str(PROJ), str(RAG), str(RAG / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

from data_pipeline.adapters import distill_adapter  # noqa: E402
from data_pipeline.adapters.distill import index as di  # noqa: E402
from eval_custom_lib import scoring  # noqa: E402

SMOKE_FILE = sys.argv[1] if len(sys.argv) > 1 else "VariantAdapters.ets"
VARIANT = Path(r"{WORKSPACE}/reuseui-lib-src/visual_variant_component_library/entry/src/main/ets/components/variants") / SMOKE_FILE


def main() -> None:
    src_text = VARIANT.read_text(encoding="utf-8", errors="replace")
    decls = di._discover_decls(src_text)

    work = Path(tempfile.mkdtemp(prefix="vcl_smoke_"))
    src_dir = work / "source"
    src_dir.mkdir(parents=True)
    (src_dir / SMOKE_FILE).write_text(src_text, encoding="utf-8")
    print(f"[smoke] workdir: {work}")

    # Task list: run _discover_files over the single-file source dir (no re-exports)
    fi = distill_adapter._discover_files(src_dir, lang="arkts")
    task_names = [n for f in fi for n in f.names]
    print(f"[smoke] 文件声明 {len(decls)} 组件（含 {sum(1 for k in decls.values() if k == 'reexport')} re-export）；"
          f"任务列表 {len(task_names)} 组件：{task_names}")

    results = {}
    for mode in ("component", "file"):
        os.environ["AGENT_DISTILL_MODE"] = mode
        out = work / f"out_{mode}"
        out.mkdir()
        # Clear any leftover cache so the run starts cold
        names = distill_adapter.run(src_dir, out, import_base="@ohos.vcl", lang="arkts")
        results[mode] = {"out": out, "names": sorted(names)}
        print(f"[smoke] mode={mode} 生成 {len(names)} 个 doc：{sorted(names)}")

    # Scoring covers only components in the task list; re-exports have no local attr and are skipped
    print("\n=== 质量对比（ground-truth = tree-sitter oracle） ===")
    for mode in ("component", "file"):
        out = results[mode]["out"]
        rows = []
        for name in task_names:
            api = scoring.ground_truth_api(str(VARIANT), name)
            md = out / f"{name}.md"
            if not api.found:
                rows.append((name, "gt_missing", 0, 0, False))
                continue
            if not md.exists():
                rows.append((name, "doc_missing", 0, 0, False))
                continue
            ds = scoring.score_doc_vs_source(md, api, src_text)
            rows.append((name, "ok", ds.coverage, ds.precision, ds.kind_correct))
        ok = [r for r in rows if r[1] == "ok"]
        n = len(ok) or 1
        cov = sum(r[2] for r in ok) / n
        prec = sum(r[3] for r in ok) / n
        kind = sum(1 for r in ok if r[4]) / n
        missing = [r[0] for r in rows if r[1] == "doc_missing"]
        print(f"\n[{mode}] docs={len(results[mode]['names'])}, evaluated={len(ok)}, "
              f"mean_coverage={cov:.3f}, mean_precision={prec:.3f}, kind_correct={kind:.3f}")
        print(f"         doc_missing={missing}")
        for r in rows:
            print(f"    {r[0]:28s} {r[1]:12s} cov={r[2]:.3f} prec={r[3]:.3f} kind={'Y' if r[4] else 'N'}")

    # Print the output paths for manual inspection
    print(f"\n[smoke] 输出：\n  component -> {results['component']['out']}\n  file      -> {results['file']['out']}")


if __name__ == "__main__":
    main()
