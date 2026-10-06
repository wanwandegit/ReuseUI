# matching: State 2, semantic annotation

> For the full design, data contract, write-back rules, and evaluation acceptance criteria of the
> canonical MatchingUnit, see [`MATCHING_UNIT_DESIGN.md`](MATCHING_UNIT_DESIGN.md). This document keeps the general overview of State 2.

## Responsibility

Call a multimodal LLM bottom-up to produce a `semantic_label` for every node of the UI tree, describing the component type, visual features, and layout relations.

Not done here: design parsing (handled by perception), retrieval (handled by generation's knowledge-graph injection)

## LLM invocation (SDK multimodal image reading)

**This stage annotates through SDK multimodal image reading** (`Agent/matching/annotator.py`).

### Why the SDK works here

1. **Matching needs multimodality** (it reads design screenshots to assign semantic labels), so the underlying model must support vision
2. Once the multimodal model `AGENT_MATCHING_MODEL=GLM-4.5V` is set in the project-root `.env`, the SDK sends images as base64 directly for reading
3. `Annotator(generator=build_matching_generator())`: an SDK multimodal call

### Runtime

SDK image annotation takes about **2 minutes** (66 nodes).

## Data flow

```
SpatialState(ui_tree=..., instance_tree=...)
    │
    ▼ load the design PNG + scale matching coordinates
    │
    ▼ _process_layer() recurses bottom-up
    │   ├─ first process all child nodes (parallel via asyncio.gather)
    │   └─ collect child labels + crop the current node's screenshot → SDK multimodal image annotation
    │
    ▼ postprocess() post-processing
    │   ├─ hoist style.fills to the outer level
    │   ├─ remove hasClippingMask: false
    │   ├─ round numbers to two decimals
    │   └─ reorder fields
    │
    ▼ enrich_semantic_annotations() generic structured semantic metadata
    │
    ▼ instance-tree projection (when instance_tree is present)
    │   ├─ synthesize an _instance_owner node for each instance (bbox = union of the instance members)
    │   ├─ move primary members into the subtree and mark them instance_member
    │   └─ owners take part in component matching; members are no longer matched on their own
    │
    ▼ _match_components() component-library matching
    │   ├─ candidate pre-screening (doc-spec text index) + bge ranking
    │   ├─ LLM component matching + geometry guard + candidate-set validation
    │   └─ compatible propagation within a repeat group (propagation among structurally compatible _instance_owner nodes)
    │
    ▼
MatchingState(tagged_tree=...)
```

## File list

| File | Contents |
|------|------|
| `models.py` | `MatchingState` data class |
| `cropper.py` | `Rect` data class + `crop_image_to_bytes()` |
| `annotator.py` | `Annotator`: SDK multimodal image annotator (concurrency control, retries, caching) |
| `postprocess.py` | `postprocess()`: fills extraction, field ordering, number normalization |
| `annotation_enhancer.py` | generic structured semantic metadata (role / content type / repeat group) |
| `processor.py` | `MatchingProcessor` public interface |

## Instance-tree consumption (INSTANCE_TREE_IMPLEMENTATION.md §5)

Matching consumes instance nodes in preference: when perception derives `SpatialState.instance_tree`,
`project_instances()` projects the instances back onto tagged_tree by synthesizing an
`_instance_owner` node for each instance under the page root (bbox = the union of the instance members,
semantic_label assembled from member facts), with the primary members moved into its subtree and marked
`instance_member`. Component matching then processes only owner nodes, and instances in the same repeat group
are propagated to each other with structurally compatible results via `_propose_repeat_matches`
(the four cards on the 05 news page become four VvNewsCard instances). Node-level fallback: when
`instance_tree=None` (not enabled, or the build failed), the node-level path is used and the pipeline
is not interrupted. In shadow mode (`AGENT_INSTANCE_TREE_SHADOW=1`) the instance tree is only generated
and not projected, for comparison.

## Public interface

```python
from Agent.matching import MatchingProcessor, MatchingState

processor = MatchingProcessor(config)
state = await processor.run(spatial_state, design_image_path="xxx.png", output_dir="./output")
# state.tagged_tree: node tree dict with semantic_label
```

## Configuration

| Variable | Default | Description |
|------|--------|------|
| `AGENT_MLLM_MAX_CONCURRENT` | 5 | Maximum number of concurrent requests |
| `AGENT_INSTANCE_TREE_ENABLED` | 1 | 0 = use node-level matching |
| `AGENT_INSTANCE_TREE_SHADOW` | 0 | 1 = only write the instance tree to disk; matching uses the node-level path |
| `AGENT_MATCHING_UNIT_SHADOW` | 0 | 1 = the node-level path produces its output as usual, and the canonical unit runs additionally in shadow |
| `AGENT_MATCHING_UNIT_ENABLED` | 1 | 1 = use the canonical unit as the production path and write results back by root GUID |

**LLM endpoint configuration** (project-root `.env`): the multimodal model is chosen by `AGENT_MATCHING_MODEL` (see `.env.example`).

## Output format

Each node gains a `semantic_label` field, in the format: `` `[组件类型](视觉特征; 布局关系)` ``
