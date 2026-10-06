"""Adapters for onboarding custom component libraries.

- registry.py: reads and writes the custom-library registry (custom_libs.json)
  and detects overwrites
- docs_template.py: writer for doc-spec standard Markdown
- arkts_utils.py: pure helpers (brace matching, kind wording) reused by the
  distillation path
- distill_adapter.py: the single extraction path, LLM distillation for every
  language (arkts/dts/html alike)
- markdown_adapter.py: copies input that is already doc-spec standard Markdown
  (md kind, not an extraction)
- arkts_adapter.py: tree-sitter rule extractor, kept only as the ground-truth
  oracle for evaluation
"""
