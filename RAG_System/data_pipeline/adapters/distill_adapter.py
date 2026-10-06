"""LLM conversion adapter (§3): a language-agnostic component-library converter.

Converts the source of any component library (ArkTS / .d.ts / HTML, later Vue and JSX) into
standard doc-spec MD that enters the existing knowledge graph. The LLM is the only conversion
and semantic engine; rules take no part in fact extraction.

Orchestration (per-component, AGENT_DISTILL_MODE=component by default): discovery, component
index, reference-closure slicing, concurrent per-component conversion, validation, retry,
cache, render. AGENT_DISTILL_MODE=file uses the older per-file path (comparison / fallback).

Consumption model (§1):
- ArkTS libraries: the current generation copy-import is kept, and import_base carries the real
  module path.
- Non-ArkTS libraries (HTML/Vue/JSX): reference-only, import_base left empty (no import is
  generated that points at a nonexistent .ets file); the generation LLM reads the API
  documentation and reimplements the component in ArkTS.

Failure handling (§12): an unavailable LLM endpoint aborts the whole registration; a JSON parse
failure is retried per PARSE_RETRY; an unanchored component name is dropped; an attribute
anchored below 30% is dropped and at or above 30% the whole component is retried once; a
still-failing retry skips the component with a warning. There is no rule-based fallback.

Usage (the single conversion path in register_lib for arkts/dts/html):
    python data_pipeline/register_lib.py --source <lib> --name <name> [--type arkts|dts|html]
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Put the project root on the path (reuses Agent/claude_cli/client)
_ROOT = Path(__file__).resolve().parent.parent.parent.parent  # <proj>/RAG_System/data_pipeline/adapters, four levels up
_RAG = _ROOT / "RAG_System"
for _p in (str(_ROOT), str(_RAG), str(_RAG / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from Agent.claude_cli.client import ClaudeCLI, build_distill_generator  # noqa: E402
from data_pipeline.adapters import arkts_utils, docs_template as tmpl  # noqa: E402

from .distill import index as distill_index  # noqa: E402
from .distill import languages, prompts, schema, slicer, validator  # noqa: E402

log = logging.getLogger(__name__)


def _rewrite_example_members(example: str, plan: dict[str, str] | None = None) -> str:
    """Rename the reserved-name member keys in an example to their deterministic new names.

    A converted example looks like `Comp({ ..., onClick: () => {}, width: 10 })`. The member
    names were already renamed in _render_one according to plan (the deconflicted mapping), and
    this rewrites the matching keys in the example (`name:` or `name :`) so the example stays
    consistent with the documented attributes and events. Without a plan it falls back to a
    per-name rename_member mapping.
    """
    from RAG_System.src.utils.reserved_names import RESERVED_MEMBERS, rename_member

    out = example
    for old in RESERVED_MEMBERS:
        if old not in out:
            continue
        new = plan.get(old) if plan else rename_member(old)
        # Rewrite only keys inside the object literal (key followed by a colon), not method calls like .onClick(
        out = re.sub(rf"\b{re.escape(old)}\s*:", f"{new}:", out)
    return out


def _cfg_int(key: str, default: int) -> int:
    raw = os.environ.get(key, "").strip()
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
        log.warning("非法 %s=%r，回退默认 %d", key, raw, default)
    return default


def _cfg_float(key: str, default: float) -> float:
    raw = os.environ.get(key, "").strip()
    if raw:
        try:
            return float(raw)
        except ValueError:
            log.warning("非法 %s=%r，回退默认 %r", key, raw, default)
    return default


@dataclass
class FileInfo:
    path: Path
    lang: str
    names: list = field(default_factory=list)


# ── Component discovery (mechanical, no LLM) ────

def _discover_in_file(path: Path, profile: languages.LanguageProfile) -> list:
    """Discover component names in a single file by grepping declaration patterns."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    names: list[str] = []
    for pat in profile.discovery_patterns:
        for m in re.finditer(pat, text):
            nm = m.group(1).strip()
            if nm and nm not in names:
                names.append(nm)
    return names


def _discover_files(lib_root: Path, lang: str = "auto", include=None,
                    manifest: str = "", generator=None,
                    out_root: Path | None = None) -> list[FileInfo]:
    """Scan a library root and return [(path, lang, [comp_names])]. Same-named components are
    deduped globally.

    Dedupe priority: a source/ path, then the primary version (no _vN suffix), then the file
    name matching the component name, then a shorter path.

    lang="generic" (any language): goes through distill.discovery (manifest, then index/export,
    then an LLM fallback, all mechanically anchored) and does not fall back to ArkTS regex
    discovery.
    """
    include = set(include or [])
    if lang == "generic":
        from .distill import discovery
        pairs = discovery.discover_generic(lib_root, include, manifest, generator, out_root)
        out: list[FileInfo] = []
        for p, names in pairs:
            if not names:
                continue
            # Dispatch the language by file extension: .tsx/.ts uses the dedicated REACT
            # profile (better extraction hints and anchoring); others (.js/.vue and so on) keep
            # weak generic anchoring.
            lang_i = languages.detect_lang_for_file(p)
            if lang_i == languages.MD:
                lang_i = "generic"
            out.append(FileInfo(path=p, lang=lang_i, names=sorted(names)))
        out.sort(key=lambda fi: str(fi.path))
        return out

    candidates: list[FileInfo] = []
    for p in sorted(lib_root.rglob("*")):
        if not p.is_file():
            continue
        lang_i = languages.detect_lang_for_file(p) if lang in ("auto", "") else lang
        if lang_i == languages.MD:
            continue
        prof = languages.get_profile(lang_i)
        if languages.file_ext(p) not in prof.extensions:
            continue
        names = _discover_in_file(p, prof)
        if names or p.stem in include:
            candidates.append(FileInfo(path=p, lang=lang_i, names=names or [p.stem]))

    if not candidates:
        return []

    def _rank(fi: FileInfo) -> tuple:
        p = fi.path
        is_primary = not re.search(r"_v\d+\.ets$", p.name)
        return (
            0 if "source" in p.parts else 1,
            0 if is_primary else 1,
            0 if p.stem in fi.names else 1,
            len(p.parts),
            str(p),
        )

    candidates.sort(key=_rank)
    chosen_names: set[str] = set()
    file_to_comps: dict[Path, list[str]] = {}
    for fi in candidates:
        for n in fi.names:
            if n in chosen_names:
                continue
            chosen_names.add(n)
            file_to_comps.setdefault(fi.path, []).append(n)

    out = []
    for p, ns in file_to_comps.items():
        lang_i = next(fi.lang for fi in candidates if fi.path == p)
        out.append(FileInfo(path=p, lang=lang_i, names=sorted(ns)))
    out.sort(key=lambda fi: str(fi.path))
    return out


# ── .distill-cache (resumable runs, §7) ─────────────────────

def _cache_key(text: str, generator: ClaudeCLI, name: str | None = None) -> str:
    """Cache key. name=None uses the file level (hashes the whole file source); a given name uses the component level (hashes the closure slice)."""
    h = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
    base = f"{h}|{generator.model}|{prompts.PROMPT_VERSION}"
    return f"{name}|{base}" if name else base


def _cache_path(out_root: Path, stem: str, name: str | None = None) -> Path:
    if name:
        return out_root / ".distill-cache" / f"{stem}__{name}.json"
    return out_root / ".distill-cache" / f"{stem}.json"


def _load_cache(out_root: Path, stem: str, text: str, generator: ClaudeCLI,
                name: str | None = None):
    """Return the cached components list on a key match, otherwise None."""
    p = _cache_path(out_root, stem, name)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("key") != _cache_key(text, generator, name):
        return None
    comps = data.get("components")
    if not isinstance(comps, list):
        return None
    try:
        return schema.parse_component_doc_json(json.dumps({"components": comps}, ensure_ascii=False))
    except ValueError:
        return None


def _save_cache(out_root: Path, stem: str, text: str, generator: ClaudeCLI,
                raw_output: str, components: list, audit: dict, degraded: bool,
                name: str | None = None) -> None:
    p = _cache_path(out_root, stem, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "key": _cache_key(text, generator, name),
        "model": generator.model,
        "prompt_version": prompts.PROMPT_VERSION,
        "raw_output": raw_output,
        "components": [c.to_dict() for c in components],
        "audit": audit,
        "degraded": degraded,
    }
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


# ── Conversion, validation, retry ────────────────────────────

def _build_audit(comp: schema.ComponentDoc, res) -> dict:
    """Build the validation audit for one component (same shape as the per-file path)."""
    return {
        "component_anchored": res.component_anchored,
        "dropped_attributes": res.dropped_attributes,
        "dropped_events": res.dropped_events,
        "dropped_enums": res.dropped_enums,
        "dropped_interfaces": res.dropped_interfaces,
        "inferred": res.inferred,
        "example_dropped": res.example_dropped,
        "attr_drop_ratio": round(res.attr_drop_ratio, 3),
    }


def _retry_failures(res) -> list:
    """Build the failure list from a validation result (injected into the retry prompt)."""
    failures = [f"属性 {a} 在源码中不存在" for a in res.dropped_attributes]
    if res.dropped_enums:
        failures += [f"枚举 {e} 在源码中无声明" for e in res.dropped_enums]
    if res.dropped_interfaces:
        failures += [f"接口 {i} 在源码中无声明" for i in res.dropped_interfaces]
    return failures


async def _retry_component(comp: schema.ComponentDoc, fi: FileInfo, name: str, index,
                           source: str, file_l1: list, generator: ClaudeCLI,
                           lib_name: str, import_base: str, budget: int,
                           failures: list) -> schema.ComponentDoc | None:
    """Retry one component once, injecting the failure list into the prompt. Returns None if it
    still fails (§5/§12).

    index=None uses the per-file path (whole-file slicing); otherwise the per-component closure
    slice is used.
    """
    prof = languages.get_profile(fi.lang)
    if index is not None:
        closure, _ = slicer.build_closure_slice(name, source, index, file_l1, budget)
    else:
        closure, _ = slicer.slice_file(source, fi.lang, budget)
    feedback = "\n".join(f"- {it}" for it in failures)
    prompt = prompts.build_user_prompt(
        fi.lang, lib_name, import_base, [name], closure, prof.extract_hint,
    )
    prompt += (
        f"\n\n以下来自你上一版输出的事实无法在源码中匹配到，请重新核对源码后修正 JSON：\n"
        f"{feedback}\n"
        f"（若确认确有，请复核名字拼写；不存在的不要输出。）"
    )
    try:
        raw = await generator.generate(prompts.SYSTEM_PROMPT, prompt,
                                       node_name=f"distill-retry:{fi.path.stem}:{name}")
        comps = schema.parse_component_doc_json(raw)
    except Exception as e:
        log.warning("[distill-retry] %s: 重试调用/解析失败（%s）", name, e)
        return None
    comps = [c for c in comps if c.name == name]
    if not comps:
        return None
    new_comp = comps[0]
    res = validator.validate_component(new_comp, source, prof,
                                       _cfg_float("AGENT_DISTILL_DROP_THRESHOLD", 0.3))
    if not res.ok or res.retry_needed:
        log.warning("[distill-retry] %s: 重试后仍校验失败，跳过", name)
        return None
    return new_comp


def _split_components_text(raw: str) -> list[str]:
    """Split the LLM's JSON output into per-component JSON fragments (binary-split retry, per-file path only)."""
    try:
        data = json.loads(schema._strip_fence(raw))
    except Exception:
        return []
    comps = data.get("components") if isinstance(data, dict) else data
    if not isinstance(comps, list):
        return []
    return [json.dumps({"components": [c]}, ensure_ascii=False) for c in comps if isinstance(c, dict)]


# ── per-file path (AGENT_DISTILL_MODE=file) ─────────────────

def _react_corpus(path: Path, source: str) -> str:
    """React component-directory corpus: this file plus other .tsx/.ts sources in the same
    directory.

    Libraries such as antd keep prop interfaces in separate files (modal/interface.ts,
    table/interface.ts), and slicing a single file would hide the interface fields from the
    LLM, leaving the validator unable to anchor the interface declaration. A component
    directory is the semantic unit of a React library, so merging the sibling sources covers it
    (no recursion into subdirectories, since internal implementations such as hooks and
    components stay out of the corpus).
    """
    parts = [source]
    try:
        siblings = sorted(path.parent.iterdir())
    except OSError:
        siblings = []
    for p in siblings:
        if p == path or not p.is_file():
            continue
        if languages.detect_lang_for_file(p) != languages.REACT:
            continue
        try:
            parts.append(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return "\n\n".join(parts) if len(parts) > 1 else source


async def _distill_file(fi: FileInfo, generator: ClaudeCLI, out_root: Path,
                        lib_name: str, import_base: str, budget: int,
                        parse_retry: int, validate_retry: int) -> list[schema.ComponentDoc]:
    """Convert one file into a list of validated ComponentDocs (a cache hit returns immediately)."""
    stem = fi.path.stem
    try:
        source = fi.path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log.error("[distill] %s: 读取失败（%s），跳过", fi.path.name, e)
        return []
    if fi.lang == languages.REACT:
        source = _react_corpus(fi.path, source)

    cached = _load_cache(out_root, stem, source, generator)
    if cached is not None:
        log.info("[distill] %s: 命中 .distill-cache，跳过 LLM", fi.path.name)
        return cached

    prof = languages.get_profile(fi.lang)
    slice_text, degraded = slicer.slice_file(source, fi.lang, budget)
    if degraded:
        log.warning("[distill] %s: 切片退化（标记 degraded）", fi.path.name)

    prompt = prompts.build_user_prompt(
        fi.lang, lib_name, import_base, fi.names, slice_text, prof.extract_hint,
    )

    raw_output = ""
    components: list[schema.ComponentDoc] = []
    for attempt in range(parse_retry + 1):
        try:
            raw_output = await generator.generate(
                prompts.SYSTEM_PROMPT, prompt, node_name=f"distill:{stem}")
            components = schema.parse_component_doc_json(raw_output)
            break
        except Exception as e:
            log.warning("[distill] %s: JSON 解析失败（第 %d/%d 次）: %s",
                        fi.path.name, attempt + 1, parse_retry + 1, e)
            if attempt < parse_retry:
                pieces = _split_components_text(raw_output or "")
                if pieces:
                    comps = []
                    for pc in pieces:
                        try:
                            comps.extend(schema.parse_component_doc_json(pc))
                        except Exception:
                            pass
                    if comps:
                        components = comps
                        log.info("[distill] %s: 二分拆分解析成功 %d 个组件", fi.path.name, len(comps))
                        break
                prompt += "\n\n注意：上次输出不是合法 JSON，请只输出一个 JSON 对象（包在 ```json 围栏里）。"
    else:
        log.error("[distill] %s: JSON 解析重试耗尽，跳过整个文件", fi.path.name)
        _save_cache(out_root, stem, source, generator, raw_output, [], {}, degraded)
        return []

    validated: list[schema.ComponentDoc] = []
    audit: dict = {}
    for comp in components:
        res = validator.validate_component(
            comp, source, prof,
            _cfg_float("AGENT_DISTILL_DROP_THRESHOLD", 0.3),
        )
        audit[comp.name] = _build_audit(comp, res)
        if not res.component_anchored:
            continue
        if res.retry_needed and validate_retry > 0:
            new_comp = await _retry_component(comp, fi, comp.name, None, source, [],
                                              generator, lib_name, import_base,
                                              budget, _retry_failures(res))
            if new_comp is None:
                log.warning("[distill] %s: 重试后仍失败，跳过该组件", comp.name)
                continue
            audit[comp.name]["retried"] = True
            comp = new_comp
        validated.append(comp)

    _save_cache(out_root, stem, source, generator, raw_output, validated, audit, degraded)
    log.info("[distill] %s: 蒸馏 %d → 校验通过 %d 个组件",
             fi.path.name, len(components), len(validated))
    return validated


# ── per-component path (AGENT_DISTILL_MODE=component) ─────────

async def _distill_component(fi: FileInfo, name: str, index, source: str, file_l1: list,
                             generator: ClaudeCLI, out_root: Path, lib_name: str,
                             import_base: str, budget: int, parse_retry: int,
                             validate_retry: int) -> schema.ComponentDoc | None:
    """Convert one component into a validated ComponentDoc (single component, isolated granularity). Returns None on failure."""
    stem = fi.path.stem
    prof = languages.get_profile(fi.lang)

    # The cache key is the closure slice: the closure embeds the signatures/Options of
    # referenced components (possibly from other files), so a change in a referenced file
    # changes the closure and invalidates the key, avoiding a stale hit when the target file is
    # unchanged but its reference closure is not.
    closure, degraded = slicer.build_closure_slice(name, source, index, file_l1, budget)
    if degraded:
        log.warning("[distill] %s/%s: 切片退化（签名行定位失败），整文件截断兜底", stem, name)

    cached = _load_cache(out_root, stem, closure, generator, name=name)
    if cached is not None:
        log.info("[distill] %s/%s: 命中 .distill-cache，跳过 LLM", stem, name)
        return cached[0] if cached else None

    prompt = prompts.build_user_prompt(
        fi.lang, lib_name, import_base, [name], closure, prof.extract_hint,
    )

    raw_output = ""
    components: list[schema.ComponentDoc] = []
    for attempt in range(parse_retry + 1):
        try:
            raw = await generator.generate(prompts.SYSTEM_PROMPT, prompt,
                                           node_name=f"distill:{stem}:{name}")
            comps = schema.parse_component_doc_json(raw)
            comps = [c for c in comps if c.name == name]     # filter to the target name (drops child components outside the manifest)
            if len(comps) == 1:
                raw_output = raw
                components = comps
                break
            log.warning("[distill] %s/%s: 输出未含目标组件（第 %d 次），重试",
                        stem, name, attempt + 1)
        except Exception as e:
            log.warning("[distill] %s/%s: JSON 解析失败（第 %d/%d 次）: %s",
                        stem, name, attempt + 1, parse_retry + 1, e)
    else:
        _save_cache(out_root, stem, closure, generator, raw_output, [], {}, degraded, name=name)
        return None

    comp = components[0]
    res = validator.validate_component(
        comp, source, prof,
        _cfg_float("AGENT_DISTILL_DROP_THRESHOLD", 0.3),
    )
    audit = {comp.name: _build_audit(comp, res)}
    if not res.component_anchored:
        log.error("[distill] %s/%s: 组件名锚不到源码声明，丢弃", stem, name)
        _save_cache(out_root, stem, closure, generator, raw_output, [], audit, degraded, name=name)
        return None
    if res.retry_needed and validate_retry > 0:
        new_comp = await _retry_component(comp, fi, name, index, source, file_l1,
                                          generator, lib_name, import_base,
                                          budget, _retry_failures(res))
        if new_comp is None:
            log.warning("[distill] %s/%s: 重试后仍失败，跳过该组件", stem, name)
            _save_cache(out_root, stem, closure, generator, raw_output, [], audit, degraded, name=name)
            return None
        audit[name]["retried"] = True
        comp = new_comp

    _save_cache(out_root, stem, closure, generator, raw_output, [comp], audit, degraded, name=name)
    log.info("[distill] %s/%s: 蒸馏通过（attrs=%d, events=%d, ifaces=%d, enums=%d）",
             stem, name, len(comp.attributes), len(comp.events),
             len(comp.interfaces), len(comp.enums))
    return comp


async def _run_async_file(files, generator, out_root, lib_name, import_base, budget,
                          parse_retry, validate_retry, max_conc) -> list:
    """Per-file concurrency (AGENT_DISTILL_MODE=file)."""
    sem = asyncio.Semaphore(max_conc)

    async def one(fi):
        async with sem:
            return await _distill_file(fi, generator, out_root, lib_name, import_base,
                                       budget, parse_retry, validate_retry)

    return await asyncio.gather(*[one(fi) for fi in files])


async def _run_async_components(files, index, generator, out_root, lib_name, import_base,
                                budget, parse_retry, validate_retry, max_conc) -> list:
    """Per-component concurrency. Returns a flat list[(stem, ComponentDoc)]."""
    # Source and the L1 type blocks both come from the index (built by reading each file once, so no repeated read_text here)
    file_source: dict = {fi.path: index.source_of(fi.path) for fi in files}
    file_l1: dict = {fi.path: index.local_types(fi.path) for fi in files}
    sem = asyncio.Semaphore(max_conc)

    tasks = [(fi, name) for fi in files for name in fi.names]

    async def one(fi, name):
        async with sem:
            comp = await _distill_component(fi, name, index, file_source[fi.path],
                                            file_l1[fi.path], generator, out_root,
                                            lib_name, import_base, budget,
                                            parse_retry, validate_retry)
            return (fi.path.stem, comp) if comp else None

    flat = await asyncio.gather(*[one(fi, name) for fi, name in tasks])
    return [t for t in flat if t]


# ── Rendering ──────────────────────────────────────────────────

def _render_one(out_root: Path, comp: schema.ComponentDoc, file_stem: str,
                import_base: str, role: str = "") -> str:
    """Render the doc-spec MD for one component. Returns the component name.

    role: wrapper means a forwarding shell (the doc header carries <!--Role: wrapper-->); an
    empty value means a real component.
    """
    # Reserved-name members (onClick/width/enabled and similar) clash with the ArkUI base class
    # and always fail compilation with 10505001. Conversion renames them to deterministic names
    # matching the copied source, keeping the knowledge-graph document, the copied source, and
    # the fixer fallback under one naming (see RAG_System.src.utils.reserved_names). A react
    # library is reference-only (no copy-import), so its real React API names are kept (onClick
    # stays onClick; renaming it to onPress would misrepresent it) and the rename is skipped.
    from RAG_System.src.utils.reserved_names import deconflict_rename

    if comp.kind != "react":
        plan = deconflict_rename(
            [a.name for a in comp.attributes] + [e.name for e in comp.events]
        )
        for a in comp.attributes:
            if a.name in plan:
                a.name = plan[a.name]
        for e in comp.events:
            if e.name in plan:
                e.name = plan[e.name]
        if comp.example:
            comp.example = _rewrite_example_members(comp.example, plan)

    module = f"import {{ {comp.name} }} from '{import_base}.{file_stem}'" if import_base else ""
    kind_display = arkts_utils._kind_display(comp.kind)
    description = comp.description or f"{comp.name} 自定义组件。"
    if kind_display not in description:
        description = f"{description}（{kind_display} 组件）"
    md = tmpl.component_md(
        name=comp.name,
        description=description,
        module=module,
        kind=comp.kind,
        attributes=[(a.name, a.type, a.required, a.default or "-", a.description)
                    for a in comp.attributes],
        events=[(e.name, e.signature or e.description) for e in comp.events],
        interfaces=comp.interfaces,
        enums=comp.enums,
        examples=[comp.example] if comp.example else [],
        role=role,
    )
    tmpl.write_component_doc(out_root, comp.name, md)
    log.info("[distill] 渲染 %s.md（attrs=%d, events=%d, ifaces=%d, enums=%d）",
             comp.name, len(comp.attributes), len(comp.events),
             len(comp.interfaces), len(comp.enums))
    return comp.name


# ── Entry point ─────────────────────────────────────────────────

def run(lib_root: Path, out_root: Path, import_base: str = "",
        include: list | None = None, lang: str = "auto",
        manifest: str = "",
        generator: ClaudeCLI | None = None) -> list[str]:
    """Run conversion: discovery, index, slicing, concurrent LLM calls, validation, and render
    the doc-spec MD.

    Returns the list of component names converted successfully. The orchestration finishes with
    an internal asyncio.run, so a synchronous register_lib script can call it directly.

    lang="generic" (any language): discovery goes manifest, then index/export, then an LLM
    fallback; per-file mode is forced (the component index uses ArkTS-specific regexes); wrapper
    detection is skipped.
    """
    lib_root = Path(lib_root)
    out_root = Path(out_root)
    include = set(include or [])
    generator = generator or build_distill_generator()

    files = _discover_files(lib_root, lang, include, manifest=manifest,
                            generator=generator, out_root=out_root)
    if not files:
        raise SystemExit(f"未在 {lib_root} 发现可蒸馏的组件源文件（lang={lang}）")

    lib_name = out_root.name or lib_root.name
    budget = _cfg_int("AGENT_DISTILL_TOKEN_BUDGET", 12000)
    parse_retry = _cfg_int("AGENT_DISTILL_PARSE_RETRY", 1)
    validate_retry = _cfg_int("AGENT_DISTILL_VALIDATE_RETRY", 1)
    max_conc = _cfg_int("AGENT_DISTILL_MAX_CONCURRENT", 5)
    mode = os.environ.get("AGENT_DISTILL_MODE", "component").strip().lower()
    # generic (any language): component mode relies on the ArkTS-specific index and closure slicing, so per-file is forced.
    if lang == "generic" and mode != "file":
        log.info("[distill] generic 库强制 per-file 模式（原 mode=%s）", mode)
        mode = "file"

    total_names = sum(len(fi.names) for fi in files)
    log.info("[distill] 发现 %d 个源文件 / %d 个组件，lang=%s，mode=%s，并发=%d，token_budget=%d",
             len(files), total_names, lang, mode, max_conc, budget)

    names: list[str] = []
    # Wrapper detection always goes through ComponentIndex (local structural criteria only, zero
    # LLM cost). generic builds no index (ArkTS-specific regexes are meaningless for other
    # languages), so wrapper detection never runs.
    index = None if lang == "generic" else distill_index.build_component_index(files)

    def _role_of(comp: schema.ComponentDoc) -> str:
        if index is None:
            return ""
        rec = index.resolve(comp.name)
        return "wrapper" if (rec is not None and rec.is_wrapper) else ""

    if mode == "file":
        results = asyncio.run(_run_async_file(files, generator, out_root, lib_name,
                                              import_base, budget, parse_retry,
                                              validate_retry, max_conc))
        for fi, comps in zip(files, results):
            if not comps:
                continue
            for comp in comps:
                names.append(_render_one(out_root, comp, fi.path.stem, import_base,
                                         role=_role_of(comp)))
    else:
        flat = asyncio.run(_run_async_components(files, index, generator, out_root,
                                                 lib_name, import_base, budget,
                                                 parse_retry, validate_retry, max_conc))
        for stem, comp in flat:
            names.append(_render_one(out_root, comp, stem, import_base,
                                     role=_role_of(comp)))

    tmpl.write_readme(out_root, names, lang=lang)
    return names
