# Agent: Multimodal UI Code Generation Engine

## Role

It takes a design file (.sketch, with a PNG screenshot as an optional input) and outputs ArkTS declarative UI code.

3-State DAG pipeline: Parsing → Matching → Generation → Compilation

## LLM Invocation (Unified Provider)

All LLM calls are wrapped in `Agent/claude_cli/client.py`. The default is the SDK Provider; when
`LLM_PROVIDER=claude_cli` is set, the Claude Code CLI only relays messages to the model, while the
existing Python `LocalToolExecutor` keeps running `kg_query` and the file tools.

| Stage | Invocation | max_turns | Tools |
|------|---------|-----------|------|
| Matching semantic annotation | Provider, multimodal | 1 | The CLI path uses only Read to ingest the temporary image |
| Tree abstraction (Phase 1) | Provider, text only | 1 | None |
| Code generation (Phase 3) | Provider + Python tool-use | 5 | `kg_query` |
| Compilation repair | Provider + Python tool-use | 8 | `kg_query` + `read_file`/`edit_file`/`write_file` |

**Model routing**: determined by the project-root `.env` or by environment variables:
- `AGENT_MATCHING_MODEL` → `GLM-5.2` (multimodal; used by matching to read images and annotate)
- `MODEL_SONNET` → `DeepSeek-V4-Flash-0731` (generation, tree abstraction, and repair; fast and cheap)
- `MODEL_OPUS` → `GLM-4.5V` (fallback multimodal model)

**⚠️ On multimodality**: Matching must read images to annotate, so it depends on the underlying model supporting vision.
Once a multimodal model is assigned to `AGENT_MATCHING_MODEL`, the SDK passes it the image directly as base64; the CLI
Provider writes a single temporary PNG and exposes only `Read`, then cleans it up as soon as it finishes.

## Architecture Overview

```
.sketch file (PNG optional)
        │
        ▼
┌──────────────────────────────────────────────────────────────────┐
│  Agent Workflow (DAG)                                            │
│                                                                  │
│  State 1: perception/    design structure repair                 │
│    .sketch → cleaned UI tree JSON                                │
│           │                                                      │
│           ▼                                                      │
│  State 2: matching/       semantic annotation                    │
│    UI tree + screenshot → tree with semantic_label               │
│           │                                                      │
│           ▼                                                      │
│  State 3: generation/    code generation (three phases)          │
│    annotated tree → code tree/PageIR shadow → chunked generation │
│           │                                                      │
│           ▼                                                      │
│  State 4: compilation/   compile check + automatic repair        │
│    hvigorw compile → on failure, claude CLI repairs → recompile  │
│                                                                  │
│  Memory: memory/      task memory + long-term knowledge (empty)  │
└──────────────────────────────────────────────────────────────────┘
        │
        ▼
  ArkTS code files (.ets)
```

## Directory Structure

```
Agent/
├── README.md               # This document
├── config.py                # Agent global configuration (Pydantic Settings)
├── claude_cli/              # Unified model orchestration, providers, and Python tool execution
│   ├── client.py            # ClaudeCLI: tool-use loop and stage factory
│   ├── providers.py         # SDK Provider + Claude CLI relay Provider
│   ├── cli_runner.py        # Restricted claude -p process, timeouts, and concurrency
│   └── relay_protocol.py    # messages/tools relay protocol
├── perception/              # State 1: design structure repair
│   ├── README.md
│   ├── models.py            # SpatialState data types
│   ├── node.py              # Node class (coordinates, hierarchy, original layers)
│   ├── adjuster.py          # SketchStructureAdjuster core logic
│   └── processor.py         # PerceptionProcessor public interface
├── matching/                # State 2: semantic annotation
│   ├── README.md
│   ├── models.py            # MatchingState data types
│   ├── cropper.py           # Image cropping and encoding
│   ├── annotator.py         # Semantic annotator (SDK multimodal image reading)
│   ├── postprocess.py       # Post-processing (fills extraction, field ordering, number normalization)
│   └── processor.py         # MatchingProcessor public interface
├── generation/              # State 3: PageIR shadow + default node chunked generation
│   ├── README.md
│   ├── models.py            # GenerationState + CodeBlockNode + ValidationErrors
│   ├── abstraction_prompts.py # Tree-abstraction prompt templates (block/none binary classification)
│   ├── abstraction.py       # TreeAbstracter: claude CLI labels code_block_type(block/none)
│   ├── code_tree.py         # CodeTreeBuilder: abstract tree → CodeBlockNode tree, keeping all non-empty visual fields
│   ├── page_ir.py           # Responsive full-page layout contract + full-page prompt
│   ├── prompt_builder.py    # _build_unified_prompt: unified prompt (child-node code embedded in visual_props)
│   └── processor.py         # GenerationProcessor public interface
├── workflow/                # DAG workflow engine
│   ├── README.md
│   ├── states.py            # StateData aggregate exports
│   ├── engine.py            # UIWorkflow orchestrator
│   └── cli.py               # CLI entry point
└── memory/                  # Task memory (not yet implemented)
    └── README.md
```

## Relationship to External Modules

| External module | Interaction | Description |
|----------|---------|------|
| **RAG_System** (`RAG_System/`) | Calls `kg_query.py` directly (KG injection) / invokes the skill through the claude CLI | Retrieves component APIs from the knowledge graph for the generation stage to consult |

## Configuration

Environment variables use the `AGENT_` prefix. **Secrets live only in `.env`; no API key is hard-coded in the code**.

| Variable | Description |
|------|------|
| `AGENT_KG_INJECT_ENABLED` | KG injection switch (default true; false skips pre-retrieval, for ablation experiments) |
| `AGENT_GENERATION_MODE` | page / node / hybrid (default node) |

**LLM endpoint configuration** (project-root `.env`): model routing is determined by `.env` or environment variables:
- `AGENT_MATCHING_MODEL` → `GLM-4.5V` (multimodal; used by matching to read images and annotate)
- `AGENT_MATCHING_MATCH_MODEL` → `DeepSeek-V4-Flash-0731` (matching component matching, text only; defaults to MODEL_SONNET)
- `MODEL_SONNET` → `DeepSeek-V4-Flash-0731` (generation, tree abstraction, component matching)
- `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` supply the credentials for the Anthropic-protocol endpoint

## Usage

```bash
# Full pipeline
python -m Agent.workflow.cli --sketch xxx.sketch --mode full --output ./output

# Resume from an already-annotated JSON (skips parsing and matching)
python -m Agent.workflow.cli --mode from_tagged --tagged-json tagged_tree.json --output ./output
```

## Architecture Constraints

- The Agent does not import RAG_System's internal modules; it interacts through the `kg_query.py` script (KG injection)
- States are implemented in-house; LangGraph is not used
- The entry point is a CLI first; an HTTP API is not a priority
- `GenerationState.errors` uses a structured format (`ValidationErrors`), not `list[str]`

## Known Limitations

- Only single-page designs are supported; in a multi-page file only the first screen is used
- All LLM calls go through the SDK (including matching's image reading); matching's annotator uses SDK multimodality through `Annotator(generator=build_matching_generator())`
- SDK calls in the generation and repair stages: max_turns=1 for tree abstraction (pure classification), and 15 for generation and repair (including skill retrieval); the `build_*` functions in `Agent/claude_cli/client.py` tell them apart
