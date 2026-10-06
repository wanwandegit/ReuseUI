"""API route handlers for the RAG system."""

from __future__ import annotations

import asyncio
import json
import logging
import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from src.config.settings import settings
from src.api.dependencies import get_rag
from src.api.models import (
    ErrorResponse,
    FigureItem,
    FigureSearchResponse,
    FigureSearchRequest,
    HealthResponse,
    QueryRequest,
    QueryResponse,
    RankedCandidate,
    RankCandidatesRequest,
    RankCandidatesResponse,
    RetrieveItem,
    RetrieveRequest,
    RetrieveResponse,
    SkillRetrieveRequest,
    SkillRetrieveResponse,
    SkillResultItem,
    SkillEntityItem,
)

log = logging.getLogger(__name__)

router = APIRouter()


def _namespaces_from_lib(lib: str) -> Optional[list]:
    """Turn the request's lib parameter into a namespace list; an empty string returns None (full retrieval).

    lib may be a full namespace (custom:advanced_ui) or a bare library name (advanced_ui).
    """
    lib = (lib or "").strip()
    if not lib:
        return None
    return [lib if lib.startswith("custom:") else f"custom:{lib}"]


# ── POST /retrieve (plain retrieval, no generation)─────────────────


@router.post(
    "/retrieve",
    response_model=RetrieveResponse,
    summary="纯检索（不生成）",
    description="仅执行双路检索+融合，不调用 LLM：查询理解强制走规则层，不受 RAG_QU_LLM 影响。"
                "用于评估检索质量，以及 KG_QUERY_NO_LLM=1 时 kg_query.py 的快速无 LLM 路径。",
)
async def handle_retrieve(req: RetrieveRequest):
    rag = get_rag()
    if rag.vector is None:
        raise HTTPException(status_code=503, detail="向量服务未初始化")

    # Query understanding: this endpoint's contract is plain retrieval, so it forces
    # the rule layer (allow_llm=False) and ignores RAG_QU_LLM. kg_query.py switches to
    # this endpoint under KG_QUERY_NO_LLM=1, and evaluation scripts rely on it for
    # retrieval measurements that spend no model calls, so it must stay LLM-free.
    # For LLM intent understanding use /skill-retrieve.
    understanding = await rag.query_understanding.run(req.question, allow_llm=False)

    # mode branch: hybrid = fuse both paths / vector = vector only / graph = graph only
    if req.mode not in ("hybrid", "vector", "graph"):
        raise HTTPException(status_code=400, detail=f"非法 mode: {req.mode}")

    # Two-path retrieval (when lib is given, retrieve only that namespace)
    namespaces = _namespaces_from_lib(req.lib)
    v_where = {"namespace": {"$in": namespaces}} if namespaces else None
    v_results: list = []
    g_results: list = []
    if req.mode in ("hybrid", "vector"):
        v_results = await rag.vector.retrieve(understanding.vector_query, top_k=req.top_k, where=v_where)
    if req.mode in ("hybrid", "graph"):
        g_results = await rag.graph.retrieve_with_understanding(understanding, namespaces=namespaces)

    if req.mode == "hybrid":
        combined = rag._fuse(v_results, g_results, top_k=req.top_k, understanding=understanding)
    elif req.mode == "vector":
        combined = sorted(v_results, key=lambda x: x.get("score", 0), reverse=True)[: req.top_k]
    else:  # graph
        combined = sorted(g_results, key=lambda x: x.get("score", 0), reverse=True)[: req.top_k]

    items = []
    for r in combined:
        uid = r.get("id", r.get("uid", ""))
        if not uid:
            continue
        meta = r.get("metadata") or {}
        items.append(RetrieveItem(
            uid=uid,
            title=r.get("title", ""),
            text=r.get("text", "")[:200],
            node_type=r.get("type", r.get("node_type", "")),
            score=round(r.get("final_score", r.get("score", 0)), 4),
            source=r.get("source", ""),
            namespace=meta.get("namespace", ""),
            source_path=meta.get("source_path", ""),
            file_uid=meta.get("file_uid", r.get("file_uid", "")),
        ))
    return RetrieveResponse(
        results=items,
        total=len(items),
        intent=understanding.intent.value,
        entities=[e.name for e in understanding.entities],
    )


# ── POST /skill-retrieve (mirrors the kg-query skill)──────

import time  # noqa: E402  used only to time /skill-retrieve


@router.post(
    "/skill-retrieve",
    response_model=SkillRetrieveResponse,
    summary="kg-query skill 检索（常驻服务）",
    description=(
        "复用 production RAGSystem.query_understanding，"
        "支持 hybrid/vector/graph 三模式，返回结构与 kg_query.do_retrieve 一致。"
        "供 kg-query skill 通过 HTTP 调用，避免每次冷启动 bge 模型。"
    ),
)
async def handle_skill_retrieve(req: SkillRetrieveRequest):
    try:
        rag = get_rag()
    except RuntimeError:
        raise HTTPException(status_code=503, detail="RAG 服务尚未就绪")
    if rag.vector is None or rag.graph is None:
        raise HTTPException(status_code=503, detail="检索器未初始化")

    if req.mode not in ("hybrid", "vector", "graph"):
        raise HTTPException(status_code=400, detail=f"非法 mode: {req.mode}")

    start = time.monotonic()
    understanding = await rag.query_understanding.run(req.question)

    # When lib is given, retrieve only that namespace; when node_type is given, retrieve
    # only that node type (for example entity). A multi-condition ChromaDB where must use
    # $and (several top-level keys raise "exactly one operator").
    namespaces = _namespaces_from_lib(req.lib)
    _conds = []
    if namespaces:
        _conds.append({"namespace": {"$in": namespaces}})
    if req.node_type:
        _conds.append({"type": {"$eq": req.node_type}})
    if len(_conds) > 1:
        v_where: Optional[dict] = {"$and": _conds}
    elif len(_conds) == 1:
        v_where = _conds[0]
    else:
        v_where = None

    if req.mode in ("hybrid", "vector"):
        v_results = await rag.vector.retrieve(understanding.vector_query, top_k=req.top_k, where=v_where)
    else:
        v_results = []

    if req.mode in ("hybrid", "graph"):
        g_results = await rag.graph.retrieve_with_understanding(
            understanding, max_hops=req.max_hops, namespaces=namespaces
        )
    else:
        g_results = []

    if req.mode == "hybrid":
        combined = rag._fuse(v_results, g_results, top_k=req.top_k, understanding=understanding)
    elif req.mode == "vector":
        combined = sorted(v_results, key=lambda x: x.get("score", 0), reverse=True)[: req.top_k]
    else:  # graph
        combined = sorted(g_results, key=lambda x: x.get("score", 0), reverse=True)[: req.top_k]

    items = []
    for r in combined:
        uid = r.get("id", r.get("uid", ""))
        if not uid:
            continue
        meta = r.get("metadata") or {}
        items.append(
            SkillResultItem(
                uid=uid,
                title=r.get("title", ""),
                text=r.get("text", ""),
                node_type=r.get("type", r.get("node_type", "")),
                score=round(r.get("final_score", r.get("score", 0)), 4),
                source=r.get("source", ""),
                vector_score=round(r.get("vector_score", 0), 4),
                graph_score=round(r.get("graph_score", 0), 4),
                namespace=meta.get("namespace", ""),
                source_path=meta.get("source_path", ""),
                file_uid=meta.get("file_uid", r.get("file_uid", "")),
            )
        )

    elapsed = time.monotonic() - start
    return SkillRetrieveResponse(
        question=req.question,
        intent=understanding.intent.value,
        intent_confidence=round(understanding.intent_confidence, 2),
        entities=[
            SkillEntityItem(name=e.name, type=getattr(e, "entity_type", "unknown"))
            for e in understanding.entities
        ],
        results=items,
        meta={
            "mode": req.mode,
            "top_k": req.top_k,
            "max_hops": req.max_hops,
            "vector_hits": len(v_results),
            "graph_hits": len(g_results),
            "fused_hits": len(items),
            "elapsed_sec": round(elapsed, 2),
        },
    )


# ── POST /rank-candidates ────────────────────────────────────────────────────


def _cos_similarity(query_emb: list[float], doc_embs: list[list[float]]) -> list[float]:
    """Cosine similarity of the query against several document vectors (bge output is L2-normalized, so the dot product is already cos; renormalize as a fallback)."""
    import numpy as _np

    q = _np.asarray(query_emb, dtype=_np.float64).reshape(-1)
    qn = _np.linalg.norm(q)
    if qn < 1e-12:
        return [0.0] * len(doc_embs)
    q = q / qn
    out: list[float] = []
    for e in doc_embs:
        v = _np.asarray(e, dtype=_np.float64).reshape(-1)
        n = _np.linalg.norm(v)
        out.append(float(_np.dot(q, v) / (n + 1e-12)) if n >= 1e-12 else 0.0)
    return out


@router.post(
    "/rank-candidates",
    response_model=RankCandidatesResponse,
    summary="候选子集内语义排序（bge，组件匹配专用）",
    description="对 query 与候选子集内每个组件的已存向量算余弦相似度，按相似度降序重排。"
                "区别于全库检索 top-K：交集必非空（候选自身就在索引里），消除匹配阶段 "
                "「全库 top-K 与预筛子集无交集 → bge 空转」的既有缺陷。",
)
async def handle_rank_candidates(req: RankCandidatesRequest):
    try:
        rag = get_rag()
    except RuntimeError:
        raise HTTPException(status_code=503, detail="RAG 服务尚未就绪")
    vector = getattr(rag, "vector", None)
    if vector is None or vector.collection is None or vector.model is None:
        raise HTTPException(status_code=503, detail="向量检索器未初始化")

    namespaces = _namespaces_from_lib(req.lib)
    conds = [
        {"title": {"$in": req.candidates}},
        {"type": {"$eq": "entity"}},
    ]
    if namespaces:
        conds.append({"namespace": {"$in": namespaces}})
    where: Optional[dict] = {"$and": conds} if len(conds) > 1 else conds[0]
    try:
        got = vector.collection.get(where=where, include=["metadatas", "embeddings"])
        qemb = vector.model.encode([req.question]).tolist()[0]
    except Exception as e:  # noqa: BLE001  treat a retrieval failure as service-unavailable (the matching side soft-degrades to the original order)
        raise HTTPException(status_code=503, detail=f"候选内排序查询失败: {e}")

    # The same title may appear several times (same name across docs / namespaces), so
    # keep the highest cosine. ChromaDB returns embeddings as a numpy array, which cannot
    # be written `or []` (ambiguous truth value).
    embs = got.get("embeddings")
    if embs is None:
        embs = []
    best: dict[str, float] = {}
    for _uid, meta, emb in zip(got.get("ids") or [], got.get("metadatas") or [], embs):
        name = (meta or {}).get("title", "")
        if not name or emb is None:
            continue
        sim = _cos_similarity(qemb, [emb])[0]
        if name not in best or sim > best[name]:
            best[name] = sim

    ranked = [
        RankedCandidate(name=c, score=round(best.get(c, -1.0), 4), found=c in best)
        for c in req.candidates
    ]
    ranked.sort(key=lambda r: (-r.score, r.name))
    return RankCandidatesResponse(question=req.question, ranked=ranked)


# ── POST /query ────────────────────────────────────────────────────────────────


@router.post(
    "/query",
    response_model=None,  # streaming and non-streaming return different types; response_model is handled internally
    responses={
        200: {"description": "成功（流式 SSE 或 JSON）"},
        400: {"model": ErrorResponse, "description": "输入校验失败"},
        422: {"description": "请求体格式不正确"},
        504: {"model": ErrorResponse, "description": "请求超时"},
    },
    summary="RAG 查询",
    description="提交自然语言查询，返回生成的代码或解答。默认 SSE 流式输出。",
)
async def handle_query(req: QueryRequest):
    try:
        rag = get_rag()
    except RuntimeError:
        raise HTTPException(status_code=503, detail="RAG 服务尚未就绪")

    async def _run():
        if not req.use_rag:
            # Skip retrieval and generate directly
            if req.stream:
                return _stream_direct(rag, req)
            else:
                answer = await rag._generate(
                    req.question,
                    context=[],
                    temperature=req.temperature,
                    max_tokens=req.max_tokens,
                )
                return QueryResponse(
                    question=req.question,
                    answer=answer,
                    rag_enabled=False,
                )
        else:
            # Full RAG flow
            if req.stream:
                # Retrieve first, then stream the generation
                understanding = await rag.query_understanding.run(req.question)
                k = req.top_k if req.top_k is not None else settings.top_k
                v_results = await rag.vector.retrieve(understanding.vector_query, top_k=k)
                g_results = await rag.graph.retrieve_with_understanding(
                    understanding, max_hops=req.max_hops
                )
                combined = rag._fuse(v_results, g_results, top_k=k, understanding=understanding)
                return _stream_rag(rag, req, understanding, combined)
            else:
                result = await rag.query(
                    req.question,
                    top_k=req.top_k,
                    max_hops=req.max_hops,
                    temperature=req.temperature,
                    max_tokens=req.max_tokens,
                )
                return QueryResponse(
                    question=result["question"],
                    answer=result["answer"],
                    intent=result["intent"],
                    intent_confidence=result["intent_confidence"],
                    entities=result["entities"],
                    vector_hits=result["vector_hits"],
                    graph_hits=result["graph_hits"],
                    context_used=result["context_used"],
                    rag_enabled=True,
                )

    try:
        return await asyncio.wait_for(_run(), timeout=settings.api_timeout)
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail=f"请求超时（{settings.api_timeout}s）",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _stream_rag(
    rag,
    req: QueryRequest,
    understanding,
    combined: list,
) -> StreamingResponse:
    """SSE streaming: RAG retrieval + LLM generation"""

    async def event_stream():
        # Send metadata first
        meta = {
            "intent": understanding.intent.value,
            "intent_confidence": understanding.intent_confidence,
            "entities": [e.name for e in understanding.entities],
            "rag_enabled": True,
        }
        yield f"data: {json.dumps(meta, ensure_ascii=False)}\n\n"

        idx = 0
        async for token_data in rag._generate_stream(
            req.question,
            combined,
            understanding=understanding,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
        ):
            payload = {
                "token": token_data.get("token", ""),
                "index": idx,
            }
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            idx += 1

        done = {"done": True}
        yield f"data: {json.dumps(done, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _stream_direct(rag, req: QueryRequest) -> StreamingResponse:
    """SSE streaming: skip retrieval, generate with the LLM directly"""

    async def event_stream():
        meta = {"rag_enabled": False}
        yield f"data: {json.dumps(meta, ensure_ascii=False)}\n\n"

        idx = 0
        async for token_data in rag._generate_stream(
            req.question,
            context=[],
            temperature=req.temperature,
            max_tokens=req.max_tokens,
        ):
            payload = {
                "token": token_data.get("token", ""),
                "index": idx,
            }
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            idx += 1

        done = {"done": True}
        yield f"data: {json.dumps(done, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ── GET /health ────────────────────────────────────────────────────────────────


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="健康检查",
    description="检查 Neo4j 连接和 ChromaDB 状态",
)
async def handle_health() -> HealthResponse:
    neo4j_ok = False
    chromadb_ok = False
    vectordb_count = 0

    try:
        rag = get_rag()
    except RuntimeError:
        return HealthResponse(
            status="unhealthy",
            neo4j_connected=False,
            chromadb_ok=False,
            vectordb_count=0,
            figure_count=0,
        )

    # Neo4j
    if rag.graph and rag.graph.driver:
        try:
            with rag.graph.driver.session() as session:
                session.run("RETURN 1", timeout=3)
            neo4j_ok = True
        except Exception:
            pass

    # ChromaDB
    if rag.vector and rag.vector.collection:
        try:
            vectordb_count = rag.vector.collection.count()
            chromadb_ok = True
        except Exception:
            pass

    # Figure count
    figure_count = 0
    try:
        import chromadb
        fc = chromadb.PersistentClient(path=rag.vector.vector_db_path if hasattr(rag.vector, "vector_db_path") else "data/vector_db")
        figure_count = fc.get_collection(os.getenv("FIGURE_COLLECTION", "figures")).count()
    except Exception:
        pass

    if neo4j_ok and chromadb_ok:
        status = "healthy"
    elif neo4j_ok or chromadb_ok:
        status = "degraded"
    else:
        status = "unhealthy"

    return HealthResponse(
        status=status,
        neo4j_connected=neo4j_ok,
        chromadb_ok=chromadb_ok,
        vectordb_count=vectordb_count,
        figure_count=figure_count,
    )


@router.post("/figures/search", response_model=FigureSearchResponse)
async def search_figures(request: FigureSearchRequest):
    """Search for similar component screenshots from a text description."""
    import chromadb

    from sentence_transformers import SentenceTransformer

    rag = get_rag()
    if rag.vector is None:
        raise HTTPException(status_code=503, detail="向量服务未初始化")

    try:
        client = chromadb.PersistentClient(
            path=rag.vector.vector_db_path if hasattr(rag.vector, "vector_db_path") else "data/vector_db"
        )
        collection = client.get_collection(os.getenv("FIGURE_COLLECTION", "figures"))
    except Exception:
        raise HTTPException(status_code=503, detail="图片向量库不可用")

    # Encode the query text with the CLIP text encoder, then retrieve images
    try:
        import os as _os
        _os.environ.setdefault("HF_ENDPOINT", os.getenv("HF_ENDPOINT") or "")

        from PIL import Image
        from transformers import CLIPProcessor, CLIPModel
        import torch

        _figure_model = os.getenv("FIGURE_MODEL")
        if not _figure_model:
            raise HTTPException(status_code=500, detail="FIGURE_MODEL not configured")
        model = CLIPModel.from_pretrained(_figure_model)
        processor = CLIPProcessor.from_pretrained(_figure_model)
        model.eval()
        inputs = processor(text=[request.query], return_tensors="pt", padding=True)
        with torch.no_grad():
            text_features = model.get_text_features(**inputs)
            emb = text_features.pooler_output if hasattr(text_features, "pooler_output") else text_features
        query_embedding = emb.cpu().tolist()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"编码失败: {e}")

    results = collection.query(query_embeddings=query_embedding, n_results=request.top_k)
    items = []
    if results["ids"] and results["ids"][0]:
        for i, uid in enumerate(results["ids"][0]):
            meta = results.get("metadatas", [[{}]])[0][i] if results.get("metadatas") else {}
            dist = results.get("distances", [[1.0]])[0][i] if results.get("distances") else 1.0
            items.append(FigureItem(
                uid=uid,
                alt_text=meta.get("alt_text", ""),
                entity_uid=meta.get("entity_uid", ""),
                layer_key=meta.get("layer_key", ""),
                width="", height="", format="",
                score=round(1.0 - dist if dist <= 2.0 else 0.0, 4),
            ))

    return FigureSearchResponse(results=items, total=len(items))

