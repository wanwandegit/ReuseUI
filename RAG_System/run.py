#!/usr/bin/env python3
"""Unified launcher for the RAG system

Usage:
  python run.py              # full startup (check, build, import, embed, API)
  python run.py --api-only   # start the API service only (assumes the graph is ready)
  python run.py --rebuild    # force a graph rebuild
  python run.py --cli        # interactive CLI mode
  python run.py --status     # check each component's status only

Environment requirement: a .env file (cp .env.example .env and fill in the configuration)
"""

import os
import subprocess
import sys
import time
from pathlib import Path

# ── Configuration ─────────────────────────────────────────────────────────

RAG_ROOT = Path(__file__).resolve().parent
os.chdir(RAG_ROOT)  # keep every path relative to RAG_System/

GRAPH_NAME = os.getenv("GRAPH_NAME", "arkui")
GRAPH_DIR = os.getenv("GRAPH_DIR")
if not GRAPH_DIR:
    raise SystemExit("GRAPH_DIR not set. Please configure it in .env")
CSV_DIR = Path(GRAPH_DIR) / GRAPH_NAME / "structure_csv"
NEO4J_URI = os.getenv("NEO4J_URI")
if not NEO4J_URI:
    raise SystemExit("NEO4J_URI not set. Please configure it in .env")


def run(cmd, desc="", check=True):
    print(f"  [{desc}] $ {' '.join(cmd)}")
    return subprocess.run(cmd, capture_output=False, check=check)


def is_neo4j_running():
    """Check whether Neo4j is reachable"""
    import socket
    host = NEO4J_URI.replace("bolt://", "").split(":")[0]
    port = int(NEO4J_URI.split(":")[-1]) if ":" in NEO4J_URI.replace("bolt://", "") else 7687
    try:
        s = socket.create_connection((host, port), timeout=2)
        s.close()
        return True
    except Exception:
        return False


def is_graph_built():
    """Check whether the graph CSV files have been generated"""
    return (CSV_DIR / "DocEntities.csv").exists()


def needs_graph_update():
    """Check whether the graph needs updating (GRAPH_NAME changed or the CSV is absent)"""
    stamp = Path(GRAPH_DIR) / GRAPH_NAME / ".graph_built"
    return not stamp.exists()


def check_status():
    print("=== RAG System Status ===")
    print(f"  Neo4j:     {'RUNNING' if is_neo4j_running() else 'STOPPED'} ({NEO4J_URI})")
    print(f"  Graph:     {'BUILT' if is_graph_built() else 'NOT BUILT'} ({GRAPH_NAME})")
    print(f"  GRAPH_DIR: {GRAPH_DIR}")
    print(f"  CSV_DIR:   {CSV_DIR}")
    print(f"  GRAPH_NAME:{GRAPH_NAME}")
    print(f"  VECTOR_DB: {os.getenv('VECTOR_DB_PATH', './vector_db')}")


def start_neo4j():
    """Start the local Neo4j if it is not running"""
    if is_neo4j_running():
        print("  Neo4j 已在运行")
        return True
    neo4j_home = os.getenv("NEO4J_HOME", "")
    if neo4j_home:
        print(f"  启动 Neo4j: {neo4j_home}")
        subprocess.Popen([f"{neo4j_home}/bin/neo4j.bat", "console"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        print("  未设置 NEO4J_HOME，尝试 docker compose...")
        # Docker fallback
        subprocess.run(["docker", "compose", "up", "neo4j", "-d"], check=False)
    # Wait for Neo4j
    for i in range(30):
        if is_neo4j_running():
            print("  Neo4j 启动成功")
            return True
        time.sleep(2)
    print("  Neo4j 启动超时")
    return False


def build_graph(force=False):
    if not force and is_graph_built() and not needs_graph_update():
        print("  图谱已就绪，跳过构建")
        return True
    print(f"  构建图谱: {GRAPH_NAME}...")
    r = subprocess.run([sys.executable, "data_pipeline/build_layered_graph.py"], check=False)
    if r.returncode != 0:
        print("  构建失败！")
        return False
    (Path(GRAPH_DIR) / GRAPH_NAME / ".graph_built").touch()
    print("  图谱构建完成")
    return True


def import_graph():
    if not is_neo4j_running():
        print("  Neo4j 未运行，跳过导入")
        return False
    print("  导入 Neo4j...")
    r = subprocess.run([sys.executable, "data_pipeline/neo4j_import.py"], check=False)
    return r.returncode == 0


def build_embeddings():
    print("  文本向量入库...")
    subprocess.run([sys.executable, "data_pipeline/embedding_ingest.py"], check=False)
    print("  图片向量入库...")
    subprocess.run([sys.executable, "data_pipeline/figure_embed.py"], check=False)
    return True


def start_api(port=None):
    port = port or os.getenv("API_PORT", "8088")
    print(f"\n  启动 API 服务: http://localhost:{port}")
    print(f"  Swagger UI: http://localhost:{port}/docs")
    import uvicorn
    uvicorn.run("src.api.app:app", host="0.0.0.0", port=int(port), log_level="info")


def start_cli():
    from src.rag_engine import RAGSystem
    import asyncio
    async def run_cli():
        rag = RAGSystem()
        await rag.initialize()
        print("\n欢迎使用 RAG 系统（输入 quit 退出）")
        print("-" * 60)
        while True:
            try:
                q = input("\n请输入问题: ").strip()
                if q.lower() in ("quit", "exit", "q"):
                    break
                if not q:
                    continue
                result = await rag.query(q)
                print(f"\n{'='*60}")
                print(f"检索: 向量 {result['vector_hits']} 条, 图谱 {result['graph_hits']} 条")
                print(f"意图: {result['intent']} (置信度 {result['intent_confidence']:.2f})")
                print("-" * 60)
                print(result['answer'])
                print("=" * 60)
            except KeyboardInterrupt:
                break
        await rag.close()
    asyncio.run(run_cli())


# ── Main ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="RAG System Launcher")
    p.add_argument("--status", action="store_true", help="检查状态")
    p.add_argument("--api-only", action="store_true", help="仅启动 API")
    p.add_argument("--rebuild", action="store_true", help="强制重建图谱")
    p.add_argument("--cli", action="store_true", help="交互式 CLI 模式")
    p.add_argument("--port", type=int, default=None, help="API 端口")
    args = p.parse_args()

    if args.status:
        check_status()
        sys.exit(0)

    print("=" * 60)
    print("  RAG System Launcher")
    print("=" * 60)

    if args.cli:
        if not is_neo4j_running():
            print("启动 Neo4j...")
            if not start_neo4j():
                print("Neo4j 启动失败")
                sys.exit(1)
        start_cli()
        sys.exit(0)

    if args.api_only:
        if not is_neo4j_running():
            print("启动 Neo4j...")
            start_neo4j()
        start_api(args.port)
        sys.exit(0)

    # Full pipeline
    print("\n[1/4] Neo4j")
    if not start_neo4j():
        print("Neo4j 启动失败，终止")
        sys.exit(1)

    print("\n[2/4] 图谱构建")
    if not build_graph(force=args.rebuild):
        sys.exit(1)

    print("\n[3/4] 数据导入")
    if not import_graph():
        print("Neo4j 导入失败")
        sys.exit(1)

    print("\n[4/4] 向量入库")
    build_embeddings()

    print("\n启动 API 服务...")
    start_api(args.port)
