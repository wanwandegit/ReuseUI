# Component Reuse Quick Guide

## 1. Recommended Entry Points

- Manual viewing: open `entry/src/main/ets/pages/Index.ets`. The showcase page renders one component per page; use the bottom buttons or the slider to browse pages 1 through 92.
- Manual lookup: consult `docs/COMPONENT_CATALOG.md`.
- Programmatic lookup: read `variant_catalog.json` at the repository root and select only the records with `migration_status=api23_verified`.

## 2. Source Locations

- Compilable implementation: `entry/src/main/ets/components/variants/*.ets`
- Per-component original source snapshot: `variants/<candidate_id>/original/`
- Per-component adapted snapshot: `variants/<candidate_id>/adapted/`
- Optional unified call adapter: `variants/<candidate_id>/adapter/`
- Upstream repository or contextual screenshots: `variants/<candidate_id>/preview/`

## 3. How to Invoke

Import the actual component class directly from the corresponding batch source file, for example:

```ts
import { VvMusicMiniPlayer } from '../components/variants/SeventhVisualVariants'

VvMusicMiniPlayer({
  title: 'Blue Hour',
  artist: 'Daily Music',
  playing: false,
  onPlayPause: () => {}
})
```

If a record includes `adapter_component`, you can also import the unified adapter entry point from the corresponding adapter file. The adapter layer only maps parameters and callbacks; it does not redraw different upstream components into a single shared appearance.

## 4. Integration Constraints

1. Inject images preferentially through `ResourceStr` resource parameters in the host project.
2. Business data, navigation, databases, networking, and system services are the host project's responsibility.
3. Do not modify `variants/<candidate_id>/original/`; it is a provenance snapshot.
4. After modifying a release implementation, re-run `assembleHap` and PreviewBuild.
