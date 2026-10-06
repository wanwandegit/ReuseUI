#!/usr/bin/env python3
"""kg-query resident retrieval HTTP service

Runs RAG retrieval (bge + Neo4j) as a long-lived process so the skill avoids a
cold start on every call. The skill (kg_query.py) calls this service through
POST /skill-retrieve.

Environment conventions:
- Explicitly load the project-root ReuseUI/.env (override=True, the valid
  key plus the DeepSeek model), then fall back to loading RAG_System/.env
  (override=False to fill in RAG_System-specific configuration). The key in
  RAG_System/.env has expired, so skipping this order returns 401.
- The port defaults to 8089 (overridable with KG_SERVER_PORT) to avoid clashing
  with the default API port 8088.
- HF_HUB_OFFLINE=1 must be set; otherwise bge initialization blocks for roughly
  4 minutes waiting for a HuggingFace timeout.

Usage:
    python RAG_System/scripts/kg_server.py
    KG_SERVER_PORT=8090 python RAG_System/scripts/kg_server.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# ── Paths: make src importable ───────────────────────────────────────
_SCRIPT_DIR = Path(__file__).resolve().parent
_RAG_ROOT = _SCRIPT_DIR.parent            # RAG_System/
_PROJECT_ROOT = _RAG_ROOT.parent          # ReuseUI/
for _p in (str(_RAG_ROOT), str(_RAG_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── .env load order: root override=True, RAG_System override=False ─
try:
    from dotenv import load_dotenv

    _root_env = _PROJECT_ROOT / ".env"
    _rag_env = _RAG_ROOT / ".env"
    if _root_env.exists():
        load_dotenv(str(_root_env), override=True)
    if _rag_env.exists():
        load_dotenv(str(_rag_env), override=False)
except ImportError:
    pass

# Load bge offline; otherwise initialization blocks on a HuggingFace timeout.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def main():
    import uvicorn

    port = int(os.getenv("KG_SERVER_PORT", "8089"))
    host = os.getenv("KG_SERVER_HOST", "127.0.0.1")
    print(f"[kg_server] 启动常驻检索服务: http://{host}:{port}", flush=True)
    print(f"[kg_server] RAG_System root: {_RAG_ROOT}", flush=True)
    print(f"[kg_server] root .env loaded: {_root_env.exists()}", flush=True)
    uvicorn.run(
        "src.api.app:app",
        host=host,
        port=port,
        log_level="info",
        log_config=None,  # use setup_logging inside the app
    )


if __name__ == "__main__":
    main()
