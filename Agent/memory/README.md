# memory: Task Memory and Long-Term Knowledge

## Status

Not yet implemented; an empty skeleton is kept in place.

## Plan

| File | Content |
|------|---------|
| `task_memory.py` | Per-task Session Context (saving and restoring State data) |
| `long_term.py` | Long-term knowledge (component-library samples, common patterns) |

## Constraints

- Syntax Memory and Visual Memory are kept separate (different collections, different embedders, different lifecycles)
- Task Memory is serializable: each State can be saved and restored once it completes, which supports breakpoint debugging
- Neo4j is a knowledge-structure database, not a runtime state database: it stores no task/session state
