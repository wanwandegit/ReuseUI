"""Custom component library registration CLI.

One command brings a custom component library into the knowledge graph system:
    type detection -> a source adapter generates doc-spec Markdown
                   -> subprocesses run build_layered_graph / neo4j_import /
                      embedding_ingest, with NAMESPACE=custom:<lib> and a
                      separate GRAPH_NAME injected to isolate libraries
                   -> update the custom_libs.json registry (component names and
                      the list of overridden official components)

Extraction is LLM distillation only (`distill_adapter`); the LLM is the sole
extraction and semantic engine. `arkts`, `dts`, `html`, and `generic` (any
language) all go through distillation. `md` is already a doc-spec document, so it
is copied rather than extracted, through `markdown_adapter`. Discovery for generic
libraries falls back through manifest, then index/export, then the LLM
(`distill/discovery.py`), and stays reference-only.

The shipped component library is registered as `vcl` (namespace `custom:vcl`).

Usage (from RAG_System/):
    python data_pipeline/register_lib.py \
        --source D:\\...\\advanced_ui_component --name advanced_ui [--override-check]
    python data_pipeline/register_lib.py --source D:\\...\\mylib --name mylib --type dts

Notes:
- NAMESPACE is forced to custom:<lib>; it is the only key for cross-library
  isolation, so never omit it.
- The build scripts call os.getenv at module top level, so they must run as a
  subprocess with an injected env; changing os.environ and importing them in this
  process does not work.
- Generated docs contain no images, so figure_embed is not needed; if a library
  ships Markdown with images, run figure_embed separately afterwards.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

# Paths: this script lives under RAG_System/data_pipeline/
_PIPELINE_DIR = Path(__file__).resolve().parent
_RAG_ROOT = _PIPELINE_DIR.parent          # RAG_System/
_PROJECT_ROOT = _RAG_ROOT.parent          # ReuseUI/
for _p in (str(_RAG_ROOT), str(_PIPELINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Load .env with the project root overriding and RAG_System not overriding,
# matching how kg_server loads it.
_loaded = False
for _env, _ov in ((_PROJECT_ROOT / ".env", True), (_RAG_ROOT / ".env", False)):
    if _env.exists():
        load_dotenv(_env, override=_ov)
        _loaded = True
if not _loaded:
    print("[warn] 未找到 .env，环境变量可能不完整")

from data_pipeline.adapters import markdown_adapter, registry  # noqa: E402


def detect_type(src: Path) -> str:
    if list(src.rglob("source/*.ets")) or list(src.rglob("*.ets")):
        return "arkts"
    if list(src.rglob("*.d.ts")):
        return "dts"
    if list(src.rglob("*.html")) or list(src.rglob("*.htm")):
        return "html"
    # generic (source in any language) takes priority over md, so a Vue or React
    # repository is not classified as md just because it ships a README.md.
    from data_pipeline.adapters.distill import languages
    has_md = False
    has_generic = False
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() in (".md", ".markdown"):
            has_md = True
            continue
        if languages.is_generic_source_file(p):
            has_generic = True
    if has_generic:
        return "generic"
    if has_md:
        return "md"
    return "generic"


def run_adapter(lib_type: str, src: Path, out: Path, import_base: str, include: list = None,
                manifest: str = "") -> list:
    """Run a source adapter to produce doc-spec Markdown.

    arkts, dts, html, and generic all use LLM distillation (`distill_adapter`):
    the LLM is the sole extraction and semantic engine, source anchoring is
    strictly validated, and a component that fails is skipped rather than filled
    in by a rule-based fallback. `md` is copied rather than extracted, through
    `markdown_adapter`. Non-ArkTS libraries (html, generic) stay reference-only.
    For generic libraries, discovery falls back through manifest, then
    index/export, then the LLM (see distill/discovery).
    """
    if lib_type == "md":
        return markdown_adapter.run(src, out, include=include)
    from data_pipeline.adapters import distill_adapter
    return distill_adapter.run(src, out, import_base, include=include,
                               lang=lib_type, manifest=manifest)


def build_env(lib_name: str, namespace: str, docs_out: Path) -> dict:
    """Build the subprocess env: copy os.environ and inject this library's settings."""
    graph_name = f"arkui-{lib_name}"
    env = dict(os.environ)
    env.update({
        "DOCS_ROOT": str(docs_out),
        "README_FILE": "Readme-CN.md",
        "GRAPH_NAME": graph_name,
        "GRAPH_DIR": "data_pipeline/graph_data",
        "NAMESPACE": namespace,
        "CSV_DIR": str(_RAG_ROOT / "data_pipeline" / "graph_data" / graph_name / "structure_csv"),
    })
    return env


def run_pipeline(env: dict, steps: list[str]) -> bool:
    for script in steps:
        print(f"\n=== 运行 {script} ===")
        r = subprocess.run([sys.executable, script], env=env, cwd=_RAG_ROOT)
        if r.returncode != 0:
            print(f"[FAIL] {script} (rc={r.returncode})")
            return False
        print(f"[OK] {script}")
    return True


def reset_namespace(namespace: str, lib_name: str = "", collection_name: str = "docs") -> None:
    """Delete a namespace's old data (Neo4j nodes, ChromaDB vectors, and the
    graph_data cache) so re-registering a library leaves no stale records."""
    try:
        from neo4j import GraphDatabase
        driver = GraphDatabase.driver(
            os.getenv("NEO4J_URI", ""),
            auth=(os.getenv("NEO4J_USERNAME", ""), os.getenv("NEO4J_PASSWORD", "")),
        )
        with driver.session() as s:
            r = s.run("MATCH (n) WHERE n.namespace = $ns DETACH DELETE n RETURN count(n) AS c", ns=namespace)
            print(f"[reset] Neo4j 删除 {r.single()['c']} 个 {namespace} 节点")
        driver.close()
    except Exception as e:
        print(f"[warn] Neo4j 清理失败: {e}")

    try:
        import chromadb
        from src.config.settings import settings
        client = chromadb.PersistentClient(path=settings.vector_db_abs)
        try:
            col = client.get_collection(name=collection_name)
            ids = col.get(where={"namespace": namespace}, include=[])["ids"]
            if ids:
                col.delete(ids=ids)
            print(f"[reset] ChromaDB 删除 {len(ids)} 条 {namespace} 向量")
        except Exception:
            print(f"[reset] ChromaDB 集合 '{collection_name}' 中无 {namespace} 数据")
    except Exception as e:
        print(f"[warn] ChromaDB 清理失败: {e}")

    # Clear the graph_data cache so build_layered_graph does not re-import stale
    # data on the next run.
    if lib_name:
        graph_dir = _RAG_ROOT / "data_pipeline" / "graph_data" / f"arkui-{lib_name}"
        if graph_dir.exists():
            import shutil
            shutil.rmtree(graph_dir)
            print(f"[reset] 已删除 graph_data 缓存: {graph_dir}")


def unregister(lib_name: str) -> None:
    """Unregister a custom library: clear its data, delete its docs and graph
    artifacts, and remove it from the registry."""
    namespace = f"custom:{lib_name}"
    reset_namespace(namespace, lib_name=lib_name)

    docs_dir = _RAG_ROOT / "data_pipeline" / "docs" / "custom" / lib_name
    if docs_dir.exists():
        shutil.rmtree(docs_dir)
        print(f"[unregister] 已删除文档目录: {docs_dir}")
    graph_dir = _RAG_ROOT / "data_pipeline" / "graph_data" / f"arkui-{lib_name}"
    if graph_dir.exists():
        shutil.rmtree(graph_dir)
        print(f"[unregister] 已删除图谱产物: {graph_dir}")

    reg = registry.load_registry()
    before = len(reg.get("libraries", []))
    reg["libraries"] = [lib for lib in reg.get("libraries", []) if lib.get("name") != lib_name]
    registry.save_registry(reg)
    print(f"[unregister] 注册表条目数: {before} → {len(reg['libraries'])}")
    print(f"[OK] 已注销库 '{lib_name}'")


def update_registry(lib_name: str, namespace: str, source: str, components: list, overrides: list, include: list = None) -> None:
    reg = registry.load_registry()
    reg["libraries"] = [lib for lib in reg.get("libraries", []) if lib.get("name") != lib_name]
    reg["libraries"].append({
        "name": lib_name,
        "namespace": namespace,
        "source": source,
        "components": sorted(set(components)),
        "overrides_official": sorted(set(overrides)),
        "include": sorted(set(include or [])),
    })
    registry.save_registry(reg)
    print(f"[OK] 注册表已更新: {registry.DEFAULT_REGISTRY_PATH}")


def main() -> None:
    p = argparse.ArgumentParser(description="把自定义组件库注册进知识图谱体系")
    p.add_argument("--source", help="组件库源码根目录（--unregister 时不需要）")
    p.add_argument("--name", required=True, help="库名（如 advanced_ui），命名空间为 custom:<name>")
    p.add_argument("--type", choices=["auto", "arkts", "dts", "html", "md", "generic"], default="auto",
                   help="源类型（默认 auto 检测）；arkts/dts/html/generic 统一走 LLM 蒸馏，md 直接复制；"
                        "generic=任意语言兜底（发现走 manifest/LLM，reference-only）")
    p.add_argument("--manifest", default="",
                   help="generic 库组件清单（JSON {\"components\":[...]} 或逐行名单），跳过 LLM 发现（0 LLM）")
    p.add_argument("--import-base", default="",
                   help="生成 import 语句的模块前缀（默认按类型：arkts=@ohos.<库名>, dts=@ohos.arkui, html/md=留空 reference-only）")
    p.add_argument("--override-check", action="store_true",
                   help="查 Neo4j 现有 DocEntity，检测与官方同名的覆盖组件")
    p.add_argument("--no-build", action="store_true",
                   help="仅生成文档+更新注册表，不跑 build/import/embed")
    p.add_argument("--reset", action="store_true",
                   help="重新注册前清理该命名空间旧数据（Neo4j 节点 + ChromaDB 向量）")
    p.add_argument("--unregister", action="store_true",
                   help="注销库（配合 --name）：清数据 + 删文档/图谱产物 + 移除注册表")
    p.add_argument("--include", default="",
                   help="手动补录组件名单（逗号分隔），强制保留启发式过滤漏掉的组件，如 SubNavigation")
    args = p.parse_args()

    if args.unregister:
        unregister(args.name)
        sys.exit(0)

    if not args.source:
        raise SystemExit("注册库需要 --source 指定源码目录")
    src = Path(args.source)
    if not src.exists():
        raise SystemExit(f"源码目录不存在: {src}")

    lib_name = args.name.strip()

    # Manual component list: the command-line --include wins; if it is absent,
    # keep the list already stored in the registry so repeated runs are idempotent.
    include = [n.strip() for n in args.include.split(",") if n.strip()]
    if not include:
        existing = registry.load_registry()
        for lib in existing.get("libraries", []):
            if lib.get("name") == lib_name:
                include = list(lib.get("include", []) or [])
                break

    namespace = f"custom:{lib_name}"
    docs_out = _RAG_ROOT / "data_pipeline" / "docs" / "custom" / lib_name

    lib_type = args.type if args.type != "auto" else detect_type(src)
    print(f"[info] 类型检测: {lib_type}，docs 输出: {docs_out}")

    # Default import_base per type: arkts=@ohos.<lib name>, dts=@ohos.arkui.
    # Non-ArkTS languages such as html stay empty because they are reference-only
    # and generation never copy-imports them.
    if lib_type == "arkts":
        import_base = args.import_base or f"@ohos.{lib_name}"
    elif lib_type == "dts":
        import_base = args.import_base or "@ohos.arkui"
    else:
        import_base = args.import_base or ""
    components = run_adapter(lib_type, src, docs_out, import_base, include=include,
                             manifest=args.manifest)
    print(f"[OK] adapter 生成 {len(components)} 个组件文档（LLM 蒸馏）")
    if not components:
        raise SystemExit("未生成任何组件，终止")

    # Check source consistency: every component must have a defining declaration
    # in some source file. A component in a multi-component file (for example
    # SectionHeader.ets also defines ContentCardRow) has no .ets file of its own,
    # so it is verified by searching the file contents.
    if lib_type in ("arkts", "html", "generic"):
        if lib_type == "generic":
            # Any language: weak anchoring on a word-boundary token, the same rule
            # as distill/discovery._is_token.
            from data_pipeline.adapters.distill import languages as _langs
            src_contents = {}
            for p in sorted(src.rglob("*")):
                if not (p.is_file() and _langs.is_generic_source_file(p)):
                    continue
                try:
                    txt = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "\x00" in txt:
                    continue
                src_contents[p] = txt
        else:
            # Target file extensions (arkts: .ets; html: .html/.htm).
            target_exts = (".ets",) if lib_type == "arkts" else (".html", ".htm")
            src_contents = {}
            for p in sorted(src.rglob("*")):
                if p.is_file() and p.suffix in target_exts:
                    try:
                        src_contents[p] = p.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        pass

        validated = []
        for comp in components:
            if lib_type == "arkts":
                # ArkTS component declaration forms, matching
                # distill/index._discover_decls:
                #   - a struct or class decorated with @Component / @CustomDialog
                #     (export optional)
                #   - an export function decorated with @Builder
                #   - a bare struct, class, or function; export is optional, so a
                #     declaration such as `struct VvPieIcon` without export is
                #     still matched
                decl_re = re.compile(
                    rf"(?:@(?:Component|CustomDialog)\b[^@]*(?:struct|class)\s+{comp}\b"
                    rf"|@Builder\b[^@]*\bfunction\s+{comp}\b"
                    rf"|(?:export\s+)?(?:struct|class|function)\s+{comp}\b)"
                )
            elif lib_type == "html":
                decl_re = re.compile(
                    rf"(?:customElements\.define\s*\(\s*['\"]{comp}['\"]|<{comp}\b)"
                )
            else:  # generic: weak anchoring on a word-boundary token
                decl_re = re.compile(rf"(?<![\w$]){re.escape(comp)}(?![\w$])")
            found = any(decl_re.search(content) for content in src_contents.values())
            if not found:
                print(f"[warn] 组件 {comp} 在源目录中不存在（仅 {comp}.md），跳过注册")
                continue
            validated.append(comp)
        if len(validated) < len(components):
            print(f"[info] 源文件一致性检查: {len(components)} → {len(validated)} 个组件通过")
            components = validated
            if not components:
                raise SystemExit("无组件通过源文件一致性检查，终止")

    # Override detection (components sharing a name with an official one)
    overrides = []
    if args.override_check:
        try:
            from neo4j import GraphDatabase
            driver = GraphDatabase.driver(
                os.getenv("NEO4J_URI", ""),
                auth=(os.getenv("NEO4J_USERNAME", ""), os.getenv("NEO4J_PASSWORD", "")),
            )
            with driver.session() as s:
                overrides = registry.detect_overrides(components, s)
            driver.close()
            print(f"[info] 覆盖官方组件: {overrides or '无'}")
        except Exception as e:
            print(f"[warn] 覆盖检测失败（Neo4j 未启动?）: {e}")

    if args.reset:
        reset_namespace(namespace, lib_name=lib_name)

    if not args.no_build:
        # build_layered_graph.py does not create its output directory (GRAPH_DIR/GRAPH_NAME)
        graph_out = _RAG_ROOT / "data_pipeline" / "graph_data" / f"arkui-{lib_name}"
        graph_out.mkdir(parents=True, exist_ok=True)
        env = build_env(lib_name, namespace, docs_out)
        ok = run_pipeline(env, [
            "data_pipeline/build_layered_graph.py",
            "data_pipeline/neo4j_import.py",
            "data_pipeline/embedding_ingest.py",
        ])
        if not ok:
            raise SystemExit("构建/导入/入库失败，注册表未更新")

    update_registry(lib_name, namespace, str(src), components, overrides, include=include)
    print(f"\n完成！库 '{lib_name}' 已注册（namespace={namespace}）。")
    print("验证: python Skills/kg-query/scripts/kg_query.py \"<组件> 属性\" --lib", lib_name)


if __name__ == "__main__":
    main()
