"""Custom component-library registry read/write helpers.

Registry file: RAG_System/data_pipeline/custom_libs.json
Structure:
{
  "libraries": [
    {
      "name": "advanced_ui",
      "namespace": "custom:advanced_ui",
      "source": "D:\\\\...\\\\advanced_ui_component",
      "components": ["Chip", "Counter"],
      "overrides_official": ["Button"]
    }
  ]
}
"""

import json
from pathlib import Path

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().parent.parent / "custom_libs.json"


def load_registry(path=None) -> dict:
    """Load the registry; return an empty structure when the file is missing or corrupt."""
    p = Path(path or DEFAULT_REGISTRY_PATH)
    if not p.exists():
        return {"libraries": []}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("libraries"), list):
                return data
    except Exception:
        pass
    return {"libraries": []}


def save_registry(registry: dict, path=None) -> None:
    """Write the registry back.

    Atomicity is left to the filesystem: write a temp file, then replace it.
    """
    p = Path(path or DEFAULT_REGISTRY_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(registry, f, ensure_ascii=False, indent=2)
    tmp.replace(p)


def namespace_of(lib: dict) -> str:
    """Namespace of a library: the explicit namespace when set, else custom:<name>."""
    return str(lib.get("namespace") or "custom:" + str(lib.get("name", "")))


def components_by_namespace(registry=None) -> dict:
    """{namespace: set(component_names)}"""
    reg = registry if registry is not None else load_registry()
    out: dict = {}
    for lib in reg.get("libraries", []):
        ns = namespace_of(lib)
        out.setdefault(ns, set()).update(str(c).strip() for c in (lib.get("components") or []) if str(c).strip())
    return out


def detect_overrides(component_names: list, session) -> list:
    """Query existing DocEntity nodes in Neo4j.

    Returns the names that collide with official components (an override).
    """
    names = [str(n).strip() for n in component_names if str(n).strip()]
    if not names:
        return []
    try:
        result = session.run(
            "MATCH (n:DocEntity) WHERE n.name IN $names RETURN DISTINCT n.name AS name",
            names=names,
        )
        return [r["name"] for r in result]
    except Exception:
        return []
