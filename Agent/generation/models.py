"""Data types for the generation module.

Defines every data structure used by State 3 (code generation):
- CodeBlockNode: a node of the code-abstraction tree, spanning the three phases
  of tree abstraction, code-tree construction, and divide-and-conquer generation
- ValidationErrors: structured validation errors, grouped by category
- GenerationState: the final output of State 3
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class CodeBlockNode:
    """A node of the code-abstraction tree.

    Each node corresponds to one independent code-generation task, and the whole
    generation flow is built around this type:
      Phase 1 (abstraction): annotate UI tree nodes with a code_block_type
      Phase 2 (code_tree):   turn dicts into this dataclass, binding paths,
                             properties, and retrieval context
      Phase 3 (generation):  generate code bottom-up for each node and store it
                             in generated_code

    code_block_type decides how the code is organized:
      - "page":  the outermost page, rendered as @Entry + @Component in its own
                 .ets file
      - "block": a code fragment; the LLM decides whether to inline it or
                 extract it into a separate @Component file
    """

    # Original name; keeps the Sketch layer name for display in prompts.
    name: str
    # Either "page" or "block".
    code_block_type: str
    # Output path: set for a page, empty for a block (the parent node decides).
    file_path: str
    # Semantic label produced by the matching stage.
    semantic_label: str = ""
    # Visual property summary: colors, font sizes, borders, and so on.
    visual_props: dict = field(default_factory=dict)
    # Child code blocks.
    children: list[CodeBlockNode] = field(default_factory=list)
    # LLM-generated code, filled during divide-and-conquer generation.
    generated_code: str = ""
    # Interface description: functionality, props, and usage_example.
    interface_desc: dict = field(default_factory=dict)
    # Files the LLM chose to extract into separate components, {filename: code}.
    component_files: dict = field(default_factory=dict)
    # No precomputed API context is stored here; the model queries the knowledge
    # graph on its own through the kg_query tool.
    # Exact custom-library component name from matching (e.g. SelectTitleBar),
    # used for pre-retrieval.
    kg_component: str = ""
    # Namespace of the custom library this component belongs to (e.g.
    # custom:movie_app); the reuse import path is generated from it.
    kg_lib: str = ""
    # High-confidence slot mapping; direct output uses it to skip the LLM.
    slot_assignment: dict = field(default_factory=dict)
    # Full matching contract; used by direct output and for prompt slot injection.
    resolved_component: dict = field(default_factory=dict)
    # Canonical matching unit id; non-empty marks an instance-level generation
    # boundary.
    generation_unit_id: str = ""
    # Either "library_component" or "custom_block".
    generation_unit_kind: str = ""
    # Stable node id in PageIR v2, produced by the perception module.
    source_node_id: str = ""
    # Layout inference result (row/column/stack, gap, align, ...); used to build
    # a streaming layout in the prompt.
    layout: dict = field(default_factory=dict)
    # Fixed-viewport layer flag: "", "bottom" or "top"; a floating layer pinned
    # to the top gets the highest zIndex.
    fixed_layer: str = ""

    def to_prompt_dict(self) -> dict:
        """Convert to a compact dict, skipping empty fields to shorten the prompt.

        Used to:
        - serialize the code_tree.json intermediate artifact
        - pass node information into a prompt while keeping only meaningful fields

        The key "code_block_type" is abbreviated to "type" to save tokens.
        """
        d: dict = {
            "name": self.name,
            "type": self.code_block_type,
        }
        if self.semantic_label:
            d["semantic_label"] = self.semantic_label
        if self.file_path:
            d["file_path"] = self.file_path
        if self.kg_component:
            d["kg_component"] = self.kg_component
        if self.kg_lib:
            d["kg_lib"] = self.kg_lib
        if self.generation_unit_id:
            d["generation_unit_id"] = self.generation_unit_id
            d["generation_unit_kind"] = self.generation_unit_kind or "custom_block"
        if self.source_node_id:
            d["source_node_id"] = self.source_node_id
        if self.fixed_layer:
            d["fixed_layer"] = self.fixed_layer
        if self.layout:
            d["layout"] = self.layout
        if self.visual_props:
            d["visual_props"] = self.visual_props
        if self.children:
            d["children"] = [c.to_prompt_dict() for c in self.children]
        return d


@dataclass
class ValidationErrors:
    """Structured validation errors, grouped by category.

    Validation feedback is grouped by category rather than pasted back into the
    prompt as raw natural-language text. The three categories map to different
    repair strategies: component structure, property and style, and other.
    """
    component_errors: list[str] = field(default_factory=list)   # component type/structure errors
    property_errors: list[str] = field(default_factory=list)    # property/style errors
    other_errors: list[str] = field(default_factory=list)       # other errors

    def has_errors(self) -> bool:
        return bool(self.component_errors or self.property_errors or self.other_errors)

    def to_dict(self) -> dict:
        """Convert to a dict for the structured error report."""
        return {
            "component_errors": self.component_errors,
            "property_errors": self.property_errors,
            "other_errors": self.other_errors,
        }


@dataclass
class GenerationState:
    """Final output of State 3.

    - code_tree: the full CodeBlockNode tree; each node holds its generated_code
    - generated_code: the main page code (a convenience alias, equal to
      code_tree.generated_code)
    - errors: structured errors collected during generation
    - compile_state: output of the State 4 compile verification, filled in by the
      workflow engine
    """
    code_tree: Optional[CodeBlockNode] = None
    generated_code: str = ""  # main page code (convenience alias)
    errors: ValidationErrors = field(default_factory=ValidationErrors)
    compile_state: object = None  # CompileState; typed as object to avoid a circular import
    generation_mode_used: str = ""  # mode actually used: page | node (hybrid resolves to one)
