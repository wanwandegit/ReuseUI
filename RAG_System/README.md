# RAG System

A document question-answering system built on retrieval-augmented generation (RAG). It takes a natural-language description as input and returns a runnable code snippet.

Through dual-path recall that combines vector retrieval with a knowledge graph, it injects structured knowledge from the documentation, such as components, attributes, events, APIs, and examples, into the large model's context, constraining code generation and reducing hallucination.

---

## Project structure

```
RAG_System/
├── README.md               # this document (project overview)
├── requirements.txt        # Python dependencies
├── pyproject.toml          # project configuration
├── Dockerfile              # multi-stage build (base / pipeline / app)
│
├── src/                    # RAG service core (retrieval + generation + design document)
└── data_pipeline/          # offline knowledge-graph construction pipeline
```

Detailed documentation:
- `src/` → see [src/README.md](./src/README.md) (includes the RAG system design document)
- `data_pipeline/` → see [data_pipeline/README.md](./data_pipeline/README.md)

---

## System architecture

```
User query (natural language)
    │
    ▼
QueryUnderstanding (query-understanding layer)
    ├── Rule layer: intent classification (8 types) + entity extraction + keyword expansion (zero latency)
    └── LLM layer: precise intent/entity/rewritten query (triggered when the query is ≥ 10 characters; on failure it falls back to the rule layer)
    │
    ├── VectorRetriever ──── ChromaDB + BAAI/bge-large-zh (weight 0.7)
    │   └── uses the rewritten vector_query for semantic retrieval
    │
    ├── EnhancedGraphRetriever ──── Neo4j full-text index + exact match (weight 0.3)
    │   ├── Step1: entity exact match (+0.15 bonus)
    │   ├── Step2: multi-keyword parallel full-text retrieval
    │   ├── Step3: node-type/layer filtering (by intent)
    │   ├── Step4: 1-to-2-hop relation expansion (hop count decided by intent)
    │   └── Step5: intent-based reranking
    │
    └── Weighted fusion (deduplicated by uid) → top-k results
           │
           ▼
       LLM generation (intent hint + reference documents + user question)
       LLM API → code
```

**Query intent types (8)**: `how_to_use` / `api_signature` / `attribute_query` / `event_query` / `error_code` / `example_request` / `layout_relation` / `concept_explain`

**Data sources**:

```
Official Markdown documents
    └── data_pipeline offline construction
          ├── structure_csv/ → Neo4j knowledge graph (graph retrieval)
          └── structure_csv/ → ChromaDB vector database (vector retrieval)
```

---

## Core capabilities

- **Offline knowledge construction**: Markdown documents → structured CSV → Neo4j knowledge graph + ChromaDB vector database
- **Dual-path retrieval**: query understanding (8 intents) → vector semantic retrieval + graph structural retrieval → weighted fusion
- **Code generation**: the retrieved context is injected into the LLM, which generates runnable code
- **Figure retrieval**: CLIP encodes document screenshots → visual similarity matching
- **Retrieval evaluation**: a four-dimension, eight-metric suite plus a 100-item annotated test set
- **Document normalization**: the `/doc-spec` skill converts any Markdown file into the standard format

---

## Quick start with Docker

```bash
# In the ReuseUI/ root directory

# 1. Configure environment variables
cp .env.example .env
# LLM credentials/model configuration live in the project-root .env (such as ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN /
# AGENT_MATCHING_MODEL and so on; see the .env.example notes); RAG_System/.env holds the graph configuration such as Neo4j

# 2. Start Neo4j
docker compose up neo4j -d

# 3. Offline construction (four independent steps, rerun as needed)
docker compose run --rm build-graph    # parse MD → structure_csv (~5 minutes)
docker compose run --rm neo4j-import  # CSV → Neo4j (~2 minutes, requires Neo4j healthy)
docker compose run --rm embed          # text embeddings → ChromaDB (~15 minutes the first time, includes model download)
docker compose run --rm figure-embed   # image embeddings → ChromaDB (~5 minutes the first time, includes CLIP download)

# 4. Start the RAG API service (listening on http://localhost:8088)
docker compose up app

# 5. API query (SSE streaming, default)
curl -N -X POST http://localhost:8088/query \
  -H "Content-Type: application/json" \
  -d '{"question": "Button组件的onClick事件怎么用"}'

# non-streaming query
curl -X POST http://localhost:8088/query \
  -H "Content-Type: application/json" \
  -d '{"question": "Button组件的onClick事件怎么用", "stream": false}'

# skip RAG retrieval and ask the LLM directly
curl -X POST http://localhost:8088/query \
  -H "Content-Type: application/json" \
  -d '{"question": "什么是 RAG", "use_rag": false}'
```

> **Key optimization**: the three build steps are independent, and their data is bind-mounted to the local `./data/`. After changing the graph, only `neo4j-import` needs to be rerun; embedding supports incremental ingestion, and the locally cached model is not downloaded again.

---

## REST API

Once the service is running, it is available at `http://localhost:8088`, with the Swagger UI at `http://localhost:8088/docs`.

### Endpoints

| Method | Path | Description |
|------|------|------|
| POST | `/query` | Submit a natural-language query; returns an SSE stream by default |
| GET | `/health` | Health check |

### POST /query

**Request parameters:**

| Field | Type | Required | Default | Description |
|------|------|------|------|------|
| `question` | string | yes | - | Natural-language query, 1-2000 characters |
| `stream` | bool | no | `true` | Whether to stream the output over SSE |
| `use_rag` | bool | no | `true` | Whether to enable RAG retrieval; when `false`, retrieval is skipped and the LLM is called directly |
| `top_k` | int | no | environment variable | Number of snippets returned by retrieval (1-50) |
| `max_hops` | int | no | environment variable (1) | Graph expansion switch: `0` = no expansion, `>=1` = single-hop expansion; multi-hop expansion is not supported (values 0-5 are accepted only as a lenient validation range for backward compatibility with older clients) |
| `temperature` | float | no | environment variable | LLM generation temperature (0.0-2.0) |
| `max_tokens` | int | no | environment variable | Maximum LLM output tokens (1-8000) |

**Streaming SSE response (stream=true, default):**
```
data: {"intent":"how_to_use","intent_confidence":0.85,"entities":["Button"],"rag_enabled":true}

data: {"token":"Button","index":0}
data: {"token":" 组件","index":1}
...
data: {"done":true}
```

Each `data:` line is a single JSON object. The first line carries the intent and entity metadata, the following lines are token increments, and the last line contains `done: true`.

**Non-streaming response (stream=false):**
```json
{
  "question": "Button组件的onClick事件怎么用",
  "answer": "@Component\nstruct ...",
  "intent": "event_query",
  "intent_confidence": 0.85,
  "entities": ["Button", "onClick"],
  "vector_hits": 5,
  "graph_hits": 8,
  "context_used": 5,
  "rag_enabled": true
}
```

### GET /health

```json
{
  "status": "healthy",
  "neo4j_connected": true,
  "chromadb_ok": true,
  "vectordb_count": 5444
}
```

### Starting the API for local development

```bash
cd RAG_System
pip install fastapi uvicorn sse-starlette
uvicorn src.api.app:app --host 0.0.0.0 --port 8088
```

---

## Local development start (CLI)

```bash
cd RAG_System

# install dependencies
python -m venv venv
venv\Scripts\activate      # Windows
pip install -r requirements.txt

# configure environment variables (using the root .env.example)
cp ../.env.example .env

# build the graph (requires a local Neo4j; see data_pipeline/README.md)
python data_pipeline/build_layered_graph.py
python data_pipeline/neo4j_import.py
python data_pipeline/embedding_ingest.py

# start the RAG service
python run.py --cli --interactive
```

---

## Technology stack

| Component | Technology |
|------|------|
| Vector retrieval | ChromaDB + BAAI/bge-large-zh |
| Graph retrieval | Neo4j 5.x (bolt protocol, full-text index) |
| Code generation | Any Anthropic-protocol-compatible endpoint (`LLM_PROVIDER=anthropic`; credentials in .env) |
| Document parsing | markdown-it (CommonMark) |
| REST API | FastAPI + uvicorn + SSE streaming |
| Configuration management | Pydantic BaseSettings v2 |
| CLI | click |
| Containerization | Docker Compose (6 services + 5 volumes) |

---

## Key configuration (.env)

| Variable | Default | Description |
|------|--------|------|
| `NEO4J_URI` | `bolt://neo4j:7687` | Neo4j address (inside Docker) |
| `NEO4J_USERNAME` | `neo4j` | Neo4j username |
| `NEO4J_PASSWORD` | `neo4j123` | Neo4j password |
| `TOP_K` | `5` | Number of results returned by retrieval |
| `MAX_HOPS` | `2` | Graph expansion hop count |
| `MAX_TOKENS` | `2000` | Maximum number of generated tokens |
| `VECTOR_DB_PATH` | `/data/vector_db` | ChromaDB path (inside Docker) |
| `LOG_LEVEL` | `INFO` | Log level |
| `API_PORT` | `8088` | API listening port |
| `API_TIMEOUT` | `60` | API request timeout (seconds) |

---

## Related documentation

- [src/ module documentation and RAG design](./src/README.md)
- [data_pipeline/ construction pipeline](./data_pipeline/README.md)
- [Input document specification (required reading before adding your own documents)](../Skills/doc-spec/references/spec-details.md)
- [graph_data/ graph artifacts and field descriptions](./data_pipeline/graph_data/README.md)
- [Document normalization skill](../Skills/doc-spec/) (Claude Code `/doc-spec` command)

---

## Document normalization skill

Rewrites loosely structured Markdown documents into standard documents that conform to the `doc_spec.md` specification, so that they can be parsed correctly by `MarkdownParser` and built into the knowledge graph.

### Usage

```bash
# invoke it in Claude Code
/doc-spec <source document path or entity description>

# example: normalize an existing document
/doc-spec ./docs/my-component.md

# example: generate a new document from a description
/doc-spec "一个名为 ListView 的滚动列表组件，支持纵向滚动、下拉刷新"
```

### Installation

After cloning the project, copy the skill into Claude Code's skills directory:

```bash
# project level (recommended, takes effect only in the current project)
cp -r Skills/doc-spec/ .claude/skills/doc-spec/

# personal level (applies to all projects)
cp -r Skills/doc-spec/ ~/.claude/skills/doc-spec/
```

See [Skills/doc-spec/](../Skills/doc-spec/) for details.
