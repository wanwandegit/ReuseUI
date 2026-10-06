# workflow: DAG workflow engine

## Responsibility

Implement 4-state directed acyclic graph (DAG) orchestration that chains parsing → matching → generation → compilation into a deterministic pipeline.

It does not use ReAct or LangGraph, because UI code generation is a deterministic pipeline in which every step has an explicit input and output type.

## State transition diagram

```
[Start]
   │
   ▼
State 1: Parsing ──failure──▶ [Retry ×2] ──still failing──▶ [Abort]
   │
   ▼
State 2: Matching ──failure──▶ [Retry ×2] ──still failing──▶ [Abort]
   │
   ▼
State 3: Generation ──failure──▶ [Retry ×2] ──still failing──▶ [Abort]
   │
   ▼
State 4: Compilation ──failure──▶ automatic repair by the claude CLI (up to 3 rounds) ──▶ recompile
   │
   ▼
[Done] → output code_tree + generated_code + ValidationErrors
```

- State 4 (Compilation) runs only when `DEVECO_HOME` is configured; otherwise it is skipped
- The retry limit is 2 (3 attempts including the initial one)

## Run modes

| Mode | Description | Skipped steps |
|------|------|----------|
| `full` | Full pipeline starting from .sketch | none |
| `from_tagged` | Starts from an annotated JSON | parsing + matching |

## File list

| File | Contents |
|------|------|
| `states.py` | Aggregated StateData exports (SpatialState, MatchingState, GenerationState, CodeBlockNode) |
| `engine.py` | `UIWorkflow` orchestrator (with retry logic and compilation triggering) |
| `cli.py` | CLI entry point (`python -m Agent.workflow.cli`) |

## Public interface

```python
from Agent.workflow import UIWorkflow

workflow = UIWorkflow(config)
result = await workflow.run(
    sketch_path="xxx.sketch",
    design_image_path="",  # optional; when absent, the Sketch preview is parsed or a reference image is synthesized
    mode="full",
    output_dir="./output",
)
# result: GenerationState
```

## CLI usage

```bash
python -m Agent.workflow.cli --sketch xxx.sketch --mode full --output ./output
python -m Agent.workflow.cli --sketch xxx.sketch --image xxx.png --generation-mode hybrid --output ./output
python -m Agent.workflow.cli --mode from_tagged --tagged-json tagged_tree.json --output ./output
```

## Intermediate artifacts

After each State runs, artifacts are saved automatically to output_dir:

| File | Source |
|------|------|
| `perception_json/` | State 1: one JSON per screen |
| `ui_tree.json` | State 1: main screen JSON |
| `design_reference.png` | Visual reference parsed or synthesized when no screenshot is provided |
| `tagged_tree.json` | State 2: annotated JSON |
| `abstracted_tree.json` | State 3 Phase 1: abstraction tree |
| `code_tree.json` | State 3 Phase 2: code tree summary |
| `page_ir_source.json` | State 1: immutable Sketch geometry, hierarchy, clipping, and resource facts |
| `page_ir_matching.json` | State 2: semantics, components, and slots appended by node/instance ID |
| `page_ir.json` | State 3: the final PageIR contract after binding the code units |
| `ArkUI_Project/` | State 3+4 output: the DevEco Studio project + generated code + compilation output |
| `debug/generation/llm_calls.jsonl` | debug mode: all LLM call records (prompt + response) |
