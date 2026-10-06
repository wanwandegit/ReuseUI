"""LLM distillation adapter subpackage.

- schema.py     ComponentDoc JSON schema, dataclass and JSON parsing
- languages.py  language profile registry (extraction-point hints, validation
                grep patterns, BUILTIN_IDENTIFIERS)
- validator.py  strong source-anchoring validation
- prompts.py    system and user prompt assembly plus PROMPT_VERSION
- slicer.py     hybrid slicing and per-component reference-closure slicing
                (build_closure_slice / collect_refs)
- index.py      ComponentIndex (component or type to declaration context; a
                self-contained regex discovery that also follows re-exports)
"""