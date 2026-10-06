# Retrieval Modes & Output Reference

Detailed reference for `kg_query.py` modes, output schemas, and worked examples. Read this when the quick guidance in `SKILL.md` is not enough.

## Retrieval modes (`--mode`)

| Mode | When to use | Strength | Weakness |
|------|-------------|----------|----------|
| `hybrid` (default) | General queries | Combines semantic vector match + precise graph relations | None |
| `graph` | Known component name, need exact relations | Exhaustive listing of properties / events / APIs | Cannot handle vague descriptions |
| `vector` | Vague / scenario-style descriptions | Strong semantic understanding | May return semantically-close-but-imprecise results |

## Common flags

| Flag | Default | Purpose |
|------|---------|---------|
| `--top-k` | 3 | Number of results to return |
| `--max-hops` | 1 | Graph expansion switch: `1` = single-hop expansion, `0` = no expansion (graph / hybrid modes). Multi-hop expansion has been removed |
| `--timeout` | 60 | HTTP request timeout in seconds (generous by default: enough for a rule-layer query plus, if `RAG_QU_LLM=1`, the extra LLM interpretation call) |

## Output schemas

### `--compact` (recommended for CLI)

```
查询: List divider property
意图: attribute_query (置信度 0.85)
实体: List, divider
检索: 向量 5, 图谱 3, 融合 5 (0.32s)
------------------------------------------------------------
1. List (Attribute) score=0.872 [both]
   divider 属性：设置列表分割线样式，类型为 DividerConfiguration...

2. List (API) score=0.745 [vector]
   List() 构造函数，用于创建可滚动的列表容器...
```

### `--text-only` (feed into LLM reasoning)

```
【List】(Attribute)
divider 属性：设置列表分割线样式，类型为 DividerConfiguration...

【List】(API)
List() 构造函数，用于创建可滚动的列表容器...
```

### `--json` (programmatic handling)

Full JSON object:

```json
{
  "question": "...",
  "intent": "attribute_query",
  "intent_confidence": 0.85,
  "entities": [{"name": "List", "type": "Component"}, {"name": "divider", "type": "Attribute"}],
  "results": [
    {
      "uid": "...", "title": "List", "text": "...",
      "node_type": "Attribute", "score": 0.872,
      "source": "both", "vector_score": 0.71, "graph_score": 0.90
    }
  ],
  "meta": {
    "mode": "hybrid", "top_k": 3, "max_hops": 1,
    "vector_hits": 5, "graph_hits": 3, "fused_hits": 5,
    "elapsed_sec": 0.32
  }
}
```

## Worked query examples

| User question | Recommended command | Expected return |
|---------------|---------------------|-----------------|
| "Does List have a `dividerColor` property?" | `--mode graph` | All `HAS_ATTRIBUTE` relations of List; confirm whether `dividerColor` exists |
| "What is Button's onClick callback parameter type?" | `--mode graph` | Button's `HAS_EVENT` relations with onClick signature and param type |
| "How to make a horizontally swipeable tab switch" | `--mode vector` | Semantically matches Tabs component example code |
| "How to use Navigation component" | `--mode hybrid` | Navigation API signature + usage example + property list |
| "What does error code 100001 mean?" | `--mode graph` | Exact match on ErrorCode node |
| Compile error: "Property 'xxx' does not exist on 'List'" | `--mode graph` | List's legal property list; confirm whether `xxx` exists |

## Architecture (background)

`kg_query.py` is a thin HTTP client. It calls a resident `kg_server` (FastAPI on `127.0.0.1:8089`) that holds the `bge` embedding model, Neo4j driver, and ChromaDB collection as singletons. This avoids re-loading the model on every call.

- `/skill-retrieve` (POST) — used by `kg_query.py` for retrieval. Runs the shared `QueryUnderstanding` (which honours `RAG_QU_LLM`) and then dual-path retrieval (vector + graph, graph expansion is a single hop) fused with fixed equal weights v:g = 0.5:0.5.
- `/retrieve` (POST) — legacy flat-shape retrieval endpoint (no generation). Same retrieval pipeline, but its query understanding is **forced to the rule layer** and ignores `RAG_QU_LLM`. `kg_query.py` switches to it when `KG_QUERY_NO_LLM=1`.
- `/query` (POST) — full RAG: retrieval plus LLM answer generation (SSE streaming by default).
- `/rank-candidates` (POST) — semantic re-ranking inside a candidate subset (used by the matching stage).
- `/health` (GET) — service health (Neo4j connected, ChromaDB ok, vectordb count).

## Query understanding: rule layer by default

`QueryUnderstanding` extracts intent, entities, graph keywords, and the vector query. **The default interpreter is rule-based and costs no model calls** — a single query takes milliseconds.

An optional LLM interpreter exists. It is off by default and is only constructed when the environment variable `RAG_QU_LLM=1` is set. Because it adds one LLM call per (long) query, it raises per-query latency from milliseconds to tens of seconds. If the call fails or returns unparseable JSON, the retrieval silently falls back to the rule layer field by field, so enabling it cannot perform worse than the rule baseline.

`KG_QUERY_NO_LLM=1` selects `/retrieve`, whose understanding is hard-wired to the rule layer. Use it when you want a guaranteed no-LLM, fast retrieval — for example to measure pure retrieval quality while `RAG_QU_LLM=1` is on for the other arm. It is the `kg_query.py` counterpart of the `allow_llm=False` argument on the endpoint.
