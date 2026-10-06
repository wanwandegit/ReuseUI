"""Vector retriever.

Semantic retrieval backed by ChromaDB and BAAI/bge-large-zh.
"""
import os
import logging
from typing import List, Dict, Any, Optional

log = logging.getLogger(__name__)


class VectorRetriever:
    """ChromaDB-backed vector retriever."""

    def __init__(
        self,
        vector_db_path: str,
        top_k: int = 5,
        model_name: str | None = None,
        collection_name: str = "docs",
    ):
        self.vector_db_path = vector_db_path
        self.top_k = top_k
        self.model_name = model_name or os.getenv("EMBED_MODEL") or ""
        if not self.model_name:
            raise ValueError("EMBED_MODEL not set. Please configure it in .env")
        self.collection_name = collection_name

        self.model = None
        self.client = None
        self.collection = None

    async def initialize(self) -> None:
        """Initialize the embedding model and the ChromaDB connection."""
        import chromadb
        from sentence_transformers import SentenceTransformer

        log.info(f"加载向量模型：{self.model_name}")
        self.model = SentenceTransformer(self.model_name)

        log.info(f"连接 ChromaDB：{self.vector_db_path}")
        os.makedirs(self.vector_db_path, exist_ok=True)
        self.client = chromadb.PersistentClient(path=self.vector_db_path)

        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        count = self.collection.count()
        log.info(f"向量检索器就绪，集合 '{self.collection_name}' 共 {count} 条")
        if count == 0:
            log.warning("向量库为空，请先运行 embedding_ingest.py 完成入库")

    async def retrieve(
        self,
        query: str,
        top_k: Optional[int] = None,
        where: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Semantic retrieval: return the most relevant document chunks.

        where is a ChromaDB metadata filter (for example
        {"namespace": {"$in": ["custom:advanced_ui"]}}); when non-empty, only that
        subset is searched.
        """
        if not self.collection or not self.model:
            log.error("向量检索器未初始化")
            return []

        k = top_k or self.top_k
        if self.collection.count() == 0:
            return []

        try:
            embedding = self.model.encode([query]).tolist()
            kwargs = {
                "query_embeddings": embedding,
                "n_results": min(k, self.collection.count()),
                "include": ["documents", "metadatas", "distances"],
            }
            if where:
                kwargs["where"] = where
            results = self.collection.query(**kwargs)

            formatted = []
            docs = results.get("documents", [[]])[0]
            metas = results.get("metadatas", [[]])[0]
            dists = results.get("distances", [[]])[0]

            for doc, meta, dist in zip(docs, metas, dists):
                # ChromaDB cosine distance is 1 - cosine_similarity, ranging over [0, 2].
                # bge-large-zh emits L2-normalized vectors, so cosine_similarity lies in
                # [0, 1] and the actual distance lies in [0, 1]. Convert to a similarity:
                # score = 1 - dist. With a non-normalized embedding model this must
                # become score = 1 - dist / 2.
                score = max(0.0, 1.0 - dist)
                formatted.append({
                    "id": meta.get("uid", ""),
                    "text": doc,
                    "title": meta.get("title", ""),
                    "type": meta.get("type", "section"),
                    "file_uid": meta.get("file_uid", ""),
                    "layer_key": meta.get("layer_key", ""),
                    "metadata": meta,
                    "score": score,
                    "source": "vector",
                })

            log.debug(f"向量检索返回 {len(formatted)} 条")
            return formatted

        except Exception as e:
            log.error(f"向量检索失败：{e}")
            return []

    async def close(self) -> None:
        """Release resources; a ChromaDB PersistentClient needs no explicit close."""
        self.model = None
        self.collection = None
        self.client = None
