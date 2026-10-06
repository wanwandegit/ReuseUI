import argparse
import csv
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha1
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

RAG_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAG_ROOT))

from graph_build.markdown_parser import MarkdownParser  # noqa: E402


def _sha1_short(text: str, length: int = 12) -> str:
    return sha1(text.encode("utf-8", errors="ignore")).hexdigest()[:length]


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\u00A0]+")
_NEWLINE_RE = re.compile(r"\r\n|\r|\n")
_INDENT_AFTER_NL_RE = re.compile(r"\n[ \t]+")


def _clean_title(title: str) -> str:
    """
    Section and entity titles often contain <sup>xx+</sup> or other inline HTML.
    This performs a light cleanup so matching and stable UID generation work.
    """
    if not title:
        return ""
    t = str(title)
    t = _HTML_TAG_RE.sub("", t)
    t = _WS_RE.sub(" ", t)
    return t.strip()


def _clean_csv_text(text: Any, *, max_len: Optional[int] = None) -> str:
    """
    Cosmetic cleanup for text written to CSV:
    - replace real newlines with the literal \\n so cells stay on one line in viewers
    - collapse redundant whitespace and strip indentation after newlines

    Note: this targets display and storage friendliness, not exact layout.
    """
    if text is None:
        return ""
    t = str(text)
    t = _NEWLINE_RE.sub("\n", t)
    t = _INDENT_AFTER_NL_RE.sub("\n", t)
    t = _WS_RE.sub(" ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = t.strip()
    if max_len is not None and max_len > 0 and len(t) > max_len:
        t = t[: max_len - 1].rstrip() + "…"
    # Single-line: avoid multi-line CSV cells
    return t.replace("\n", "\\n")


def _summarize_text_blocks(text_blocks: List[str], *, max_len: int = 240) -> str:
    """
    Join several text blocks into a short summary for the CSV summary field.
    """
    if not text_blocks:
        return ""
    merged = " ".join([tb.strip() for tb in text_blocks if tb and tb.strip()])
    merged = re.sub(r"[ \t\u00A0]+", " ", merged).strip()
    return _clean_csv_text(merged, max_len=max_len)


def _extract_entity_aliases(entity_name: str, derived_entity_names: Any) -> List[str]:
    """
    entity_name usually comes from H1.
    - component: ArcButton
    - module: @ohos.xxx (alias)

    Returns the alias list used for section matching (deduplicated, order preserved).
    """
    aliases: List[str] = []

    if isinstance(derived_entity_names, dict):
        for cand in derived_entity_names.get("candidates") or []:
            cand = str(cand or "").strip()
            if cand and cand not in aliases:
                aliases.append(cand)

    raw = str(entity_name or "").strip()
    if raw and raw not in aliases:
        aliases.append(raw)

    m = re.match(r"^\s*(@[^\s(]+)\s*\(\s*([^)]+?)\s*\)\s*$", raw)
    if m:
        q = m.group(1).strip()
        a = m.group(2).strip()
        for cand in (q, a):
            if cand and cand not in aliases:
                aliases.append(cand)

    # Common case: @ohos.xxx.yyy => yyy (section title prefix for yyy.xxx)
    for cand in list(aliases):
        if cand.startswith("@") and "." in cand:
            last = cand.split(".")[-1].strip()
            if last and last not in aliases:
                aliases.append(last)

    return aliases


def _looks_like_api_title(title_clean: str, entity_aliases: List[str]) -> bool:
    """
    Many method/interface entries appear as H2 sections whose titles do not
    necessarily contain the "接口" keyword.

    Typical titles:
    - componentUtils.getRectangleById(deprecated)
    - uicontext.getComponentUtils
    - getContext
    """
    t = (title_clean or "").strip()
    if not t: return False

    canonical = re.sub(r"[\(（][^)\uFF09]*[\)\uFF09]\s*$", "", t).strip()
    if not canonical: canonical = t

    # 1. Titles with explicit (), most likely an API (e.g. componentUtils.getRectangleById() )
    if "(" in t and ")" in t:
        return True

    # 2. Titles with an entity prefix (e.g. moduleName.apiName)
    if "." in canonical and re.match(r"^[A-Za-z_@][A-Za-z0-9_@.]*$", canonical):
        for a in entity_aliases:
            a = (a or "").strip()
            if a and canonical.startswith(a + "."):
                return True
        last = canonical.split(".")[-1]
        if last and last[0].islower():
            return True

    # 3. Bare lowerCamelCase words (e.g. getContext, postCardAction)
    if re.match(r"^[a-z][A-Za-z0-9_]*$", canonical):
        return True
    # Reject error-code titles (e.g. "160004 创建的离屏图...")
    if re.search(r"异常|校验|错误|错误码|error", title_clean):
        return False
    if re.match(r"^\d{5,6}\s", title_clean):
        return False

    return False


_PLACEHOLDER_TITLES = {"接口", "方法"}
_PLACEHOLDER_SIG = re.compile(r"([A-Za-z_][\w]*)\s*\(")
_DEDUP_SUFFIX = re.compile(r"\(\d+\)\s*$")


def _realize_placeholder_title(display_title: str, g_text: List[str]) -> str:
    """Resolve placeholder titles: a component's constructor section is commonly titled
    "接口" or "方法" (H2). Without an H3 sub-method it becomes an API node display_title
    and the real method name is lost. The real constructor signature (e.g.
    Flex(value?: FlexOptions)) is the section's first text block.

    Rule (from the common ArkUI document structure, not sample-driven): when the
    display_title, after stripping the (N) suffix added by _dedup_title, is a
    placeholder and the first text matches ``\\w+(``, take the method name as
    display_title. group_title (the uid seed) is untouched, so uids do not drift;
    this is a display-name fix only.
    """
    base = _DEDUP_SUFFIX.sub("", (display_title or "").strip())
    if base not in _PLACEHOLDER_TITLES:
        return display_title
    for tb in g_text or []:
        if not tb or not tb.strip():
            continue
        m = _PLACEHOLDER_SIG.search(tb)
        if m:
            return m.group(1)
    return display_title


def _is_method_h3(title: str, aliases: List[str]) -> bool:
    """Detect whether an H3 sub-title under a TYPE/EVENT section is a method
    (used to build API nodes).

    Differs from _looks_like_api_title: the trailing ``N+`` version suffix is
    stripped first, so versioned method titles like ``getPiPWindowInfo15+`` are
    recognized too. Used only to judge a flattened H3 group_title inside the
    TYPE/EVENT branch; the global section_kind decision is unchanged, so H2
    section uids are unaffected.
    """
    t = (title or "").strip()
    if not t:
        return False
    canonical = re.sub(r"[\(（][^\)）]*[\)）]\s*$", "", t).strip()
    canonical = re.sub(r"\d+\+\s*$", "", canonical).strip()
    if not canonical:
        return False
    # Parameter signature (e.g. on('stateChange'))
    if "(" in t and ")" in t:
        return True
    # Entity prefix (e.g. moduleApi.method)
    if "." in canonical and re.match(r"^[A-Za-z_@][A-Za-z0-9_@.]*$", canonical):
        return True
    # Bare lowerCamelCase method name
    if re.match(r"^[a-z][A-Za-z0-9_]*$", canonical):
        return True
    return False


def _looks_like_error_section(title_clean: str) -> bool:
    """Parameter/return sections in error-code docs, whose titles usually start with a numeric code"""
    t = (title_clean or "").strip()
    if not t:
        return False
    if re.match(r"^\d{5,6}\s", t):
        return True
    if re.search(r"错误信息|错误码|error code|异常", t):
        return True
    return False


_TYPE_SUFFIX_WHITELIST = ("对象说明", "枚举说明", "对象枚举")


def _looks_like_type_title(title_clean: str) -> bool:
    """
    Type/enum/struct titles are usually PascalCase: ComponentInfo / ArcButtonOptions / Offset.

    Component-level options section titles often carry a version marker and a
    Chinese suffix: ``ColumnOptions<sup>18+</sup>对象说明`` becomes
    ``ColumnOptions18+对象说明`` after _clean_title strips HTML. A plain
    PascalCase regex missed these, dropping both the Type node and its HAS_TYPE
    edge.

    Rule (whitelist, limited to the phrases ArkUI docs conventionally use):
    strip the trailing ``N+`` version marker, then a whitelisted Chinese suffix;
    if the remainder is pure PascalCase, classify as TYPE. This anchors on the
    identifier shape rather than widening the wording.
    """
    t = (title_clean or "").strip()
    if not t:
        return False

    # Allow a trailing version marker (e.g. ArcButtonProgressConfig23+)
    if re.match(r"^[A-Z][A-Za-z0-9_]*[0-9+]*$", t):
        return True

    # Options sections with a whitelisted suffix: strip N+ and the suffix, then test PascalCase
    core = re.sub(r"\d*\+\s*$", "", t).strip()
    for suf in _TYPE_SUFFIX_WHITELIST:
        if core.endswith(suf):
            core = core[: -len(suf)].strip()
            if core and re.match(r"^[A-Z][A-Za-z0-9_]*[0-9+]*$", core):
                return True
            break

    return False


# Chinese suffixes on type section titles (title artifacts that pollute exact lookup)
_CN_SUFFIXES = ("对象说明", "枚举说明", "对象枚举", "类型说明")


def _strip_version_suffix(title: str) -> tuple[str, int | None]:
    """Strip the API version/title suffix: ``justifyContent8+`` -> (``justifyContent``, 8).

    Background: a version number appended to the name broke exact lookup
    (MATCH a.name='justifyContent' failed because 'justifyContent8+' was stored).
    The version is stored in the separate since field and name keeps only the
    plain API name. The uid seed is unchanged (still the raw group_title/
    title_clean), so only the display name is cleaned.
    """
    t = (title or "").strip()
    if not t:
        return t, None
    has_dep = bool(re.search(r"\(deprecated\)", t, re.IGNORECASE))
    core = re.sub(r"\s*\(deprecated\)\s*", " ", t, flags=re.IGNORECASE).strip()
    core = re.sub(r"\((\d+)\)\s*$", "", core).strip()
    changed = has_dep
    since = None

    # 0. A bare "说明/类型" suffix is stripped only when preceded by a version
    #    marker (Rectangle8+说明 -> Rectangle8+, OnGetStartIndexByOffsetCallback23+类型
    #    -> ...Callback; plain Chinese titles are unaffected)
    for bare_suf in ("说明", "类型"):
        m = re.match(r"^(.*[0-9]\+?)\s*" + bare_suf + r"$", core)
        if m:
            core = m.group(1).strip()
            changed = True
            break

    # 1. Trailing Chinese suffix (xxx对象说明)
    for suf in _CN_SUFFIXES:
        if core.endswith(suf):
            core = core[: -len(suf)].strip()
            changed = True
            break

    # 2. Generation suffix of the form V<n> (lazy match avoids eating the 1 of 18; spaces allowed)
    m = re.match(r"^(.+?V\d)\s*(\d{1,2})\+$", core)
    if m:
        core, since, changed = m.group(1).strip(), int(m.group(2)), True
    else:
        # 3. Regular version suffix: preceded by a letter, closing paren, or quote (spaces allowed)
        m = re.match(r"^(.+[A-Za-z)\]'\"])\s*(\d{1,2})\+$", core)
        if m:
            core, since, changed = m.group(1).strip(), int(m.group(2)), True
        else:
            # 4. Chinese suffix in the middle, version at the end: SourceType对象说明8+
            m = re.match(r"^(.+?)\s*(\d{1,2})\+$", core)
            if m:
                b = m.group(1).rstrip()
                for suf in _CN_SUFFIXES:
                    if b.endswith(suf):
                        core = b[: -len(suf)].strip()
                        since = int(m.group(2))
                        changed = True
                        break

    if not changed:
        return t, None
    return re.sub(r"\s+", " ", core).strip(), since


def _strip_generic(title: str) -> str:
    """Strip generic parameters and trailing markers to recover the class root:
    ``AttributeUpdater<T,C=Initializer<T>>`` -> ``AttributeUpdater``.
    Used to decide whether an H2 title is an entity class-definition root
    (which carries H3 methods).

    Note: after markdown parsing and ``_clean_title`` HTML stripping, the generic
    ``<T,...>`` in ArkUI docs is often removed as an HTML tag, leaving a trailing
    ``>`` (title_clean looks like ``AttributeUpdater>``). So take the part before
    the first ``<``/``>``, then loop to remove residual ``<...>``, covering both
    forms.
    """
    t = (title or "").strip()
    t = re.sub(r"^#+\s*", "", t)
    t = re.split(r"[<>]", t, 1)[0].strip()
    prev = None
    while prev != t:
        prev = t
        t = re.sub(r"<[^<>]*>", "", t).strip()
    t = re.sub(r"\(deprecated\)\s*$", "", t, flags=re.I).strip()
    t = re.sub(r"\d*\+\s*$", "", t).strip()
    return re.sub(r"\s+", " ", t).strip()


# Suffix whitelist for attribute-source sections: the field tables of these type
# sections (e.g. ToolBarOptions / ChipOptions / ToolBarV2Item) are the source of a
# component's configurable attributes, so they expand into Attribute nodes rather
# than only being stored as the Type's properties_json.
_ATTRIBUTE_SOURCE_SUFFIXES = ("Options", "Option", "Modifier", "Item", "ItemOptions", "ItemText", "ItemImage")


def _is_attribute_source_title(title_clean: str, entity_name: str, entity_aliases: List[str]) -> bool:
    """Decide whether a PascalCase section is a component attribute source rather
    than an ordinary type/enum/interface section.

    Two cases match:
    1. The section title equals the component entity name itself (e.g. ``## ToolBarV2``):
       new-style @ComponentV2 components put the constructor-parameter (attribute)
       table directly under an H2 named after the component, with no separate
       ``## 属性`` section.
    2. The section title equals the component name plus an attribute-source suffix
       (e.g. ``## ToolBarOptions`` / ``## ChipOptions`` / ``## ToolBarV2Item``): the
       field tables of these types declare the component's configurable attributes.

    Both compare exactly after stripping the version marker (N+), so real enums
    like ToolBarV2ItemState are not mistaken for attributes.
    """
    if not title_clean:
        return False
    t = _strip_generic(title_clean)
    # Take the entity-name root (generic/version stripped) and match the component name exactly
    names = [entity_name] + [a for a in entity_aliases if a]
    for n in names:
        bare = _strip_generic(n)
        if not bare:
            continue
        # 1. Title is the component name itself
        if t == bare:
            return True
        # 2. Title is the component name plus an attribute-source suffix
        for suf in _ATTRIBUTE_SOURCE_SUFFIXES:
            if t == bare + suf:
                return True
    return False


def _stable_uid(prefix: str, layer_key: str, file_uid: str, *parts: str) -> str:
    seed = "|".join([prefix, layer_key, file_uid, *[str(p or "") for p in parts]])
    return f"{prefix}:{layer_key}:{_sha1_short(seed)}"


def _normalize_section_key(title: str) -> str:
    if not title:
        return "OTHER"
    t = _clean_title(title).lower()
    mapping = [
        ("示例", "EXAMPLE"),
        ("example", "EXAMPLE"),
        ("开发示例", "EXAMPLE"),
        ("属性", "ATTRIBUTE"),
        ("attribute", "ATTRIBUTE"),
        ("接口", "API"),
        ("api", "API"),
        ("方法", "API"),
        ("事件", "EVENT"),
        ("event", "EVENT"),
        ("回调", "EVENT"),
        ("导入模块", "MODULE"),
        ("import", "MODULE"),
        ("组件类型", "TYPE"),
        ("错误码", "ERROR_CODE"),
        ("error code", "ERROR_CODE"),
        ("异常", "ERROR_CODE"),
        ("返回值", "RETURN"),
        ("参数", "PARAM"),
    ]
    for k, v in mapping:
        if k in t:
            return v
    return "OTHER"


def _resolve_doc_path(
    file_node: Dict[str, Any],
    docs_root: Path,
) -> Tuple[Path, bool]:
    """
    The path in graph_structure.json may come from another machine or
    environment (for example a Linux absolute path). This maps it to docs_root
    under the current repository as far as possible.
    """
    if "path" in file_node and file_node["path"]:
        p = Path(str(file_node["path"]))
        if p.exists():
            return p, True

        # Try mapping via rel_path
        rel_path = file_node.get("rel_path")
        if rel_path:
            candidate = docs_root / rel_path
            if candidate.exists():
                return candidate, True

        # Try searching docs_root by filename only (expensive, use sparingly)
        filename = file_node.get("filename")
        if filename:
            matches = list(docs_root.rglob(filename))
            if len(matches) == 1:
                return matches[0], True
            if len(matches) > 1:
                # Several files share the name: conservatively take the first (mark as uncertain)
                return matches[0], False

        return p, False

    rel_path = file_node.get("rel_path")
    if rel_path:
        candidate = docs_root / rel_path
        return candidate, candidate.exists()

    filename = file_node.get("filename")
    if filename:
        candidate = docs_root / filename
        return candidate, candidate.exists()

    return docs_root, False


@dataclass(frozen=True)
class StructureNode:
    uid: str
    node_type: str  # LAYER | DIR | FILE
    layer_key: str
    name: str
    tree_path: str
    rel_path: str
    abs_path: str
    exists: bool


@dataclass(frozen=True)
class StructureEdge:
    uid: str
    from_uid: str
    to_uid: str
    edge_type: str  # CONTAINS


def _walk_structure(
    layer_key: str,
    tree_nodes: List[Dict[str, Any]],
    docs_root: Path,
    namespace: str = "",
) -> Tuple[List[StructureNode], List[StructureEdge], List[Tuple[str, Dict[str, Any], Path, bool]]]:
    """
    Returns:
    - all structure nodes (layer/dir/file)
    - all structure edges (CONTAINS)
    - the parse jobs for all file nodes (file_uid, file_node_raw, resolved_path, exists)
    """
    nodes: List[StructureNode] = []
    edges: List[StructureEdge] = []
    parse_jobs: List[Tuple[str, Dict[str, Any], Path, bool]] = []

    layer_uid = f"layer:{layer_key}:{namespace}" if namespace else f"layer:{layer_key}"
    nodes.append(
        StructureNode(
            uid=layer_uid,
            node_type="LAYER",
            layer_key=layer_key,
            name=layer_key,
            tree_path=layer_key,
            rel_path="",
            abs_path="",
            exists=True,
        )
    )

    def add_dir(parent_uid: str, path_segments: List[str]) -> str:
        tree_path = "/".join(path_segments)
        uid = f"dir:{layer_key}:{_sha1_short(namespace + '|' + tree_path)}" if namespace else f"dir:{layer_key}:{_sha1_short(tree_path)}"
        nodes.append(
            StructureNode(
                uid=uid,
                node_type="DIR",
                layer_key=layer_key,
                name=path_segments[-1],
                tree_path=tree_path,
                rel_path="",
                abs_path="",
                exists=True,
            )
        )
        edge_uid = f"edge:{_sha1_short(parent_uid + '->' + uid)}"
        edges.append(StructureEdge(edge_uid, parent_uid, uid, "CONTAINS"))
        return uid

    def add_file(parent_uid: str, path_segments: List[str], file_node: Dict[str, Any]) -> str:
        rel_path = str(file_node.get("rel_path") or file_node.get("filename") or "")
        tree_path = "/".join(path_segments + [file_node.get("name", "")]).strip("/")
        uid = f"file:{layer_key}:{namespace}:{rel_path}" if namespace and rel_path else (
            f"file:{layer_key}:{namespace}:{_sha1_short(tree_path)}" if namespace else (
                f"file:{layer_key}:{rel_path}" if rel_path else f"file:{layer_key}:{_sha1_short(tree_path)}"
            )
        )

        resolved_path, exists = _resolve_doc_path(file_node, docs_root)
        nodes.append(
            StructureNode(
                uid=uid,
                node_type="FILE",
                layer_key=layer_key,
                name=file_node.get("name", ""),
                tree_path=tree_path,
                rel_path=rel_path,
                abs_path=str(resolved_path),
                exists=exists,
            )
        )
        edge_uid = f"edge:{_sha1_short(parent_uid + '->' + uid)}"
        edges.append(StructureEdge(edge_uid, parent_uid, uid, "CONTAINS"))

        parse_jobs.append((uid, file_node, resolved_path, exists))
        return uid

    def recurse(parent_uid: str, children: List[Dict[str, Any]], path_segments: List[str]):
        for n in children:
            if not isinstance(n, dict):
                continue
            name = str(n.get("name") or "").strip()
            if not name:
                continue
            
            # Independently decide whether this is a file and whether it has children
            is_file = bool(n.get("rel_path") or n.get("filename") or n.get("path"))
            has_children = bool(n.get("children") and isinstance(n["children"], list))

            current_uid = parent_uid

            # Without a physical file path this is a pure virtual directory
            if not is_file:
                current_uid = add_dir(parent_uid, path_segments + [name])
            else:
                # A real md file (even with children below, it is itself a file entity)
                current_uid = add_file(parent_uid, path_segments, n)

            # Whether it is a pure directory or an index file, recurse when it has children
            if has_children:
                recurse(current_uid, n["children"], path_segments + [name])

    recurse(layer_uid, tree_nodes, [])
    return nodes, edges, parse_jobs


def _flatten_section_groups(section_items: Any, default_title: str) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """
    MarkdownParser's sections[title] is a list whose elements may be:
    - {"title": "...", "content": [...] }  (h3 sub-section)
    - {"type": "...", ...}                 (ordinary content block)
    This normalizes it into [(group_title, items), ...]
    """
    if not isinstance(section_items, list):
        return []

    groups: List[Tuple[str, List[Dict[str, Any]]]] = []
    current_title = default_title
    current_items: List[Dict[str, Any]] = []

    def flush():
        nonlocal current_items
        if current_items:
            groups.append((current_title, current_items))
            current_items = []

    for item in section_items:
        if isinstance(item, dict) and "title" in item and isinstance(item.get("content"), list):
            flush()
            current_title = str(item.get("title") or default_title)
            current_items = list(item.get("content") or [])
            flush()
            current_title = default_title
        elif isinstance(item, dict):
            current_items.append(item)

    flush()
    return groups


def _split_content_blocks(items: List[Dict[str, Any]]) -> Tuple[List[str], List[List[Dict[str, Any]]], List[List[str]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Split MarkdownParser's section item list into categories:
    - text_blocks: ["...", ...]
    - tables: [ [ {header:cell,...}, ...], ... ]
    - lists:  [ [ "...", ...], ... ]
    - codes:  [ {"language": "...", "content": "..."} , ... ]
    - others: [ {...}, ... ]
    """
    text_blocks: List[str] = []
    tables: List[List[Dict[str, Any]]] = []
    lists: List[List[str]] = []
    codes: List[Dict[str, Any]] = []
    others: List[Dict[str, Any]] = []

    for it in items or []:
        if not isinstance(it, dict):
            continue
        t = it.get("type")
        if t == "text":
            c = str(it.get("content") or "").strip()
            if c and not re.match(r'^\*\*[^*]+\*\*$', c):
                text_blocks.append(c)
            continue
        if t == "table":
            rows = it.get("content") or []
            if isinstance(rows, list) and rows:
                tables.append(rows)
            continue
        if t == "list":
            li = it.get("items") or it.get("content") or []
            if isinstance(li, list) and li:
                lists.append([str(x) for x in li])
            continue
        if t == "code":
            lang = str(it.get("language") or "")
            code = str(it.get("content") or "")
            if code.strip():
                codes.append({"language": lang, "content": code})
            continue

        others.append(it)

    return text_blocks, tables, lists, codes, others


def _classify_table(rows: List[Dict[str, Any]]) -> str:
    """
    Coarse table-type detection, so metadata lands in a more specific CSV column.
    """
    if not rows or not isinstance(rows, list) or not isinstance(rows[0], dict):
        return "OTHER"

    headers = " ".join([str(k) for k in rows[0].keys()])
    h = headers.lower()

    if "错误码" in headers or "错误信息" in headers or "error" in h:
        return "ERROR_CODE"

    # Parameter table
    if ("参数名" in headers or "参数" in headers) and ("类型" in headers or "type" in h):
        return "PARAM"

    # Return-value table
    if ("返回值" in headers) or (("类型" in headers or "type" in h) and ("说明" in headers or "description" in h) and len(rows[0].keys()) <= 3):
        return "RETURN"

    # Attribute/field table (type/read-only/optional/required/default etc.).
    # New-style @ComponentV2 constructor tables have the header "名称|类型|必填|装饰器类型";
    # "必填" is accepted here too, otherwise such tables are classified OTHER and
    # their attributes never expand into Attribute nodes.
    if ("名称" in headers or "字段" in headers) and ("类型" in headers or "type" in h) and ("可选" in headers or "只读" in headers or "默认" in headers or "必填" in headers):
        return "PROPERTY"

    # Enum-value table (name/value/description)
    if ("值" in headers or "value" in h) and ("说明" in headers or "description" in h):
        return "ENUM"

    return "OTHER"


def build_csv(
    structure_json_path: Path,
    output_dir: Path,
    docs_root: Path,
    limit: Optional[int] = None,
    namespace: str = "",
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    structure = json.loads(structure_json_path.read_text(encoding="utf-8"))
    generated_at = datetime.now().isoformat(timespec="seconds")
    layer_keys = [k for k in ("API", "Component", "ErrorCode") if k in structure]

    # 1) Structure nodes/edges
    all_nodes: List[StructureNode] = []
    all_edges: List[StructureEdge] = []
    all_parse_jobs: List[Tuple[str, str, Path, bool]] = []  # (file_uid, layer_key, path, exists)

    for layer_key in layer_keys:
        layer_tree = structure.get(layer_key) or []
        nodes, edges, parse_jobs = _walk_structure(layer_key, layer_tree, docs_root, namespace=namespace)
        all_nodes.extend(nodes)
        all_edges.extend(edges)
        for file_uid, _raw, resolved_path, exists in parse_jobs:
            all_parse_jobs.append((file_uid, layer_key, resolved_path, exists))

    # 2) Layers.csv: overview file describing the layered structure
    layers_csv = output_dir / "Layers.csv"
    with layers_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "layer_key",
                "docs_root",
                "graph_structure_json",
                "node_types",
                "edge_types",
                "generated_at",
            ]
        )
        for layer_key in layer_keys:
            w.writerow(
                [
                    layer_key,
                    str(docs_root),
                    str(structure_json_path),
                    _json_dumps(["LAYER", "DIR", "FILE", "ENTITY", "SECTION", "TYPE", "INSTANCE", "EXAMPLE", "ATTRIBUTE", "API", "EVENT", "MODULE", "ERROR_CODE", "ATTRIBUTE_ITEM"]),
                    _json_dumps(["CONTAINS", "DESCRIBES", "HAS_SECTION", "HAS_TYPE", "HAS_INSTANCE", "HAS_EXAMPLE", "HAS_ATTRIBUTE", "HAS_API", "HAS_EVENT", "HAS_MODULE", "MAY_THROW", "HAS_DETAIL"]),
                    generated_at,
                ]
            )

    nodes_csv = output_dir / "StructureNodes.csv"
    with nodes_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        w.writerow(["uid", "node_type", "layer_key", "name", "tree_path", "rel_path", "abs_path", "exists"])
        for n in all_nodes:
            w.writerow([n.uid, n.node_type, n.layer_key, n.name, n.tree_path, n.rel_path, n.abs_path, "1" if n.exists else "0"])

    edges_csv = output_dir / "StructureEdges.csv"
    with edges_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["uid", "from_uid", "to_uid", "edge_type"])
        for e in all_edges:
            w.writerow([e.uid, e.from_uid, e.to_uid, e.edge_type])

    # 3) Document-detail and content-layer CSVs
    doc_files_csv = output_dir / "DocFiles.csv"
    entities_csv = output_dir / "DocEntities.csv"
    examples_csv = output_dir / "DocExamples.csv"
    attributes_csv = output_dir / "DocAttributes.csv"
    apis_csv = output_dir / "DocAPIs.csv"
    events_csv = output_dir / "DocEvents.csv"
    types_csv = output_dir / "DocTypes.csv"
    content_sections_csv = output_dir / "ContentSections.csv"
    figures_csv = output_dir / "DocFigures.csv"
    modules_csv = output_dir / "DocModules2Import.csv"
    instances_csv = output_dir / "DocInstances.csv"
    error_codes_csv = output_dir / "DocErrorCodes.csv"
    content_nodes_csv = output_dir / "ContentNodes.csv"
    content_edges_csv = output_dir / "ContentEdges.csv"

    with (
        doc_files_csv.open("w", encoding="utf-8", newline="") as f_docfiles,
        entities_csv.open("w", encoding="utf-8", newline="") as f_entities,
        examples_csv.open("w", encoding="utf-8", newline="") as f_examples,
        attributes_csv.open("w", encoding="utf-8", newline="") as f_attrs,
        apis_csv.open("w", encoding="utf-8", newline="") as f_apis,
        events_csv.open("w", encoding="utf-8", newline="") as f_events,
        types_csv.open("w", encoding="utf-8", newline="") as f_types,
        content_sections_csv.open("w", encoding="utf-8", newline="") as f_content_sections,
        modules_csv.open("w", encoding="utf-8", newline="") as f_modules,
        instances_csv.open("w", encoding="utf-8", newline="") as f_instances,
        error_codes_csv.open("w", encoding="utf-8", newline="") as f_err,
        figures_csv.open("w", encoding="utf-8", newline="") as f_figures,
        content_nodes_csv.open("w", encoding="utf-8", newline="") as f_cnodes,
        content_edges_csv.open("w", encoding="utf-8", newline="") as f_cedges,
    ):
        w_docfiles = csv.writer(f_docfiles, quoting=csv.QUOTE_NONNUMERIC)
        w_entities = csv.writer(f_entities, quoting=csv.QUOTE_NONNUMERIC)
        w_examples = csv.writer(f_examples, quoting=csv.QUOTE_NONNUMERIC)
        w_attrs = csv.writer(f_attrs, quoting=csv.QUOTE_NONNUMERIC)
        w_apis = csv.writer(f_apis, quoting=csv.QUOTE_NONNUMERIC)
        w_figures = csv.writer(f_figures, quoting=csv.QUOTE_NONNUMERIC)
        w_events = csv.writer(f_events, quoting=csv.QUOTE_NONNUMERIC)
        w_types = csv.writer(f_types, quoting=csv.QUOTE_NONNUMERIC)
        w_content_sections = csv.writer(f_content_sections, quoting=csv.QUOTE_NONNUMERIC)
        w_modules = csv.writer(f_modules, quoting=csv.QUOTE_NONNUMERIC)
        w_instances = csv.writer(f_instances, quoting=csv.QUOTE_NONNUMERIC)
        w_err = csv.writer(f_err, quoting=csv.QUOTE_NONNUMERIC)
        w_cnodes = csv.writer(f_cnodes, quoting=csv.QUOTE_NONNUMERIC)
        w_cedges = csv.writer(f_cedges, quoting=csv.QUOTE_NONNUMERIC)

        w_docfiles.writerow(
            [
                "file_uid",
                "layer_key",
                "source_path",
                "exists",
                "entity_name",
                "entity_aliases_json",
                "section_count",
                "section_kind_counts_json",
                "generated_at",
            ]
        )
        w_entities.writerow(
            [
                "entity_uid",
                "file_uid",
                "layer_key",
                "entity_name",
                "summary",
                "note_summary",
                "doc_meta",
                "system_capabilities",
                "api_versions",
                "atomic_service_api_text",
                "error_code_count",
                "source_path",
                "entity_aliases_json",
                "is_system",
                "is_deprecated",
                "since",
            ]
        )
        w_examples.writerow(["example_uid", "file_uid", "layer_key", "title", "summary", "language", "code"])
        w_attrs.writerow(["attribute_uid", "file_uid", "layer_key", "title", "summary", "text_json", "tables_json", "lists_json", "codes_json", "others_json", "source_section_uid", "since"])
        w_apis.writerow(["api_uid", "file_uid", "layer_key", "title", "summary", "text_json", "params_json", "returns_json", "error_codes_json", "other_tables_json", "lists_json", "codes_json", "others_json", "source_section_uid", "api_kind", "since"])
        w_events.writerow(["event_uid", "file_uid", "layer_key", "title", "summary", "text_json", "tables_json", "lists_json", "codes_json", "others_json", "source_section_uid", "since"])
        w_types.writerow(["type_uid", "file_uid", "layer_key", "title", "summary", "text_json", "properties_json", "enum_values_json", "other_tables_json", "lists_json", "codes_json", "others_json", "source_section_uid", "since"])
        w_content_sections.writerow(["section_uid", "file_uid", "layer_key", "title_raw", "title_clean", "summary", "text_json", "tables_json", "lists_json", "codes_json", "others_json"])
        w_modules.writerow(["module_uid", "file_uid", "layer_key", "code", "source_section_uid"])
        w_instances.writerow(["instance_uid", "file_uid", "layer_key", "title", "summary", "text_json", "tables_json", "lists_json", "codes_json", "others_json", "source_section_uid"])
        w_err.writerow(["error_uid", "file_uid", "layer_key", "code", "message", "section_title", "source_section_uid"])
        w_figures.writerow(["figure_uid", "entity_uid", "file_uid", "layer_key", "alt_text", "rel_path", "abs_path", "width", "height", "format"])
        w_cnodes.writerow(["uid", "node_type", "layer_key", "file_uid", "name", "payload_json"])
        w_cedges.writerow(["uid", "from_uid", "to_uid", "edge_type"])

        jobs = all_parse_jobs[:limit] if limit else all_parse_jobs
        for file_uid, layer_key, path, exists in jobs:
            if not exists:
                continue
            try:
                parsed = MarkdownParser(str(path)).parse()
            except Exception as e:
                # A single file's failure must not stop the batch; log upstream if needed
                continue

            entity_name = str(parsed.get("component") or "")
            derived = parsed.get("derived") or {}
            entity_aliases = _extract_entity_aliases(entity_name, derived.get("entity_names"))
            entity_aliases_json = _json_dumps(entity_aliases) if entity_aliases else ""

            entity_uid = f"entity:{layer_key}:{_sha1_short(file_uid)}"
            w_cnodes.writerow([entity_uid, "ENTITY", layer_key, file_uid, entity_name, _json_dumps({"aliases": entity_aliases}) if entity_aliases else ""])
            w_cedges.writerow([f"cedge:{_sha1_short(file_uid + '->' + entity_uid)}", file_uid, entity_uid, "DESCRIBES"])

            doc_meta = parsed.get("doc_meta") or {}
            cap_ver = derived.get("capabilities_versions") or {}
            sys_caps = cap_ver.get("system_capabilities") or []
            api_versions = cap_ver.get("api_versions") or []
            atomic_text = cap_ver.get("atomic_service_api_text")
            error_codes = derived.get("error_codes") or []

            entity_summary = _clean_csv_text(parsed.get("description") or "", max_len=240)
            note_summary = _clean_csv_text(parsed.get("note") or "", max_len=240)
            
            is_system = 1 if derived.get("is_system_api") else 0
            is_deprecated = 1 if derived.get("is_deprecated") else 0
            # entity-level since = minimum API version marker in the document
            entity_since = min(api_versions) if isinstance(api_versions, list) and api_versions else ""

            w_entities.writerow(
                [
                    entity_uid,
                    file_uid,
                    layer_key,
                    entity_name,
                    entity_summary,
                    note_summary,
                    _json_dumps(doc_meta) if doc_meta else "",
                    _json_dumps(sys_caps) if sys_caps else "",
                    _json_dumps(api_versions) if api_versions else "",
                    _clean_csv_text(atomic_text or "", max_len=240),
                    len(error_codes) if isinstance(error_codes, list) else 0,
                    str(path),
                    entity_aliases_json,
                    is_system,
                    is_deprecated,
                    entity_since,
                ]
            )

            sections = parsed.get("sections") or {}
            if not isinstance(sections, dict):
                sections = {}

            section_uid_by_title: Dict[str, str] = {}
            section_kind_counts: Dict[str, int] = {}
            # Deduplicate same-named nodes within a file: title -> times seen
            _title_seen: Dict[str, int] = {}

            def _dedup_title(name: str) -> str:
                if not name:
                    return name
                cnt = _title_seen.get(name, 0) + 1
                _title_seen[name] = cnt
                return name if cnt == 1 else f"{name}({cnt})"

            for section_title, section_items in sections.items():
                title_raw = str(section_title or "")
                title_clean = _clean_title(title_raw)
                normalized = _normalize_section_key(title_clean)

                section_uid = _stable_uid("sec", layer_key, file_uid, title_clean)
                section_uid_by_title[title_clean] = section_uid

                groups_for_section = _flatten_section_groups(section_items, default_title=title_clean or title_raw)
                merged_items: List[Dict[str, Any]] = []
                for _gt, _items in groups_for_section:
                    merged_items.extend(_items)

                text_blocks, tables, lists, codes, others = _split_content_blocks(merged_items)
                sec_summary = _summarize_text_blocks(text_blocks, max_len=240)
                text_json = _json_dumps([tb.strip() for tb in text_blocks if tb and tb.strip()]) if text_blocks else ""
                tables_json = _json_dumps(tables) if tables else ""
                lists_json = _json_dumps(lists) if lists else ""
                codes_json = _json_dumps(codes) if codes else ""
                others_json = _json_dumps(others) if others else ""

                section_kind = normalized
                if section_kind == "OTHER":
                    if _looks_like_error_section(title_clean):
                        section_kind = "ERROR_CODE"
                    elif _is_attribute_source_title(title_clean, entity_name, entity_aliases):
                        # New-style @ComponentV2 components: the attribute table sits
                        # directly under an H2 named after the component, or after the
                        # component name plus an Options/Modifier/Item type, with no
                        # separate ## 属性 section. Classify as ATTRIBUTE so the field
                        # table expands into Attribute nodes with HAS_ATTRIBUTE edges.
                        # This precedes API_METHOD/TYPE; otherwise _looks_like_type_title
                        # would classify it as TYPE and the attributes would only reach
                        # Type.properties_json, invisible to HAS_ATTRIBUTE queries.
                        section_kind = "ATTRIBUTE"
                    elif any(a and title_clean == a for a in entity_aliases):
                        # H2 title == entity name/alias: this structure is a class
                        # definition root or a wrapper around a component constructor
                        # signature, with H3 methods below it (e.g. FrameNode ->
                        # getChild12+). Building INSTANCE nodes here would mislabel
                        # those methods, and the HAS_INSTANCE edge semantics would be
                        # wrong. Classify as API_METHOD instead, reusing the API branch:
                        # H3 children become API nodes with HAS_API edges. No node in
                        # the corpus carries a genuine instantiation meaning, so this
                        # conversion is safe.
                        section_kind = "API_METHOD"
                    elif _looks_like_api_title(title_clean, entity_aliases):
                        section_kind = "API_METHOD"
                    elif _looks_like_type_title(title_clean) or any(
                        a and title_clean.startswith(a) and title_clean != a and _looks_like_type_title(title_clean) for a in entity_aliases
                    ):
                        section_kind = "TYPE"

                # Correct class-definition root titles. A generic class-name H2 (e.g.
                # ``AttributeUpdater<T,C=Initializer<T>>``) contains the substring
                # "attribute", so _normalize_section_key misclassified it as
                # ATTRIBUTE, sending its H3 methods (applyNormalAttribute etc.) into
                # the ATTRIBUTE branch and skipping API-node creation. Rule: when the
                # title, after stripping generics/version/(deprecated), equals
                # entity_name or an alias, classify as API_METHOD; the API_METHOD
                # branch then walks the H3 methods into API nodes with HAS_API edges.
                # Triggered only for real class roots (== entity name after
                # strip_generic), so type members such as Initializer<T> are untouched.
                #
                # New-style @ComponentV2 components: a plain component-name H2 (no
                # generic or signature, e.g. ``## ToolBarV2``) is followed by a
                # constructor-parameter table, so it is an attribute source, not a
                # class root. Only generic/signature class roots are reclassified;
                # plain PascalCase component names stay ATTRIBUTE, otherwise their
                # attribute table would land in DocAPIs instead of DocAttributes and
                # queries for HAS_ATTRIBUTE would miss them.
                if section_kind == "ATTRIBUTE" and entity_name:
                    bare = _strip_generic(title_clean)
                    # Only a title with generic or signature parentheses can be a class root
                    has_generic_or_sig = ("<" in title_clean or ">" in title_clean
                                          or "(" in title_clean or ")" in title_clean)
                    if bare and bare == entity_name.strip() and has_generic_or_sig:
                        section_kind = "API_METHOD"

                section_kind_counts[section_kind] = section_kind_counts.get(section_kind, 0) + 1

                # RETURN/PARAM join the ERROR_CODE family
                content_kind = section_kind
                if section_kind in ("RETURN", "PARAM"):
                    content_kind = "ERROR_CODE"

                if section_kind == "TYPE":
                    properties: List[List[Dict[str, Any]]] = []
                    enum_values: List[List[Dict[str, Any]]] = []
                    other_tables: List[List[Dict[str, Any]]] = []
                    for trows in tables:
                        cat = _classify_table(trows)
                        if cat == "PROPERTY":
                            properties.append(trows)
                        elif cat == "ENUM":
                            enum_values.append(trows)
                        else:
                            other_tables.append(trows)

                    type_uid = _stable_uid("type", layer_key, file_uid, title_clean)
                    type_title = _dedup_title(title_clean or title_raw)
                    # Strip the version suffix (SnapshotOptions12+ -> SnapshotOptions, since=12)
                    type_title, type_since = _strip_version_suffix(type_title)
                    w_types.writerow(
                        [
                            type_uid,
                            file_uid,
                            layer_key,
                            type_title,
                            sec_summary,
                            text_json,
                            _json_dumps(properties) if properties else "",
                            _json_dumps(enum_values) if enum_values else "",
                            _json_dumps(other_tables) if other_tables else "",
                            lists_json,
                            codes_json,
                            others_json,
                            section_uid,
                            type_since if type_since is not None else "",
                        ]
                    )
                    w_cnodes.writerow([type_uid, "TYPE", layer_key, file_uid, type_title, _json_dumps({"source_section_uid": section_uid})])
                    w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + type_uid)}", entity_uid, type_uid, "HAS_TYPE"])

                    # Build H3 sub-methods under a TYPE section (e.g.
                    # PiPController.startPiP) as API nodes. Without this the TYPE
                    # branch creates only the type node and drops every method H3
                    # below it. H3 group_titles that _is_method_h3 recognizes become
                    # APIs attached to the entity (HAS_API), with
                    # api_kind=API_METHOD_FROM_TYPE for auditing. Detection is local
                    # (_is_method_h3 handles the N+ suffix) and does not change the
                    # parent H2's section_kind or uid.
                    for h3_title, h3_items in _flatten_section_groups(section_items, default_title=title_clean or title_raw):
                        if h3_title == (title_clean or title_raw):
                            continue  # Skip default_title itself (not an H3)
                        if not _is_method_h3(h3_title, entity_aliases):
                            continue
                        h3_text, h3_tables, _h3_lists, h3_codes, _h3_others = _split_content_blocks(h3_items)
                        h3_summary = _summarize_text_blocks(h3_text, max_len=240)
                        h3_text_json = _json_dumps([tb.strip() for tb in h3_text if tb and tb.strip()]) if h3_text else ""
                        h3_tables_json = _json_dumps(h3_tables) if h3_tables else ""
                        h3_codes_json = _json_dumps(h3_codes) if h3_codes else ""
                        h3_others_json = _json_dumps(_h3_others) if _h3_others else ""
                        h3_lists_json = _json_dumps(_h3_lists) if _h3_lists else ""
                        h3_params: List[List[Dict[str, Any]]] = []
                        h3_returns: List[List[Dict[str, Any]]] = []
                        h3_errors: List[List[Dict[str, Any]]] = []
                        h3_other_t: List[List[Dict[str, Any]]] = []
                        for trows in h3_tables:
                            cat = _classify_table(trows)
                            if cat == "PARAM":
                                h3_params.append(trows)
                            elif cat == "RETURN":
                                h3_returns.append(trows)
                            elif cat == "ERROR_CODE":
                                h3_errors.append(trows)
                            else:
                                h3_other_t.append(trows)
                        api_uid = _stable_uid("api", layer_key, file_uid, section_uid, h3_title, h3_tables_json, h3_codes_json, h3_text_json)
                        api_display = _dedup_title(h3_title)
                        api_display, h3_since = _strip_version_suffix(api_display)
                        w_apis.writerow(
                            [
                                api_uid, file_uid, layer_key, api_display, h3_summary,
                                h3_text_json,
                                _json_dumps(h3_params) if h3_params else "",
                                _json_dumps(h3_returns) if h3_returns else "",
                                _json_dumps(h3_errors) if h3_errors else "",
                                _json_dumps(h3_other_t) if h3_other_t else "",
                                h3_lists_json, h3_codes_json, h3_others_json,
                                section_uid, "API_METHOD_FROM_TYPE",
                                h3_since if h3_since is not None else "",
                            ]
                        )
                        w_cnodes.writerow([api_uid, "API", layer_key, file_uid, api_display, _json_dumps({"source_section_uid": section_uid, "api_kind": "API_METHOD_FROM_TYPE", "parent_type": type_title})])
                        w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + api_uid)}", entity_uid, api_uid, "HAS_API"])

                if section_kind == "EXAMPLE":
                    for group_title, items in _flatten_section_groups(section_items, default_title=entity_name or section_title):
                        g_text, _g_tables, _g_lists, g_codes, _g_others = _split_content_blocks(items)
                        group_summary = _summarize_text_blocks(g_text, max_len=240)
                        for cb in g_codes:
                            language = str(cb.get("language") or "")
                            code = str(cb.get("content") or "")
                            if not code.strip():
                                continue
                            ex_uid = _stable_uid("ex", layer_key, file_uid, section_uid, group_title, language, code)
                            ex_title = _dedup_title(group_title)
                            w_examples.writerow([ex_uid, file_uid, layer_key, ex_title, group_summary, language, _clean_csv_text(code)])
                            w_cnodes.writerow([ex_uid, "EXAMPLE", layer_key, file_uid, ex_title, _json_dumps({"language": language, "source_section_uid": section_uid})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + ex_uid)}", entity_uid, ex_uid, "HAS_EXAMPLE"])
                    continue

                if section_kind == "MODULE":
                    for _group_title, items in _flatten_section_groups(section_items, default_title=section_title):
                        g_text, _g_tables, _g_lists, g_codes, _g_others = _split_content_blocks(items)
                        desc_text = " ".join([x.strip() for x in g_text if x and x.strip()]).strip()

                        for cb in g_codes:
                            code = str(cb.get("content") or "")
                            if not code.strip():
                                continue
                            m_uid = _stable_uid("m", layer_key, file_uid, section_uid, code)
                            w_modules.writerow([m_uid, file_uid, layer_key, _clean_csv_text(code), section_uid])
                            w_cnodes.writerow([m_uid, "MODULE", layer_key, file_uid, "", _json_dumps({"source_section_uid": section_uid})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + m_uid)}", entity_uid, m_uid, "HAS_MODULE"])

                        if desc_text and "import" in desc_text:
                            m_uid = _stable_uid("m", layer_key, file_uid, section_uid, desc_text)
                            w_modules.writerow([m_uid, file_uid, layer_key, _clean_csv_text(desc_text), section_uid])
                            w_cnodes.writerow([m_uid, "MODULE", layer_key, file_uid, "", _json_dumps({"source_section_uid": section_uid})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + m_uid)}", entity_uid, m_uid, "HAS_MODULE"])
                    continue

                if section_kind in {"ATTRIBUTE", "API", "EVENT", "INSTANCE", "API_METHOD"}:
                    normalized_for_export = "API" if section_kind == "API_METHOD" else section_kind
                    groups = _flatten_section_groups(section_items, default_title=section_title)
                    for group_title, items in groups:
                        g_text, g_tables, g_lists, g_codes, g_others = _split_content_blocks(items)
                        g_summary = _summarize_text_blocks(g_text, max_len=240)
                        g_text_json = _json_dumps([tb.strip() for tb in g_text if tb and tb.strip()]) if g_text else ""
                        g_tables_json = _json_dumps(g_tables) if g_tables else ""
                        g_lists_json = _json_dumps(g_lists) if g_lists else ""
                        g_codes_json = _json_dumps(g_codes) if g_codes else ""
                        g_others_json = _json_dumps(g_others) if g_others else ""
                        display_title = _dedup_title(group_title)
                        # Resolve placeholder titles (constructor sections titled "接口"/
                        # "方法" become the real method name). Only the display_title
                        # output changes; group_title (the uid seed) is untouched.
                        display_title = _realize_placeholder_title(display_title, g_text)
                        # Strip the version suffix: justifyContent8+ -> justifyContent,
                        # since=8. Again display name only; the uid seed is unchanged.
                        display_title, display_since = _strip_version_suffix(display_title)

                        if normalized_for_export == "ATTRIBUTE":
                            a_uid = _stable_uid("a", layer_key, file_uid, section_uid, group_title, g_tables_json, g_codes_json, g_text_json)
                            w_attrs.writerow([a_uid, file_uid, layer_key, display_title, g_summary, g_text_json, g_tables_json, g_lists_json, g_codes_json, g_others_json, section_uid, display_since if display_since is not None else ""])
                            w_cnodes.writerow([a_uid, "ATTRIBUTE", layer_key, file_uid, display_title, _json_dumps({"source_section_uid": section_uid})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + a_uid)}", entity_uid, a_uid, "HAS_ATTRIBUTE"])
                            
                            # Expand the attribute table, one finer-grained node per attribute
                            for trows in g_tables:
                                if _classify_table(trows) in ("PROPERTY", "PARAM"):
                                    for row in trows:
                                        # Try the common header key names
                                        attr_name = row.get("名称", row.get("属性名称", row.get("参数名", row.get("属性", ""))))
                                        attr_name_clean = str(attr_name)
                                        if attr_name:
                                            # Strip the version suffix from the display
                                            # name only; the uid seed keeps the raw name, so
                                            # re-imports produce no duplicate nodes.
                                            attr_name_clean, _ = _strip_version_suffix(str(attr_name))
                                        attr_type = row.get("类型", "")
                                        attr_desc = row.get("说明", row.get("描述", ""))

                                        if attr_name:
                                            # Create the finer-grained entity
                                            detail_uid = _stable_uid("attr_item", layer_key, file_uid, section_uid, str(attr_name))
                                            # Node type ATTRIBUTE_ITEM is written to ContentNodes.csv
                                            w_cnodes.writerow([
                                                detail_uid, "ATTRIBUTE_ITEM", layer_key, file_uid, attr_name_clean, 
                                                _json_dumps({"type": str(attr_type), "description": str(attr_desc), "required": str(row.get("必填", "")), "source_section_uid": section_uid})
                                            ])
                                            # Edge: Attribute Section -> Attribute Item
                                            w_cedges.writerow([f"cedge:{_sha1_short(a_uid + '->' + detail_uid)}", a_uid, detail_uid, "HAS_DETAIL"])

                        elif normalized_for_export == "API":
                            params_tables: List[List[Dict[str, Any]]] = []
                            returns_tables: List[List[Dict[str, Any]]] = []
                            error_tables: List[List[Dict[str, Any]]] = []
                            other_tables: List[List[Dict[str, Any]]] = []
                            for trows in g_tables:
                                cat = _classify_table(trows)
                                if cat == "PARAM":
                                    params_tables.append(trows)
                                elif cat == "RETURN":
                                    returns_tables.append(trows)
                                elif cat == "ERROR_CODE":
                                    error_tables.append(trows)
                                else:
                                    other_tables.append(trows)

                            api_uid = _stable_uid("api", layer_key, file_uid, section_uid, group_title, g_tables_json, g_codes_json, g_text_json)
                            w_apis.writerow(
                                [
                                    api_uid,
                                    file_uid,
                                    layer_key,
                                    display_title,
                                    g_summary,
                                    g_text_json,
                                    _json_dumps(params_tables) if params_tables else "",
                                    _json_dumps(returns_tables) if returns_tables else "",
                                    _json_dumps(error_tables) if error_tables else "",
                                    _json_dumps(other_tables) if other_tables else "",
                                    g_lists_json,
                                    g_codes_json,
                                    g_others_json,
                                    section_uid,
                                    section_kind,
                                    display_since if display_since is not None else "",
                                ]
                            )
                            w_cnodes.writerow([api_uid, "API", layer_key, file_uid, display_title, _json_dumps({"source_section_uid": section_uid, "api_kind": section_kind})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + api_uid)}", entity_uid, api_uid, "HAS_API"])

                        elif normalized_for_export == "EVENT":
                            if not (g_text or g_tables or g_lists or g_codes or g_others):
                                continue
                            ev_uid = _stable_uid("ev", layer_key, file_uid, section_uid, group_title, g_tables_json, g_codes_json, g_text_json)
                            w_events.writerow([ev_uid, file_uid, layer_key, display_title, g_summary, g_text_json, g_tables_json, g_lists_json, g_codes_json, g_others_json, section_uid, display_since if display_since is not None else ""])
                            w_cnodes.writerow([ev_uid, "EVENT", layer_key, file_uid, display_title, _json_dumps({"source_section_uid": section_uid})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + ev_uid)}", entity_uid, ev_uid, "HAS_EVENT"])

                        elif normalized_for_export == "INSTANCE":
                            ins_uid = _stable_uid("ins", layer_key, file_uid, section_uid, group_title, g_tables_json, g_codes_json, g_text_json)
                            w_instances.writerow([ins_uid, file_uid, layer_key, display_title, g_summary, g_text_json, g_tables_json, g_lists_json, g_codes_json, g_others_json, section_uid])
                            w_cnodes.writerow([ins_uid, "INSTANCE", layer_key, file_uid, display_title, _json_dumps({"source_section_uid": section_uid})])
                            w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + ins_uid)}", entity_uid, ins_uid, "HAS_INSTANCE"])

                # ERROR_CODE / RETURN / PARAM -> create ErrorCode nodes
                if content_kind == "ERROR_CODE":
                    for _group_title, items in _flatten_section_groups(section_items, default_title=title_clean or title_raw):
                        g_text, g_tables, _g_lists, _g_codes, _g_others = _split_content_blocks(items)
                        code_val = title_clean
                        msg_val = _summarize_text_blocks(g_text, max_len=240)
                        for trows in g_tables:
                            for row in trows:
                                c = row.get("错误码ID", row.get("错误码", row.get("error", "")))
                                m = row.get("错误信息", row.get("描述", row.get("message", "")))
                                if c:
                                    err_code = _dedup_title(str(c))
                                    err_uid = _stable_uid("err", layer_key, file_uid, str(c), str(m))
                                    w_err.writerow([err_uid, file_uid, layer_key, err_code, _clean_csv_text(str(m), max_len=240), title_clean, section_uid])
                        if not g_tables:
                            err_code = _dedup_title(code_val)
                            err_uid = _stable_uid("err", layer_key, file_uid, code_val, msg_val)
                            w_err.writerow([err_uid, file_uid, layer_key, err_code, _clean_csv_text(msg_val, max_len=240), title_clean, section_uid])

                # OTHER -> write to ContentSections.csv and create a Section node (fallback)
                if content_kind == "OTHER":
                    section_title = _dedup_title(title_clean or title_raw)
                    w_content_sections.writerow(
                        [section_uid, file_uid, layer_key, title_raw, section_title, sec_summary,
                         text_json, tables_json, lists_json, codes_json, others_json]
                    )
                    w_cnodes.writerow(
                        [section_uid, "SECTION", layer_key, file_uid, section_title,
                         _json_dumps({"title_raw": title_raw}) if title_raw else ""]
                    )
                    w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + section_uid)}", entity_uid, section_uid, "HAS_SECTION"])

            # Image references
            figures = parsed.get("figures")
            if isinstance(figures, list):
                for fig in figures:
                    fig_key = f"{fig.get('alt', '')}|{fig.get('rel_path', '')}"
                    _fig_dedup = _title_seen.get(f"_fig:{fig_key}", 0) + 1
                    _title_seen[f"_fig:{fig_key}"] = _fig_dedup
                    fig_uid = _stable_uid("fig", layer_key, file_uid, fig.get("alt", ""), fig.get("rel_path", ""), str(_fig_dedup))
                    abs_path = fig.get("abs_path", "")
                    width, height, fmt = "", "", ""
                    try:
                        if abs_path and Path(abs_path).exists():
                            from PIL import Image
                            with Image.open(abs_path) as im:
                                width, height = str(im.width), str(im.height)
                                fmt = im.format or ""
                    except Exception:
                        pass
                    w_figures.writerow([fig_uid, entity_uid, file_uid, layer_key,
                                        fig.get("alt", ""), fig.get("rel_path", ""),
                                        abs_path, width, height, fmt])

            if isinstance(error_codes, list):
                for e in error_codes:
                    if not isinstance(e, dict):
                        continue
                    code = str(e.get("code") or "").strip()
                    msg = str(e.get("message") or "").strip()
                    sec = str(e.get("section_title") or "").strip()
                    if not code or not msg:
                        continue
                    sec_uid = section_uid_by_title.get(_clean_title(sec)) or ""
                    err_code = _dedup_title(code)
                    err_uid = _stable_uid("err", layer_key, file_uid, code, msg)
                    w_err.writerow([err_uid, file_uid, layer_key, err_code, _clean_csv_text(msg, max_len=240), sec, sec_uid])
                    w_cnodes.writerow([err_uid, "ERROR_CODE", layer_key, file_uid, err_code, _json_dumps({"message": msg, "section_title": sec, "source_section_uid": sec_uid})])
                    w_cedges.writerow([f"cedge:{_sha1_short(entity_uid + '->' + err_uid)}", entity_uid, err_uid, "MAY_THROW"])

            w_docfiles.writerow(
                [
                    file_uid,
                    layer_key,
                    str(path),
                    "1",
                    entity_name,
                    entity_aliases_json,
                    len(sections),
                    _json_dumps(section_kind_counts) if section_kind_counts else "",
                    generated_at,
                ]
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert layered graph_structure.json into CSV tables.")
    parser.add_argument(
        "--structure-json",
        default=None,
        help="Path to graph_structure.json",
    )
    parser.add_argument(
        "--docs-root",
        default=None,
        help="Docs root directory (required; also set via DOCS_ROOT env var)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Output directory for CSV files",
    )
    parser.add_argument("--limit", type=int, default=None, help="Limit number of md files parsed (for smoke test).")
    args = parser.parse_args()

    graph_name = os.getenv("GRAPH_NAME", "arkui")
    graph_dir = os.getenv("GRAPH_DIR")
    if not graph_dir:
        raise SystemExit("GRAPH_DIR not set. Please configure it in .env or pass --out-dir / --structure-json.")
    graph_default = RAG_ROOT / graph_dir / graph_name
    structure_json_path = Path(args.structure_json) if args.structure_json else graph_default / "graph_structure.json"
    docs_root_str = args.docs_root or os.getenv("DOCS_ROOT")
    if not docs_root_str:
        raise SystemExit("DOCS_ROOT not set. Please configure it in .env or pass --docs-root.")
    docs_root = Path(docs_root_str)
    out_dir = Path(args.out_dir) if args.out_dir else graph_default / "structure_csv"

    if not structure_json_path.exists():
        raise SystemExit(f"graph_structure.json not found: {structure_json_path}")
    if not docs_root.exists():
        raise SystemExit(f"docs_root not found: {docs_root}")

    build_csv(
        structure_json_path,
        out_dir,
        docs_root,
        limit=args.limit,
        namespace=os.getenv("NAMESPACE", "") or "",
    )
    print(f"CSV exported to: {out_dir}")


if __name__ == "__main__":
    main()
