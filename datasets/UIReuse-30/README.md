# UIReuse-30

30 page-level design cases, used to evaluate whether the system can identify which components from the component library are actually used on a page.

## Directory structure

Each case has its own directory, named `01` through `30`:

| File | Description |
|------|------|
| `design.sketch` | The original design file; the input to the parsing stage |
| `design.png` | An exported image of the same page, used in the multimodal matching stage |
| `gt.json` | The list of library components actually used on this page, used to compute identification accuracy |

## Index file

`_manifest.json` is the index of the whole dataset, with 30 records, one per page; its fields match each page's `gt.json`, with the following additions:

| Field | Description |
|------|------|
| `id` | Sequence number, 1-30 |
| `design_sketch` / `design_png` / `gt_json` | Asset paths relative to this directory |
| `gt_components` | Same as `components` in `gt.json` |

The development-environment index also carries two fields, `source_dir` and `source_sheet`, which point to the original collection directories and lie outside the scope of this release.

## gt.json fields

| Field | Description |
|------|------|
| `set` | The dataset this page belongs to; always `UIReuse30` |
| `page` | The page number, 1-30, matching the directory name and the `id` field in `_manifest.json` |
| `components` | The list of library component names actually used, i.e. the evaluation ground truth |
| `english_names` | The English names given to these components in the design file, for manual cross-checking |
| `note` | A remark on the provenance of this page's ground truth; empty in most cases |

## Relation to the component library

The names in `components` correspond to components in `component-library/` at the repository root. The evaluation scripts live in `RAG_System/eval_custom_lib/`, and their test cases are derived from the component library's own `variant_catalog.json`, so the whole evaluation can be reproduced by replacing the component-library directory.

## Source

These 30 pages are derived from another batch of 63 page cases. A substantial portion of those 63 pages comes from third-party community UI kits, so they are not released here. See the repository root README for the release scope.
