# ── Stage 1: base ─────────────────────────────────────────────────────────────
FROM python:3.11-slim AS base

WORKDIR /app

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc g++ curl wget git \
    && rm -rf /var/lib/apt/lists/*

# Install CPU-only torch first (avoids pulling the CUDA build, saves roughly 2GB)
RUN pip install --no-cache-dir \
    torch --index-url https://download.pytorch.org/whl/cpu

# Install the remaining dependencies (torch is filtered out, already installed above)
COPY requirements.txt .
RUN grep -v "^torch" requirements.txt > /tmp/req_no_torch.txt \
    && pip install --no-cache-dir -r /tmp/req_no_torch.txt

# Extra data_pipeline dependencies (markdown-it-py lives in pyproject.toml, not in requirements.txt)
RUN pip install --no-cache-dir markdown-it-py click pydantic-settings

# Copy the project source
COPY . .

ENV PYTHONPATH=/app

# ── Stage 2: pipeline ─────────────────────────────────────────────────────────
# Offline build stage, shared by the three steps defined in docker-compose.yml:
#   build-graph   (profile: build)  → python data_pipeline/build_layered_graph.py
#   neo4j-import  (profile: import) → python data_pipeline/neo4j_import.py
#   embed         (profile: embed)  → python data_pipeline/embedding_ingest.py
#
# Each step supplies its own command: in docker-compose.yml; the CMD below is only
# the default entry point for a bare `docker run` (not the recommended path).
FROM base AS pipeline

CMD ["python", "data_pipeline/build_layered_graph.py"]

# ── Stage 3: app ──────────────────────────────────────────────────────────────
# RAG online service
FROM base AS app

# Fixed in-container paths, matching the volume mounts in docker-compose.yml
ENV VECTOR_DB_PATH=/data/vector_db
ENV HF_HOME=/data/hf_cache

CMD ["uvicorn", "src.api.app:app", "--host", "0.0.0.0", "--port", "8088"]
