"""
Vector ingestion script.

Vectorizes the text of every content node in structure_csv/ (DocEntity / API /
Attribute / Event / Example / Type / ErrorCode / Module / Instance / Section)
and writes it to ChromaDB (the text-vector collection).

Called by the pipeline service in a Docker environment (after the Neo4j import
finishes). It can also be run locally: python data_pipeline/embedding_ingest.py
"""

import csv
import json
import logging
import os
import sys
import time
from pathlib import Path

# Content CSV fields can exceed the default 128 KB limit
csv.field_size_limit(min(sys.maxsize, 10 * 1024 * 1024))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

# ── Paths and parameters ────────────────────────────────────────────────

GRAPH_NAME = os.getenv("GRAPH_NAME", "arkui")
GRAPH_DIR = Path(os.getenv("GRAPH_DIR") or "")
if not os.getenv("GRAPH_DIR"):
    raise SystemExit("GRAPH_DIR not set. Please configure it in .env")
CSV_DIR = Path(os.getenv("CSV_DIR") or str(GRAPH_DIR / GRAPH_NAME / "structure_csv"))

VECTOR_DB_PATH = os.getenv("VECTOR_DB_PATH")
if not VECTOR_DB_PATH:
    raise SystemExit("VECTOR_DB_PATH not set. Please configure it in .env")

HF_ENDPOINT = os.getenv("HF_ENDPOINT")
if HF_ENDPOINT:
    os.environ.setdefault("HF_ENDPOINT", HF_ENDPOINT)
MODEL_NAME = os.getenv("EMBED_MODEL")
if not MODEL_NAME:
    raise SystemExit("EMBED_MODEL not set. Please configure it in .env")
HF_HOME = os.getenv("HF_HOME")
COLLECTION_NAME = os.getenv("EMBED_COLLECTION", "docs")
BATCH_SIZE = 64   # texts encoded per batch (lower it when memory is tight)

# Namespace (the basis for cross-library isolation): empty means "official" for
# the official library; a custom library must set it, for example custom:<lib>
NAMESPACE = os.getenv("NAMESPACE") or "official"

# ── Utility functions ───────────────────────────────────────────────────

def read_csv(filename: str) -> list[dict]:
    path = CSV_DIR / filename
    if not path.exists():
        log.warning(f"文件不存在，跳过：{path}")
        return []
    with open(path, encoding="utf-8") as f:
        rows = []
        for r in csv.DictReader(f):
            r = {k: (v or "") for k, v in r.items()}
            if any(v.strip() for v in r.values()):
                rows.append(r)
    log.info(f"读取 {filename}：{len(rows)} 行")
    return rows


def batched(lst: list, size: int):
    for i in range(0, len(lst), size):
        yield lst[i: i + size]


# ── Ingest document prep ───────────────────────────────────────────────

# (csv, uid, title, summary, type, json_cols, plain_cols)
CONTENT_CSV_SPECS = [
    # (csv, uid, title, summary, type, json_cols, plain_cols)
    ('DocEntities.csv', 'entity_uid', 'entity_name', 'summary', 'entity', [], []),
    ('DocAPIs.csv', 'api_uid', 'title', 'summary', 'api', ['text_json', 'params_json', 'returns_json', 'error_codes_json', 'other_tables_json', 'lists_json', 'codes_json', 'others_json'], []),
    ('DocAttributes.csv', 'attribute_uid', 'title', 'summary', 'attribute', ['text_json', 'tables_json', 'lists_json', 'codes_json', 'others_json'], []),
    ('DocEvents.csv', 'event_uid', 'title', 'summary', 'event', ['text_json', 'tables_json', 'lists_json', 'codes_json', 'others_json'], []),
    ('DocExamples.csv', 'example_uid', 'title', 'summary', 'example', [], ['code']),
    ('DocTypes.csv', 'type_uid', 'title', 'summary', 'type', ['text_json', 'properties_json', 'enum_values_json', 'other_tables_json', 'lists_json', 'codes_json', 'others_json'], []),
    ('DocErrorCodes.csv', 'error_uid', 'code', 'message', 'error_code', [], []),
    ('DocModules2Import.csv', 'module_uid', 'code', None, 'module', [], []),
    ('DocInstances.csv', 'instance_uid', 'title', 'summary', 'instance', ['text_json', 'tables_json', 'lists_json', 'codes_json', 'others_json'], []),
    ('ContentSections.csv', 'section_uid', 'title_clean', 'summary', 'section', ['text_json', 'tables_json', 'lists_json', 'codes_json', 'others_json'], []),
]



def build_content_docs(filename: str, uid_col: str, title_col: str,
                       summary_col: str, type_tag: str,
                       json_cols: list, plain_cols: list):
    # build vector doc text: title + summary + json details + plain cols
    rows = read_csv(filename)
    docs = []
    for r in rows:
        uid = r.get(uid_col, '').strip()
        title = r.get(title_col, '').strip()
        summary = (r.get(summary_col, '').strip() if summary_col and r.get(summary_col, '') else '')
        if not uid or not title:
            continue
        parts = [title]
        if summary:
            parts.append(summary)
        for col in json_cols:
            raw = r.get(col, '')
            if not raw:
                continue
            try:
                data = json.loads(raw)
                label = col.replace('_json', '')
                parts.append(label + ':' + json.dumps(data, ensure_ascii=False))
            except Exception:
                parts.append(raw)
        for col in plain_cols:
            v = r.get(col, '')
            if v:
                parts.append(v)
        text = '\n'.join(parts)[:2048].strip()
        docs.append({
            'uid': uid,
            'text': text,
            'metadata': {
                'uid': uid,
                'type': type_tag,
                'file_uid': r.get('file_uid', ''),
                'layer_key': r.get('layer_key', ''),
                'title': title,
                'namespace': NAMESPACE,
            },
        })
    return docs


def ingest(docs: list[dict], collection, model):
    """Batch-encode and write to ChromaDB (docs is already filtered by the caller, all new)."""
    if not docs:
        return 0

    log.info(f"  写入 {len(docs)} 条...")
    total = 0
    for batch in batched(docs, BATCH_SIZE):
        texts = [d["text"] for d in batch]
        ids = [d["uid"] for d in batch]
        metas = [d["metadata"] for d in batch]

        embeddings = model.encode(texts, show_progress_bar=False).tolist()
        collection.add(ids=ids, embeddings=embeddings, documents=texts, metadatas=metas)
        total += len(batch)
        log.info(f"    写入 {total}/{len(docs)}")
    return total


# ── Main flow ────────────────────────────────────────────────────────────

def _get_existing_uids(collection) -> set[str]:
    """Return the set of uids already in ChromaDB so they are not embedded twice."""
    try:
        count = collection.count()
        if count == 0:
            return set()
        all_ids = collection.get(include=[])["ids"]
        return set(all_ids)
    except Exception:
        return set()


def main():
    import chromadb

    log.info(f"向量模型：{MODEL_NAME}")
    log.info(f"HF_HOME：{HF_HOME}")
    log.info(f"ChromaDB 路径：{VECTOR_DB_PATH}")
    log.info(f"CSV 目录：{CSV_DIR}")

    if not CSV_DIR.exists():
        raise FileNotFoundError(f"CSV 目录不存在：{CSV_DIR}")

    # 1. Connect to ChromaDB and read the existing uids first
    Path(VECTOR_DB_PATH).mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=VECTOR_DB_PATH)
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )
    existing_uids = _get_existing_uids(collection)
    log.info(f"ChromaDB 集合 '{COLLECTION_NAME}' 当前已有 {len(existing_uids)} 条")

    # 2. Build documents from every content CSV and filter out the ones already stored
    all_doc_groups = []
    total_new = 0
    for filename, uid_col, title_col, summary_col, type_tag, json_cols, plain_cols in CONTENT_CSV_SPECS:
        docs = build_content_docs(filename, uid_col, title_col, summary_col, type_tag, json_cols, plain_cols)
        if not docs:
            continue
        # Filter out uids that already exist
        freshen = [d for d in docs if d["uid"] not in existing_uids]
        if freshen:
            all_doc_groups.append((type_tag, freshen))
            total_new += len(freshen)
        log.info(f"  {type_tag}: CSV {len(docs)} 条，新增 {len(freshen)} 条")

    if total_new == 0:
        log.info("无新增文档，跳过模型加载和入库")
        return

    log.info(f"待新增总计：{total_new} 条")

    # 3. Load the model only when there are new documents (a first run downloads
    # ~1.3GB from HuggingFace, later runs use the cache)
    from sentence_transformers import SentenceTransformer

    log.info("加载 Embedding 模型...")
    if HF_HOME:
        os.environ["HF_HOME"] = HF_HOME
    t0 = time.time()
    model = SentenceTransformer(MODEL_NAME)
    log.info(f"模型加载完成，耗时 {time.time()-t0:.1f}s")

    # 4. Ingest, one type at a time so progress is easy to follow
    total = 0
    for type_tag, docs in all_doc_groups:
        log.info(f"入库 {type_tag}...")
        n = ingest(docs, collection, model)
        total += n

    log.info(f"向量入库完成：新增 {total} 条，集合总量 {collection.count()} 条")


if __name__ == "__main__":
    main()
