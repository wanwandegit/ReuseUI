# generation: State 3, code generation

## Responsibility

Convert the visual-granularity annotated tree into ArkTS declarative UI code:

1. **Tree abstraction**: visual-granularity tree → code-abstraction-granularity tree (distinguishing block from none)
2. **Code tree construction**: binds file_path and visual_props (keeping all non-empty fields)
3. **PageIR shadow**: binds the design facts from parsing and the component/slot enrichments from matching; persisted for audit only, without overriding the code tree layout
4. **Block generation**: bottom-up generation block by block by default; whole-page page/hybrid modes are kept only as explicit experiments

Image resources are a hard constraint: PageIR converts the Sketch `image_ref` into an accurate
`$r('app.media.<stem>')`, and a whole-page completeness gate verifies the required images block by
block, forbidding placeholders such as gradients, emoji, or solid colors. `from_tagged` explicitly
carries the media sources from the output directory that holds the tagged file, copying them into
`entry/src/main/resources/base/media/` when the project is written.

Not done here: semantic annotation (handled by matching)

## LLM invocation (claude CLI)

All LLM calls go through the **claude CLI** (`ClaudeCLI` in `Agent/claude_cli/client.py`):

| Sub-stage | Generator | max_turns | Uses skill |
|--------|--------|-----------|---------|
| Tree abstraction (Phase 1) | `build_abstraction_generator()` | 1 | No (plain-text classification) |
| Name normalization (Phase 2.5) | `build_generation_generator()` | 15 | Yes |
| Divide-and-conquer generation (Phase 3) | `build_generation_generator()` | 15 | Yes (`/kg-query`) |
| Whole-page generation (Phase 3) | `build_page_generation_generator()` | 1 | No (component APIs are pre-injected) |

**Skill guidance**: when `use_skills=True`, the system prompt appends `_SKILL_HINT`:
```
You can call the /kg-query skill (or run kg_query.py via Bash) to query the ArkUI/OpenHarmony
component knowledge graph and obtain precise component API information (property names, event
signatures, type constraints, enum values). For any component property, event, or type you are
unsure about, query the real API before writing code; never fabricate.
```
With `--allowed-tools "Bash,Read"` and `--max-turns 15`, Claude can run `kg_query.py` retrieval autonomously.

## Data flow

```
MatchingState.tagged_tree + MatchingState.page_ir
    |
    v Phase 1: TreeAbstracter (claude CLI, max_turns=1)
bottom-up annotation of code_block_type(block/none) + code_block_name by Claude
    |
    v Phase 2: CodeTreeBuilder
abstraction tree -> CodeBlockNode tree (binds paths, keeps all non-empty visual properties)
    |
    v Phase 2.5: Name normalization
non-ASCII names (such as Chinese) → transcribed by Claude into English PascalCase
    |
    v Phase 2.6: PageIR shadow (pure rules)
immutable source_facts + matching annotations + code-unit audit, never written back into the layout
    |
    v Phase 2.7: KG API context injection (node fallback path, optional, see below)
pre-retrieve the knowledge graph for each node with a semantic label → node.api_context
    |
    v Phase 3: node (default)
bottom-up: children are generated first → injected into the parent → the page is assembled last
    |
    v
GenerationState(code_tree=..., generated_code=..., errors=ValidationErrors)
```

## KG API context injection (`_enrich_api_context`)

Before Phase 3, the knowledge graph is **proactively pre-retrieved** for every node with a semantic
label, and the component API references are written into the prompt:

- For each node, calls `kg_query.py <semantic_label> --mode hybrid --compact --top-k 3`
- **Takes the no-LLM path** (environment variable `KG_QUERY_NO_LLM=1` → the kg_server `/retrieve` endpoint), avoiding the 30s+ timeout of DeepSeek intent understanding
- The results are stored in `node.api_context` and, during Phase 3 generation, injected into the prompt as the `[API Reference]` section

**Switch**: `AGENT_KG_INJECT_ENABLED` (`kg_inject_enabled` in `Agent/config.py`, default `true`).
Setting it to `false` skips pre-retrieval, for ablation experiments comparing generation quality with and without KG pre-retrieval.

**Relationship to the skill**:
- KG injection = the system **proactively pre-retrieving** (inserted into the prompt once before generation), covering APIs that are certain to be used
- skill = Claude **retrieving on demand** (querying in real time for APIs not covered during generation)
- The two are complementary and query the same knowledge graph

## Unified Block architecture

All non-page nodes use a single `block` type, with no separate component or builder kinds.

| code_block_type | Meaning | LLM behavior |
|-----------------|------|---------|
| `page` | The outermost page | Emits @Entry + @Component, either inline or extracted into a child component via component_file |
| `block` | A meaningful UI fragment | Emits @Component + export code; the parent node decides how to organize it |
| `none` | A pure container/decoration element | Generates no code; its child nodes are promoted to an ancestor |

The `visual_props.sub_nodes` of the parent prompt already contains each child block's `generated_code` field.
Child code is embedded as a JSON string (`\n` escaped), and the parent's Claude can:
- embed the child component call directly
- rewrite it before embedding
- extract it into a standalone file (a `component_file:Name.ets` code block)

The output does not include `interface_json`.

## File list

| File | Contents |
|------|------|
| `models.py` | `GenerationState` + `CodeBlockNode` + `ValidationErrors` |
| `abstraction_prompts.py` | Prompt template for the tree abstraction stage (block/none binary classification) |
| `abstraction.py` | `TreeAbstracter`: bottom-up annotation of code_block_type by Claude |
| `code_tree.py` | `CodeTreeBuilder`: converts the abstraction tree into a CodeBlockNode tree, keeping all non-empty visual fields |
| `prompt_builder.py` | `_build_unified_prompt()`: the unified prompt (node info → visual properties including child code → generation requirements) |
| `page_ir.py` | `build_page_ir()` / `build_whole_page_prompt()`: the whole-page responsive contract and prompt |
| `processor.py` | `GenerationProcessor` public interface (orchestrates the three phases + name normalization + KG injection + file writing) |

## Public interface

```python
from Agent.generation import GenerationProcessor, GenerationState

processor = GenerationProcessor(config)
state = await processor.run(matching_state, output_dir="./output", design_image_path="optional.png")
# state.code_tree: CodeBlockNode tree (each node carries generated_code)
# state.generated_code: main page code (also exposed as a top-level field)
# state.errors: ValidationErrors (structured errors)
```

## File output

| Type | Output path |
|------|---------|
| page root node | `entry/src/main/ets/pages/{Name}.ets` |
| Standalone component extracted by the LLM | `entry/src/main/ets/components/{Name}.ets` (via a `component_file:` code block) |
| Blocks not extracted | no standalone file; the code is inlined in the parent component |
| Image resources | copied from `perception_json/media` or another output directory in the project (also supported in from_tagged mode) |

## Prompt structure (_build_unified_prompt)

```
[Current Page / Current Fragment]
- name + type + semantics

[API Reference] (when node.api_context is non-empty)
{component API information retrieved from the knowledge graph}

[Visual Properties]
{ ... all non-empty fields, sub_nodes: [{ ... including each child's generated_code }, ...] }

[Generation Requirements]
1. Emit @Entry/@Component code
2. Styles consistent with the visual properties
3. Use only $r('app.media.xxx')
4. Put the code inside a ```arkts block
5. Optionally extract a standalone file via component_file:Name.ets (English PascalCase)
6. Output nothing outside the code
```

## Configuration

| Variable | Default | Description |
|------|--------|------|
| `AGENT_GEN_MAX_RETRIES` | 2 | Number of code-generation retries |
| `AGENT_GEN_MAX_CONCURRENT` | 5 | Concurrency limit for divide-and-conquer generation LLM calls |
| `AGENT_MLLM_MAX_CONCURRENT` | 5 | Concurrency limit for tree abstraction LLM calls |
| `AGENT_GENERATION_MODE` | node | Block generation by default; page / hybrid are explicit experiments only |
| `AGENT_GENERATION_PAGE_MAX_UNITS` | 12 | Maximum number of direct child blocks in whole-page generation |
| `AGENT_GENERATION_PAGE_USE_IMAGE` | true | Use multimodal whole-page generation when a visual reference is available |
| `AGENT_KG_INJECT_ENABLED` | true | KG API context injection switch (false skips it, for ablation experiments) |

## Error format

`ValidationErrors` groups errors by category:

```python
@dataclass
class ValidationErrors:
    component_errors: list[str]   # component type/structure errors
    property_errors: list[str]    # property/style errors
    other_errors: list[str]       # other errors
```
