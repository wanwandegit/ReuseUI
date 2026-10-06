# MatchingUnit component-matching design

This document describes the canonical MatchingUnit scheme used once the instance tree is wired into component matching. It complements the matching stage of `Agent/perception/INSTANCE_TREE_IMPLEMENTATION.md` and focuses on:

- why MatchingUnit is needed;
- how to construct a single unique matching object from the original layer tree;
- how matching results are safely written back to the original `tagged_tree`;
- how the canonical and node-level paths are switched between, rolled back, and evaluated.

## 1. Background and goals

Node-level matching places the container, the members, the repeated areas, and the synthesized areas of the same visual instance into the candidate pool at the same time, which tends to produce the following problems:

1. the same instance is claimed by several nodes at once, producing duplicate components in the generation stage;
2. genuinely repeated instances are wrongly removed by bbox deduplication;
3. after instance members are projected away, the text observations along the parent chain are incomplete;
4. component-matching results can only be written back through a bbox or a temporary synthesized node, so the identity is unstable.

The goal of MatchingUnit is to establish a stable component-matching-object layer: each matchable instance appears only once, instance members are kept only as evidence, and the final result is written back precisely by the original node GUID.

MatchingUnit does not decide the component name of an instance, and it does not replace `ui_tree.json` or `instance_tree.json`. Instance recognition is still performed by the local rules of perception, and the component name is still determined by matching's candidate recall, rules, and LLM decision.

## 2. Overall data flow

```text
.sketch / PNG
    │
    ▼
perception
    ├─ ui_tree.json          source of original layer facts
    └─ instance_tree.json    derived result: instances, members, repeat groups, bbox
    │
    ▼
matching semantic annotation
    └─ tagged_tree.json      attaches semantic_label and structural facts to the original tree
    │
    ▼
MatchingUnit adapter
    ├─ rebuild the original hierarchy and semantic evidence
    ├─ merge / deduplicate instance candidates
    └─ produce a canonical unit tree with a unique root
    │
    ▼
canonical component matching
    ├─ match the unit root only
    ├─ the unit subtree is evidence only
    └─ candidate pre-screening → rules → LLM → review / deduplication
    │
    ▼
exact GUID apply
    └─ write the unit root's result back to the original tagged_tree
    │
    ▼
generation / compilation
```

## 3. Module responsibilities

| Module | Responsibility |
|---|---|
| `Agent/matching/matching_unit_builder.py` | constructs raw units from `ui_tree`, `instance_tree`, and the semantic tree, and performs structural deduplication |
| `Agent/matching/matching_unit_adapter.py` | rebuilds semantic subtrees, produces the shadow/canonical tree, and writes results back by GUID |
| `Agent/matching/processor.py` | controls the node-level path, the shadow path, and the canonical MatchingUnit path |
| `Agent/config.py` | provides the `matching_unit_shadow` and `matching_unit_enabled` switches |
| `Agent/eval_matching/` | the evaluation entry point and metric implementation for component matching (`run_eval_match.py`, `scoring.py`) |
| `Agent/tests/test_matching_unit_*.py` | verifies construction, deduplication, evidence isolation, conflict resolution, and exact write-back |

## 4. MatchingUnit data contract

### 4.1 canonical root

Every unit that enters component matching must be a direct child root of the page and contain at least:

```json
{
  "_matching_unit": true,
  "matching_unit_id": "unit_001",
  "canonical_root_guid": "Sketch-layer-guid",
  "semantic_label": "[卡片](...) ",
  "x": 0,
  "y": 0,
  "width": 100,
  "height": 80,
  "layers": []
}
```

Field constraints:

- `_matching_unit=true`: marks a canonical unit; ordinary nodes must not fabricate this field;
- `matching_unit_id`: a unit identifier that is stable for this construction, used for debugging and reporting;
- `canonical_root_guid`: must locate a corresponding node in the original `tagged_tree`, and is the only write-back key;
- `layers`: preserves the original hierarchy; members are no longer independent matching objects but can still be read by candidates and the LLM;
- `_matching_unit_local_context`: the local context recovered from the original parent chain, used only as prompt evidence and not written directly into the component-identity conclusion.

### 4.2 Identity and evidence boundary

`ui_tree.json` is the source of identity facts, `instance_tree.json` is a rebuildable structural derived result, and `tagged_tree.json` provides semantic observations. MatchingUnit may only combine these existing facts and must not write special cases based on a page number, fixed coordinates, or a sample's component name.

The child nodes of a unit root are evidence-only:

- child nodes may provide text, role, layout, and visual information;
- child nodes may not re-enter the component-matching node pool;
- different sibling roots are not deduplicated against each other merely because their bboxes overlap;
- nested conflicts of the same component are resolved only between canonical roots.

## 5. Construction and deduplication flow

The processing order of `build_matching_unit_nodes()` is:

1. call `build_matching_units()` to generate raw units from Symbols, existing containers, tiled aggregation, repeat groups, and variants;
2. call `deduplicate_matching_units()` to handle multiple claims on the same primary node, duplicate roots, and nesting relations;
3. choose the canonical root and attach the members' original semantic subtrees under that root;
4. rebuild the hierarchy from the original `ui_tree`, then overlay the semantic fields that correspond by GUID in `tagged_tree`;
5. recover the local parent-chain context for each root;
6. produce the canonical unit tree with the page node as the parent.

A construction failure must not damage the original tree. The canonical path switches over only once a usable unit tree has been obtained; otherwise it continues on the node-level matching. When the canonical path finds that a unit result cannot be written back by GUID, it must fail explicitly and must not silently fall back to a bbox guess.

## 6. Canonical matching rules

`MatchingProcessor._match_components(..., canonical_unit_mode=True)` shares candidate pre-screening, candidate guards, the LLM call, and the family-rescue decision with the existing matching chain, but the node pool and the finalization rules differ:

### 6.1 Node pool

- collect only the page's direct-child `_matching_unit` roots;
- the root's descendants provide evidence only;
- the anchored, struct, schema, and repeated proposal heuristics are disabled, so that competing representatives are not recreated;
- text leaves, weak atomic nodes, and purely decorative icons are forbidden from matching a component on their own.

### 6.2 Deterministic evidence

- a unique multi-word identity correspondence between a canonical root's source layer name and a candidate name counts as strong evidence;
- when the whole subtree has no text, filter out candidates that require two or more visible text slots;
- for generalized components on the high-risk watchlist, a final assignment is allowed only with source- or rule-bound evidence;
- a small canonical root composed only of shapes/paths is treated as a decorative icon and does not take part in component matching.

These rules are enabled only in canonical mode and do not change the node-level path.

### 6.3 Nested conflicts

When nested roots of the same component conflict, one is kept according to the following evidence priority:

```text
source identity > deterministic/rule > family rescue > LLM
```

Sibling roots at the same level are not merged, because they may be genuinely repeated instances.

## 7. Result write-back

`apply_matching_unit_results()` performs the following operations:

1. clear the existing `kg_component`, `kg_lib`, `slot_assignment`, and `resolved_component` on the original `tagged_tree`;
2. build a `guid → node` index of the original tree;
3. walk all unit roots and locate the target node only by `canonical_root_guid`;
4. mark every canonical root with `_generation_unit`; for roots that matched a component, additionally copy the component decision fields;
5. aggregate `annotated`, `applied`, `missing`, `units`, and `matches`;
6. when `missing` is non-empty, raise an error to prevent an identity-incomplete result from being produced.

No bbox, name, or hierarchy position is used as a write-back basis here. This ensures that generation still sees the original hierarchy while each component result corresponds to a definite original design node.

## 8. Switches, modes, and fallback

| Configuration | Default | Effect |
|---|---:|---|
| `AGENT_INSTANCE_TREE_ENABLED` | `1` | whether to build the instance tree; when off, the canonical unit cannot be enabled |
| `AGENT_INSTANCE_TREE_SHADOW` | `0` | write only the instance tree to disk; matching still uses the node-level path |
| `AGENT_MATCHING_UNIT_SHADOW` | `0` | the node-level path produces its output as usual, and the canonical unit additionally runs in shadow |
| `AGENT_MATCHING_UNIT_ENABLED` | `1` | use the canonical unit as the production path and write results back by GUID |

Run modes:

- default: the canonical unit is the production path;
- shadow: the node-level result is the official result, the canonical result is written to a separate shadow directory, and an exception does not break production;
- enabled: skip `project_instances()` and match the canonical unit directly, then write back exactly on success;
- enabled but no valid instance tree: fall back to the node-level path;
- enabled and a GUID write-back is missing: fail explicitly, without a bbox guess.

Recommended rollout order:

```text
shadow → input/GT equivalence audit → enabled on a small traffic share → stability reruns → switch the default
```

## 9. Evaluation and acceptance criteria

The metric implementation is in `Agent/eval_matching/`: `run_eval_match.py` is the evaluation entry point for the matching stage, and `scoring.py` is the single implementation of identification accuracy. Judging uses strict one-to-one matching: a prediction counts as TP only when the component name matches and the bbox IoU reaches the threshold; a duplicate prediction counts as FP, and a missed detection counts as FN. The main acceptance metrics are instance-level precision, recall, and F1; supporting metrics include name recall, count exact, IoU mean, and grounded rate.

The canonical MatchingUnit path was compared with the instance-projection path on a 10-page development set, which is not part of this repository. The table below is the result snapshot from that comparison and illustrates the gain in consistency once instance projection is dropped:

| Path | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| Node-level path + instance projection | 17 | 6 | 6 | 0.739 | 0.739 | 0.739 |
| Node-level path + projection off | 14 | 9 | 9 | 0.609 | 0.609 | 0.609 |
| canonical MatchingUnit (stability rerun 1) | 23 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| canonical MatchingUnit (stability rerun 2) | 23 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| canonical MatchingUnit (stability rerun 3) | 23 | 0 | 0 | 1.000 | 1.000 | 1.000 |

In addition, the unit-on and unit-off construction inputs are byte-for-byte identical on 10/10 pages of this development set, and 23/23 GT roots map to a canonical root. This equivalence is a structural audit result and does not replace an independent LLM stability rerun.

Project regression commands:

```powershell
python -m pytest Agent/tests -q
cd RAG_System
python -m pytest tests -q
```

## 10. Known limitations and future work

1. The current evaluation on the 10-page development set covers instance-level identification only and is not equivalent to a 95% guarantee over all design distributions; GT from more pages, more libraries, and text-free instances still needs to be added.
2. Source-name identity can serve as strong evidence only for a unique multi-word correspondence and must not be extended to arbitrary fuzzy name matching.
3. The family-rescue production switch is still controlled by `decision_family_rescue_enabled`; when it is off, the evaluation result should be recorded separately and not mixed directly into this table.
4. generation continues to consume the original `tagged_tree` after write-back, but treats `_generation_unit` as the sole instance-block boundary: a unit that matched no component is generated once as a whole, while a unit that matched a library component is generated as a reuse wrapper; ordinary members inside provide visual evidence only and no longer enter node-by-node abstraction. Nested units remain as child generation units, but a library-component unit still owns and absorbs its entire internal subtree.
5. The default switch stays off, and switching the default path will be considered only after more real pages pass the ≥95% acceptance bar.

## 11. Related documents and tests

- `Agent/perception/INSTANCE_TREE_IMPLEMENTATION.md`
- `Agent/matching/README.md`
- `Agent/matching/matching_unit_builder.py`
- `Agent/matching/matching_unit_adapter.py`
- `Agent/tests/test_matching_unit_builder.py`
- `Agent/tests/test_matching_unit_adapter.py`
