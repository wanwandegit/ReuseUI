# Distillation slicing: per-component + reference closure

> Design document · 2026-08-13 · distill slicing and orchestration
> Status: awaiting review, then implementation

## 0. Problem statement

In the per-file mode, `_distill_file` produces a single slice per **file**, and one LLM call outputs the JSON for **all components** in that file:

1. **Output truncation (the root cause)**: output size is proportional to the number of components in the file. A single vcl file holds 11 to 16 components, and complex JSON plus the reasoning model's thinking (which cannot be disabled through the API, since `max_tokens` counts both thinking and the answer) means 8192 inevitably truncates and even 24000 comes close to the limit. Truncation is not recoverable by retry: a retry after truncation returns empty text, so the whole file fails to distill, and a single failure can lose all 11 components of the file.
2. **Large blast radius**: one failed call for a file loses every component in that file, with no fine-grained retry.
3. **Component-naming hallucination**: although the per-file mode passes `fi.names` (mechanically discovered) into the prompt as the "component list (already discovered, treat this as authoritative)", the output side does **not** filter against that list, so the LLM also emits internal subcomponents that are not on the list (the VvPieIcon case: in the source it is a subcomponent instantiated inside the body of `VvPieChatBubble`, yet the LLM emitted it as a separate component and it passed validation). This causes naming drift. The per-component mode filters on the output side with `c.name == name`, eliminating this path.
4. **Inter-component coupling**: measurements across the whole library find 19 places where "one component instantiates another inside its body", 8 `Hc*Adapter` thin wrappers that import across files, and components depending on file-level shared enum/interface types (the vcl data contains 428 type-level references). Slicing per component and passing only the target component would lose this information.

## 1. Design overview

```
run()
 ├─ _discover_files(...)                    # mechanically discover {file -> [component names]}
 ├─ build ComponentIndex                    # whole-library component name -> declaration context + cross-file import table
 ├─ _run_components(...)                    # per-component concurrency
 │    └─ _distill_component(fi, name, index, ...)
 │         ├─ closure = build_closure_slice(name, file_source, index, file_l1, budget)
 │         ├─ prompt  = build_user_prompt(lang, lib, import_base, [name], closure, ...)  # single component
 │         ├─ generate → schema.parse(...)  # validation: length == 1 and name == target
 │         ├─ validator.validate(comp, whole-file source, ...)   # anchoring surface
 │         └─ single-component retry / skip (fine-grained isolation)
 ├─ _run_async returns a flat list[(fi.stem, ComponentDoc)]   # a flat, per-component result list
 └─ render doc-spec MD (a flat per-component traversal)
```

At the core of the design: **task granularity is the component rather than the file; the input is a reference-closure slice rooted at the target component rather than a whole-file mixed slice; the output is a single component rather than all components at once; and results are collected as a flat per-component list rather than a per-file `gather`**, with the render loop traversing a flat `(stem, comp)` list instead of `zip(files, results)`.

## 2. ComponentIndex

Defined in `distill_adapter.py` or in `distill/index.py`:

```python
@dataclass
class CompRecord:
    name: str
    kind: str                # builder / component / custom_dialog / reexport
    file: Path               # the source file it lives in
    file_stem: str
    sig_line: str            # signature line (including the declaration form)
    options_block: str       # {Name}Options → {Name}Option → struct/class body (brace-matching)
    # Top-level shared types (enum/interface/type/class) of the file where the declaration lives;
    # defined once per file.
    # It does not store every reference relationship; it exposes only two APIs:
    #   .local_types(file) -> list[str]     file-level type blocks (for parallel rendering)
    #   .resolve(name) -> CompRecord | None library-internal component resolution

index = build_component_index(files)   # reuses the {name→file} global deduplication logic of _discover_files
```

- Reuses `arkts_adapter._extract_brace_block` (pure brace-matching, no AST).
- **Note**: the body branch of `options_block` (`@Component struct Foo {…}` / `@CustomDialog class Foo {…}`) **cannot reuse `_decl_context`**, because the latter's regex matches only `interface|class|enum|type` and does not include `struct`. A `_struct_body(source, name, brace_helper)` is needed in `slicer` (locate the first `{` after `(?:struct|class)\s+Name\b`, then run `_extract_brace_block`, covering the `@CustomDialog` class declaration). The Options interface branch can still reuse `_decl_context`.
- **Re-export discovery (self-contained `_discover_decls`)**: the `discovery_patterns` of `_discover_files` include only `@Builder`/`@Component`/`@CustomDialog` and **not re-exports** (`export { X } from './y'` / `export { X as Y }`). When the index is built, `_discover_decls(source)` in `distill/index.py` (**self-contained pure regex**) is used in place of `slicer._find_arkts_decls`, obtaining in one pass the full set including re-exports plus the component kind.
  - **Why not reuse `arkts_adapter._regex_declarations`**: its `_COMPONENT_RE`/`_CUSTOM_DIALOG_RE` match only `class` and **not `struct`**. It works inside arkts_adapter because `_collect_declarations` hands it the text after `_preprocess()` (struct to class, `arkts_adapter.py:85-87`); calling it directly on raw `.ets` source misses every `@Component struct` component (all vcl components are structs). In addition, its `_add` strips a component-name suffix via `re.sub(r"Component$", "", nm)`, which is inconsistent with the semantics of `_discover_in_file`. `_discover_decls` therefore matches `struct|class` directly and does not strip the suffix, matching the semantics of `languages.ARKTS.discovery_patterns`, and only additionally covers re-exports.
  - Re-exported names only enter the index for L2 resolution (`resolve` can hit them) and **do not produce distillation tasks** (the task list still comes from `fi.names`); a pure `export { X as Y }` alias has no local declaration to distill, and a thin wrapper in the `@Builder export function` form is already covered by discovery and is distilled as usual.
- **Single source read**: each file's source is read only once, at index construction (or at the `_run_async` entry), and cached in `CompRecord.source`; `_run_async` takes the source from `index` (`file_source = {fi.path: index.source_of(fi.path)}`) and **does not call `read_text` on its own**, avoiding a double read by index and `_run_async`.
- Cross-file import table: for each file, parse `import { ... } from './relative'` and `from '@ohos...'`, mapping file name to path for Level 2 reference resolution.

## 3. Reference-closure slice `build_closure_slice`

**Input**: the target component name, the source of its file, the ComponentIndex, `file_l1` (the same-file L1 type block, computed once per file by `_run_async` and passed in), and a token budget.
**Output**: `(slice_text, degraded)`.

Blocks are assembled by priority and filled in order within the budget:

| Level | Content | Guarantee |
|---|---|---|
| **L0 target body** | Signature line + its own Options block (`{Name}Options`→`{Name}Option`, via `_decl_context`) or struct/class body (via `_struct_body`) | Required |
| **L2 reference closure** | Library-internal components/types referenced from the target body/Options:<br>• component: signature line + Options block (taken directly when in the same file; when cross-file, locate the referenced file via the import table)<br>• type (`enum/interface/type/class`): its declaration block, taken from `file_l1` when in the same file, or resolved via the import table for imported types when cross-file<br>• depth ≤ `AGENT_DISTILL_CLOSURE_DEPTH` (default 1) | **Required** (the only source of cross-file coupling; small and irreplaceable) |
| **L1 file-level shared types** | All top-level `enum/interface/type/class` declarations in the file (reuses step 3 of slice_arkts, keeping `class`); **excludes class/struct declarations already marked as components by discovery** (so `@CustomDialog class Foo` is not duplicated and inflated across both L0 and L1) | **Best-effort/yields** (a bulky full set, truncatable to make room for L2/L3) |
| **L3 fallback** | Remaining budget → `_truncate_chars(file_source, remaining)` (keeps implementation-body detail for inferring default/description) | Optional |

> **Budget priority**: marking L0/L2 as "required" means they are **not subject to the budget and are admitted even if they exceed it**. The reason: L0 is the target body, and L2 is the exact closure of what the target directly references (only a few referenced components/types, small in size) and is the **only source of cross-file coupling** (L1 is same-file only), so neither is replaceable. L1 is the full set of same-file types and is bulky, so it is set to "best-effort/yields": the budget protects L0+L2 first, then fills L1 with the remaining space, and L1 is truncated via the `max_len` of `_extract_brace_block` when it exceeds the remainder; L3 is filled last from the leftover budget.
>
> **Why L1 is not required**: making L0/L1 required and L2 best-effort would let L1 (the same-file full set, which §6 estimates may be 3-10x larger) squeeze L2 down to 0, losing all cross-file information (the 8 `Hc*Adapter` cross-file import thin wrappers in §0.4), contradicting the cross-file coupling goal that §0.4 addresses. L2 is exact and small and cannot be replaced, so it takes priority; L1 is bulky and truncatable, so it yields.

> **Excluding irrelevant references**: built-in ArkUI components and system words (Text, Row, Column, Stack, List, ForEach, `$r`, `ResourceStr`…) are on a built-in allowlist and are not expanded. The allowlist is the `BUILTIN_IDENTIFIERS` in `distill/languages.py`.

**Reference scan** `collect_refs(body_text) -> set[str]` (pure regex within the file, taking only capitalized identifiers to avoid noise):
- Calls: `\b([A-Z][A-Za-z0-9_]*)\s*\(` (`VvBottomTabItem({...})`; only capitalized-initial component calls are collected, filtering out lowercase built-ins such as `forEach(`, `console.log(`)
- Type annotations: `:\s*([A-Z][A-Za-z0-9_<>\[\]]*)` (a capitalized type name after a colon, such as `: SortMode` / `: FilterChip[]`; skips lowercase primitives like `: number`/`: string` and parameter declarations like `(index: number)`)
- Options references: `\b([A-Z][A-Za-z0-9_]*)Options\b` (`VvBottomTabItemOptions`)
- Whole-file import lines: `from\s+['"]([^'"]+)['"]` → record the module (the basis for cross-file Level 2)
- Scan results are deduplicated and filtered against the `BUILTIN_IDENTIFIERS` allowlist

**Why the L1+L2 redundancy (L2 primary, L1 auxiliary)**: L2 is "the exact closure of what the target directly references" (required, including cross-file), while L1 preserves "the full set of same-file types" (best-effort, possibly truncated). Together they guarantee that any **same-file** library type appearing in the target's Options exists at least once in some slice segment before L1 is truncated, while **cross-file** references are covered exactly by L2. L2 takes priority over L1 so that a bulky L1 cannot squeeze out the irreplaceable cross-file closure.

## 4. `_distill_file` → `_distill_component`

```python
async def _distill_component(fi, name, index, source, file_l1, generator, out_root, lib_name,
                             import_base, budget, parse_retry, validate_retry):
    # source / file_l1 are read once per file by _run_async and passed in (avoiding one read per component)
    closure, degraded = slicer.build_closure_slice(name, source, index, file_l1, budget)
    # The cache key is the closure slice text: the closure embeds the signatures/Options of referenced
    # components (which may come from other files), so a change to a referenced file changes the closure
    # and invalidates the key, avoiding a stale-cache hit when "the target file did not change but the
    # reference closure did".
    cached = _load_cache(out_root, fi.stem, name, closure, generator)   # name dimension + closure-text key
    if cached is not None: return cached

    prompt = prompts.build_user_prompt(lang, lib_name, import_base, [name], closure, extract_hint)
    prompt += f"\n只输出组件 {name} 一个对象的 JSON；不要输出其子组件/兄弟组件/import 组件（它们各有独立提取任务）。"

    raw_output = ""        # initialized before the loop (the else branch can still reference it if the first attempt throws)
    audit: dict = {}       # as above
    for attempt in range(parse_retry + 1):
        try:
            raw = await generator.generate(SYSTEM, prompt, node_name=f"distill:{fi.stem}:{name}")
            comps = schema.parse_component_doc_json(raw)
            comps = [c for c in comps if c.name == name]     # filter by target name (eliminates out-of-list subcomponents)
            if len(comps) == 1:
                break
            # Parsing succeeded but the name does not match: the LLM emitted a component outside the list, so log and retry
            log.warning("[distill] %s/%s: 输出未含目标组件（第 %d 次），重试", fi.stem, name, attempt + 1)
        except Exception as e:
            log.warning("[distill] %s/%s: JSON 解析失败（第 %d/%d 次）: %s",
                        fi.stem, name, attempt + 1, parse_retry + 1, e)
    else:
        _save_cache(..., raw_output, [], audit, degraded)    # the cache is written even on failure
        return []

    res = validator.validate_component(comps[0], source, prof,
                                        _cfg_float("AGENT_DISTILL_DROP_THRESHOLD", 0.3))
    if res.retry_needed and validate_retry > 0:
        comps[0] = await _retry_component(comps[0], fi, name, index, source, file_l1, generator,
                                          lib_name, import_base, budget, failures)
        # the _retry_component signature must be extended (see the bullet below)
    _save_cache(..., raw_output, validated, audit, degraded)
    return validated
```

- **`_retry_component` signature**: `_retry_component(comp, fi, name, index, source, file_l1, generator, lib_name, import_base, budget, failures)`. The `name`/`index`/`file_l1` parameters are required because the internal slice is `build_closure_slice(name, source, index, file_l1, budget)`. The rest of the logic is: inject the failure list, retry once, and return None if it still fails. **The retry result must also be filtered by `c.name == name`** (a retried LLM call can again emit a sibling component), rather than taking `comps[0]` directly as the file mode does.
- In the per-component mode, **the binary-split retry (`_split_components_text`) is not used**: a single-component output cannot be truncated across multiple components, so a parse failure goes straight to the whole-call `parse_retry`. `_split_components_text` is used only on the `AGENT_DISTILL_MODE=file` path.
- Failure semantics: a single component failure skips that component with a warning and **does not affect the other components in the file**.
- Cache: the path is `_cache_path(stem, name)`, and `_cache_key` includes the name, with **the closure slice text as its input** (see above, which covers cross-file closure invalidation). This component-level key is incompatible with the file-level cache used by the file mode, so a resumed run simply follows the component path; any leftover file-level `<stem>.json` cache files are orphans that can optionally be cleaned up once. `_load_cache` / `_save_cache` take a `name` parameter, and the `source` parameter holds the slice text.

## 5. Concurrency orchestration `_run_async`

Concurrency is organized per component instead of per file:

```python
# both the source and the L1 type blocks come from the index (read once per file at index construction, not re-read here)
file_source: dict[Path, str] = {fi.path: index.source_of(fi.path) for fi in files}
file_l1: dict[Path, list[str]] = {fi.path: index.local_types(fi.path) for fi in files}   # computed and cached during index construction

tasks = [(fi, name) for fi in files for name in fi.names]
async def one(fi, name):
    async with sem:                                     # sem = AGENT_DISTILL_MAX_CONCURRENT (default 5)
        comp = await _distill_component(fi, name, index, file_source[fi.path], file_l1[fi.path], generator, ...)
        return (fi.path.stem, comp) if comp else None

flat = await asyncio.gather(*[one(fi, name) for fi, name in tasks])
return [t for t in flat if t]                          # list[(stem, ComponentDoc)]
```

- **The return structure is a flat `list[(stem, ComponentDoc)]`**, which the `run()` render loop traverses per component (see §1).
- The total number of tasks is about 87 for vcl (per component) versus 16 (per file). At concurrency 5 the wall time is dominated by a single LLM round trip, so it is roughly the same or shorter (each call is faster, the failure probability is lower, and there is no need to rerun a whole file).
- Static dependencies between components are resolved inside the closure slice, and there is no shared mutable state, so full concurrency is safe.

## 6. Cost and quality expectations (an honest assessment)

| Dimension | per-file mode | per-component mode |
|---|---|---|
| Single-output ceiling | JSON for all components (large, will truncate) | One component (a few hundred tokens, immune to truncation) |
| Blast radius of a failure | All components of the file | A single component, precisely retryable |
| Component naming | Decided by the LLM (hallucinates subcomponents) | Fixed by mechanical discovery (eliminates VvPieIcon-style misjudgements) |
| Shared-type context | Whole file | L2 reference closure (required, includes cross-file) + L1 file-level full type set (best-effort, truncatable/yields) |
| Total input token cost | One slice per file | L0+L2 injected per component (exact and small) + L1 (same-file full set, may be truncated). L2 is exact and small so the total is controllable; L1 is the main variable. **The total input volume must be measured once on vcl**; if the L1 block is large (the 428 type-level references suggest it is not empty) and L1 is truncated frequently, consider changing L1 from "the full set" to a filtered version "reachable from the target", or adding an `AGENT_DISTILL_L1_MODE` switch. L2 (including cross-file) is always required and is unaffected by L1 truncation |
| Number of calls | 16 | ~87 (concurrency 5) |
| Resumability | File level | Component level (a failure or interruption reruns only the missing components) |

## 7. Degradation and compatibility

- `AGENT_DISTILL_MODE`: `component` (default) | `file` (the per-file behavior, available as a comparison and fallback).
- **Degradation condition: the L0 signature line fails to resolve** (not "no library-internal references" and not "no Options / no struct body"): `build_closure_slice` degrades when the target's **signature line** (`re.search(r"(?:export\s+)?(?:function|struct|class)\s+Name\b...")`) cannot be found. Note that a builder component normally has no struct body and may have no Options; that is **not** degradation, because its L0, the signature line itself, is still valid. Degradation happens only in the extreme case where the discovered name and the declared name disagree (HTML dynamic registration via `customElements.define`, discovery catching an alias, and so on): **degradation means sending a whole-file slice (`slice_arkts`/`slice_file`) for that name, while the prompt still asks about only that one component** (it does not revert to per-file multi-component semantics, which would reintroduce truncation), and the result is marked with `degraded=True`. **A leaf component with no internal references is the normal case, not degradation**: an empty `collect_refs` must never trigger degradation to a whole-file slice, since that would stuff the implementation bodies of sibling components back into the prompt and reintroduce VvPieIcon-style subcomponent/sibling hallucinations.
- With `AGENT_DISTILL_MODE=file`, the per-file `_distill_file` path is used (including the `_split_components_text` binary-split retry), mutually exclusive with the component mode; the component mode is the default.
- `schema.parse_component_doc_json` remains backward-compatible (a multi-component array is still parseable); single-component validation is performed in `_distill_component` and does not break the schema contract.
- HTML reference-only consumption is unchanged (the generated doc contains no import lines).

## 8. Environment variables

| Variable | Default | Description |
|---|---|---|
| `AGENT_DISTILL_MODE` | `component` | `file` = fall back to per-file distillation |
| `AGENT_DISTILL_CLOSURE_DEPTH` | `1` | Maximum reference-closure depth |
| `AGENT_DISTILL_TOKEN_BUDGET` | `12000` | Input budget for the closure slice (semantics unchanged) |
| `AGENT_DISTILL_MAX_TOKENS` | `8192` | Output space for a single component (`build_distill_generator` already reads this variable), so the ceiling does not need to be raised to cover a whole file. If truncation still occurs (the reasoning model's thinking counts toward `max_tokens`), simply raise this variable |

## 9. Validation plan (reusing the evaluation module)

1. **Extraction quality**: `python -m eval_custom_lib extraction --lib vcl` (CWD=`RAG_System/`; from the project root, `python -m RAG_System.eval_custom_lib`)
   - Key metrics: `mean_coverage / mean_precision / kind_correct_rate` at least as good as the per-file mode;
   - `doc_missing` (including VvPieIcon-style naming discrepancies) should approach 0.
2. **Registration completeness**: the number of `docs/custom/vcl/*.md` files is about 87 (in the per-file mode a single file with 11/16 components can still lose the whole file).
3. **Failure rate**: the distillation log (`蒸馏 n → 校验通过 m`) and the `audit.attr_drop_ratio` statistics; at component granularity there should be no "whole-file skip".
4. **End to end**: evaluation retrieval / generation (generation in particular verifies that composite components such as `VvCommunityBottomTabs→VvBottomTabItem` are still generated correctly when the subcomponent is not registered as a component).

## 10. Implementation checklist

- [ ] `distill/languages.py`: add `BUILTIN_IDENTIFIERS` (built-in ArkUI components and resource words: Text/Row/Column/Stack/List/ForEach/Image/Button/`$r`/ResourceStr…)
- [ ] `distill/slicer.py`:
  - add `_struct_body(source, name, brace_helper)` (`_decl_context` does not cover `struct`; match `(?:struct|class)\s+Name\b` to cover the `@CustomDialog` class declaration, for the L0 body)
  - add `_collect_file_level_types(source, comp_names)` (for L1; extract all top-level `enum/interface/type/class` declaration blocks, keeping `class`, and **exclude the component class/struct in `comp_names`** to avoid duplicating L0)
  - add `collect_refs(body_text)` (the capitalized-identifier regex from §3, filtered against `BUILTIN_IDENTIFIERS`)
  - add `build_closure_slice(name, source, index, file_l1, budget)` (L0-L3 assembly; **L0/L2 are required and not subject to the budget, L1 is best-effort/yields, L3 fills the trailing remainder**)
- [ ] `distill/index.py` (or inside distill_adapter): `ComponentIndex` + `CompRecord` + a self-contained `_discover_decls` (pure regex that matches `struct|class` directly and includes re-exports; do not reuse `arkts_adapter._regex_declarations`, to avoid coupling to the struct-to-class preprocessing and the Component-suffix stripping) + a global type-name-to-block table; each file's source is read once and cached in `index.source_of`, and `_run_async` takes the source from the index (no double `read_text`)
- [ ] `distill/prompts.py`:
  - `build_user_prompt` single-component mode with the "output only the target component" instruction
  - `PROMPT_VERSION` is `2` (the prompt content affects the cache key, so it must be bumped)
- [ ] `distill_adapter.py`:
  - add `_distill_component` (with target-name filtering and single-component retry/skip; **the cache key is the closure slice text**, calling `build_closure_slice` before `_load_cache`)
  - `_retry_component` takes `name`/`index`/`file_l1`, slices via `build_closure_slice`, and filters the result by `c.name == name`
  - `_run_async` is per-component concurrency, returning a flat `list[(stem, ComponentDoc)]`, with the same-file source/L1 shared
  - `run()` render loop traverses a flat `(stem, comp)` list
  - cache: `_cache_path`/`_cache_key`/`_load_cache`/`_save_cache` carry a `name` dimension, and the `source` parameter holds the slice text; optionally clean up orphan `<stem>.json` caches
  - read `AGENT_DISTILL_MODE`/`AGENT_DISTILL_CLOSURE_DEPTH`
- [ ] `_split_components_text`: used only on the `AGENT_DISTILL_MODE=file` path; the component path does not use it
- [ ] Smoke test: vcl_smoke (1 file, 11 components), comparing doc count and quality against the per-file path, and recording the total input tokens once for comparison (the data source for the cost figures in §6)
- [ ] Full run: 16 vcl files, validated against the metrics in §9
