---
name: kg-query
description: Query a local knowledge graph built from official ArkUI/OpenHarmony docs to retrieve exact component API information — property names, event callback signatures, type constraints, enum values, usage examples, and error codes. Use whenever you are generating or fixing ArkTS code and need to verify a component's real API signature instead of guessing from memory (e.g. "does List have a dividerColor property", "what is the onClick callback parameter type", "should I use Refresh or List.pullRefresh for pull-to-refresh"). Also use when the user asks about an ArkUI component's API/properties/events/usage, or when fixing a compile error like "Property 'xxx' does not exist on type 'List'". Do NOT use for general programming questions unrelated to ArkUI components, or for full design-to-code workflows.
---

# ArkUI Knowledge Graph Lookup

To look up an ArkUI component's real API, run the `kg_query.py` script. It queries a local knowledge graph (built from official docs) plus a vector store and returns exact property names, event signatures, type constraints, enum values, and usage examples. Use it to verify API details instead of guessing from memory.

**You MUST run `kg_query.py` via Bash to get real retrieval results. This document only tells you how to call the script — it does NOT contain the component APIs themselves. Do not generate code based on this document's text alone; always retrieve first.**

## Retrieval strategy (READ THIS — most failure comes from misusing results)

The #1 cause of compile errors even after retrieval is **attaching a property to the WRONG component type** (e.g. `divider` belongs to `List`, but is wrongly put on `ListItem`/`Column`; `placeholder` belongs to `Search`/`TextInput`, not `SearchAttribute`). Retrieval gives you the right API — your job is to attach it to the component that declares it.

**Query efficiently — do NOT waste turns:**
- Query with **"component name + the specific property/API you need"**, e.g. `"List divider"`, `"Tabs barPosition"`, `"Search placeholder"`. NOT broad queries like `"List all properties"` — they return noise and burn turns.
- For "which component owns property X" or "list this component's properties" → use **`--mode graph`**: it returns the component's declared properties/events unambiguously, making ownership clear.
- **Cap retrieval at 1–2 queries per component.** Query once, read the result, then WRITE CODE. Do not repeatedly query the same component — that exhausts your turn budget and produces no code.
- After retrieving, move on to writing code. Do not query components you already know (common attributes below).

## Run the script

Always use `--compact` to keep the output small in the CLI context window.

The script is at the project's `Skills/kg-query/scripts/kg_query.py` — run it relative to the project root (skill is project-level, not global).

```bash
# Best for "does component X have property Y / which component owns Y": graph mode
python "Skills/kg-query/scripts/kg_query.py" "List divider" --mode graph --compact

# Known component, confirm a specific API: component + focus, hybrid mode
python "Skills/kg-query/scripts/kg_query.py" "Tabs barPosition" --compact

# Vague / scenario-style description → vector mode
python "Skills/kg-query/scripts/kg_query.py" "how to make a horizontally swipeable tab switch" --mode vector --compact

# Check the retrieval service is up
python "Skills/kg-query/scripts/kg_query.py" --health

# Scope to a specific custom component library (namespace), e.g. only the advanced_ui library
python "Skills/kg-query/scripts/kg_query.py" "Chip 属性" --lib advanced_ui --compact
```

The script auto-locates its backend (Neo4j, vector DB, `.env`) via an internal path resolver, so it runs correctly from **any working directory** — just run the command as-is.

Run `python "Skills/kg-query/scripts/kg_query.py" --help` to see all flags if you need something not shown here.

## Custom component libraries (custom:xxx source)

The knowledge base may contain **user custom component libraries** in addition to official ArkUI docs. Each result is tagged with a `namespace`: `official` or `custom:<lib>`.

- **同名组件优先自定义**：when a component name exists in both official docs and a registered custom library (e.g. `Button`, `Counter`, `Chip`), the custom-library version is ranked first. Trust the highest-ranked source's signature; the two may differ.
- **`--lib <name>`** scopes retrieval to one library (`advanced_ui` or `custom:advanced_ui`). Use it when you know the design target uses a specific custom library.
- **结果来源标注**：compact/`--text-only` output prefixes the source, e.g. `(graph|custom:advanced_ui)` — code a custom component per its `custom:` signature, not the official one.

## When to query

- **When generating ArkTS code**: for any component-specific property / event / type you are not certain about, query first, then write. Do not invent component-specific attributes.
- **When fixing a compile error like `Property 'X' does not exist on type 'YAttribute'`**: read it as "X is not owned by Y". Query with `--mode graph` to find which component actually declares X, then attach X to that component (or replace with the correct property of Y).
- **Constructor variants & usage constraints**: some components have multiple constructors with different rules — query the component (graph mode) and read each constructor's constraints. E.g. `Button(label: ResourceStr, ...)` (with a text label) **cannot have child components**, while `Button(options)` can. Do NOT pass a label AND nest children — that's a compile error. Same pattern: check a component's constructor variants before nesting children into it.
- **Common attributes** inherited from `CommonAttribute` (width / height / padding / margin / backgroundColor / borderRadius / etc.) are safe to use directly without querying.
- Query with **"component name + focus"** for the most precise result (e.g. `"List divider"`, `"Button onClick signature"`, `"Tabs barPosition"`).

## Output flags at a glance

| Flag | When to use |
|------|-------------|
| `--compact` | Default. Each result: title + score + first 200 chars. Best for CLI context. |
| `--text-only` | Plain text only, good to feed straight into your next reasoning step. |
| `--json` | Full structured result (intent, entities, scores). For programmatic handling. |
| `--health` | Check whether the retrieval service is available. |

## How to use results (turn retrieval into correct code)

- Cross-check the returned `intent` and `entities` match what you asked.
- Pick the 1–3 results most directly relevant to the question.
- **CRITICAL — attribute ownership**: a property returned for component X must be set on the **construct X(...)** itself or its attribute chain — NOT on a different component or a different component's `*Attribute` type. If the result says "`divider` is a property of `List`", write `List() { ... }.divider({...})`. Do not write `ListItem().divider(...)` or `Column().divider(...)` — that compiles to "Property 'divider' does not exist on 'ListItemAttribute'/'ColumnAttribute'".
- If two parts of your UI need similar features (e.g. swipe-to-refresh on a list), check WHICH component owns the feature first (`Refresh` owns `pullRefresh`'s concept; `List` does not have `pullRefresh`) — attach to the owner.
- If a retrieved API conflicts with your memory, **trust the retrieval** — the knowledge graph is built from official docs.
- If results are empty, the component may not be in the graph; fall back to your own knowledge but note the uncertainty.

## Service auto-start (no manual setup)

On first call, `kg_query.py` automatically launches a resident `kg_server` process in the background (≈30–60s to load the bge embedding model on cold start; progress prints to stderr). Subsequent calls reuse it and a single retrieval takes ~0.2s. You do not need to start anything manually.

If `--health` returns `unhealthy`, the backend (Neo4j / .env) is likely down. See `reference/troubleshooting.md`.

## Further reference (read on demand)

- `reference/modes_and_output.md` — hybrid / graph / vector mode selection, full output schema, worked query examples.
- `reference/troubleshooting.md` — Neo4j / ChromaDB / `.env` requirements, `--health` diagnostics, common errors and fixes.
