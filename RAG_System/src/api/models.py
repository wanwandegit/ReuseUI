"""Pydantic models for RAG API request/response."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    """POST /query request body"""

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="自然语言查询",
        examples=["Button 组件的 onClick 事件怎么用？"],
    )
    stream: bool = Field(
        True,
        description="是否 SSE 流式输出，默认 true；false 则一次性返回完整结果",
    )
    use_rag: bool = Field(
        True,
        description="是否启用 RAG 检索，默认 true；false 则跳过检索直接调用 LLM",
    )
    top_k: Optional[int] = Field(
        None, ge=1, le=50, description="检索返回片段数量，默认使用全局配置"
    )
    max_hops: Optional[int] = Field(
        None, ge=0, le=5,
        description="图谱扩展开关：0=不扩展，>=1=单跳扩展（多跳扩展已删除）；默认使用全局配置",
    )
    temperature: Optional[float] = Field(
        None, ge=0.0, le=2.0, description="LLM 生成温度，默认使用全局配置"
    )
    max_tokens: Optional[int] = Field(
        None, ge=1, le=8000, description="LLM 最大输出 token 数，默认使用全局配置"
    )


class QueryResponse(BaseModel):
    """POST /query non-streaming response body"""

    question: str
    answer: str
    intent: str = ""
    intent_confidence: float = 0.0
    entities: list[str] = []
    vector_hits: int = 0
    graph_hits: int = 0
    context_used: int = 0
    rag_enabled: bool = True


class HealthResponse(BaseModel):
    """GET /health response body"""

    status: str  # "healthy" | "degraded" | "unhealthy"
    neo4j_connected: bool
    chromadb_ok: bool
    vectordb_count: int
    figure_count: int = 0


class FigureSearchRequest(BaseModel):
    """POST /figures/search request body"""

    query: str = Field(..., min_length=1, max_length=500, description="图片描述文本（如 '按钮 登录'）")
    top_k: int = Field(5, ge=1, le=20, description="返回数量")


class FigureItem(BaseModel):
    """A single image result"""

    uid: str
    alt_text: str
    entity_uid: str = ""
    layer_key: str = ""
    width: str = ""
    height: str = ""
    format: str = ""
    score: float


class FigureSearchResponse(BaseModel):
    """POST /figures/search response body"""

    results: list[FigureItem]
    total: int


class RetrieveRequest(BaseModel):
    """POST /retrieve request body: retrieval only, no generation"""

    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(10, ge=1, le=50)
    lib: str = Field("", description="限定命名的自定义组件库（namespace），空=全部")
    mode: str = Field("hybrid", description="hybrid | vector | graph")


class RetrieveItem(BaseModel):
    uid: str
    title: str = ""
    text: str = ""
    node_type: str = ""
    score: float = 0.0
    source: str = ""  # "vector" | "graph" | "both"
    namespace: str = ""   # document-source namespace ("official" | "custom:<lib>")
    source_path: str = ""
    file_uid: str = ""    # uid of owning component doc (file:Component:custom:vcl:X.md)


class RetrieveResponse(BaseModel):
    """POST /retrieve response body: retrieval-only result list"""

    results: list[RetrieveItem]
    total: int
    intent: str = ""
    entities: list[str] = []


class SkillRetrieveRequest(BaseModel):
    """POST /skill-retrieve request body; mirrors the kg-query skill's do_retrieve

    Supports the hybrid/vector/graph modes, matching the --mode behavior of
    kg_query.py.
    """

    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(5, ge=1, le=50)
    max_hops: int = Field(1, ge=0, le=5,
                          description="图谱扩展开关：0=不扩展，>=1=单跳扩展（多跳已删除）")
    mode: str = Field("hybrid", description="hybrid | vector | graph")
    lib: str = Field("", description="限定命名的自定义组件库（namespace），空=全部")
    node_type: str = Field("", description="向量检索限定节点类型（如 entity 只取组件实体，空=全部）")


class SkillResultItem(BaseModel):
    uid: str
    title: str = ""
    text: str = ""
    node_type: str = ""
    score: float = 0.0
    source: str = ""
    vector_score: float = 0.0
    graph_score: float = 0.0
    namespace: str = ""   # document-source namespace ("official" | "custom:<lib>")
    source_path: str = ""
    file_uid: str = ""    # uid of owning component doc (file:Component:custom:vcl:X.md)


class SkillEntityItem(BaseModel):
    name: str
    type: str = "unknown"


class SkillRetrieveResponse(BaseModel):
    """POST /skill-retrieve response body; same structure as kg_query.do_retrieve returns"""

    question: str
    intent: str = ""
    intent_confidence: float = 0.0
    entities: list[SkillEntityItem] = []
    results: list[SkillResultItem] = []
    meta: dict = {}


class RankCandidatesRequest(BaseModel):
    """POST /rank-candidates request body: semantic re-ranking within a candidate
    subset (component matching by bge re-ranking).

    Unlike /skill-retrieve, which returns the top-K hits of a whole-library
    search in ranked order, this endpoint scores the query against the existing
    vector of **each component** in the candidate subset and re-ranks the
    candidates by similarity. The intersection is then always non-empty, so a
    pre-filtered subset never leaves the embedding model idle when it shares no
    item with the whole-library top-K.
    """

    question: str = Field(..., min_length=1, max_length=2000)
    candidates: list[str] = Field(..., min_length=1, max_length=200)
    lib: str = Field("", description="库名（vcl）或 namespace（custom:vcl），空=官方+全部自定义")
    top_k: int = Field(50, ge=1, le=200)


class RankedCandidate(BaseModel):
    name: str
    score: float = -1.0
    found: bool = False  # whether the candidate has an entity vector; a missing vector ranks last


class RankCandidatesResponse(BaseModel):
    """POST /rank-candidates response body: candidates in descending semantic similarity."""

    question: str
    ranked: list[RankedCandidate]


class ErrorResponse(BaseModel):

    detail: str
    error_type: str  # "validation_error" | "timeout" | "internal_error"
