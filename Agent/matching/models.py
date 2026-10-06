"""Data types for the matching module.

Defines the output type of state 2 (semantic annotation). tagged_tree is the UI tree from
the parsing output with semantic_label and general structured semantic fields added; it
feeds the retrieval and generation modules. The structured fields carry no component-library
name, only roles, content kinds, layout evidence and repeated-instance relations.
"""

from dataclasses import dataclass, field


@dataclass
class MatchingState:
    """State 2 output: a node tree carrying semantic_label.

    Attributes:
        tagged_tree: the semantically annotated UI tree JSON (nodes carry
                     semantic_label plus optional semantic_role/content_kind/
                     semantic_evidence/repeat_* fields)
        kg_lib: the custom component-library namespace recognized during matching
                (for example 'custom:vcl'). Non-empty when the design sketch matches
                a custom-library component; the generation stage injects it into the
                system prompt so the knowledge graph is queried with --lib. Empty when
                no custom library is recognized (official components are used).
    """
    tagged_tree: dict
    kg_lib: str = ""
    page_ir: dict = field(default_factory=dict)
    design_image_path: str = ""
    design_image_source: str = ""
    design_media_dirs: list[str] = field(default_factory=list)
