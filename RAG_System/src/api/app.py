"""FastAPI application factory for the RAG System API.

Usage:
    uvicorn src.api.app:app --host 0.0.0.0 --port 8088
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.config.settings import settings
from src.api.dependencies import get_rag, set_rag
from src.api.routes import router
from src.rag_engine import RAGSystem
from src.utils.logger import get_logger, setup_logging

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Application lifecycle: initialize the RAGSystem on startup and release
    its resources on shutdown."""
    # startup
    setup_logging()
    log.info("正在初始化 RAG 系统（可能需要 30 秒以上，含模型加载）...")
    rag = RAGSystem()
    await rag.initialize()
    set_rag(rag)
    log.info("RAG 系统初始化完成，API 就绪")
    yield
    # shutdown
    try:
        r = get_rag()
        await r.close()
        log.info("RAG 系统已关闭")
    except RuntimeError:
        pass


app = FastAPI(
    title="RAG System API",
    description=(
        "基于检索增强生成的文档问答 API。"
        "输入自然语言描述，返回可运行的代码片段。"
        f"<br><br>端口 **{settings.api_port}**，默认 **SSE 流式** 输出。"
    ),
    lifespan=lifespan,
)

app.include_router(router)
