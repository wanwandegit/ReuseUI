"""Distill "nesting constraint" relations between official components and inject them into Neo4j.

Background:
  ArkUI's official docs contain a class of "component nesting constraints": a child component
  must be used as a child of a specific parent container (for example Path must be nested inside
  Shape, GridItem must be nested inside Grid, FlowItem must be nested inside WaterFlow). These
  constraints are written in two scattered places:
    1. The ``## 子组件`` (child components) section of a parent container's doc (a structured
       forward enumeration, e.g. the Shape doc lists Rect/Path/...)
    2. Phrases in a child component's doc description such as "only supported as a child of X"
       and "must be used together with X"

  The current official graph is "flat": Path has a commands property and Shape has none, but the
  graph does not express the relation "Path must be nested inside Shape". During generation the
  LLM receives the flat list and makes mistakes such as ``Shape().commands()`` (attaching a
  property or child to the wrong parent), which the compile-fix stage cannot repair either.

Approach (LLM plus graph-entity anchoring, reusing the distillation anti-hallucination philosophy):
  1. The LLM semantically extracts triples (child, parent, evidence), separating "component
     nesting" from "property pairing" noise;
  2. Anchoring check: both child and parent must be component entities that actually exist in the
     official graph (DocEntity, layer=Component); those that cannot be anchored are dropped
     (prefer misses over errors);
  3. MERGE ``(:DocEntity)-[:NESTED_IN]->(:DocEntity)`` edges, idempotent and re-runnable.

Structured-first, no LLM dependency:
  A parent container doc's ``## 子组件`` section is a deterministic forward enumeration, so rules
  are used first (zero cost, 100% precise); the LLM only fills in the reverse declarations in
  child component doc descriptions that the rules miss, and filters out "non-components" picked
  up by the rules (for example the Shape ``## 子组件`` section mixing in general containers like
  Column/Row/Text/Image).

Usage (run under RAG_System/, loading .env first):
  python -c "from dotenv import load_dotenv; load_dotenv(r'<proj>/.env', override=True); \
             import data_pipeline.nesting_constraints as nc; nc.main()"
  Parameters (environment variables):
    NESTING_DOCS_ROOT  official component doc root (default data_pipeline/docs/.../apis-arkui/arkui-ts)
    NESTING_DRY_RUN    1=extract and validate only, no write (default)
    NESTING_USE_LLM    1=enable LLM supplemental extraction (default 0, run the rule layer first)
    NESTING_SAMPLE     int=process only the first N components (small-sample validation)
    NESTING_OUT_JSON   output triple JSON path (default graph_data/arkui/nesting_constraints.json)
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

# Add the project root to path (reuse Agent/claude_cli/client and graph_build/markdown_parser)
_ROOT = Path(__file__).resolve().parent.parent.parent  # <proj>
_RAG = _ROOT / "RAG_System"
for _p in (str(_ROOT), str(_RAG), str(_RAG / "src"), str(_RAG / "data_pipeline")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from graph_build.markdown_parser import MarkdownParser  # noqa: E402

log = logging.getLogger(__name__)

# Official component doc root (relative to the RAG_System root)
_DOCS_ROOT_DEFAULT = (
    "data_pipeline/docs/zh-cn/application-dev/reference/apis-arkui/arkui-ts"
)

# "General content components" to exclude from the ``## 子组件`` section: these components can be
# placed in almost any container and are not dedicated children that "can only be nested in one
# parent container" (for example the Shape child list mixes in general layout components like
# Column/Row/Text/Image). Excluding them avoids weak-constraint noise.
# Note:
#   1. Path/Circle/Rect/Ellipse/Line/Polygon/Polyline are "drawing-only child components" that
#      can only go inside Shape; they are strong constraints and must never be excluded.
#   2. Container components (List/Grid/Tabs/WaterFlow/Stepper/Menu/Navigation and so on) must not
#      enter this list: as a parent they are legitimate strong constraints (FlowItem->WaterFlow,
#      GridItem->Grid and so on). This list only filters "general content used as a child", not
#      "containers used as a parent".
_GENERIC_CONTENT = {
    "Column", "Row", "Stack", "Text", "Image", "Button", "Flex",
    "Divider", "Blank", "RelativeContainer", "SideBarContainer", "Panel",
    "ForEach", "if", "else", "LazyForEach", "Repeat",
}

# Weak constraints removed after manual review: these pairs listed in a ``## 子组件`` section are
# not strong nesting constraints.
# - NavRouter->Navigation: NavRouter can be used independently of Navigation, so it is not a
#   "must be nested" case.
_IGNORED_TRIPLES = {
    ("NavRouter", "Navigation"),
}

# Normalized aliases for the ``## 子组件`` section title
_CHILD_SECTION_KEYS = {"子组件", "子组件说明", "支持的子组件"}

# Reverse-declaration phrases for "nesting constraints" in child component doc descriptions
# (the rule layer supplies them, the LLM reviews)
_NESTING_PATTERNS = [
    # only supported as a child of the X component
    re.compile(r"仅支持作为\s*\[?([A-Za-z][A-Za-z0-9]*)\]?[^\n，。]{0,8}子组件"),
    # must be used together with X / must be used together with X
    re.compile(r"必须配合\s*\[?([A-Za-z][A-Za-z0-9]*)\]?"),
    # must be used as a child of X
    re.compile(r"必须作为\s*\[?([A-Za-z][A-Za-z0-9]*)\]?[^\n，。]{0,8}子组件"),
    # as a child of the X component
    re.compile(r"作为\s*\[?([A-Za-z][A-Za-z0-9]*)\]?\s*组件的子组件"),
]


def _cfg(key: str, default: str) -> str:
    return os.environ.get(key, default).strip()


def _strip_generic(title: str) -> str:
    """Strip generic/version markers to get the component name (reusing the graph_structure_to_csv idea)."""
    t = (title or "").strip()
    # Turn a markdown link [X](...) into X
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    # Remove the version marker N+ and sup
    t = re.sub(r"\d+\+", "", t)
    # Remove generics <...>
    t = re.sub(r"<[^>]*>", "", t)
    # Remove the method-signature parentheses and everything after them
    t = re.sub(r"\(.*$", "", t)
    # Remove parenthesized notes such as (deprecated)
    t = re.sub(r"[（(].*?[)）]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _link_text(s: str) -> str:
    """Extract the markdown link text, e.g. [Path](x.md) -> Path; plain text is returned unchanged."""
    s = (s or "").strip()
    m = re.search(r"\[([^\]]+)\]", s)
    return m.group(1).strip() if m else s


def _iter_child_names(section_items: list) -> list[str]:
    """Extract the child component names from the items of a ``## 子组件`` section.

    An item may be a string ("无" / "包含 Rect、Path...") or {"text":..., "href":...}.
    """
    names: list[str] = []
    for it in section_items or []:
        if isinstance(it, dict):
            txt = it.get("text") or ""
        else:
            txt = str(it)
        txt = txt.strip()
        if not txt:
            continue
        if txt.startswith("无"):
            continue
        # Extract the PascalCase token from "包含Rect、Path、Circle..." or from a list item
        # First extract by link ([Rect](ts-drawing-components-rect.md))
        for link in re.findall(r"\[([A-Za-z][A-Za-z0-9]*)\]\([^)]*\)", txt):
            names.append(link)
        # Then extract bare tokens: PascalCase separated by `、`, `,` or spaces
        for tok in re.findall(r"[A-Z][A-Za-z0-9]+", txt):
            if tok not in names:
                names.append(tok)
    # Deduplicate while preserving order
    seen: set[str] = set()
    out = []
    for n in names:
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _extract_children_section(parsed: dict) -> list[str]:
    """Find the ``## 子组件`` section in the parsed sections and return the child component name list."""
    sections = parsed.get("sections") or {}
    for title, content in sections.items():
        t = _strip_generic(title)
        if t in _CHILD_SECTION_KEYS or "子组件" in t:
            # Actual content structure: a list of {"type":"text","content":"包含[Rect](...)"}
            # or a list of {"type":"list","items":[...]} (produced by _parse_section)
            items = []
            if isinstance(content, dict):
                items = content.get("items") or content.get("text") or []
            elif isinstance(content, list):
                items = content
            # Flatten {"type":"text","content":...} / {"type":"list","items":[...]} into text lines
            lines = []
            for it in items:
                if isinstance(it, dict):
                    if it.get("content"):
                        lines.append(str(it["content"]))
                    for sub in it.get("items") or []:
                        if isinstance(sub, dict):
                            lines.append(str(sub.get("text") or ""))
                        else:
                            lines.append(str(sub))
                else:
                    lines.append(str(it))
            return _iter_child_names(lines)
    return []


def _load_entity_whitelist() -> set[str]:
    """Load the official component entity names (DocEntity, layer_key=Component) from Neo4j as the anchoring whitelist."""
    from neo4j import GraphDatabase
    uri = _cfg("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = _cfg("NEO4J_USERNAME", "neo4j")
    pwd = _cfg("NEO4J_PASSWORD", "")
    driver = GraphDatabase.driver(uri, auth=(user, pwd))
    names: set[str] = set()
    try:
        with driver.session() as s:
            r = s.run(
                'MATCH (e:DocEntity) WHERE e.namespace="official" AND e.layer_key="Component" '
                'RETURN e.name AS name'
            )
            for rec in r:
                n = (rec["name"] or "").strip()
                if n:
                    names.add(n)
    finally:
        driver.close()
    return names


def rule_extract(parsed: dict, comp_name: str, whitelist: set[str]) -> list[dict]:
    """Rule-layer extraction: a parent container doc's ``## 子组件`` forward enumeration -> (parent=comp, child=xxx).

    This is the deterministic source, zero cost and precise. The LLM stage does not repeat it.
    """
    children = _extract_children_section(parsed)
    triples: list[dict] = []
    for child in children:
        # Anchoring: child must be an official component entity, and general content components
        # (Column/Row/Text and so on) are excluded
        if child not in whitelist:
            continue
        if child in _GENERIC_CONTENT:
            continue
        if child == comp_name:
            continue
        triples.append({
            "child": child,
            "parent": comp_name,
            "source": "rule_children_section",
            "evidence": f"{comp_name} 文档「## 子组件」章节列出 {child}",
        })
    return triples


def _collect_docs(docs_root: Path) -> list[tuple[str, Path, dict]]:
    """Scan the official component docs and return [(comp_name, path, parsed)], keeping only those with a component name."""
    out = []
    for p in sorted(docs_root.glob("*.md")):
        try:
            parsed = MarkdownParser(str(p)).parse()
        except Exception as e:
            log.warning("解析失败 %s: %s", p.name, e)
            continue
        comp = (parsed.get("component") or "").strip()
        if not comp:
            continue
        out.append((comp, p, parsed))
    return out


def llm_extract_from_note(parsed: dict, comp_name: str, whitelist: set[str]) -> list[dict]:
    """LLM supplemental extraction: pull reverse-declaration constraints from a child component doc's note/description.

    The rule layer already covers the main phrases with _NESTING_PATTERNS; this runs the rule layer
    first and the LLM enhancement as a second stage (enabled when NESTING_USE_LLM=1).
    """
    note = parsed.get("note") or ""
    desc = parsed.get("description") or ""
    text = f"{desc}\n{note}"
    triples: list[dict] = []
    for pat in _NESTING_PATTERNS:
        for m in pat.finditer(text):
            parent = m.group(1).strip()
            if parent and parent in whitelist and parent != comp_name:
                triples.append({
                    "child": comp_name,
                    "parent": parent,
                    "source": "rule_note_pattern",
                    "evidence": m.group(0),
                })
    return triples


# ── LLM reverse-declaration extraction from notes ────

_LLM_SYSTEM_PROMPT = """你是 ArkUI 组件文档分析专家。阅读组件文档的「说明/描述」文字，
抽取其中的「组件嵌套约束」三元组。

定义：嵌套约束 = 某个子组件【只能/必须】作为某个父容器的子组件使用。例如：
  - Path 必须作为 Shape 的子组件（Path 的 commands 属性只能在 Shape() { Path() } 内生效）
  - GridItem 仅支持作为 Grid 的子组件
  - NavDestination 必须配合 Navigation 使用
  - ListItem 的父组件只能是 List 或 ListItemGroup

硬规则：
1. 只抽取「组件 ↔ 组件」的嵌套约束，不抽取「属性 ↔ 属性」的配合关系
   （如"minFontSize 需配合 maxFontSize 使用"不是嵌套约束，跳过）。
2. child 和 parent 都必须是组件名（PascalCase），不是属性名/类型名。
3. 只从给定文字里抽取，不臆造文字里没有的约束。
4. 输出 JSON（包在 ```json 围栏），无多余文字。

JSON 结构：
```json
{"constraints": [
  {"child": "Path", "parent": "Shape", "evidence": "Path 必须作为 Shape 的子组件"}
]}
```

无约束时返回 {"constraints": []}。"""


def _parse_llm_constraints(raw: str) -> list[dict]:
    """Parse the constraints JSON emitted by the LLM. Returns [] on failure."""
    import json as _json
    t = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    try:
        data = _json.loads(t)
    except Exception:
        return []
    items = data.get("constraints") if isinstance(data, dict) else data
    out = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            child = (it.get("child") or "").strip()
            parent = (it.get("parent") or "").strip()
            if child and parent:
                out.append({
                    "child": child,
                    "parent": parent,
                    "source": "llm_note",
                    "evidence": (it.get("evidence") or "").strip(),
                })
    return out


async def _llm_extract_async(
    docs: list[tuple[str, Path, dict]],
    whitelist: set[str],
    max_conc: int = 5,
) -> list[dict]:
    """Asynchronously extract reverse-declaration constraints from note/description with the LLM. Whitelist anchoring guards against hallucination."""
    import asyncio
    from Agent.claude_cli.client import build_distill_generator

    generator = build_distill_generator()
    sem = asyncio.Semaphore(max_conc)
    triples: list[dict] = []
    dropped: list[str] = []

    async def one(comp_name: str, parsed: dict) -> list[dict]:
        note = parsed.get("note") or ""
        desc = parsed.get("description") or ""
        text = f"{desc}\n{note}".strip()
        if not text:
            return []
        user_prompt = (
            f"组件名：{comp_name}\n\n"
            f"以下是该组件文档的「说明/描述」文字，请抽取其中的组件嵌套约束：\n\n"
            f"---\n{text}\n---\n"
            f"（若无嵌套约束，返回空数组）"
        )
        async with sem:
            try:
                raw = await generator.generate(
                    _LLM_SYSTEM_PROMPT, user_prompt,
                    node_name=f"nesting:{comp_name}",
                )
            except Exception as e:
                log.warning("[nesting-llm] %s 调用失败: %s", comp_name, e)
                return []
        parsed_items = _parse_llm_constraints(raw)
        kept = []
        for it in parsed_items:
            child, parent = it["child"], it["parent"]
            # Anchoring: child/parent must both be official component entities
            if child not in whitelist or parent not in whitelist:
                dropped.append(f"{child}→{parent}（锚不到实体）")
                continue
            if child == parent:
                dropped.append(f"{child}→{parent}（自环）")
                continue
            # Filter only "general content used as a child" (Column/Row/Text and so on); a parent
            # is a container and does not take part in this filter (FlowItem->WaterFlow is a
            # legitimate parent).
            if child in _GENERIC_CONTENT:
                dropped.append(f"{child}→{parent}（child 是通用内容）")
                continue
            kept.append(it)
        return kept

    results = await asyncio.gather(
        *[one(comp_name, parsed) for comp_name, _p, parsed in docs],
    )
    for r in results:
        triples.extend(r)
    if dropped:
        log.warning("[nesting-llm] 丢弃 %d 条（锚定失败/通用内容/自环）: %s",
                    len(dropped), dropped[:20])
    return triples


def llm_extract(docs: list[tuple[str, Path, dict]], whitelist: set[str]) -> list[dict]:
    """Synchronous entry point for LLM reverse-declaration extraction (wraps asyncio.run)."""
    import asyncio
    max_conc = int(_cfg("NESTING_LLM_CONCURRENT", "5") or "5")
    return asyncio.run(_llm_extract_async(docs, whitelist, max_conc))


def merge_triples(all_triples: list[dict]) -> list[dict]:
    """Deduplicate (child+parent unique), keeping the first evidence (rule layer first)."""
    seen: dict[tuple[str, str], dict] = {}
    for t in all_triples:
        key = (t["child"], t["parent"])
        if key not in seen:
            seen[key] = t
        else:
            # Rule-layer evidence takes precedence over LLM evidence (the rule layer is more deterministic)
            if seen[key].get("source", "").startswith("rule") and t.get("source", "").startswith("llm"):
                continue
            if t.get("source", "").startswith("rule"):
                seen[key] = t
    return list(seen.values())


def _write_neo4j(triples: list[dict]) -> int:
    """MERGE the NESTED_IN edges (idempotent). Returns the number of edges written."""
    from neo4j import GraphDatabase
    uri = _cfg("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = _cfg("NEO4J_USERNAME", "neo4j")
    pwd = _cfg("NEO4J_PASSWORD", "")
    driver = GraphDatabase.driver(uri, auth=(user, pwd))
    try:
        with driver.session() as s:
            for t in triples:
                s.run(
                    """
                    MATCH (c:DocEntity {namespace:"official", layer_key:"Component", name:$child})
                    MATCH (p:DocEntity {namespace:"official", layer_key:"Component", name:$parent})
                    MERGE (c)-[r:NESTED_IN]->(p)
                    SET r.evidence = $evidence, r.source = $source
                    """,
                    child=t["child"], parent=t["parent"],
                    evidence=t["evidence"], source=t["source"],
                )
    finally:
        driver.close()
    return len(triples)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    dry_run = _cfg("NESTING_DRY_RUN", "1") == "1"
    use_llm = _cfg("NESTING_USE_LLM", "0") == "1"
    sample = _cfg("NESTING_SAMPLE", "")
    out_json = _cfg(
        "NESTING_OUT_JSON",
        str(_RAG / "data_pipeline" / "graph_data" / "arkui" / "nesting_constraints.json"),
    )

    docs_root = _RAG / _DOCS_ROOT_DEFAULT
    log.info("文档目录: %s", docs_root)

    whitelist = _load_entity_whitelist()
    log.info("官方组件实体白名单: %d 个", len(whitelist))

    docs = _collect_docs(docs_root)
    log.info("解析出组件文档: %d 个", len(docs))

    if sample:
        docs = docs[: int(sample)]
        log.info("样本模式：只处理前 %d 个", len(docs))

    all_triples: list[dict] = []
    for comp_name, path, parsed in docs:
        # Rule layer: the parent container's ``## 子组件`` forward enumeration
        t1 = rule_extract(parsed, comp_name, whitelist)
        # Rule layer: the child note's reverse declarations (phrase enumeration covering common variants)
        t2 = llm_extract_from_note(parsed, comp_name, whitelist)
        for t in t1 + t2:
            all_triples.append(t)

    rule_count = len(merge_triples(all_triples))

    # LLM enhancement: implicit constraints in note/description that the rules miss (semantic extraction plus whitelist anchoring)
    if use_llm:
        log.info("启用 LLM 反向声明抽取（%d 个文档）...", len(docs))
        llm_triples = llm_extract(docs, whitelist)
        log.info("LLM 抽取到 %d 条（锚定后）", len(llm_triples))
        all_triples.extend(llm_triples)

    merged = merge_triples(all_triples)
    # Manual review removal: pairs in _IGNORED_TRIPLES are not treated as strong nesting constraints
    merged = [t for t in merged if (t["child"], t["parent"]) not in _IGNORED_TRIPLES]
    log.info("抽取到唯一约束三元组: %d 条（规则层 %d 条，LLM 补充 %d 条，人工剔除 %d 条）",
             len(merged), rule_count, len(merged) - rule_count,
             len(_IGNORED_TRIPLES))

    # Print grouped by parent for easy manual checking
    by_parent: dict[str, list[str]] = {}
    for t in merged:
        by_parent.setdefault(t["parent"], []).append(t["child"])
    for parent in sorted(by_parent):
        log.info("  %s ← %s", parent, ", ".join(sorted(by_parent[parent])))

    out_path = Path(out_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log.info("三元组已写: %s", out_path)

    if dry_run:
        log.info("DRY RUN：未写入 Neo4j（设 NESTING_DRY_RUN=0 落库）")
        return

    n = _write_neo4j(merged)
    log.info("已 MERGE %d 条 NESTED_IN 边到 Neo4j", n)


if __name__ == "__main__":
    main()
