# Code Generation

This stage converts the visual-granularity annotation tree into ArkUI declarative UI code. It is the third stage of the Agent pipeline.

## Core Idea: Divide and Conquer

The UI tree of a design typically has dozens of nodes, and asking an LLM to generate an entire page in one pass tends to produce a tangled structure with missing components. The stage therefore uses a **divide-and-conquer strategy**: first split the tree into independent code units, then generate them one by one from the bottom up, feeding the generated result of each child unit to its parent as context.

## Three-Stage Pipeline

### Phase 1: Tree Abstraction

The input is the visual-granularity annotation tree produced by the matching stage, where each node stands for one visual element (rectangle, text, image, and so on). Visual granularity, however, is not the same as code granularity: a pure layout container in Sketch needs no corresponding component in code, while a visually indivisible area may correspond to a single `@Builder` method.

Phase 1 therefore walks the tree from the bottom up and asks the LLM to decide, for each node, what role it plays in the code:

| code_block_type | Meaning | Code organization |
|-----------------|------|---------|
| `page` | Page root | `@Entry` + `@Component`, in its own `.ets` file |
| `component` | Reusable component | `@Component` + `export`, in its own `.ets` file |
| `builder` | Page-specific layout fragment | Inlined as a `@Builder` method in the parent component struct |
| `none` | Pure layout container, generates no code | Child nodes are promoted to the nearest code-block ancestor |

The LLM bases its decision on the node's semantic label, visual properties, and context. For example, a node named "HotsSection" that contains several card child nodes may be labeled `builder`, whereas a node named "NavBar" that is reused across pages may be labeled `component`.

### Phase 2: Code Tree Construction

This phase converts the abstract tree from Phase 1 into a strongly typed CodeBlockNode tree, doing three things:

1. **Skipping `none` nodes**: nodes of type `none` do not appear in the code tree; their children are promoted to the nearest non-none ancestor (the tree is flattened). This avoids generating meaningless intermediate container code.

2. **Collecting visual properties**: recursively collect the style properties (color, font size, margin, and so on) of a node and its `none` descendants, stopping at any component or builder boundary. When properties of the same name conflict, they are merged into a list.

3. **Binding file paths**: `page` nodes map to `pages/{Name}.ets`, `component` nodes map to `components/{Name}.ets`, and builders have no separate file.

Each CodeBlockNode ultimately carries its name, type, semantic label, visual properties, and file path, together with two child lists: `children` (independent child components) and `builder_children` (inlined Builder fragments).

### Phase 3: Divide-and-Conquer Generation

The LLM is invoked from the bottom up, so that by the time a parent node is generated the code of all its child nodes is already available:

1. **Builders first**: leaf builders are generated first, and non-leaf builders are generated after their child builders have been processed recursively. A builder emits only the method body (without the decorator or signature), and the generated code is attached to its `generated_code` field.

2. **Then components**: independent child components are generated recursively as complete struct definitions. The `builder_children` code of a child component is provided as context in the prompt.

3. **Page last**: the page root node is generated last, once the code for all child components and builder fragments is ready; they are provided in the prompt by reference.

The two kinds of prompt differ: the component prompt asks for a complete struct (including `import`, `@Component`, and `build()`), while the builder prompt asks only for the method body, starting from the top-level container such as `Column() { ... }`.

## Why Builders Do Not Get Their Own Files

A builder is a page-specific layout fragment (such as a "trending recommendations" section or a "mood" section) that is not reused across pages. Writing it as an independent component would give every page a large number of `.ets` files that are referenced only once, raising maintenance costs. Inlining it as a `@Builder` method, called by the parent component through `this.xxx()`, keeps the structure more compact.

## Deduplicating Same-Name Components and Mapping Multiple Instances

A design commonly contains several sibling nodes that **share the same structure but differ in content** (for example, the three movie cards on a favorites page, each with a different title and poster). The LLM generates the same-named `component_file` for all of them through `_safe_filename(name)` (for example, `MovieCard.ets`); if only the first is kept, the remaining cards render the content of the first.

Handling this takes two steps (both are deterministic safety nets that do not rely on the LLM's own discipline):

1. **Collection-level numbering** (`_collect_component_files`): same-named files that come from **different nodes** are automatically numbered `MovieCard.ets` / `MovieCard2.ets` / `MovieCard3.ets` (with no hyphen, so that the `struct` name can be aligned to a legal identifier). `_align_struct_name` then aligns the `struct` names of the numbered files to `MovieCard2` and so on, avoiding an import error of "no exported member".

2. **Page-level multi-instance mapping** (`_map_same_name_instances`): the page code is generated by the LLM under a unified import hint, so it writes N argument-less calls to the same-named component (all pointing at the base component). This function replaces the N-th call with the N-th numbered component and automatically adds `import { MovieCard2 } from '../components/MovieCard2'`.

Each card then renders its own data, and the code compiles. The relevant tests are in `Agent/tests/test_same_name_components.py`.

## Output

- `GenerationState`: contains the code tree, the main page code, and structured errors
- `.ets` files: written into the `ArkUI_Project/` directory following the ArkUI project structure
- `main_pages.json`: the page routing configuration
