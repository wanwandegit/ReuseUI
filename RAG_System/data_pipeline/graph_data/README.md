# graph_data: graph artifacts

This directory holds all CSV artifacts produced by the `data_pipeline` build pipeline.
The directory name is set by `GRAPH_DIR` in `.env`, and the subdirectory name by `GRAPH_NAME`.

---

## Directory structure

```
graph_data/                         # [artifact root] set by GRAPH_DIR
│
├── README.md                       # this document
│
└── <GRAPH_NAME>/                   # [artifact] graph subdirectory (set by GRAPH_NAME)
    │
    ├── graph_structure.json        # [Step 1] document tree index (intermediate artifact)
    │
    └── structure_csv/              # [Step 2] CSV artifact set
        ├── Layers.csv              #         graph layer definitions
        ├── StructureNodes.csv      #         structure nodes (directory levels)
        ├── StructureEdges.csv      #         structure edges (parent-child relationships)
        ├── DocFiles.csv            #         source-file index
        ├── DocEntities.csv         #         document entities
        ├── ContentSections.csv     #         content sections
        ├── DocAPIs.csv             #         API nodes
        ├── DocAttributes.csv       #         attribute nodes
        ├── DocEvents.csv           #         event nodes
        ├── DocTypes.csv            #         type nodes
        ├── DocExamples.csv         #         example nodes
        ├── DocErrorCodes.csv       #         error-code nodes
        ├── DocModules2Import.csv   #         module-import nodes
        ├── DocInstances.csv        #         instance nodes
        ├── DocFigures.csv          #         figure index
        ├── ContentNodes.csv        #         content-layer nodes
        └── ContentEdges.csv        #         content-layer edges
```

> The CSV list may grow or shrink as the `doc_spec.md` specification evolves; the actual artifacts are authoritative.

---

## Switching graphs

Change `GRAPH_NAME` in `.env`:

```ini
# Use a different graph
GRAPH_NAME=my_library
```

Artifacts are then written to `graph_data/my_library/`.

---

## Data scale reference (443 MD files)

| CSV file | Approximate rows |
|---------|---------|
| ContentSections.csv | ~1,234 |
| DocAPIs.csv | ~836 |
| DocAttributes.csv | ~1,347 |
| DocEvents.csv | ~615 |
| DocTypes.csv | ~1,382 |
| DocExamples.csv | ~1,356 |
| DocErrorCodes.csv | ~537 |
| ContentNodes.csv | ~7,918 |
| ContentEdges.csv | ~7,918 |
| DocFigures.csv | ~1,704 |

---

## Nodes covered by the full-text index

Neo4j defines a full-text index named `entity_search` over the `name` and `summary` fields of the following labels:

```cypher
CREATE FULLTEXT INDEX entity_search IF NOT EXISTS
  FOR (n:DocEntity|API|Attribute|Event|Type|Example|ErrorCode|Module|Instance|Section)
  ON EACH [n.name, n.summary]
```

---

## Related scripts

| Script | Role |
|------|------|
| `build_layered_graph.py` | Parse MD documents -> generate structure_csv/ |
| `neo4j_import.py` | Read CSV -> bulk-write to Neo4j |
| `embedding_ingest.py` | Read CSV -> text embeddings -> ChromaDB |
| `figure_embed.py` | Read DocFigures.csv -> image embeddings -> ChromaDB |
