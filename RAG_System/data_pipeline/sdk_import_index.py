"""HarmonyOS/OpenHarmony SDK .d.ts import-form indexer.

Scans the ets/ declaration files of an OpenHarmony SDK and produces an import
form index for every top-level type and global declaration entity, which fills
the import_kind / import_from fields of the official knowledge graph.

Background: the official ArkUI documentation often omits import statements in
its examples, so the knowledge graph cannot tell whether a type is a global
declaration (no import needed) or must be imported from @kit.X / @ohos.X. A
typical compile error: the model emits import { ... } from '@kit.ArkUI' for
CanvasRenderingContext2D / RenderingContextSettings, but these are declare
class global declarations in component/*.d.ts that need no import, and the
compiler reports "Module has no exported member".

Sources (merged by priority; first hit wins):
  0. import/re-export statements in ets/kits/@kit.*.d.ts (authoritative:
     import { LengthMetricsUnit } from '@ohos.arkui.node' means an import is
     needed and its source is known)
  1. top-level declare class/interface/type/enum/... in ets/component, ets/arkts
     -> kind=global (no import needed)
  2. declarations with export in ets/api -> kind=module, source unknown
     (from="", only signals that an import is needed)

Usage:
  python -m data_pipeline.sdk_import_index --sdk-root D:\\uiSDK\\23 --out graph_data/arkui/sdk_import_index.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Start of a top-level declaration: optional export, optional declare, then a
# declaration keyword
_DECL_RE = re.compile(
    r"^\s*(?:(export)\s+)?(?:(declare)\s+)?"
    r"(class|interface|type|enum|const|function|namespace)\s+"
    r"([A-Za-z_$][A-Za-z0-9_$]*)"
)
# declare module '...' / declare module "..."
_MODULE_RE = re.compile(r"^\s*declare\s+module\s+['\"]([^'\"]+)['\"]")
# @kit annotation in the file header
_KIT_RE = re.compile(r"@kit\s+([A-Za-z0-9_.]+)")
# import statements in kit files (default and named imports)
_IMPORT_RE = re.compile(
    r"^\s*import\s+(?:([A-Za-z_$][A-Za-z0-9_$]*)\s*,\s*)?(?:\{([^}]*)\}\s*)?"
    r"from\s*['\"]([^'\"]+)['\"]"
)
# re-export statements in kit files: export { A, B as C } from 'X'
_REEXPORT_RE = re.compile(r"^\s*export\s+\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]")


def _iter_dts_files(sdk_root: Path) -> list[Path]:
    ets = sdk_root / "ets"
    if ets.is_dir():
        return sorted(p for p in ets.rglob("*.d.ts") if p.is_file())
    return sorted(p for p in sdk_root.rglob("*.d.ts") if p.is_file())


def _dir_priority(p: Path) -> int:
    """Source priority: kits=0, component/arkts=1, api=2, other=3."""
    s = str(p).replace("\\", "/")
    if "/ets/kits/" in s:
        return 0
    if "/ets/component/" in s or "/ets/arkts/" in s:
        return 1
    if "/ets/api/" in s:
        return 2
    return 3


def _file_kit(text: str) -> str:
    """@kit X from the file-header comment (the first 2KB are enough to cover
    the header)."""
    m = _KIT_RE.search(text[:2048])
    return m.group(1).strip() if m else ""


def _split_named_list(named: str) -> list[str]:
    """Split the named list of import { A, B as C } into the original names."""
    out = []
    for part in (named or "").split(","):
        part = part.strip()
        if not part:
            continue
        name = part.split(" as ")[0].strip()
        if name:
            out.append(name)
    return out


def index_file(path: Path) -> dict:
    """Scan a single .d.ts file and return {path, kit, entries: {name: {kind, from}}}."""
    text = path.read_text(encoding="utf-8", errors="replace")
    kit = _file_kit(text)
    pri = _dir_priority(path)
    entries: dict[str, dict] = {}

    # Priority 0: import / re-export in a kit aggregation file is the
    # authoritative import source
    if pri == 0:
        for line in text.splitlines():
            m = _IMPORT_RE.match(line.strip())
            if m:
                default_name = m.group(1)
                named = m.group(2)
                module = m.group(3)
                for name in _split_named_list(named):
                    entries[name] = {"kind": "module", "from": module}
                if default_name:
                    entries[default_name] = {"kind": "module", "from": module}
                continue
            m = _REEXPORT_RE.match(line.strip())
            if m:
                module = m.group(2)
                for name in _split_named_list(m.group(1)):
                    entries[name] = {"kind": "module", "from": module}
        return {"path": str(path), "kit": kit, "entries": entries}

    # Priority 1/2: declare / export declarations
    module_stack: list[str] = []
    module_depths: list[int] = []
    depth = 0
    for raw in text.splitlines():
        stripped = raw.strip()

        mm = _MODULE_RE.match(stripped)
        if mm:
            module_stack.append(mm.group(1))
            module_depths.append(depth)

        dm = _DECL_RE.match(stripped)
        if dm:
            exported = bool(dm.group(1))
            name = dm.group(4)
            if module_stack:
                entries[name] = {"kind": "module", "from": module_stack[-1]}
            elif exported:
                entries[name] = {"kind": "module", "from": ""}
            else:
                entries[name] = {"kind": "global", "from": ""}

        depth += stripped.count("{") - stripped.count("}")
        while module_depths and depth < module_depths[-1]:
            module_depths.pop()
            if module_stack:
                module_stack.pop()

    return {"path": str(path), "kit": kit, "entries": entries}


def build_index(sdk_root: Path) -> dict:
    merged: dict[str, dict] = {}
    files_scanned = 0
    for p in _iter_dts_files(sdk_root):
        try:
            res = index_file(p)
        except Exception:
            continue
        files_scanned += 1
        kit = res["kit"]
        pri = _dir_priority(p)
        for name, info in res["entries"].items():
            if name in merged:
                existing = merged[name]
                if pri < existing["pri"]:
                    # A higher-priority source overrides (kits override the
                    # global alias from component)
                    existing["kind"] = info["kind"]
                    existing["from"] = info.get("from", "")
                    existing["pri"] = pri
                if kit and kit not in existing["kits"]:
                    existing["kits"].append(kit)
                if len(existing["files"]) < 8:
                    existing["files"].append(str(p))
            else:
                merged[name] = {
                    "kind": info["kind"],
                    "from": info.get("from", ""),
                    "kits": [kit] if kit else [],
                    "files": [str(p)],
                    "pri": pri,
                }
    # Drop the internal sort field
    out = {}
    for name, e in merged.items():
        out[name] = {"kind": e["kind"], "from": e["from"],
                     "kits": e["kits"], "files": e["files"]}
    return {"files_scanned": files_scanned, "entities": out}


def main() -> None:
    ap = argparse.ArgumentParser(description="SDK .d.ts import-form indexer")
    ap.add_argument("--sdk-root", required=True, help="OpenHarmony SDK 根（含 ets/）")
    ap.add_argument("--out", required=True, help="输出 JSON 路径")
    args = ap.parse_args()

    sdk_root = Path(args.sdk_root)
    if not sdk_root.is_dir():
        print(f"[sdk_import_index] SDK root 不存在: {sdk_root}", file=sys.stderr)
        sys.exit(2)

    index = build_index(sdk_root)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    n_files = index["files_scanned"]
    n_ents = len(index["entities"])
    print(f"[sdk_import_index] 扫描 {n_files} 个 d.ts，索引 {n_ents} 个实体 -> {out}")


if __name__ == "__main__":
    main()
