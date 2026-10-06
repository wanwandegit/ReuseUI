# ReuseUI

A system that generates ArkTS declarative UI code from design mockups (code accompanying the paper).

> Input: a design mockup (`.sketch` plus a PNG screenshot). Output: compilable ArkTS declarative UI code.
> At its core are an ArkUI knowledge graph (Neo4j + ChromaDB) and a component-library distillation pipeline that provide precise component API references for code generation, together with an identity-evidence decision on whether to reuse an existing component from the component library or write a new one.

---

## Repository Contents

| Directory | Contents |
|------|------|
| `RAG_System/` | Knowledge graph construction pipeline, retrieval service, component-library registration and distillation, evaluation scripts |
| `Agent/` | Four-stage generation engine (parsing → matching → generation → compilation repair) |
| `Skills/` | Knowledge graph query skill |
| `component-library/` | Source and documentation of the custom component library, including per-component provenance |
| `datasets/UIReuse-30/` | 30 page-level design cases, each containing `design.sketch` / `design.png` / `gt.json` |
| `ArkUI_Project/` | Empty ArkUI project template, copied into the output directory during generation; see [2.3](#23-arkui-template-project-version-requirements) for version requirements |

Not included: experiment reports, intermediate artifacts, batch-run and probe scripts, internal documents under `docs/`, and the 63 additional design mockups in the paper that come from third-party community UI kits.

## Path Placeholders

All developer-machine absolute paths were anonymized before release. The `{WORKSPACE}` placeholder that appears in configuration and scripts must be replaced with your actual location:

| Placeholder | Meaning | Example value |
|--------|------|----------|
| `{WORKSPACE}` | The working directory that holds this repository and its sibling companion repositories | `D:/work` |

This repository's own path is therefore written as `{WORKSPACE}/ReuseUI`. The component library shipped with this repository lives in `component-library/`; its original location in the development environment was `{WORKSPACE}/reuseui-lib-src/visual_variant_component_library`. Files such as `RAG_System/data_pipeline/custom_libs.json` reference the component library by that original path, so to register this library into the knowledge graph, either copy `component-library/` to the corresponding location or repoint the paths in those files to `component-library/`.

## Machine-Specific Paths

The SDK, DevEco, Neo4j, and other tools are installed in non-default locations in the development environment, so some scripts carry machine-specific path constants. The defaults are the local machine's actual locations; when reproducing, override them with your own install locations (most can be set through `.env` or environment variables, with no code changes needed):

| Environment variable | Purpose | Default in code |
|----------|------|----------------|
| `DEVECO_HOME` | DevEco Studio installation directory; the compilation stage derives the SDK path and API version from it | `D:\DevEco Studio` |
| `OHOS_SDK_HOME` | OpenHarmony SDK directory | `D:\OpenHarmony\Sdk` |
| `NEO4J_HOME` | Neo4j installation directory (`ensure_neo4j` prefers to launch a local instance with it) | None; falls back to docker compose when unset |
| `JAVA_HOME` | JDK for the compilation toolchain | None |
| `ARKUI_ACE_ENGINE_HOME` | Clone path of the ArkUI engine source, referenced by `advanced_ui_component` | None |

The defaults above are the development machine's actual install locations; override them with your own install locations, with no code changes needed. Machine-specific SDK paths of the form `D:\uiSDK\23\ets` that appear in development notes record the SDK's location at the time and do not affect execution.

## Dataset

Each case directory under `datasets/UIReuse-30/` (`01` … `30`) contains:

| File | Description |
|------|------|
| `design.sketch` | Original design file, the input to the Agent parsing layer |
| `design.png` | Exported image of the same page, used by the multimodal matching stage |
| `gt.json` | List of components actually used on the page, used to compute identification accuracy |

These 30 pages are derived from another batch of 63 page cases. A substantial portion of those 63 pages come from third-party community UI kits, so they are not released here.

## Custom Component Library

`component-library/` is the component library retrieved and reused in the paper's experiments. It is derived from Huawei's official codelab examples and pie-design resources. Per-component provenance is recorded in `variants/<candidate_id>/variant.json` and summarized in `component-library/variant_catalog.json`; see also `component-library/docs/ATTRIBUTION.md`.

## License

The code of this repository itself is licensed under MIT, see [LICENSE](LICENSE).

---

## Contents

- [1. System Overview](#1-system-overview)
- [2. Environment Setup](#2-environment-setup)
- [3. Knowledge Graph Construction (RAG System)](#3-knowledge-graph-construction-rag-system)
- [4. Design-to-Code Generation (Agent Engine)](#4-design-to-code-generation-agent-engine)
- [5. Integrating a Custom Component Library](#5-integrating-a-custom-component-library)
- [6. Configuration Reference](#6-configuration-reference)
- [7. Directory Structure](#7-directory-structure)
- [8. FAQ](#8-faq)

---

## 1. System Overview

The system has **two main parts**:

### 1. RAG Knowledge Graph System (`RAG_System/`)

Builds a knowledge graph and vector database from the official ArkUI documentation, providing precise component API references for code generation (property names, event signatures, type constraints, enum values, and more).

**Stack**: Neo4j (graph database) + ChromaDB (vector database) + BGE Chinese embeddings + CLIP image encoding

### 2. Agent Code Generation Engine (`Agent/`)

A 4-state DAG pipeline that turns a design mockup into ArkTS code:

```
.sketch (PNG screenshot optional)
    │
    ▼ State 1: Parsing ── design structure parsing and repair + PageIR fact layer (fully local, no LLM)
    │
    ▼ State 2: Matching ──── multimodal semantic/component matching, augmenting PageIR by stable identifier
    │
    ▼ State 3: Generation ── generates code in three phases:
    │     ├─ tree abstraction (block/page classification)
    │     ├─ PageIR fact/resource audit (does not override the generated layout)
    │     └─ bottom-up block generation by default; whole-page mode is experimental only
    │
    ▼ State 4: Compilation ── compile verification + automatic repair loop
    │
    ▼ ArkTS code files (.ets)
```

**All LLM calls** go through the unified Provider in `Agent/claude_cli/client.py`. By default the SDK connects directly; alternatively, set `LLM_PROVIDER=claude_cli` so a logged-in Claude Code CLI only relays messages to the model. Under either path, tools are executed by the existing Python `LocalToolExecutor`.

---

## 2. Environment Setup

### 2.1 Prerequisites

| Tool | Minimum version | Purpose |
|------|---------|------|
| Python | 3.10+ | Runs the core code |
| Neo4j | 5.x | Knowledge graph database |
| Claude Code CLI | Supports `--json-schema`/`--tools` | Optional: acts as a model-relay Provider with no domain tools |
| Disk space | ~15GB | Includes model caches (BGE ~1.3GB + CLIP ~400MB) |

### 2.2 Configure the LLM Endpoint

Copy `.env.example` to `.env` and choose either the SDK endpoint or the Claude CLI relay backend:

```bash
cp .env.example .env
```

Edit `.env` for your endpoint:

```dotenv
# Anthropic-protocol endpoint (default)
LLM_PROVIDER=anthropic
ANTHROPIC_BASE_URL=
ANTHROPIC_AUTH_TOKEN=

# Model alias mapping (sonnet is used for code generation, tree abstraction, and repair)
MODEL_SONNET=deepseek-ai/DeepSeek-V4-Flash-0731
MODEL_OPUS=zai-org/GLM-4.5V
MODEL_HAIKU=deepseek-ai/DeepSeek-V4-Flash-0731
# Multimodal image-annotation model for the matching stage
AGENT_MATCHING_MODEL=zai-org/GLM-5.2
```

Claude CLI mode does not require an API key configured in the project:

```dotenv
LLM_PROVIDER=claude_cli
CLAUDE_CLI_COMMAND=claude
CLAUDE_CLI_MAX_CONCURRENT=2
```

CLI mode never lets Claude Code execute KG or file tools directly; the relay protocol and stage factories live in
`Agent/claude_cli/` (`client.py`, `providers.py`, `cli_runner.py`, `relay_protocol.py`) and in `Agent/README.md`.

> Configuration precedence: process environment variables > `.env`. `.env` is gitignored and not committed.

### 2.3 ArkUI Template Project Version Requirements

`ArkUI_Project/` is an empty project created by DevEco Studio 6.0.1. The generation stage first copies it in full to the output directory, then writes the generated pages and components into `pages/` and `components/` under `entry/src/main/ets/`. Fields tied to the DevEco version:

| File | Field | Template value |
|------|------|--------|
| `oh-package.json5`, `hvigor/hvigor-config.json5` | `modelVersion` | `6.0.1` |
| `oh-package.json5` | devDependencies | `@ohos/hypium` `1.0.24`, `@ohos/hamock` `1.0.0` |
| `build-profile.json5` | `targetSdkVersion` / `compatibleSdkVersion` / `compileSdkVersion` | `23` |
| `build-profile.json5` | `runtimeOS` | `OpenHarmony` |
| `hvigorfile.ts`, `entry/hvigorfile.ts` | `@ohos/hvigor-ohos-plugin` | Version not pinned; ships with DevEco Studio |

**The SDK side adapts automatically.** Once `DEVECO_HOME` is configured, `_patch_project_config()` in `Agent/generation/processor.py` derives the SDK path and API version from your installation, writes `local.properties` (`sdk.dir` / `hwsdk.dir`), and rewrites `targetSdkVersion` / `compatibleSdkVersion` / `compileSdkVersion` in `build-profile.json5`. The SDK version therefore does not need to be aligned by hand.

**What does not adapt automatically is `modelVersion`, the hvigor plugin, and the hypium/hamock versions.** These are determined by the DevEco Studio version itself and form a version axis independent of the SDK version. If your DevEco Studio is not 6.0.1, `hvigorw` reports an error because `modelVersion` does not match. Choose one of two remedies:

1. **Use your own empty project**: create a new empty project with your DevEco Studio and replace the entire `ArkUI_Project/` directory with it. Keep the `entry` module and `entry/src/main/ets/pages/`; the generated pages and components are written into that directory, and the ETS page files already present in the template are skipped and not copied.
2. **Align `modelVersion`**: change `modelVersion` in `ArkUI_Project/oh-package.json5` and `ArkUI_Project/hvigor/hvigor-config.json5` to your DevEco Studio version number; if necessary, also adjust the versions of `@ohos/hypium`, `@ohos/hamock`, and the hvigor plugin.

Whichever path you take, `DEVECO_HOME` must point to your DevEco Studio installation directory and `OHOS_SDK_HOME` to your OpenHarmony SDK directory; see "Machine-Specific Paths" above.

### 2.4 Install Neo4j

**Option A: Neo4j Desktop (recommended on Windows/macOS)**

1. Download [Neo4j Desktop](https://neo4j.com/download/)
2. Create a local DBMS and set the password to `neo4j123`
3. Start the database and confirm that port `bolt://localhost:7687` is reachable
4. Install the APOC plugin (DBMS → Plugins → APOC → Install)

**Option B: Docker**

```bash
docker run -d --name neo4j \
  -p 7474:7474 -p 7687:7687 \
  -e NEO4J_AUTH=neo4j/neo4j123 \
  -e NEO4J_PLUGINS='["apoc"]' \
  neo4j:5
```

### 2.5 Python Environment

```bash
# Clone the project
git clone <repository-url>
cd ReuseUI

# Create a virtual environment (RAG system)
cd RAG_System
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Return to the project root
cd ..
```

### 2.6 Configure Environment Variables

```bash
cp .env.example .env
```

Edit `.env` and change at least the following:

```ini
# Neo4j (local direct connection)
NEO4J_URI=bolt://localhost:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=neo4j123

# LLM calls are executed through the Claude Code CLI; no API key configuration is needed.
```

---

## 3. Knowledge Graph Construction (RAG System)

### 3.1 One-Command Build (Recommended)

```bash
cd RAG_System
python run.py
```

This command runs, in order: check the environment → parse documents → import into Neo4j → vectorize → start the API service.

### 3.2 Step-by-Step Build

```bash
# Step 1: Parse official MD docs → structured CSV
python data_pipeline/build_layered_graph.py
# Output: data_pipeline/graph_data/arkui/structure_csv/ (15 CSV files)
# Runtime: about 5 minutes

# Step 2: CSV → Neo4j knowledge graph
python data_pipeline/neo4j_import.py
# Requires: Neo4j running
# Output: about 8,932 nodes in Neo4j + full-text index
# Runtime: about 2 minutes

# Step 3: Text vectorization → ChromaDB
python data_pipeline/embedding_ingest.py
# First run downloads the BAAI/bge-large-zh model (about 1.3GB)
# Output: vector_db/ directory, arkui_docs collection
# Runtime: about 15 minutes on the first run, then seconds for incremental updates

# Step 4: Image vectorization → ChromaDB
python data_pipeline/figure_embed.py
# First run downloads the CLIP model (about 400MB)
# Output: ChromaDB arkui_figures collection
# Runtime: about 8 minutes on the first run
```

### 3.3 Start the Knowledge Graph Retrieval Service

```bash
# Start kg_server (long-running; used by the Agent generation stage to retrieve component APIs)
# Port 8089; the first start loads the bge model and takes about 30-60s
python RAG_System/scripts/kg_server.py

# Health check
python Skills/kg-query/scripts/kg_query.py --health

# Manual query test
python Skills/kg-query/scripts/kg_query.py "Button 属性" --compact
python Skills/kg-query/scripts/kg_query.py "List divider" --mode graph --compact
```

### 3.4 Start the RAG API Service (Optional, Q&A Only)

```bash
# Option A: run.py
cd RAG_System
python run.py --api-only

# Option B: start directly with uvicorn
uvicorn src.api.app:app --host 0.0.0.0 --port 8088

# Verify
curl http://localhost:8088/health
curl -X POST http://localhost:8088/query \
  -H "Content-Type: application/json" \
  -d '{"question":"Button 组件怎么用","stream":false}'
```

---

## 4. Design-to-Code Generation (Agent Engine)

### 4.1 Full Pipeline (full mode)

Starting from a `.sketch` design file, run the full 4-state pipeline:

```bash
python -m Agent.workflow.cli \
  --sketch design.sketch \
  --mode full \
  --output ./output
```

Optionally add `--image design.png` for the best visual reference. When it is not provided, the pipeline falls back in order to the Sketch-embedded preview and then to a reference image synthesized from the UI tree.

**Arguments**:

| Argument | Required | Description |
|------|------|------|
| `--sketch` | Yes (full mode) | Path to the `.sketch` design file |
| `--image` | No | Optional PNG screenshot; when missing, the visual reference is parsed or synthesized automatically |
| `--mode` | Yes | `full` (full pipeline) or `from_tagged` (resume from annotated JSON) |
| `--tagged-json` | Yes (from_tagged mode) | Path to the annotated JSON |
| `--output` | No (default `./output`) | Output directory |
| `--debug` | No | Debug mode; saves intermediate artifacts and detailed logs |
| `--generation-mode` | No | `page` / `node` / `hybrid` (defaults to `node`, block generation) |

### 4.2 Resume from Annotated JSON (from_tagged mode)

If you already have the `tagged_tree.json` produced by the matching stage, you can skip parsing and matching and go straight to generation:

```bash
python -m Agent.workflow.cli \
  --mode from_tagged \
  --tagged-json ./output/tagged_tree.json \
  --output ./output
```

### 4.3 Pipeline Stages in Detail

#### State 1: Parsing (design parsing)

Runs entirely locally, with no LLM calls. Processes the `.sketch` file:

- Unzip the `.sketch` file and load the layer data
- Remove invisible or off-screen nodes
- Correct text dimensions
- Optimize container positions and rebuild the hierarchy
- Output the cleaned UI tree JSON

**Output**: `output/ui_tree.json`

#### State 2: Matching (semantic annotation)

Calls a multimodal LLM to read the visual reference image and annotate each node of the UI tree with a semantic label. The visual reference can come from a user screenshot, the Sketch preview, or a structure-synthesized image.

- Traverse bottom-up: annotate child nodes first, then parent nodes
- Crop the corresponding region for each node and have the LLM analyze the image
- Annotation format: `[component type](visual features; layout relations)`
- Concurrent annotation, completing in about 2 minutes (66 nodes)

**Output**: `output/tagged_tree.json`

#### State 3: Generation (code generation)

A three-phase pipeline, all through the claude CLI:

**Phase 1 - Tree abstraction**: the LLM decides the role each node plays in the code

| Type | Meaning | Code organization |
|------|------|---------|
| `page` | Page root | `@Entry @Component`, a standalone `.ets` file |
| `block` | A meaningful UI fragment | `@Component` + `export`, referenceable by the parent node |
| `none` | Pure container | No code is generated; child nodes are hoisted to an ancestor |

**Phase 2 - Code tree construction**: binds file paths, merges visual properties, flattens `none` nodes

**Phase 2.5 - Name normalization**: Chinese names → English PascalCase

**Phase 2.6 - PageIR shadow**: binds the facts and matching units from parsing and matching and writes them to disk for auditing, without overriding the code tree layout

**Phase 3 - Block generation**: by default, generates blocks and pages bottom-up. `page`/`hybrid` are retained as explicit experimental modes, but PageIR is not used to force-rewrite the final page

```
builder leaves → non-leaf builders → standalone child components → the page root node
```

After each child node is generated, its code is embedded in the parent's prompt so the parent can reference it directly during generation.

**Output**:
- `output/abstracted_tree.json`: the abstract tree
- `output/code_tree.json`: the code tree summary
- `output/page_ir_source.json` / `page_ir_matching.json` / `page_ir.json`: the three-stage PageIR
- `output/ArkUI_Project/`: the complete DevEco Studio project

#### State 4: Compilation (compile verification + automatic repair)

Runs only when the `DEVECO_HOME` environment variable is configured.

1. Invoke `hvigorw` to compile the ArkUI project
2. Collect compilation errors
3. Call the claude CLI to repair automatically (using Edit/Write to change files)
4. Recompile, with at most 3 repair rounds

**Output**: the build artifacts in `output/ArkUI_Project/`

### 4.4 Output

Generated under the directory given by `--output`:

```
output/
├── perception_json/        # State 1 per-screen JSON
├── ui_tree.json            # State 1 main-screen JSON
├── tagged_tree.json        # State 2 semantic annotation tree
├── abstracted_tree.json    # State 3 Phase 1 abstract tree
├── code_tree.json          # State 3 Phase 2 code tree
├── ArkUI_Project/          # Final output: DevEco Studio project
│   └── entry/src/main/ets/
│       ├── pages/          # Page files (*.ets)
│       └── components/     # Component files (*.ets)
├── debug/                  # Intermediate artifacts in debug mode
│   ├── generation/
│   │   └── llm_calls.jsonl # Record of all LLM calls
│   └── timing.json         # Per-stage timing statistics
└── agent.log               # Log file in debug mode
```

### 4.5 Understanding Generation Quality

**KG knowledge graph injection** is the key mechanism for improving code quality:

- **Automatic injection**: before generation, the knowledge graph is queried automatically to obtain the component API signature for each node
- **On-demand retrieval**: during generation, the LLM can call the `/kg-query` skill to look up APIs it is unsure about
- **Compilation repair**: the repair stage also queries the KG to ensure fixes match real API signatures

KG injection switch: `AGENT_KG_INJECT_ENABLED=false` (set to `false` to skip pre-retrieval, for comparative experiments)

---

## 5. Integrating a Custom Component Library

By default the system contains only the official ArkUI component library. If you have your own custom component library (for example `arkui_ace_engine/advanced_ui_component`), you can register it into the graph:

### 5.1 Registering into the Graph

```bash
cd RAG_System
# Rule-based parsing (default, fast)
python data_pipeline/register_lib.py \
  --source D:\path\to\advanced_ui_component \
  --name advanced_ui \
  --override-check

# LLM-enhanced (recommended): reads the .ets source to generate documentation of the same quality as the official docs
# Properties include semantics and default values, and the examples are genuinely usable, so the generation stage reuses library components correctly
python data_pipeline/register_lib.py \
  --source D:\path\to\advanced_ui_component \
  --name advanced_ui \
  --llm --override-check
```

> With `--llm`, an LLM reads the complete source to generate doc-spec documentation whose quality matches the official ArkUI documentation
> (property semantics, complex types, real usage examples); for a component that fails, it falls back to rule-based parsing automatically.

### 5.2 Supported Input Forms

| Input form | Description |
|---------|------|
| `.ets` files with `@Component struct` | Parses the declaration of its configuration options, events, and enums (with `--llm`, reads the source to generate full semantics) |
| `.d.ts` type-definition files | Chained methods → properties/events |
| Standard doc-spec Markdown | Assembled and ingested |

### 5.3 Using Retrieval

```bash
# Default full retrieval (official and custom coexist; a custom component with the same name takes precedence)
python kg_query.py "Chip 属性"

# Restrict retrieval to a specific library
python kg_query.py "Chip 属性" --lib advanced_ui

# Restrict the library used during Agent generation
export AGENT_KG_LIB=advanced_ui
```

---

## 6. Configuration Reference

### 6.1 Environment Variables (Agent Engine)

All configuration keys are prefixed with `AGENT_` and can be set through the `.env` file or environment variables.

| Variable | Default | Description |
|------|--------|------|
| `AGENT_DEBUG_MODE` | `true` | Debug mode (saves intermediate artifacts and detailed logs) |
| `AGENT_WORKFLOW_MAX_RETRIES` | `2` | Number of state failure retries (3 attempts total including the initial one) |
| `AGENT_INTERFACE_MIN_WIDTH` | `200` | Minimum width for screen detection |
| `AGENT_INTERFACE_MIN_HEIGHT` | `200` | Minimum height for screen detection |
| `AGENT_MLLM_MAX_CONCURRENT` | `5` | Concurrent requests for semantic annotation |
| `AGENT_GEN_MAX_CONCURRENT` | `5` | Concurrent LLM requests for code generation |
| `AGENT_GENERATION_MODE` | `node` | Block generation by default; `page`/`hybrid` are explicit experiments only |
| `AGENT_GENERATION_PAGE_MAX_UNITS` | `12` | Maximum number of direct blocks for whole-page generation |
| `AGENT_GENERATION_PAGE_USE_IMAGE` | `true` | Enables whole-page multimodal generation when a visual reference exists |
| `AGENT_GEN_MAX_RETRIES` | `2` | Number of code generation retries |
| `AGENT_KG_INJECT_ENABLED` | `true` | KG API context injection switch |
| `AGENT_KG_LIB` | `""` | Restricts KG retrieval to a custom component library (empty means all) |

### 6.2 Environment Variables (RAG System)

See `RAG_System/.env`; the main settings are:

| Variable | Default | Description |
|------|--------|------|
| `NEO4J_URI` | `bolt://localhost:7687` | Neo4j connection address |
| `NEO4J_USERNAME` | `neo4j` | Neo4j username |
| `NEO4J_PASSWORD` | `neo4j123` | Neo4j password |
| - | - | - |
| `KG_SERVER_PORT` | `8089` | kg_server port |
| `KG_QUERY_NO_LLM` | `""` | When set to `1`, kg_query uses `/retrieve` (a flat, retrieval-only structure in which query understanding is forced through the rule layer, guaranteeing no LLM call and a fast response); otherwise it uses `/skill-retrieve` (the skill structure, whose LLM intent understanding is controlled by `RAG_QU_LLM` and is off by default) |

### 6.3 Model Configuration (project-root `.env`)

| Config key | Model | Purpose |
|--------|------|------|
| `AGENT_MATCHING_MODEL` | `zai-org/GLM-5.2` | matching-stage image annotation |
| `MODEL_SONNET` | `deepseek-ai/DeepSeek-V4-Flash-0731` | Code generation, tree abstraction, repair |
| `MODEL_OPUS` | `zai-org/GLM-4.5V` | Multimodal fallback |
| `LLM_MODEL` | - | Globally overrides all stages |

---

## 7. Directory Structure

```
ReuseUI/
├── Agent/                          # Multimodal UI Agent engine
│   ├── claude_cli/
│   │   └── client.py               # claude CLI wrapper (used instead of the OpenAI API)
│   ├── workflow/
│   │   ├── cli.py                  # CLI entry point (python -m Agent.workflow.cli)
│   │   └── engine.py               # 4-state DAG orchestrator
│   ├── perception/                 # State 1: design parsing (fully local)
│   ├── matching/                   # State 2: semantic annotation (LLM image reading)
│   ├── generation/                 # State 3: code generation
│   │   ├── abstraction.py          # tree abstraction
│   │   ├── code_tree.py            # code tree construction
│   │   ├── processor.py            # main generation flow
│   │   └── prompt_builder.py       # prompt construction
│   ├── compilation/                # State 4: compilation repair
│   │   ├── fixer.py                # automatic repair loop
│   │   └── compiler.py             # hvigorw compilation wrapper
│   └── config.py                   # global configuration
├── RAG_System/                     # knowledge graph RAG system
│   ├── src/                        # RAG service core (retrieval + generation + API)
│   ├── data_pipeline/              # knowledge construction pipeline (MD→CSV→Neo4j→ChromaDB)
│   ├── scripts/
│   │   └── kg_server.py            # long-running retrieval service
├── Skills/
│   └── kg-query/                   # knowledge graph retrieval (KG query entry point, with HTTP retrieval)
├── ArkUI_Project/                  # empty ArkUI project template (DevEco Studio 6.0.1, see 2.3)
├── component-library/              # custom component library shipped with the release
├── datasets/UIReuse-30/            # 30 page-level design cases and annotations
├── Agent/prompts/                  # system prompts (tree-abstract, code-gen, code-fix, matching)
├── .env.example                    # environment variable template (copy to .env and fill in credentials)
├── docker-compose.yml              # Docker orchestration
├── CODE_GENERATION.md              # notes on the code generation method
└── LOCAL_SETUP.md                  # detailed tutorial for local environment setup
```

---

## 8. FAQ

### Q1: claude CLI reports "Not logged in"

Make sure you are logged in to Claude Code:

```bash
claude login
```

### Q2: kg_server start times out

The first start downloads the BGE model; if your network is slow, download it offline:

```bash
# Set the HF mirror
export HF_ENDPOINT=https://hf-mirror.com

# Or download the model manually
# BAAI/bge-large-zh → ~/.cache/huggingface/hub/
```

### Q3: Neo4j connection fails

```bash
# Confirm Neo4j is running
# Neo4j Desktop: check the database status
# Docker: docker ps | grep neo4j

# Confirm the connection details
# NEO4J_URI in .env should be bolt://localhost:7687
# The password is correct (default neo4j123)
```

### Q4: Compilation repair fails

- Make sure the `DEVECO_HOME` environment variable points to the DevEco Studio installation directory
- Confirm that your DevEco Studio version matches the `ArkUI_Project/` template; see [2.3](#23-arkui-template-project-version-requirements)
- On the first compilation you may need to open the project manually first to confirm the SDK configuration is correct
- The repair limit is 3 rounds; beyond that, the last compilation error is retained for manual investigation

### Q5: KG retrieval quality is poor

```bash
# Retrieval already uses the rule layer by default (millisecond latency). Make sure RAG_QU_LLM is not enabled, to avoid an extra LLM intent-understanding call
unset RAG_QU_LLM

# Adjust retrieval parameters
# Change TOP_K in .env (default 5)
```

### Q6: How to reset the knowledge graph

```bash
# Clear Neo4j
# Neo4j Desktop: DBMS → Terminal → MATCH (n) DETACH DELETE n

# Delete the vector database
rm -rf RAG_System/vector_db/

# Rebuild
cd RAG_System
python data_pipeline/build_layered_graph.py
python data_pipeline/neo4j_import.py
python data_pipeline/embedding_ingest.py
```

### Q7: Generated code quality is not good enough

- **Check whether the KG was hit**: look in `debug/generation/llm_calls.jsonl` to see whether the API reference section contains the correct component information
- **Adjust concurrency**: `AGENT_GEN_MAX_CONCURRENT=1` switches to serial execution (more stable but slower)
- **Debug mode**: run with the `--debug` argument to inspect the full LLM call record
- **Custom component library**: if you have custom components, register them into the graph with `register_lib.py`

### Q8: Cleaning up leftover kg_server processes

```bash
# Kill all leftover python processes
powershell -Command "Get-Process python -ErrorAction SilentlyContinue | Stop-Process -Force"

# Delete the orphan PID file
rm -f ~/.kg_server.pid

# Confirm the port is released
powershell -Command "Get-NetTCPConnection -LocalPort 8089 -ErrorAction SilentlyContinue"
```
