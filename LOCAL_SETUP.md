# Local Environment Setup (Without Docker)

This tutorial is for developers who cannot use Docker. It runs entirely on a Python virtual environment plus a local Neo4j instance.

## 1. Requirements

| Tool | Minimum version | Notes |
|------|---------|------|
| Python | 3.10+ | Runs the core code |
| Neo4j | 5.x | Graph database (install it separately or use Neo4j Desktop) |
| Git | Any | Clone the repository |
| Disk space | ~15GB | Includes model caches (BGE ~1.3GB + CLIP ~400MB) |

## 2. Install Neo4j

### Option A: Neo4j Desktop (recommended on Windows/macOS)

1. Download [Neo4j Desktop](https://neo4j.com/download/)
2. Create a local DBMS and set its password to `neo4j123`
3. Start the database and confirm that port `bolt://localhost:7687` is reachable
4. Install the APOC plugin (DBMS → Plugins → APOC → Install)

### Option B: Command-line installation

```bash
# Windows (choco)
choco install neo4j-community

# macOS
brew install neo4j

# Linux
wget -O - https://debian.neo4j.com/neotechnology.gpg.key | sudo apt-key add -
echo 'deb https://debian.neo4j.com stable latest' | sudo tee /etc/apt/sources.list.d/neo4j.list
sudo apt update && sudo apt install neo4j
```

After installation, set the password:
```bash
neo4j-admin set-initial-password neo4j123
neo4j start  # or neo4j console
```

## 3. Python Environment Setup

```bash
# 1. Clone the repository
git clone <repository-url>
cd <PROJECT_ROOT>/RAG_System

# 2. Create a virtual environment
python -m venv venv

# 3. Activate the virtual environment
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

# 4. Install dependencies
pip install -r requirements.txt

# 5. (Optional) Use a domestic mirror for faster downloads
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

## 4. Configure Environment Variables

In the project root (`<PROJECT_ROOT>/`), copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Edit `.env` and set the following key options:

```ini
# Neo4j (local direct connection)
NEO4J_URI=bolt://localhost:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=neo4j123

# LLM API (Anthropic-protocol direct endpoint; fill in your own relay or self-hosted endpoint)
LLM_PROVIDER=anthropic
ANTHROPIC_BASE_URL=https://your-endpoint.example.com
ANTHROPIC_AUTH_TOKEN=sk-your-key-here
# Model aliases: map sonnet/opus/haiku/fable to the real model names on that endpoint
MODEL_SONNET=your-generation-model
MODEL_OPUS=your-vision-model
MODEL_HAIKU=your-cheap-model

# HuggingFace mirror (faster access over domestic networks)
HF_ENDPOINT=https://hf-mirror.com

# Local paths
VECTOR_DB_PATH=./vector_db
CSV_DIR=./data_pipeline/graph_data/arkui/structure_csv
```

## 5. Build the Knowledge Base (Four Steps)

Run all of the commands below from the `RAG_System/` directory, and make sure the virtual environment is active.

### Step 1: Parse documents → generate CSV

```bash
python data_pipeline/build_layered_graph.py 
```

Output: `data_pipeline/graph_data/arkui/structure_csv/` (15 CSV files)

Time: about 5 minutes

### Step 2: CSV → Neo4j

```bash
python data_pipeline/neo4j_import.py
```

Prerequisite: Neo4j is running and the password in `.env` is correct.

Output: 8,932 nodes in Neo4j plus the full-text index

Time: about 2 minutes

### Step 3: Text vectors → ChromaDB

```bash
python data_pipeline/embedding_ingest.py
```

The first run downloads the BAAI/bge-large-zh model (about 1.3GB); later runs reuse the cache.

Output: the `vector_db/` directory, with a ChromaDB `arkui_docs` collection (about 8,123 entries)

Time: about 15 minutes on the first run, seconds for later incremental runs

### Step 4: Image vectors → ChromaDB

```bash
python data_pipeline/figure_embed.py
```

The first run downloads the openai/clip-vit-base-patch32 model (about 400MB).

Output: a ChromaDB `arkui_figures` collection (about 1,703 entries)

Time: about 8 minutes on the first run (CPU), seconds for later incremental runs

## 6. Start the RAG API Service

```bash
python start.py
```

Or:

```bash
uvicorn src.api.app:app --host 0.0.0.0 --port 8088
```

## 7. Verification

```bash
# 1. Health check
curl http://localhost:8088/health
# Expected: {"status":"healthy","neo4j_connected":true,"chromadb_ok":true,...}

# 2. RAG question answering
curl -X POST http://localhost:8088/query \
  -H "Content-Type: application/json" \
  -d '{"question":"Button 组件怎么用","stream":false}'

# 3. Figure search
curl -X POST http://localhost:8088/figures/search \
  -H "Content-Type: application/json" \
  -d '{"query":"Button","top_k":3}'

# 4. Swagger docs
# Open http://localhost:8088/docs in a browser
```

## 8. Directory Structure at a Glance

```
RAG_System/
├── start.py                 # API entry point
├── requirements.txt         # Python dependencies
├── src/                     # RAG service core
│   ├── main.py              # RAGSystem orchestrator
│   ├── retriever/           # Retriever (vector + graph + query understanding)
│   ├── api/                 # FastAPI routes + models
│   └── config/settings.py   # Pydantic Settings
├── data_pipeline/           # Knowledge construction pipeline
│   ├── build_layered_graph.py  # Step 1: MD → CSV
│   ├── neo4j_import.py         # Step 2: CSV → Neo4j
│   ├── embedding_ingest.py     # Step 3: text vectors
│   ├── figure_embed.py         # Step 4: image vectors
│   └── docs/                   # ArkUI official documentation (read-only)
└── vector_db/               # ChromaDB persistence directory (generated automatically)
```

## 10. FAQ

### Q1: `ModuleNotFoundError: No module named 'src'`

Make sure you are running from the `RAG_System/` directory with the virtual environment active. The code automatically adds the current directory to `sys.path`.

### Q2: Neo4j connection fails

- Confirm that the database is running in Neo4j Desktop
- Check that `NEO4J_URI` in `.env` is `bolt://localhost:7687`
- Check that the password is correct (default `neo4j123`)

### Q3: Cannot download the models (CLIP / BGE)

**Option A: Set a mirror (recommended)**

The code already uses the `hf-mirror.com` mirror internally, so no extra configuration is needed. To specify a different mirror:

- Windows: `set HF_ENDPOINT=https://hf-mirror.com`
- macOS/Linux: `export HF_ENDPOINT=https://hf-mirror.com`

**Option B: Download the model files manually**

If the mirror is still unavailable, download the files on another machine that can reach HuggingFace and copy them over.

**Path note**: the directory where models are stored is determined by `HF_HOME`:
- Local Python run (with `HF_HOME` unset): `C:\Users\<username>\.cache\huggingface\hub\` (Windows) or `~/.cache/huggingface/hub/` (macOS/Linux)
- Docker run: `./data/hf_cache/hub/` (under the project root; inside Docker it is `/data/hf_cache/hub/`)

**BGE text model** (`BAAI/bge-large-zh`, about 1.3GB):

```bash
# Download on a machine with network access, using huggingface-cli
pip install huggingface_hub
huggingface-cli download BAAI/bge-large-zh --local-dir ./bge-large-zh

# Copy to the target machine (Docker path shown as an example):
# Put the whole folder's contents into: data/hf_cache/hub/models--BAAI--bge-large-zh/snapshots/<hash>/

# If you run Python locally, put them into:
# C:\Users\<username>\.cache\huggingface\hub\models--BAAI--bge-large-zh\
```

The key files that must be present: `config.json`, `tokenizer.json`, `tokenizer_config.json`, `modules.json`, `sentence_bert_config.json`, `pytorch_model.bin`, `1_Pooling/config.json`

**CLIP image model** (`openai/clip-vit-base-patch32`, about 400MB):

```bash
# Download on a machine with network access, using huggingface-cli
huggingface-cli download openai/clip-vit-base-patch32 --local-dir ./clip-vit-base-patch32

# Copy to the target machine (Docker path shown as an example):
# Put the whole folder's contents into: data/hf_cache/hub/models--openai--clip-vit-base-patch32/snapshots/<hash>/

# If you run Python locally, put them into:
# C:\Users\<username>\.cache\huggingface\hub\models--openai--clip-vit-base-patch32\
```

The key files that must be present: `config.json`, `preprocessor_config.json`, `tokenizer_config.json`, `tokenizer.json`, `vocab.json`, `merges.txt`, `pytorch_model.bin`

### Q4: ChromaDB reports a sqlite3 version error

```bash
pip install chromadb --upgrade
# or downgrade the SQLite dependency
pip install pysqlite3-binary
```

### Q5: How to reset the data

```bash
# Clear Neo4j data
# Neo4j Desktop: DBMS → Terminal → run MATCH (n) DETACH DELETE n

# Clear the vector database
rm -rf vector_db/

# Rebuild
python data_pipeline/build_layered_graph.py 
python data_pipeline/neo4j_import.py
python data_pipeline/embedding_ingest.py
python data_pipeline/figure_embed.py
```

### Q6: Cleaning up a leftover kg_server process (the resident retrieval service)

kg_server (`RAG_System/scripts/kg_server.py`, port 8089) is the resident retrieval service; if it exits abnormally it leaves behind a process or a PID file, which makes later `kg_query.py --health` calls wait forever.

```bash
# 1. Kill all leftover python processes
powershell -Command "Get-Process python -ErrorAction SilentlyContinue | Stop-Process -Force"

# 2. Remove the orphaned PID file (a pointer to a dead process makes kg_query.py poll forever)
rm -f ~/.kg_server.pid

# 3. Confirm the port is released
powershell -Command "Get-NetTCPConnection -LocalPort 8089 -ErrorAction SilentlyContinue"
# Empty output = released
```

**Key points for starting kg_server**:
- You must set `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1`; otherwise bge model initialization goes online and hangs for 4 minutes
- Cold start takes about 30-60s (loading bge); later retrievals take about 0.2s
- Port `8089`, overridable with `KG_SERVER_PORT`; address `127.0.0.1`

**Key paths**:

| Item | Path |
|----|------|
| kg_query.py (project source) | `<PROJECT_ROOT>/Skills/kg-query/scripts/kg_query.py` |
| kg_query.py (global install) | `~/.claude/skills/kg-query/scripts/kg_query.py` |
| kg_server.py | `<PROJECT_ROOT>/RAG_System/scripts/kg_server.py` |
| .env | `<PROJECT_ROOT>/RAG_System/.env` (NEO4J_PASSWORD / OPENAI_API_KEY / GRAPH_DIR, and so on) |
| Graph CSV input | `<PROJECT_ROOT>/RAG_System/data_pipeline/graph_data/arkui/structure_csv/` |
| Vector database | `<PROJECT_ROOT>/RAG_System/data/vector_db` |
| Neo4j data volume | `<PROJECT_ROOT>/data/neo4j` (bind mount, easily lost) |
| kg_server log | `/tmp/kgserver.log` |
| PID file | `~/.kg_server.pid` (format `pid:port`) |

### Q7: Key points for calling the Claude CLI (skill / benchmark)

**Skill retrieval** (`kg_query.py`):
- To guarantee a return that does not call the LLM and is fast, set `KG_QUERY_NO_LLM=1`; queries then go to `/retrieve`, whose query understanding **forces the rule layer** and is unaffected by `RAG_QU_LLM`. LLM intent understanding is enabled only on `/skill-retrieve`, by `RAG_QU_LLM=1` (off by default; once on, a single query goes from milliseconds to tens of seconds)

**CLI parameters for the benchmark**:
- `--output-format stream-json` together with `-p` (print mode) **must be paired with `--verbose`**, otherwise it fails with `requires --verbose`
- `--allowed-tools "Bash,Read"`: on Windows the Bash tool maps to PowerShell, so no change is needed
- `--max-turns`: 20 for the generation stage (`_GEN_MAX_TURNS`); 8 turns are not enough to complete the sequence of triggering the skill, retrieving, and generating
- `--disable-slash-commands`: used by the control arm (to disable the skill); the rag arm does not add it
- `HF_HUB_OFFLINE=1` + `TRANSFORMERS_OFFLINE=1`: required when starting kg_server
