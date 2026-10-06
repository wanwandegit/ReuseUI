"""Singleton RAGSystem accessor for the API layer.

The FastAPI lifespan sets the instance at startup;
route handlers retrieve it via get_rag().
"""

from __future__ import annotations

from typing import Optional

from src.rag_engine import RAGSystem

_rag: Optional[RAGSystem] = None


def set_rag(instance: RAGSystem) -> None:
    """Set the global RAGSystem singleton (called from lifespan startup)."""
    global _rag
    _rag = instance


def get_rag() -> RAGSystem:
    """Get the global RAGSystem singleton.  Raises RuntimeError if not initialized."""
    if _rag is None:
        raise RuntimeError("RAGSystem 尚未初始化，请等待服务启动完成")
    return _rag
