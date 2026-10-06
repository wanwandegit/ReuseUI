# Troubleshooting & Backend Requirements

Read this when `--health` returns `unhealthy` or retrieval fails.

## Backend dependencies

The resident `kg_server` (auto-launched by `kg_query.py`) holds these as singletons after first start:

| Dependency | Purpose | Auto-managed by skill? |
|------|------|---------|
| **Neo4j** | Knowledge graph storage; must be running locally (`neo4j console`) | ❌ User starts it |
| **ChromaDB** | Vector store (file-based, no service to start) | ✅ |
| **`.env`** | Project root `.env` needs `NEO4J_URI` / `NEO4J_USERNAME` / `NEO4J_PASSWORD`, a valid `OPENAI_API_KEY`, and `VECTOR_DB_PATH` | ❌ User configures |
| **kg_server process** | Resident retrieval service (bge + Neo4j driver singleton) | ✅ Skill auto-spawns / reuses |

## Diagnosing with `--health`

```bash
python "~/.claude/skills/kg-query/scripts/kg_query.py" --health
```

Healthy output:
```json
{ "status": "healthy", "neo4j_connected": true, "chromadb_ok": true, "vectordb_count": 8123, "figure_count": 0 }
```

If `unhealthy`, check Neo4j and `.env` first (see table below).

## Manual control (usually not needed)

```bash
# Check health without triggering auto-spawn
python "~/.claude/skills/kg-query/scripts/kg_query.py" --health

# Run kg_server in the foreground (to see logs while debugging)
python RAG_System/scripts/kg_server.py

# PID file location (shared across projects): ~/.kg_server.pid
# File content is one line: pid:port
```

## Common errors and fixes

| Problem | Likely cause | Fix |
|------|------|------|
| `--health` returns `unhealthy` | Neo4j not started | Start Neo4j: `neo4j console` or `docker start neo4j` |
| Retrieval returns empty | Vector DB / graph not built | Run `python RAG_System/run.py pipeline` to build data |
| `ModuleNotFoundError: No module named 'src'` | Wrong working directory | Run from project root (`ReuseUI/`), or use the absolute script path |
| `neo4j.exceptions.AuthError` | `.env` misconfigured | Check `NEO4J_*` credentials in `RAG_System/.env` |
| `kg_server 启动超时` (spawn timeout) | bge model load took >120s, or backend down | Run `python RAG_System/scripts/kg_server.py` in foreground, watch stderr |
| Retrieval result seems outdated | Knowledge graph data is stale | Re-run the data pipeline to refresh |

## Cold-start vs steady-state timing

- **First call** (no kg_server running): `kg_query.py` spawns `kg_server` detached, polls `/health` until ready (≈30–60s for bge load), then retrieves. stderr prints progress: `kg_server 未运行，自动拉起中` → `后台启动（PID xxx, port 8089）` → `仍在等待...` → `就绪，开始检索`.
- **Subsequent calls**: service already healthy, single retrieval ~0.2s.
- **Query-understanding latency**: by default the interpreter is the rule layer and adds no model call (milliseconds). When `RAG_QU_LLM=1` is set, the optional LLM interpreter runs one extra call (intent + entity extraction) over the network — 10–25s is normal and is a network bottleneck, not cold-start. To keep retrieval fast while `RAG_QU_LLM` is on, set `KG_QUERY_NO_LLM=1`: it routes `kg_query.py` to `/retrieve`, whose query understanding is hard-wired to the rule layer. To measure pure retrieval without the LLM layer at all, leave `RAG_QU_LLM` unset.
