"""Evaluation of extraction and registration quality for custom component libraries.

Three layers, with the generation layer the most important: whether the model can
generate correct code from the retrieved library information.

Layers:
  1. extraction    doc-spec Markdown produced by an adapter against the real
                   source API (coverage / hallucination)
  2. retrieval     hit rate of kg_query --lib (recall@k)
  3. generation    the generation-stage LLM (carrying the kg_query tool) writes
                   code from the retrieved results, scored on import correctness,
                   call form and API fidelity (no hallucinated properties)

Entry point: python -m RAG_System.eval_custom_lib <subcommand> [--lib <name>] [--limit N]
--lib defaults to the first library registered in custom_libs.json.
"""
