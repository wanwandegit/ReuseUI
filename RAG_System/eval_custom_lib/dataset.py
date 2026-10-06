"""Evaluation dataset: build cases from variant_catalog.json in
visual_variant_component_library.

Each EvalCase corresponds to one api23_verified component:
  - Design intent: a preview screenshot plus spec text synthesized from catalog
    fields, fed to the generation prompt.
  - Ground-truth API: the adapted_source code, from which
    arkts_adapter._component_from_file extracts the real properties, events, and
    kind to serve as the scoring oracle.
  - Retrieval/generation target component name: adapted_component (for example
    VvCommunityBottomTabs).

Source preparation: the variant library's adapted sources live in
entry/src/main/ets/components/variants/*.ets (flat multi-component files).
prepare_source() copies the flat .ets files into <workdir>/source/ so the
registration script (--source <workdir> --type arkts) discovers components:
distill_adapter's _discover_files scans recursively with rglob, so handing it
<workdir> directly is enough.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

# variant-library root (the visual-fidelity custom component library referenced by the README)
VARIANT_LIB_ROOT = Path(r"{WORKSPACE}\reuseui-lib-src\visual_variant_component_library")
_CATALOG = VARIANT_LIB_ROOT / "variant_catalog.json"

# evaluation work directory (source preparation and report artifacts)
_WORKDIR = Path(__file__).resolve().parent / "_workdir"
# RAG_System root (locates docs/custom/<lib> and custom_libs.json)
_RAG_ROOT = Path(__file__).resolve().parent.parent


def registered_lib_names() -> list[str]:
    """Names of the custom component libraries in the registry, in registry order.

    Empty when the registry file is absent or unreadable.
    """
    reg = _RAG_ROOT / "data_pipeline" / "custom_libs.json"
    try:
        libs = json.loads(reg.read_text(encoding="utf-8")).get("libraries", [])
    except (OSError, ValueError):
        return []
    return [str(l.get("name")) for l in libs if l.get("name")]


def default_lib_name() -> str:
    """The library a bare evaluation run targets: the first one in the registry.

    Read from the registry rather than fixed in code, so the evaluation follows the
    library the user actually registered. Returns "" when nothing is registered, and
    the per-layer precondition then reports the library as unregistered.
    """
    names = registered_lib_names()
    return names[0] if names else ""


def lib_registered(lib_name: str) -> bool:
    """Whether the library is already registered: docs/custom/<lib> holds at least
    one MD file and custom_libs.json lists it.

    A missing doc costs extraction only a single component, but retrieval and
    generation produce meaningless results for an unregistered library (nothing
    found, LLM tokens burned), so those two layers use this as a precondition.
    """
    docs_dir = _RAG_ROOT / "data_pipeline" / "docs" / "custom" / lib_name
    if not (docs_dir.is_dir() and any(docs_dir.glob("*.md"))):
        return False
    return lib_name in registered_lib_names()


@dataclass
class EvalCase:
    """A single evaluation case."""
    candidate_id: str
    component: str          # adapted_component, e.g. VvCommunityBottomTabs (retrieval target)
    display_name: str       # display page name, used as the generation node name
    group: str
    category: str
    adaptation_note: str
    dependency_decoupling: str
    preview_paths: list[str] = field(default_factory=list) # design-intent screenshots (absolute)
    source_path: str = ""    # ground-truth adapted source (absolute path)
    adapter_component: str = ""  # unified adapter entry component (optional)

    @property
    def spec_text(self) -> str:
        """Synthesize the text design intent for generation, a text-only
        substitute for a multimodal screenshot."""
        parts = [f"组件：{self.display_name}", f"分类：{self.group}/{self.category}"]
        if self.adaptation_note:
            parts.append(f"适配说明：{self.adaptation_note}")
        if self.dependency_decoupling:
            parts.append(f"解耦策略：{self.dependency_decoupling}")
        return "；".join(parts)


def load_cases(lib_name: str | None = None, group: str | None = None,
               limit: int | None = None, only_with_preview: bool = True) -> list[EvalCase]:
    """Load evaluation cases.

    Args:
        lib_name: recorded only; it does not affect case content (cases come from
            variant_catalog).
        group: filter by group (for example navigation/cards_content).
        limit: cap the count (take the first N after sorting by candidate_id, so
            results are reproducible).
        only_with_preview: keep only cases that have a preview screenshot, so the
            design intent is traceable.
    """
    if not _CATALOG.exists():
        raise FileNotFoundError(f"variant_catalog 不存在：{_CATALOG}（确认 VARIANT_LIB_ROOT）")
    data = json.loads(_CATALOG.read_text(encoding="utf-8"))
    records = [r for r in data.get("records", [])
               if r.get("migration_status") == "api23_verified"]
    cases = []
    for r in records:
        if group and r.get("group") != group:
            continue
        preview = [str((VARIANT_LIB_ROOT / p).resolve())
                   for p in r.get("preview_files", [])
                   if (VARIANT_LIB_ROOT / p).exists()]
        if only_with_preview and not preview:
            continue
        src = VARIANT_LIB_ROOT / r.get("adapted_source", "")
        cases.append(EvalCase(
            candidate_id=r["candidate_id"],
            component=r.get("adapted_component", ""),
            display_name=r.get("display_name", ""),
            group=r.get("group", ""),
            category=r.get("category", ""),
            adaptation_note=r.get("adaptation_note", ""),
            dependency_decoupling=r.get("dependency_decoupling", ""),
            preview_paths=preview,
            source_path=str(src) if src.exists() else "",
            adapter_component=r.get("adapter_component") or "",
        ))
    cases.sort(key=lambda c: c.candidate_id)
    if limit:
        cases = cases[:limit]
    return cases


def prepare_source(lib_name: str | None = None) -> Path:
    """Copy the variant library's flat .ets files to <workdir>/<lib>/source/*.ets
    so arkts_adapter's discovery rules match. Returns that directory, to be passed
    as register_lib --source.

    Idempotent: the directory is reset on every call.
    """
    lib_name = lib_name or default_lib_name()
    src_ets = VARIANT_LIB_ROOT / "entry" / "src" / "main" / "ets" / "components" / "variants"
    if not src_ets.is_dir():
        raise FileNotFoundError(f"variant 源码目录不存在：{src_ets}")
    out = _WORKDIR / lib_name / "source"
    if out.exists():
        import shutil
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for f in sorted(src_ets.glob("*.ets")):
        (out / f.name).write_bytes(f.read_bytes())
    return out.parent  # --source points at the directory containing source/


def workdir() -> Path:
    _WORKDIR.mkdir(parents=True, exist_ok=True)
    return _WORKDIR
