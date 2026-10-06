"""
Image visual-feature ingestion script

Reads DocFigures.csv from structure_csv/, encodes each image with a CLIP model,
and writes the embeddings into ChromaDB (a collection holding the image vectors).

Run by the pipeline service inside Docker (after the Neo4j import completes).
It can also be run locally: python data_pipeline/figure_embed.py
"""

import csv
import logging
import os
import sys
import time
from pathlib import Path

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

MODEL_NAME = os.getenv("FIGURE_MODEL")
if not MODEL_NAME:
    raise SystemExit("FIGURE_MODEL not set. Please configure it in .env")
HF_ENDPOINT = os.getenv("HF_ENDPOINT")
if HF_ENDPOINT:
    os.environ.setdefault("HF_ENDPOINT", HF_ENDPOINT)
HF_HOME = os.getenv("HF_HOME")
COLLECTION_NAME = os.getenv("FIGURE_COLLECTION", "figures")
BATCH_SIZE = 16  # CLIP encoding uses more memory than BGE, so keep the batch small


# ── Helper functions ────────────────────────────────────────────────────

def read_csv(filename: str) -> list[dict]:
    path = CSV_DIR / filename
    if not path.exists():
        log.warning(f"文件不存在，跳过：{path}")
        return []
    with open(path, encoding="utf-8") as f:
        rows = []
        for r in csv.DictReader(f):
            r = {k: (v or "") for k, v in r.items()}
            if r.get("figure_uid", "").strip():
                rows.append(r)
    log.info(f"读取 {path.name}：{len(rows)} 行")
    return rows


def batched(lst: list, size: int):
    for i in range(0, len(lst), size):
        yield lst[i: i + size]


# ── Preparing the ingest ─────────────────────────────────────────────────

def build_figure_docs(rows: list[dict]) -> list[dict]:
    """Build vector documents from DocFigures.csv (metadata only; no encoding here)"""
    docs = []
    skipped = 0
    for r in rows:
        uid = r.get("figure_uid", "").strip()
        abs_path = r.get("abs_path", "").strip()
        alt = r.get("alt_text", "").strip()
        if not uid or not abs_path:
            continue
        if not Path(abs_path).exists():
            skipped += 1
            continue
        docs.append({
            "uid": uid,
            "abs_path": abs_path,
            "alt_text": alt,
            "metadata": {
                "uid": uid,
                "entity_uid": r.get("entity_uid", ""),
                "file_uid": r.get("file_uid", ""),
                "layer_key": r.get("layer_key", ""),
                "alt_text": alt,
                "type": "figure",
            },
        })
    if skipped:
        log.warning(f"  跳过 {skipped} 张（文件不存在）")
    return docs


# ── Writing to ChromaDB ────────────────────────────────────────────────────

def ingest(docs: list[dict], collection, model, processor):
    """Batch-encode images with CLIP and write them to ChromaDB"""
    from PIL import Image

    if not docs:
        return 0

    # Query the uids that already exist
    existing_ids = set()
    try:
        if collection.count() > 0:
            existing_ids = set(collection.get(include=[])["ids"])
    except Exception:
        pass

    new_docs = [d for d in docs if d["uid"] not in existing_ids]
    if not new_docs:
        log.info(f"  全部 {len(docs)} 条已入库，跳过")
        return 0

    log.info(f"  新增 {len(new_docs)} 条（共 {len(docs)} 条，已有 {len(existing_ids)} 条）")
    total = 0
    for batch in batched(new_docs, BATCH_SIZE):
        # Load the images
        images = []
        valid_docs = []
        for d in batch:
            try:
                img = Image.open(d["abs_path"]).convert("RGB")
                images.append(img)
                valid_docs.append(d)
            except Exception as e:
                log.warning(f"  跳过 {d['uid']}: {e}")

        if not images:
            continue

        # CLIP encoding
        inputs = processor(images=images, return_tensors="pt", padding=True)
        outputs = model.get_image_features(**inputs)
        # CLIPModel returns BaseModelOutputWithPooling, extract tensor
        emb = outputs.pooler_output if hasattr(outputs, "pooler_output") else outputs[0]
        if hasattr(emb, "detach"):
            emb = emb.detach()
        embeddings = emb.cpu().tolist()

        ids = [d["uid"] for d in valid_docs]
        metas = [d["metadata"] for d in valid_docs]
        texts = [d["alt_text"] for d in valid_docs]

        collection.add(ids=ids, embeddings=embeddings, documents=texts, metadatas=metas)
        total += len(valid_docs)
        log.info(f"    写入 {total}/{len(new_docs)}")

    return total


# ── Main flow ────────────────────────────────────────────────────────────

def main():
    import chromadb
    from transformers import CLIPProcessor, CLIPModel

    log.info(f"CLIP 模型：{MODEL_NAME}")
    log.info(f"HF_HOME：{HF_HOME}")
    log.info(f"ChromaDB 路径：{VECTOR_DB_PATH}")
    log.info(f"CSV 目录：{CSV_DIR}")

    if not CSV_DIR.exists():
        raise FileNotFoundError(f"CSV 目录不存在：{CSV_DIR}")

    # 1. Load the CLIP model (downloaded from HuggingFace on first run, about 400 MB)
    log.info("加载 CLIP 模型（首次运行需下载）...")
    if HF_HOME:
        os.environ["HF_HOME"] = HF_HOME
    t0 = time.time()
    model = CLIPModel.from_pretrained(MODEL_NAME)
    processor = CLIPProcessor.from_pretrained(MODEL_NAME)
    model.eval()
    log.info(f"模型加载完成，耗时 {time.time()-t0:.1f}s")

    # 2. Connect to ChromaDB
    Path(VECTOR_DB_PATH).mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=VECTOR_DB_PATH)
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )
    log.info(f"ChromaDB 集合 '{COLLECTION_NAME}' 当前已有 {collection.count()} 条")

    # 3. Prepare the documents
    figure_docs = build_figure_docs(read_csv("DocFigures.csv"))
    log.info(f"待入库：Figure {len(figure_docs)} 条")

    # 4. Ingest
    log.info("入库 Figure...")
    n = ingest(figure_docs, collection, model, processor)
    log.info(f"图片向量入库完成：新增 {n} 条，集合总量 {collection.count()} 条")


if __name__ == "__main__":
    main()
