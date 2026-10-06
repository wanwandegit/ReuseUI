# graph_build: parsing and conversion utilities

This directory contains the core utility modules that convert Markdown documentation into graph CSVs.

---

## File reference

### markdown_parser.py: document parser

The `MarkdownParser` class takes the path to a single `.md` file as input and outputs structured JSON.

What it parses:
- The H1 primary entity name (including derivation of the `@ohos.xxx (alias)` form)
- H2 section classification (example / module import / interface method / type / attribute / event / error code)
- Tables (attribute tables, parameter tables, enumeration tables)
- Code blocks (sample code)
- Document header meta (`<!--Kit: xxx-->` and similar comments)
- System capabilities (`SystemCapability.*`), API version, deprecation markers

Output JSON structure:
```
{
  "name": "Button",
  "description": "...",
  "note": "...",
  "derived": { "entity_names": {...}, "error_codes": [...] },
  "sections": {
    "示例": [...],
    "接口": [...],
    "属性": [...],
    ...
  }
}
```

### graph_structure_to_csv.py: structured export

The `build_csv()` function walks every MD file in `graph_structure.json`, calls `MarkdownParser`, and writes the results into `structure_csv/`.

Features:
- Uses SHA-1 stable UIDs (`prefix:layer_key:sha1hash`) to support incremental updates
- Additionally outputs the document-structure layer (`StructureNodes/Edges`, `DocFiles`, `ContentSections`)
- Finer-grained type nodes (`DocTypes`) and content layer (`ContentNodes/Edges`)
- Extracts constraint fields such as system capability, API version, and deprecation markers

Output files (written to `structure_csv/`):

| File | Contents |
|------|------|
| `StructureNodes.csv` | Directory-structure nodes (Layer / Dir / File) |
| `StructureEdges.csv` | Directory-structure relationships |
| `DocFiles.csv` | Metadata for each MD file |
| `DocEntities.csv` | The primary entity (H1) of each document |
| `ContentSections.csv` | Unclassified sections (fallback, Section nodes) |
| `DocAPIs.csv` | Interface/method nodes |
| `DocAttributes.csv` | Attribute nodes |
| `DocEvents.csv` | Event nodes |
| `DocTypes.csv` | Type/enum/struct nodes |
| `DocExamples.csv` | Sample-code nodes |
| `DocModules2Import.csv` | Module-import nodes |
| `DocInstances.csv` | Instance nodes |
| `DocErrorCodes.csv` | Error-code nodes |
| `DocFigures.csv` | Document figure references (not imported into Neo4j; used by figure_embed) |
| `ContentNodes.csv` | Unified content-layer nodes (aggregating the entities above) |
| `ContentEdges.csv` | Content-layer relationship edges |

---

## Data flow

```
docs_root/Readme-CN.md (directory index; path configured by the DOCS_ROOT + README_FILE environment variables)
    │
    ▼  build_layered_graph.py
graph_structure.json (intermediate artifact, regenerable)
    │
    ▼  graph_structure_to_csv.py
structure_csv/ (primary artifact, used for Neo4j import and vector ingestion)
```

To ingest your own documentation, set `DOCS_ROOT` and `README_FILE` in `.env` to point at the documentation root; the documentation format requirements are described in [../../../Skills/doc-spec/references/spec-details.md](../../../Skills/doc-spec/references/spec-details.md).
