# perception: State 1, design-parsing structure repair and information extraction

## Responsibility

Extract the component structure from a .sketch file, repair the hierarchy, and output a cleaned UI tree JSON.
While preserving the original layer tree, it also derives a visual instance layer (INSTANCE_TREE_IMPLEMENTATION.md)
that provides the matching stage with instance-level matching units.

Not done here: semantic annotation (matching handles it), retrieval (retrieval handles it), code generation (generation handles it)

## Data flow

```
.sketch file
    │
    ▼ extract_sketch_file()
unpack to a temporary directory
    │
    ▼ build_nodes_from_page()
build the Node tree (with absolute/relative coordinates)
    │
    ▼ remove_invisible_and_outside_nodes()
remove invisible nodes, off-screen nodes, empty containers, single-child containers
    │
    ▼ adjust_text_nodes()
render with PIL to adjust text node sizes
    │
    ▼ optimize_node_positions()
converge container bounds to the range of their child nodes
    │
    ▼ restructure_hierarchy()
rebuild the hierarchy from physical containment relations
    │
    ▼ node_to_json()
output simplified JSON (one per screen) + _source (guid/symbol_id preserved)
    │
    ▼ build_instance_tree()
derive the instance tree (Symbol / existing containers / tiled aggregation / repeat groups / ownership resolution)
    │
    ▼
SpatialState(ui_tree=..., instance_tree=...)
```

## File list

| File | Contents |
|------|------|
| `models.py` | `SpatialState` (ui_tree + instance_tree) data class |
| `node.py` | `Node` node class (coordinates, hierarchy, original layer, visual visibility) |
| `adjuster.py` | `SketchStructureAdjuster` core processing logic (including `_source` preservation) |
| `instance_models.py` | `InstanceState` / `instance_tree()` / `make_instance()` / `merged_bbox()` |
| `instance_builder.py` | `build_instance_tree()` / `project_instances()` pure-local instance layer |
| `processor.py` | `PerceptionProcessor` public interface |

## Instance tree (INSTANCE_TREE_IMPLEMENTATION.md)

- `build_instance_tree(ui_tree)`: returns `{schema_version, page, source_tree, instances, relations, unassigned_node_ids}`;
  instance source priority: Sketch Symbol, then existing containers, then tiled-node aggregation.
- `project_instances(tagged_tree, instance_tree)`: projects instances back onto tagged_tree by
  synthesizing `_instance_owner` nodes (bbox = the union of the instance members, semantic_label assembled from member facts),
  moving primary members into the subtree and marking them `instance_member`; matching then matches only owners, and members are
  absorbed by generation's parent-child deduplication logic.
- Pure-local rules, zero LLM; on build failure or when disabled, `instance_tree=None` and matching falls back to node level.

## Public interface

```python
from Agent.perception import PerceptionProcessor, SpatialState

processor = PerceptionProcessor(config)
state = processor.run(sketch_path="xxx.sketch", output_dir="./output")
# state.ui_tree: cleaned node tree dict
# state.instance_tree: derived instance tree dict (optional)
# state.design_image: design screenshot path (currently empty; passed separately by matching)
```

## Configuration

| Variable | Default | Description |
|------|--------|------|
| `AGENT_INTERFACE_MIN_WIDTH` | 200 | Minimum width for screen detection |
| `AGENT_INTERFACE_MIN_HEIGHT` | 200 | Minimum height for screen detection |
| `AGENT_INSTANCE_TREE_ENABLED` | 1 | 0 = use node-level matching only (do not build the instance tree) |
| `AGENT_INSTANCE_TREE_SHADOW` | 0 | 1 = build and write the instance tree, but matching still uses the node-level path (comparison) |

## Output format

One JSON per screen, with fields: `name`, `_class`, `x`, `y`, `width`, `height`, `hasClippingMask`, `style.fills`, `text`, `layers`, `_source`.
An `instance_tree.json` (the derived instance-layer result) is written to the same directory.
