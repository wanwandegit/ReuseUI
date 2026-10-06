"""Incremental backfill of gaps in the official knowledge graph.

Fills gaps in the graph for nodes with namespace=official. Every step is
idempotent and can be re-run:

  1. Version-suffix stripping and since capture: justifyContent8+ becomes
     justifyContent with since=8
  2. Attribute/event ownership fields: Attribute.owner_name, so a lookup can ask
     which entity an attribute belongs to
  3. Common attributes made attachable: documents for common attributes become
     CommonAttribute nodes with HAS_COMMON_ATTRIBUTE edges
  4. Import form: the SDK .d.ts index supplies import_kind / import_from for
     DocEntity/Type/API/Attribute/Event; a global class declaration such as
     CanvasRenderingContext2D needs no import; a component-level import form is
     then propagated to its API/Event/Type children
  5. Deprecation marking: an API/Attribute/Event whose name carries (deprecated)
     has the suffix stripped and is_deprecated set
  6. Attribute defaults: a "默认值" (default value) cell in an attribute table
     becomes Attribute.default
  7. DocEntity since: the minimum value of the api_versions column in
     DocEntities.csv

Usage (from RAG_System/):
  python -m data_pipeline.graph_gap_backfill            # dry run
  python -m data_pipeline.graph_gap_backfill --apply    # write to the graph
  python -m data_pipeline.graph_gap_backfill --only import --apply
  # SDK index: --index <path> (default graph_data/arkui/sdk_import_index.json)

Note: the import form is missing from the documentation source itself, whose
examples usually omit the import, so only the SDK declaration files can supply
it and this script is the sole injection point for the import fields. The other
steps also take effect when graph_structure_to_csv.py and neo4j_import.py are
re-run, so a rebuild reproduces them as well.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
from pathlib import Path

_RAG = Path(__file__).resolve().parent.parent  # RAG_System/
_PROJECT_ROOT = _RAG.parent  # ReuseUI/
if str(_RAG) not in sys.path:
    sys.path.insert(0, str(_RAG))

# Load .env: the root file with override=True, RAG_System with override=False,
# matching kg_server
try:
    from dotenv import load_dotenv
    _loaded = False
    for _env, _ov in ((_PROJECT_ROOT / ".env", True), (_RAG / ".env", False)):
        if _env.exists():
            load_dotenv(_env, override=_ov)
            _loaded = True
    if not _loaded:
        print("[warn] 未找到 .env，环境变量可能不完整")
except ImportError:
    pass

log = logging.getLogger("graph_gap_backfill")

_GRAPH_DIR = _RAG / os.getenv("GRAPH_DIR", "data_pipeline/graph_data")
_GRAPH_NAME = os.getenv("GRAPH_NAME", "arkui")
_CSV_DIR = Path(os.getenv("CSV_DIR", str(_GRAPH_DIR / _GRAPH_NAME / "structure_csv")))
_DEFAULT_INDEX = _GRAPH_DIR / _GRAPH_NAME / "sdk_import_index.json"

# Version-suffix stripping: X ends with N+ (N is one or two digits, optionally
# followed by the same-file dedup suffix (N)), and the preceding character is a
# letter, a closing bracket, or a quote
_VERSION_SUFFIX_RE = re.compile(r"^(.+[A-Za-z)\]'\"])(\d{1,2})\+(\((\d+)\))?$")
# The (deprecated) marker at the end of a name
_DEPRECATED_SUFFIX_RE = re.compile(r"\s*\(deprecated\)\s*$", re.IGNORECASE)


def _cfg(key: str, default: str) -> str:
    return os.environ.get(key, default).strip()


def _connect():
    from neo4j import GraphDatabase
    uri = _cfg("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = _cfg("NEO4J_USERNAME", "neo4j")
    pwd = _cfg("NEO4J_PASSWORD", "")
    driver = GraphDatabase.driver(uri, auth=(user, pwd))
    driver.verify_connectivity()
    return driver


# Chinese suffixes on type section titles: artifacts of the title that pollute exact lookup
_CN_SUFFIXES = ("对象说明", "枚举说明", "对象枚举", "类型说明")


def _strip_version_suffix(name: str):
    """Strip a version or title suffix from a name:
      - justifyContent8+ -> (justifyContent, 8)
      - ColumnOptionsV218+ -> (ColumnOptionsV2, 18)   # generation-named type
      - SourceType对象说明8+ -> (SourceType, 8)        # Chinese suffix in the middle
      - SnapshotOptions12+对象说明 -> (SnapshotOptions, 12)
      - Also strips the (deprecated) marker and the same-file dedup suffix (N).
    When there is nothing to strip, returns (name unchanged, None)."""
    t = (name or "").strip()
    if not t:
        return t, None
    has_dep = bool(re.search(r"\(deprecated\)", t, re.IGNORECASE))
    core = re.sub(r"\s*\(deprecated\)\s*", " ", t, flags=re.IGNORECASE).strip()
    core = re.sub(r"\((\d+)\)\s*$", "", core).strip()
    changed = has_dep
    since = None

    # 0. A bare "说明" (description) or "类型" (type) suffix is stripped only when
    #    a version marker precedes it: Rectangle8+说明 -> Rectangle8+, and
    #    OnGetStartIndexByOffsetCallback23+类型 -> ...Callback. An ordinary
    #    Chinese title is left alone.
    for bare_suf in ("说明", "类型"):
        m = re.match(r"^(.*[0-9]\+?)\s*" + bare_suf + r"$", core)
        if m:
            core = m.group(1).strip()
            changed = True
            break

    # 1. Trailing Chinese suffix, as in xxx对象说明 (object description)
    for suf in _CN_SUFFIXES:
        if core.endswith(suf):
            core = core[: -len(suf)].strip()
            changed = True
            break

    # 2. Generation version suffix: the lazy match avoids eating the "1" of "18",
    #    and a space is allowed before the version number
    m = re.match(r"^(.+?V\d)\s*(\d{1,2})\+$", core)
    if m:
        core, since, changed = m.group(1).strip(), int(m.group(2)), True
    else:
        # 3. Ordinary version suffix: the preceding character is a letter, a
        #    closing bracket, or a quote (a space is allowed before the version
        #    number)
        m = re.match(r"^(.+[A-Za-z)\]'\"])\s*(\d{1,2})\+$", core)
        if m:
            core, since, changed = m.group(1).strip(), int(m.group(2)), True
        else:
            # 4. Chinese suffix in the middle and the version number at the end:
            #    SourceType对象说明8+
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


def _since_from_summary(summary: str):
    """Extract an API version number from summary text, returning None when none is found."""
    if not summary:
        return None
    m = re.search(r"API\s*version\s*(\d+)", summary, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{1,2})\+", summary)
    if m:
        return int(m.group(1))
    return None


# ── 1+2. Version suffix, since, and owner fields ──────────────────

_NAME_LABELS = ("Attribute", "API", "Event", "Type", "AttributeItem")
_OWNER_RELS = {"Attribute": "HAS_ATTRIBUTE", "Event": "HAS_EVENT"}


def fix_version_and_owners(driver, dry: bool) -> dict:
    stats = {"stripped": {}, "owners_set": 0}
    with driver.session() as s:
        for label in _NAME_LABELS:
            # The version suffix may sit in the middle of the name or carry the
            # dedup suffix, as in SnapshotOptions12+对象说明 or
            # postInputEventWithStrategy24+(2). Match broadly here and let
            # _strip_version_suffix decide what to strip, which keeps it idempotent.
            pat = ".*\\d+\\+.*"
            rows = s.run(
                "MATCH (n:" + label + ") WHERE COALESCE(n.namespace,'official') = $ns "
                "AND n.name =~ $pat "
                "RETURN n.uid AS uid, n.name AS name, n.summary AS summary",
                ns="official", pat=pat,
            )
            cnt = 0
            for r in rows:
                name = (r["name"] or "").strip()
                clean, since = _strip_version_suffix(name)
                if not clean or clean == name:
                    continue
                if since is None:
                    since = _since_from_summary(r["summary"] or "")
                if dry:
                    cnt += 1
                    continue
                s.run(
                    "MATCH (n {uid: $uid}) SET n.name = $name"
                    + (" , n.since = $since" if since is not None else ""),
                    uid=r["uid"], name=clean, since=since,
                )
                cnt += 1
            # A Section node carries its version suffix on the title property, with an empty name
            if label == "Attribute":
                srows = s.run(
                    "MATCH (n:Section) WHERE COALESCE(n.namespace,'official') = $ns "
                    "AND n.title =~ '.*\\d+\\+.*' RETURN n.uid AS uid, n.title AS title, n.summary AS summary",
                    ns="official",
                )
                for r in srows:
                    clean_s, since_s = _strip_version_suffix(r["title"] or "")
                    if not clean_s or clean_s == (r["title"] or "").strip():
                        continue
                    if dry:
                        cnt += 1
                        continue
                    s.run(
                        "MATCH (n {uid: $uid}) SET n.title = $title"
                        + (" , n.since = $since" if since_s is not None else ""),
                        uid=r["uid"], title=clean_s, since=since_s,
                    )
                    cnt += 1
            # A pure Chinese suffix on a Type section title, such as xxx对象说明
            # with no version number, is stripped as well
            if label == "Type":
                rows2 = s.run(
                    "MATCH (n:Type) WHERE COALESCE(n.namespace,'official') = $ns "
                    "AND (n.name ENDS WITH '对象说明' OR n.name ENDS WITH '枚举说明' OR n.name ENDS WITH '对象枚举') "
                    "RETURN n.uid AS uid, n.name AS name",
                    ns="official",
                )
                for r in rows2:
                    clean2, _ = _strip_version_suffix(r["name"] or "")
                    if not clean2 or clean2 == (r["name"] or "").strip():
                        continue
                    if dry:
                        cnt += 1
                        continue
                    s.run("MATCH (n {uid: $uid}) SET n.name = $name",
                          uid=r["uid"], name=clean2)
                    cnt += 1
            stats["stripped"][label] = cnt

        # owner field: reverse-look the owning entity for each Attribute/Event
        for label, rel in _OWNER_RELS.items():
            if dry:
                c = s.run(
                    "MATCH (c:DocEntity)-[:" + rel + "]->(a:" + label + ") "
                    "WHERE COALESCE(a.namespace,'official') = 'official' "
                    "RETURN count(a) AS c",
                ).single()["c"]
            else:
                c = s.run(
                    "MATCH (c:DocEntity)-[r:" + rel + "]->(a:" + label + ") "
                    "WHERE COALESCE(a.namespace,'official') = 'official' "
                    "SET r.owner_name = c.name, a.owner_name = c.name "
                    "RETURN count(a) AS c",
                ).single()["c"]
            stats["owners_set"] += c
    return stats


# ── 3. Common attributes made attachable ────────────────────────────


def fix_common_attributes(driver, dry: bool) -> dict:
    """Turn attribute names from the common-attribute documents
    (ts-universal-attributes-*.md) into CommonAttribute nodes plus
    HAS_COMMON_ATTRIBUTE edges from each official Component-layer DocEntity."""
    stats = {"common_attr_names": 0, "components": 0, "edges_expected": 0}
    with driver.session() as s:
        rows = s.run(
            "MATCH (f:DocFile) WHERE f.source_path CONTAINS 'ts-universal-attributes-' "
            "MATCH (e:DocEntity {file_uid: f.uid})-[r]->(a) "
            "WHERE (a:Attribute OR a:API) AND a.name IS NOT NULL "
            "RETURN DISTINCT a.name AS name",
        )
        names = sorted({
            _strip_version_suffix((r["name"] or "").strip())[0]
            for r in rows if (r["name"] or "").strip()
        })
        comps = s.run(
            "MATCH (c:DocEntity) WHERE COALESCE(c.namespace,'official') = 'official' "
            "AND c.layer_key = 'Component' RETURN count(c) AS c",
        ).single()["c"]
        stats["common_attr_names"] = len(names)
        stats["components"] = comps
        stats["edges_expected"] = len(names) * comps
        if dry:
            return stats
        for nm in names:
            s.run(
                "MERGE (ca:CommonAttribute {uid: $uid, namespace: 'official'}) "
                "SET ca.name = $name, ca.is_common = true",
                uid="common:" + nm.lower(), name=nm,
            )
            s.run(
                "MATCH (c:DocEntity) WHERE COALESCE(c.namespace,'official') = 'official' "
                "AND c.layer_key = 'Component' "
                "MATCH (ca:CommonAttribute {namespace: 'official', name: $name}) "
                "MERGE (c)-[:HAS_COMMON_ATTRIBUTE]->(ca)",
                name=nm,
            )
            # Mark the source attribute nodes as common (either Attribute or API)
            s.run(
                "MATCH (a) WHERE (a:Attribute OR a:API) AND COALESCE(a.namespace,'official') = 'official' "
                "AND a.name = $name SET a.is_common = true",
                name=nm,
            )
        # Drop stale CommonAttribute nodes whose uid no longer matches the normalized
        # name, which a re-run can leave behind
        s.run(
            "MATCH (ca:CommonAttribute) WHERE ca.namespace = 'official' "
            "AND ca.uid <> ('common:' + toLower(ca.name)) "
            "DETACH DELETE ca"
        )
        # Rebuild the full-text index to include CommonAttribute, so a query such as
        # "width" reaches the common-attribute nodes
        s.run("DROP INDEX entity_search IF EXISTS")
        s.run(
            "CREATE FULLTEXT INDEX entity_search IF NOT EXISTS "
            "FOR (n:DocEntity|API|Attribute|Event|Type|Example|ErrorCode|Module|Instance|Section|CommonAttribute) "
            "ON EACH [n.name, n.summary]"
        )
        log.info("全文索引已重建（含 CommonAttribute）")
    return stats


# ── 4. Import form from SDK declarations ──────────────────────────


def _import_candidates(name: str) -> list[str]:
    """Build candidate names for the SDK index lookup: the original name, the
    name with its Chinese description removed, the name with the version suffix
    stripped, and the last segment of an @ohos.* path."""
    cands: list[str] = []
    base = (name or "").strip()
    if not base:
        return cands

    def add(c: str):
        c = (c or "").strip()
        if c and c not in cands:
            cands.append(c)

    add(base)
    clean, _ = _strip_version_suffix(base)
    add(clean)
    # Remove trailing bracketed segments such as "(中文说明)" (Chinese
    # description) or "(系统接口)" (system interface)
    if "(" in base:
        add(re.sub(r"\s*\([^)]*\)\s*$", "", base).strip())
        add(re.sub(r"\s*\([^)]*\)\s*$", "", clean).strip())
    # Last segment of an @ohos.xxx path
    if "." in base:
        add(base.rsplit(".", 1)[-1].strip())
        add(clean.rsplit(".", 1)[-1].strip())
    return cands


def fix_import_form(driver, index_path: Path, dry: bool) -> dict:
    """Map entries of the SDK .d.ts index to import_kind and import_from, then
    propagate the component result to its API/Event/Type children."""
    stats = {"total": 0, "matched": 0, "global": 0, "module": 0,
             "module_no_from": 0, "miss": 0, "propagated": 0}
    data = json.loads(index_path.read_text(encoding="utf-8"))
    entities = data.get("entities") or {}
    with driver.session() as s:
        rows = s.run(
            "MATCH (n) WHERE COALESCE(n.namespace,'official') = 'official' "
            "AND (n:DocEntity OR n:Type OR n:API OR n:Attribute OR n:Event) "
            "RETURN n.uid AS uid, n.name AS name",
        )
        for r in rows:
            stats["total"] += 1
            hit = None
            for cand in _import_candidates(r["name"] or ""):
                hit = entities.get(cand)
                if hit is not None:
                    break
            if hit is None:
                stats["miss"] += 1
                continue
            kind = hit.get("kind") or ""
            frm = hit.get("from") or ""
            if kind == "module" and frm:
                stats["module"] += 1
            elif kind == "module":
                stats["module_no_from"] += 1
            elif kind == "global":
                stats["global"] += 1
            else:
                stats["miss"] += 1
                continue
            stats["matched"] += 1
            if not dry:
                s.run(
                    "MATCH (n {uid: $uid}) SET n.import_kind = $kind, n.import_from = $imp_from",
                    uid=r["uid"], kind=kind, imp_from=frm,
                )
        # Propagate the import form of a component DocEntity to its API/Event/Type children
        if dry:
            stats["propagated"] = s.run(
                "MATCH (c:DocEntity)-[:HAS_API|HAS_EVENT|HAS_TYPE]->(x) "
                "WHERE COALESCE(c.namespace,'official') = 'official' "
                "AND c.import_kind IS NOT NULL AND x.import_kind IS NULL "
                "RETURN count(x) AS c",
            ).single()["c"]
        else:
            stats["propagated"] = s.run(
                "MATCH (c:DocEntity)-[r:HAS_API|HAS_EVENT|HAS_TYPE]->(x) "
                "WHERE COALESCE(c.namespace,'official') = 'official' "
                "AND c.import_kind IS NOT NULL AND x.import_kind IS NULL "
                "SET x.import_kind = c.import_kind, x.import_from = COALESCE(c.import_from, '') "
                "RETURN count(x) AS c",
            ).single()["c"]
    return stats


# ── 4.5. layer_key completion ──────────────────────────────────────


def fix_layer_keys(driver, dry: bool) -> dict:
    """Content-layer nodes can lack the layer_key property, which makes the
    retrieval-side layer filter (layer_keys) drop them entirely. Two sources fill
    it in: inherit it from the owning DocEntity, or fall back to the uid prefix
    (a:Component:hash)."""
    stats = {"from_owner": 0, "from_uid": 0}
    with driver.session() as s:
        if dry:
            stats["from_owner"] = s.run(
                "MATCH (c:DocEntity)-[:HAS_ATTRIBUTE|HAS_API|HAS_EVENT|HAS_TYPE|HAS_EXAMPLE|"
                "HAS_MODULE|MAY_THROW]->(x) "
                "WHERE COALESCE(x.namespace,'official') = 'official' AND x.layer_key IS NULL "
                "RETURN count(x) AS c",
            ).single()["c"]
            stats["from_uid"] = s.run(
                "MATCH (x) WHERE (x:Attribute OR x:API OR x:Event OR x:Type OR x:Example "
                "OR x:ErrorCode OR x:Module OR x:AttributeItem OR x:Instance) "
                "AND x.layer_key IS NULL AND x.uid =~ '^[a-z]+:(API|Component|ErrorCode):' "
                "RETURN count(x) AS c",
            ).single()["c"]
            return stats
        stats["from_owner"] = s.run(
            "MATCH (c:DocEntity)-[:HAS_ATTRIBUTE|HAS_API|HAS_EVENT|HAS_TYPE|HAS_EXAMPLE|"
            "HAS_MODULE|MAY_THROW]->(x) "
            "WHERE COALESCE(x.namespace,'official') = 'official' AND x.layer_key IS NULL "
            "SET x.layer_key = c.layer_key RETURN count(x) AS c",
        ).single()["c"]
        # AttributeItem inherits from its parent Attribute
        s.run(
            "MATCH (a:Attribute)-[:HAS_DETAIL]->(x:AttributeItem) "
            "WHERE x.layer_key IS NULL AND a.layer_key IS NOT NULL "
            "SET x.layer_key = a.layer_key",
        )
        stats["from_uid"] = s.run(
            "MATCH (x) WHERE (x:Attribute OR x:API OR x:Event OR x:Type OR x:Example "
            "OR x:ErrorCode OR x:Module OR x:AttributeItem OR x:Instance) "
            "AND x.layer_key IS NULL AND x.uid =~ '^[a-z]+:(API|Component|ErrorCode):' "
            "SET x.layer_key = split(x.uid, ':')[1] RETURN count(x) AS c",
        ).single()["c"]
    return stats


# ── 5. Deprecation marking ───────────────────────────────────────────


def fix_deprecated(driver, dry: bool) -> dict:
    stats = {"before": 0, "stripped_marked": 0, "summary_marked": 0}
    with driver.session() as s:
        stats["before"] = s.run(
            "MATCH (e:DocEntity) WHERE COALESCE(e.namespace,'official') = 'official' "
            "AND e.is_deprecated = true RETURN count(e) AS c",
        ).single()["c"]
        # A node whose name carries (deprecated) anywhere: strip the marker and set is_deprecated
        for label in ("API", "Attribute", "Event", "Type", "ErrorCode", "AttributeItem", "CommonAttribute"):
            rows = s.run(
                "MATCH (n:" + label + ") WHERE COALESCE(n.namespace,'official') = 'official' "
                "AND toLower(n.name) CONTAINS '(deprecated)' "
                "RETURN n.uid AS uid, n.name AS name",
            )
            for r in rows:
                stats["stripped_marked"] += 1
                if dry:
                    continue
                new_name = re.sub(r"\s*\(deprecated\)\s*", " ", r["name"] or "", flags=re.IGNORECASE)
                new_name = re.sub(r"\s+", " ", new_name).strip()
                s.run(
                    "MATCH (n {uid: $uid}) SET n.name = $name, n.is_deprecated = true",
                    uid=r["uid"], name=new_name,
                )
        # Mark any API/Event/Attribute/Type whose summary mentions deprecated
        for label in ("API", "Attribute", "Event", "Type"):
            if dry:
                c = s.run(
                    "MATCH (n:" + label + ") WHERE COALESCE(n.namespace,'official') = 'official' "
                    "AND toLower(n.summary) CONTAINS 'deprecated' "
                    "AND n.is_deprecated IS NULL RETURN count(n) AS c",
                ).single()["c"]
            else:
                c = s.run(
                    "MATCH (n:" + label + ") WHERE COALESCE(n.namespace,'official') = 'official' "
                    "AND toLower(n.summary) CONTAINS 'deprecated' "
                    "AND n.is_deprecated IS NULL "
                    "SET n.is_deprecated = true RETURN count(n) AS c",
                ).single()["c"]
            stats["summary_marked"] += c
    return stats


# ── 6. Attribute defaults ─────────────────────────────────────────────

_DEFAULT_VALUE_RE = re.compile(r"默认值\s*[:：]\s*([^\n。<；;]{1,80})")


def _default_from_tables(tables_json: str) -> str:
    """Find "默认值" (default value) followed by X in any cell of the attribute-table JSON."""
    if not tables_json:
        return ""
    try:
        tables = json.loads(tables_json)
    except Exception:
        return ""
    if not isinstance(tables, list):
        return ""
    for table in tables:
        if not isinstance(table, list):
            continue
        for row in table:
            if not isinstance(row, dict):
                continue
            for v in row.values():
                if not isinstance(v, str):
                    continue
                m = _DEFAULT_VALUE_RE.search(v)
                if m:
                    val = m.group(1).strip()
                    if val and val not in ("无", "空", "None", "null", "不设置"):
                        return val[:240]
    return ""


def fix_defaults(driver, dry: bool) -> dict:
    stats = {"checked": 0, "set": 0}
    with driver.session() as s:
        rows = s.run(
            "MATCH (a:Attribute) WHERE COALESCE(a.namespace,'official') = 'official' "
            "AND a.tables_json IS NOT NULL RETURN a.uid AS uid, a.tables_json AS tj",
        )
        for r in rows:
            stats["checked"] += 1
            dv = _default_from_tables(r["tj"] or "")
            if not dv:
                continue
            stats["set"] += 1
            if not dry:
                s.run("MATCH (a:Attribute {uid: $uid}) SET a.default = $dv",
                      uid=r["uid"], dv=dv)
    return stats


# ── 7. DocEntity since from DocEntities.csv ──────────────────────────────


def fix_entity_since(driver, dry: bool) -> dict:
    stats = {"rows_read": 0, "with_versions": 0, "set": 0}
    csv_path = _CSV_DIR / "DocEntities.csv"
    if not csv_path.exists():
        log.warning("DocEntities.csv 不存在，跳过 entity since：%s", csv_path)
        return stats
    uid_to_since: dict[str, int] = {}
    with csv_path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            stats["rows_read"] += 1
            av = (row.get("api_versions") or "").strip()
            if not av:
                continue
            try:
                versions = [int(x) for x in json.loads(av)]
            except Exception:
                continue
            if not versions:
                continue
            uid = (row.get("entity_uid") or "").strip()
            if uid:
                uid_to_since[uid] = min(versions)
                stats["with_versions"] += 1
    with driver.session() as s:
        for uid, since in uid_to_since.items():
            stats["set"] += 1
            if dry:
                continue
            s.run(
                "MATCH (e:DocEntity {uid: $uid}) SET e.since = $since",
                uid=uid, since=since,
            )
    return stats


# ── Main entry point ────────────────────────────────────────────────────

_FIXES = {
    "version": ("版本后缀剥离 + since + owner", fix_version_and_owners),
    "common": ("通用属性可挂载", fix_common_attributes),
    "import": ("import 形态", fix_import_form),
    "layers": ("layer_key 补齐", fix_layer_keys),
    "deprecated": ("废弃标记补齐", fix_deprecated),
    "defaults": ("属性默认值", fix_defaults),
    "entity_since": ("DocEntity since（CSV api_versions）", fix_entity_since),
}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="官方图谱缺口回填")
    ap.add_argument("--apply", action="store_true", help="落库（默认 dry-run 预演）")
    ap.add_argument("--index", type=Path, default=_DEFAULT_INDEX,
                    help="SDK import 索引 JSON（sdk_import_index.py 产出）")
    ap.add_argument("--only", default="", help="只跑单项：version/common/import/deprecated/defaults/entity_since")
    args = ap.parse_args()

    dry = not args.apply
    driver = _connect()
    report = {"dry_run": dry}
    try:
        only = args.only.strip()
        keys = [only] if only else list(_FIXES.keys())
        for key in keys:
            desc, fn = _FIXES[key]
            log.info("=== [%s] %s ===", key, desc)
            if key == "import":
                report[key] = fn(driver, args.index, dry)
            else:
                report[key] = fn(driver, dry)
        print(json.dumps(report, ensure_ascii=False, indent=1))
    finally:
        driver.close()


if __name__ == "__main__":
    main()
