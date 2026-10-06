# Instance-tree implementation guide

This document specifies a visual instance layer that interfaces with component matching, added while preserving the original design layer tree. The goal is for the system to answer how many visual instances a page contains and which original layers make up each instance, and for the matching stage to then answer which component an instance corresponds to.

## 1. Goals and scope

### Goals

- Preserve the original layer semantics, styles, and coordinates of `ui_tree.json`.
- Derive a stable `instance_tree.json` from the original layer tree.
- Support three instance sources: native Sketch Symbol instances, existing containers, and tiled text-and-image areas.
- Support layout variants within the same repeat group, for example "text + metadata" and "text + metadata + image".
- Provide matching with a stable `instance_id`, a member-node index, repeat groups, and a bbox.
- Provide generation with back-references from an instance to its original layers, so that child nodes are not generated twice.

### Non-goals

- The instance tree does not directly decide component names such as `VvNewsCard` or `VvCartProductItem`.
- The instance tree does not replace the original layer tree.
- A single LLM call does not directly output a whole instance tree.
- No component names or fixed coordinate rules are written for any particular sample.

## 2. Overall architecture

```text
.sketch
  ↓
raw layer tree / ui_tree.json
  ↓ structural feature extraction
instance proposals
  ↓ ownership, repeat-group, and nesting resolution
instance_tree.json
  ↓ instance semantic annotation
tagged instance tree
  ↓ candidate pre-screening + LLM component matching
component mapping
  ↓ result projection
tagged_tree.json + generation
```

`ui_tree.json` is the source of facts; `instance_tree.json` is a rebuildable derived result. If instance-tree construction fails, the system must be able to fall back to the existing node-level matching, and the whole pipeline must not be blocked.

## 3. Data model

### 3.1 Original node identity

Each node output by the parsing stage gains a `_source` field; when the field is absent an empty value is used, and the existing generic fields are not changed:

```json
{
  "_source": {
    "guid": "Sketch-do_objectID",
    "class": "text",
    "parent_guid": "parent-id",
    "symbol_id": "",
    "symbol_master_id": ""
  }
}
```

The source fields must be preserved in the `node_to_json()` stage of `adjuster.py`. Do not use the layer name alone as the node ID, because Sketch contains many duplicate names, for example `Rectangle 1` and `Group 2`.

### 3.2 Instance-tree top-level structure

It is recommended to output `instance_tree.json` next to `ui_tree.json`:

```json
{
  "schema_version": 1,
  "page": "05_news",
  "source_tree": "ui_tree.json",
  "instances": [],
  "relations": [],
  "unassigned_node_ids": []
}
```

### 3.3 Instance node

```json
{
  "instance_id": "region_001",
  "kind": "article",
  "parent_id": null,
  "bbox": [27, 572, 360, 83],
  "bbox_mode": "member_union",
  "primary_member_node_ids": ["node_1", "node_2"],
  "supporting_member_node_ids": ["node_3"],
  "repeat_group_id": "article_group",
  "repeat_index": 2,
  "variant": "text_meta_image",
  "confidence": 0.91,
  "evidence": {
    "has_title": true,
    "has_metadata": true,
    "has_image": true,
    "geometry_aligned": true,
    "source_symbol": false
  },
  "semantic": {},
  "component": {}
}
```

`component` must be empty during instance construction and is filled in later by matching, for example:

```json
"component": {
  "name": "VvNewsCard",
  "lib": "custom:vcl",
  "confidence": 0.88,
  "reason": "llm_primary"
}
```

### 3.4 Member ownership and overlap relations

Visual areas cannot be assumed to be strictly mutually exclusive. Ordinary text and images use `primary_member_node_ids`; backgrounds, Masks, and clipping layers use `supporting_member_node_ids`. Cross-area relations are expressed through `relations`:

```json
{
  "type": "overlap",
  "from": "dialog_001",
  "to": "mask_001"
}
```

The supported relations include at least:

- `contains`: an instance contains another at the hierarchy level;
- `overlap`: visual overlap without mutual absorption;
- `supports`: a background, Mask, or decoration layer supports the main instance;
- `same_repeat_group`: instances in the same repeat group are associated.

## 4. Instance construction flow

New modules:

```text
Agent/perception/instance_builder.py
Agent/perception/instance_models.py
```

Recommended main entry point:

```python
def build_instance_tree(ui_tree: dict) -> dict:
    """Derive the instance tree from the cleaned ui_tree without modifying the input tree."""
```

### 4.1 Extracting generic structural features

For each original node, extract:

- `node_id`: `_source.guid` when available, otherwise a stable hash generated from the node;
- `_class`: text, image, group, shape, and so on;
- the text content and the text length;
- x, y, width, height;
- the parent node and the sibling nodes;
- fills, corner radius, Mask, and clipping information;
- a preliminary role: `title`, `body`, `metadata`, `image`, `icon`, `unknown`.

A preliminary role may only describe content facts and must not use custom component names.

### 4.2 Instance-source priority

Instance candidates are generated in the following priority order:

1. **Native Sketch instances**: when a node carries `symbol_id` or `symbol_master_id`, a high-confidence instance is created directly;
2. **Existing-container instances**: a container holds several meaningful child nodes and is not a pure background, Mask, or decorative wrapper;
3. **Tiled-node instances**: sibling text, images, and metadata are aggregated into an instance through geometric and content relations.

A higher-priority instance may prevent a lower-priority candidate from covering the same area again, but the evidence and confidence must be kept for debugging.

### 4.3 Tiled-node aggregation

Tiled aggregation uses generic weighted relations, not sample names or fixed coordinates. Connections between nodes can be established from the following facts:

- alignment in the x direction, or being in the same content column;
- adjacency in the y direction with a reasonable gap;
- complementary text roles, for example a title and a time or category;
- an image positioned to the right of or below a text block;
- nodes belonging to the same visual container range;
- a node whose width, height, and arrangement direction resemble those of neighboring units.

A candidate is taken as a connected component or a contiguous content band, and the evidence that composes it is recorded. The generic signature of an article-like instance is:

```text
title/body + metadata + optional image
```

Product, chat, form, navigation, and similar instances should use their own structural signatures and must not reuse the component names from the article rule.

### 4.4 Repeat groups and layout variants

For each candidate instance, generate a normalized layout signature:

- counts of member types;
- the distribution of text, image, and interactive elements;
- the arrangement direction;
- the width-to-height ratio;
- the position of metadata;
- the spacing and alignment relations with neighboring instances.

Instances with similar signatures join the same `repeat_group_id`. Explainable variants are allowed within a group, for example:

```text
text_meta
text_meta_image
image_title_content_meta
```

Component results may propagate later only between structurally compatible instances.

### 4.5 Instance ownership resolution

After candidates are generated, unified ownership resolution is performed:

1. compute containment and IoU between candidates;
2. choose the main instance with stronger evidence and a more reasonable extent;
3. demote backgrounds, Masks, and clipping layers to supporting members;
4. forbid the same primary node from belonging to more than one main instance;
5. write the necessary overlay relations into `relations` without forcing a merge.

After ownership resolution, a list of unassigned nodes should be output so that missed instances can be located, rather than silently discarding nodes.

## 5. Pipeline integration

### 5.1 Perception integration

In `PerceptionProcessor.run()`:

1. generate `ui_tree`;
2. preserve `_source`;
3. call `build_instance_tree(ui_tree)`;
4. save `ui_tree.json` and `instance_tree.json`;
5. pass it to matching through `SpatialState.instance_tree`.

The instance-tree builder must be pure local rules without any LLM call, so that it stays reproducible and cheap.

### 5.2 Matching integration

Matching is changed to consume instance nodes in preference:

```text
instance_tree
  ↓
instance semantic annotation
  ↓
candidate pre-screening
  ↓
LLM component matching
  ↓
compatible propagation within a repeat group
```

The existing `_propose_struct_regions()`, `_propose_schema_regions()`, and `_propose_repeated_regions()` should gradually migrate to `instance_builder.py`, so that the matching stage does not temporarily modify `tagged_tree`. Compatibility wrapper functions may be kept during the migration.

Component propagation must satisfy:

- the same `repeat_group_id`;
- a structurally compatible `variant`;
- support from the documentation signature;
- no bbox conflict;
- the instance confidence reaches the threshold.

### 5.3 Result projection

In the short term, generation is not required to switch immediately to reading a standalone instance tree. Matching results can be projected back onto `tagged_tree`:

```json
{
  "kg_component": "VvNewsCard",
  "kg_lib": "custom:vcl",
  "instance_id": "region_001",
  "instance_owner": true
}
```

Member nodes are written with `instance_member: true` and absorbed by generation's parent-child deduplication logic, so that no component is generated for them separately. Over the longer term, generation can consume `instance_tree` directly.

## 6. Configuration and fallback

Recommended configuration switches:

```text
AGENT_INSTANCE_TREE_ENABLED=1
AGENT_INSTANCE_TREE_SHADOW=0
```

- `ENABLED=0`: use the existing node-level matching entirely;
- `SHADOW=1`: build and write the instance tree, but matching still uses the node-level path, for comparison;
- an instance-tree construction failure must not block perception or matching.

## 7. Evaluation and testing

### Unit tests

Add:

```text
Agent/tests/test_instance_builder.py
```

covering at least:

- direct recognition of Symbol instances;
- recognition of existing containers;
- aggregation of tiled text and images;
- the variant without an image;
- repeat groups and variants;
- Mask and supporting members;
- resolution of overlapping candidates;
- a stable instance_id;
- recording of unassigned nodes;
- no modification of the original `ui_tree`.

### 05_news regression

`05_news` serves only as a regression sample for generic tiled instances, and no branch specific to `05_news` may be added. Acceptance requirements:

```text
instance count: 4
main repeat group: 1 article_group
each instance has its own bbox
Mask Group does not become an article instance on its own
original nodes are not claimed by more than one main instance
```

### Ten-page evaluation

After instance-tree integration, re-tabulate:

- instance recall;
- count exact;
- component name accuracy;
- instance IoU;
- duplicate rate;
- unassigned member rate.

Evaluation-box matching must use one-to-one matching and must not let a single predicted bbox match several GT instances repeatedly.

## 8. Staged implementation

### Phase 1: data layer

- add the `_source` field;
- add `InstanceState`;
- output an empty or basic `instance_tree.json`;
- do not change existing matching results.

### Phase 2: instance construction

- integrate Symbol instances;
- integrate existing containers;
- integrate generic tiled-node aggregation;
- add repeat groups, variants, and ownership resolution.

### Phase 3: Matching integration

- instance semantic annotation;
- instance candidate pre-screening;
- representative-instance matching and compatible propagation;
- project results back onto `tagged_tree`;
- keep a node-level fallback.

### Phase 4: Generation integration

- use `instance_id` to manage component reuse;
- absorb original nodes through the instance member index;
- remove reliance on node names and ad-hoc parent-child guesses.

### Phase 5: evaluation consolidation

- fix the instance-level GT format;
- fix the one-to-one IoU scoring;
- run the ten-page regression;
- report separately on wrong merges, missed instances, and duplicate instances.

## 9. Design constraints

The implementation must observe:

1. instance construction does not read component names;
2. no fixed sample coordinates are used;
3. the original `ui_tree` is not broken;
4. not every visual repetition is forced to be treated as component repetition;
5. a low-confidence instance may not propagate component results;
6. every instance can be traced back to its original nodes;
7. when the instance tree fails, matching can fall back to the node-level path;
8. every instance-construction decision must be explainable through the evidence and debug records.
