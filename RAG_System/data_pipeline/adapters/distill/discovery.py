"""Generic component-library discovery layer (any text language).

Three discovery paths in priority order, stopping at the first hit and never mixing them:
1. manifest (--manifest): JSON ({"components": [...]} / ["..."] / {name: relative path}) or
   a plain per-line name list.
2. index/export entry: scan barrel-named files (index.* / export.* / main.* / barrel.*) for
   re-exports (`export { A as B } from './x'`) and resolve `from './x'` to the real
   declaration file, so the barrel itself is not distilled as a component source.
3. LLM discovery fallback: have the LLM list component names file by file.

The component names produced by all three paths pass through the same mechanical anchoring: a
name is accepted as (file -> name) only if it occurs as an independent token in a candidate
source file (preferably the one a hint points to, otherwise any); names that do not anchor are
dropped with a warning. The LLM supplies only the name, never the fact of existence, and the
anchoring gate gives LLM discovery the same hallucination protection as the validator.

The result is [(Path, [names])], which distill_adapter wraps into FileInfo for per-file
distillation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from pathlib import Path

from . import languages, prompts

log = logging.getLogger(__name__)

_BARREL_NAME_RE = re.compile(r"^(index|export|main|barrel)\.[A-Za-z0-9_]+$", re.IGNORECASE)


def _is_token(source: str, name: str) -> bool:
    """Whether the name occurs in the source as an independent word-boundary token (weak
    generic anchoring)."""
    return re.search(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])", source) is not None


def _collect_candidate_files(lib_root: Path) -> list[tuple[Path, str]]:
    """Collect generic candidate source files as [(path, text)], with denylist filtering and
    binary removal."""
    out: list[tuple[Path, str]] = []
    for p in sorted(lib_root.rglob("*")):
        if not p.is_file():
            continue
        if not languages.is_generic_source_file(p):
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        out.append((p, data.decode("utf-8", errors="replace")))
    return out


def _stem_index(candidates: list[tuple[Path, str]]) -> dict[Path, Path]:
    """Absolute extensionless path -> real file path (used to resolve from './Xxx')."""
    idx: dict[Path, Path] = {}
    for p, _ in candidates:
        idx[p.with_suffix("").resolve()] = p
    return idx


# ── manifest ───────────────────────────────────────────────────────

def _load_manifest(manifest: str, stem_idx: dict) -> list[tuple[str, Path | None]]:
    """Parse --manifest into [(name, hint_path | None)].

    Accepts JSON ({"components": [...]} / ["..."] / {name: relative path}) or a plain
    per-line name list. Relative paths are resolved against the manifest file's directory and
    matched against real files first.
    """
    if not manifest:
        return []
    mp = Path(manifest)
    if not mp.is_file():
        log.warning("[discover] manifest 不存在，跳过: %s", mp)
        return []
    try:
        text = mp.read_text(encoding="utf-8", errors="replace")
    except OSError:
        log.warning("[discover] manifest 读取失败: %s", mp)
        return []

    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None

    out: list[tuple[str, Path | None]] = []
    if isinstance(data, dict) and isinstance(data.get("components"), list):
        for x in data["components"]:
            s = str(x).strip()
            if s:
                out.append((s, None))
    elif isinstance(data, list):
        for x in data:
            s = str(x).strip()
            if s:
                out.append((s, None))
    elif isinstance(data, dict):
        # {name: relative path}
        for k, v in data.items():
            if not isinstance(v, str) or not v.strip():
                continue
            hint_raw = (mp.parent / v.strip()).resolve()
            hint = stem_idx.get(hint_raw) or stem_idx.get(hint_raw.with_suffix(""))
            out.append((str(k).strip(), hint))
    else:
        for line in text.splitlines():
            s = line.strip().strip("-,;").strip()
            if s and not s.startswith("#") and not s.startswith("//"):
                out.append((s, None))
    return out


# ── index/export entry (deterministic, no LLM) ─────────────

# Top-level declaration patterns: name -> file holding the declaration (common export forms
# in React/TS/JS). A React library component name also appears in many imports
# (`import Button from './button'`), so a token scan would anchor to the referencing file
# instead of the declaring file and the validator anchoring would fail. To avoid that, a
# declaration index is built first so anchoring prefers the declaring file, with the token
# scan only as a fallback.
_DECL_PATTERNS = (
    r"export\s+default\s+(?:function\s+)?([A-Z][A-Za-z0-9_]*)\b",
    r"export\s+(?:const|function|class)\s+([A-Z][A-Za-z0-9_]*)\b",
    r"(?:^|\n)export\s+\{\s*([A-Z][A-Za-z0-9_]*)\s*(?:,|\s*\})(?!\s*from)",
)


def _declarations(cand_text: dict[Path, str]) -> dict[str, Path]:
    """Name -> file holding the top-level declaration (first declarer wins in candidate
    order)."""
    idx: dict[str, Path] = {}
    for p, text in cand_text.items():
        for pat in _DECL_PATTERNS:
            for m in re.finditer(pat, text):
                idx.setdefault(m.group(1), p)
    return idx


def _barrel_names(candidates: list[tuple[Path, str]]) -> list[tuple[str, Path | None]]:
    """Take component names and their target files from the re-exports of barrel files
    (index/export/main/barrel.*).

    For `export { A as B } from './x'` the component name is the local name before "as", and
    the from target is resolved to the declaration file so that file is distilled instead of
    the barrel itself.
    """
    stem_idx = _stem_index(candidates)
    out: list[tuple[str, Path | None]] = []
    seen: set[str] = set()
    for p, text in candidates:
        if not _BARREL_NAME_RE.match(p.name):
            continue
        for m in re.finditer(r"export\s*\{\s*([^}]+?)\s*\}\s*from\s*['\"]([^'\"]+)['\"]", text):
            spec = m.group(2)
            hint = None
            if spec.startswith("."):
                hint = stem_idx.get((p.parent / spec).resolve())
            for part in m.group(1).split(","):
                part = part.strip()
                if not part:
                    continue
                nm = part.split(" as ")[0].strip()
                if nm and nm not in seen:
                    seen.add(nm)
                    out.append((nm, hint))
    return out


# ── LLM discovery fallback ─────────────────────────────────────

def _parse_discovery_output(raw: str) -> list[str]:
    """Parse the component-name list from LLM discovery: JSON components/names or per-line
    identifiers."""
    text = raw.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    names: list[str] = []
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            arr = data.get("components") or data.get("names") or []
        else:
            arr = data
        if isinstance(arr, list):
            for x in arr:
                if isinstance(x, str) and x:
                    names.append(x)
                elif isinstance(x, dict) and x.get("name"):
                    names.append(str(x["name"]))
    except json.JSONDecodeError:
        pass
    if not names:
        for line in text.splitlines():
            s = line.strip().strip("-,;").strip()
            if s and not s.startswith("#") and re.fullmatch(r"[A-Za-z_$][\w$.~-]*", s):
                names.append(s)
    return names


def _discover_cache_path(out_root: Path, stem: str) -> Path:
    return out_root / ".distill-cache" / f".discover__{stem}.json"


async def _llm_discover_one(p: Path, text: str, generator, out_root: Path | None) -> list[str]:
    stem = p.stem
    key = (
        f"{hashlib.sha1(text.encode('utf-8', errors='ignore')).hexdigest()}"
        f"|{generator.model}|{prompts.DISCOVERY_PROMPT_VERSION}"
    )
    if out_root is not None:
        cp = _discover_cache_path(out_root, stem)
        if cp.is_file():
            try:
                cached = json.loads(cp.read_text(encoding="utf-8"))
                if cached.get("key") == key and isinstance(cached.get("names"), list):
                    return [str(x) for x in cached["names"]]
            except (OSError, json.JSONDecodeError):
                pass

    prompt = prompts.build_discovery_user_prompt(stem, text)
    raw = await generator.generate(
        prompts.DISCOVERY_SYSTEM_PROMPT, prompt, node_name=f"discover:{stem}"
    )
    names = _parse_discovery_output(raw)

    if out_root is not None:
        cp = _discover_cache_path(out_root, stem)
        cp.parent.mkdir(parents=True, exist_ok=True)
        tmp = cp.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"key": key, "names": names}, ensure_ascii=False), encoding="utf-8"
        )
        tmp.replace(cp)
    return names


async def _llm_discover_all(candidates, generator, out_root, max_conc: int):
    sem = asyncio.Semaphore(max_conc)

    async def one(p, text):
        async with sem:
            try:
                names = await _llm_discover_one(p, text, generator, out_root)
            except Exception as e:  # noqa: BLE001 (one file failing must not break discovery)
                log.warning("[discover] %s: LLM 发现失败（%s），跳过", p.name, e)
                return None
            return (p, names)

    results = await asyncio.gather(*[one(p, t) for p, t in candidates])
    return [r for r in results if r and r[1]]


# ── main entry ──────────────────────────────────────────────────

def _stem_match(cand_text: dict[Path, str], n: str) -> Path | None:
    """File stem == name, or the parent directory name in PascalCase == name (the React
    component-directory convention: list/ -> List, input-number/ -> InputNumber). On a
    directory match the index entry file (index.tsx/ts) is preferred over the alphabetically
    first file (an internal file such as list/context.ts)."""
    for p in cand_text:
        if p.stem == n:
            return p
    by_dir: dict[Path, list[Path]] = {}
    for p in cand_text:
        dirn = p.parent.name
        pascal = re.sub(r"(^|[-_])(\w)", lambda m: m.group(2).upper(), dirn)
        if pascal == n:
            by_dir.setdefault(p.parent, []).append(p)
    for _, ps in by_dir.items():
        for p in ps:
            if p.name in ("index.tsx", "index.ts", "index.jsx", "index.js"):
                return p
        return ps[0]
    return None


def _anchor(suggested: list[tuple[str, Path | None]], cand_text: dict[Path, str],
            include: set[str]) -> dict[Path, list[str]]:
    """Anchor each (name, hint) to a file: hint, then directory/stem match, then declaration
    index, then token scan."""
    out: dict[Path, list[str]] = {}
    entries: list[tuple[str, Path | None]] = list(suggested)
    for n in sorted(include):
        entries.append((n, None))

    decl = _declarations(cand_text)
    for n, hint in entries:
        n = n.strip()
        if not n:
            continue
        anchored: Path | None = None
        if hint is not None and hint in cand_text and _is_token(cand_text[hint], n):
            anchored = hint
        else:
            # Directory/stem match first, to keep a same-named export elsewhere from
            # stealing the anchor (e.g. Form.tsx exporting List, or input-number aliasing
            # its default export as TypedInputNumber)
            stem_p = _stem_match(cand_text, n)
            if stem_p is not None and _is_token(cand_text[stem_p], n):
                anchored = stem_p
            elif n in decl:
                # Prefer the declaring file over a file that merely imports the name
                anchored = decl[n]
            else:
                for p, text in cand_text.items():
                    if _is_token(text, n):
                        anchored = p
                        break
        if anchored is None:
            log.warning("[discover] 组件 %s 锚不到任何源文件，跳过", n)
            continue
        out.setdefault(anchored, [])
        if n not in out[anchored]:
            out[anchored].append(n)
    return out


def discover_generic(
    lib_root: Path,
    include: set[str] | None = None,
    manifest: str = "",
    generator=None,
    out_root: Path | None = None,
) -> list[tuple[Path, list[str]]]:
    """Generic discovery: manifest, then index/export, then LLM fallback, all under the same
    mechanical anchoring.

    Returns [(Path, [names])] (each file anchors at least one component name), or [] when
    there is nothing to distill.
    """
    candidates = _collect_candidate_files(lib_root)
    if not candidates:
        return []
    cand_text = {p: t for p, t in candidates}
    include = set(include or [])

    suggested: list[tuple[str, Path | None]] = []
    source = "llm"

    mnames = _load_manifest(manifest, _stem_index(candidates))
    if mnames:
        suggested, source = mnames, "manifest"
    else:
        bnames = _barrel_names(candidates)
        if bnames:
            suggested, source = bnames, "index"
        else:
            max_conc = max(1, int(os.environ.get("AGENT_DISTILL_MAX_CONCURRENT", "5") or 5))
            llm_pairs = asyncio.run(_llm_discover_all(candidates, generator, out_root, max_conc))
            out: dict[Path, list[str]] = {}
            for p, nlist in llm_pairs:
                text = cand_text[p]
                kept = [n for n in nlist if _is_token(text, n)]
                if kept:
                    out[p] = kept
            for n in sorted(include):
                for p, text in candidates:
                    if _is_token(text, n):
                        out.setdefault(p, [])
                        if n not in out[p]:
                            out[p].append(n)
                        break
            log.info("[discover] generic 发现（%s）：%d 个组件 / %d 个文件",
                     source, sum(len(v) for v in out.values()), len(out))
            return [(p, sorted(out[p])) for p in sorted(out, key=lambda x: str(x))]

    out = _anchor(suggested, cand_text, include)
    log.info("[discover] generic 发现（%s）：%d 个组件 / %d 个文件",
             source, sum(len(v) for v in out.values()), len(out))
    return [(p, sorted(out[p])) for p in sorted(out, key=lambda x: str(x))]