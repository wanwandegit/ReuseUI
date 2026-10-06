# ReuseUI Visual-Fidelity Custom Component Library

This project extracts independently reusable ArkUI components from open-source HarmonyOS / OpenHarmony applications, organizing them as a visual union:
implementations of the same kind that differ in appearance, layout, or interaction are each kept, while parent-internal builders, repeated fragments, and complete page flows are not counted toward the component library.

## Current Status

| Item | Count / Status |
|---|---:|
| Original candidates | 134 |
| Verified against OpenHarmony API 23 | 87 |
| Excluded after union review | 47 |
| Functional categories | 13 |
| With a unified adapter layer | 42 |
| With upstream or contextual screenshots | 87 |
| Awaiting Previewer screenshots | 0 |
| `assembleHap` | Passing |
| `PreviewBuild` | Passing |

## Processing Principles

```text
Original wrapped components from open-source apps
  ↓ retain layout, styles, resource relationships, and key interactions
Remove databases, routing, networking, global state, and business singletons
  ↓
Inject data and behavior through parameters and callbacks
  ↓
Add a unified call adapter layer where needed (the adapter layer does not redraw components)
  ↓
OpenHarmony API 23 compilation and PreviewBuild verification
```

## Image Resource Policy

Fixed decorative icons are built into the components, while business images such as avatars, covers, and product photos continue to be injected through parameters; the showcase page replaces blank placeholders with traceable upstream images. See [`docs/RESOURCE_POLICY.md`](docs/RESOURCE_POLICY.md) for details.

## Quick Links

- **All component source**: `entry\src\main\ets\components\variants`
- **Preview all components**: `entry/src/main/ets/pages/Index.ets`
- **Categorized catalog**: `docs/COMPONENT_CATALOG.md`
- **Reuse guide**: `docs/USAGE_GUIDE.md`
- **Machine-readable compact index**: `component_index.json`
- **Complete provenance and status catalog**: `variant_catalog.json`
- **Components removed for lack of visual evidence**: `docs/REMOVED_NO_VISUAL_EVIDENCE.md`
- **Provenance**: `docs/ATTRIBUTION.md`

## Directory Structure

```text
visual_variant_component_library/
├─ entry/src/main/ets/
│  ├─ components/variants/       # compilable components and adapter layer
│  └─ pages/Index.ets            # single-page showcase cycling through the 92 components
├─ variants/<candidate_id>/
│  ├─ original/                  # original source snapshot, read-only
│  ├─ adapted/                   # decoupled API 23 snapshot
│  ├─ adapter/                   # optional unified call entry point
│  ├─ preview/                   # upstream or Previewer screenshots
│  └─ variant.json               # per-component metadata
├─ docs/                         # catalog, usage, migration, and deduplication docs
├─ validation/                   # compilation and PreviewBuild records
├─ component_index.json          # compact index for retrieval and matching
└─ variant_catalog.json          # full machine-readable catalog
```

## Viewing with DevEco Studio

1. Open this directory in DevEco Studio.
2. Wait for the project to finish syncing.
3. Open `entry/src/main/ets/pages/Index.ets`.
4. Start the Previewer. The showcase page renders one component per page; use the "上一页 / 下一页" buttons at the bottom or the slider to move between pages 1 and 92.

All 92 components in the release library have an upstream or contextual screenshot. The 6 candidates that lack reliable visual evidence are excluded from the release source, the showcase page, and the available indexes; their original candidate snapshots remain only for provenance.

The project targets OpenHarmony API 23. A missing HAP signing configuration produces only a warning and does not affect the Previewer or component code reuse.

## Usage Example

```ts
import { VvMusicMiniPlayer } from '../components/variants/SeventhVisualVariants'

VvMusicMiniPlayer({
  title: 'Blue Hour',
  artist: 'Daily Music',
  playing: false,
  onPlayPause: () => {}
})
```

For detailed parameters, adapter layers, and integration constraints, see `docs/USAGE_GUIDE.md`.
