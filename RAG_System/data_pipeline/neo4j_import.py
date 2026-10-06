"""
Neo4j import script.

Reads the generated CSV files from the structure_csv/ directory and bulk-loads
them into Neo4j over the bolt protocol. In Docker it is invoked by the pipeline
service once the CSVs are generated; it can also be run manually as
python data_pipeline/neo4j_import.py
"""

import csv
import logging
import os
import sys
import time
from pathlib import Path

from neo4j import GraphDatabase

# Files such as ContentSections hold large JSON blobs; the default 131072-byte limit is too small
csv.field_size_limit(min(sys.maxsize, 10 * 1024 * 1024))  # 10 MB

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ── Connection config (env vars, matching .env) ───────────
NEO4J_URI = os.getenv("NEO4J_URI")
NEO4J_USER = os.getenv("NEO4J_USERNAME")
NEO4J_PASS = os.getenv("NEO4J_PASSWORD")
if not NEO4J_URI or not NEO4J_USER or not NEO4J_PASS:
    raise SystemExit("NEO4J_URI/NEO4J_USERNAME/NEO4J_PASSWORD not set. Please configure them in .env")

# CSV directory, configurable through the GRAPH_NAME/GRAPH_DIR env vars
GRAPH_NAME = os.getenv("GRAPH_NAME", "arkui")
GRAPH_DIR = Path(os.getenv("GRAPH_DIR") or "")
if not os.getenv("GRAPH_DIR"):
    raise SystemExit("GRAPH_DIR not set. Please configure it in .env")
CSV_DIR = Path(os.getenv("CSV_DIR") or str(GRAPH_DIR / GRAPH_NAME / "structure_csv"))

# Namespace, the key for cross-library isolation. Empty means official;
# a custom library must set it, e.g. custom:<lib>
NAMESPACE = os.getenv("NAMESPACE") or "official"

BATCH_SIZE = 500  # nodes/edges written per batch


# ── Utility functions ───────────────────────────────────────────────────

def read_csv(filename: str) -> list[dict]:
    """Read a CSV into a list of dicts, skipping empty rows and turning None values
    into empty strings."""
    path = CSV_DIR / filename
    if not path.exists():
        log.warning(f"CSV 文件不存在，跳过：{path}")
        return []
    with open(path, encoding="utf-8") as f:
        rows = []
        for r in csv.DictReader(f):
            # Convert None values to empty strings so .strip() does not fail
            r = {k: (v or "") for k, v in r.items()}
            if any(v.strip() for v in r.values()):
                # Inject the namespace; CSVs are homogeneous per library (module-level NAMESPACE)
                r["namespace"] = NAMESPACE
                rows.append(r)
        return rows


def batched(lst: list, size: int):
    for i in range(0, len(lst), size):
        yield lst[i: i + size]


# ── Constraints and indexes ─────────────────────────────────────────────

CONSTRAINTS = [
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:StructureNode) REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:DocFile)       REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:DocEntity)     REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Section)       REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:API)           REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Attribute)     REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Event)         REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Type)          REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Example)       REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:ErrorCode)     REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Module)        REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Instance)      REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT IF NOT EXISTS FOR (n:AttributeItem) REQUIRE n.uid IS UNIQUE",
]

FULLTEXT_INDEX = """
CREATE FULLTEXT INDEX entity_search IF NOT EXISTS
  FOR (n:DocEntity|API|Attribute|Event|Type|Example|ErrorCode|Module|Instance|Section|CommonAttribute)
  ON EACH [n.name, n.summary]
"""


def setup_schema(session):
    log.info("建立约束与索引...")
    for stmt in CONSTRAINTS:
        session.run(stmt)
    session.run(FULLTEXT_INDEX)
    log.info("Schema 准备完成")


# ── Node import ─────────────────────────────────────────────────────────

def import_structure_nodes(session):
    rows = read_csv("StructureNodes.csv")
    if not rows:
        return
    log.info(f"导入 StructureNode 节点：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:StructureNode {uid: r.uid})
            SET n.node_type  = r.node_type,
                n.layer_key  = r.layer_key,
                n.name       = r.name,
                n.tree_path  = r.tree_path,
                n.rel_path   = r.rel_path,
                n.namespace  = r.namespace
            """,
            rows=batch,
        )


def import_doc_files(session):
    rows = read_csv("DocFiles.csv")
    if not rows:
        return
    log.info(f"导入 DocFile 节点：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:DocFile {uid: r.file_uid})
            SET n.layer_key      = r.layer_key,
                n.name           = r.entity_name,
                n.source_path    = r.source_path,
                n.section_count  = toInteger(r.section_count),
                n.generated_at   = r.generated_at,
                n.namespace      = r.namespace
            """,
            rows=batch,
        )


def import_doc_entities(session):
    rows = read_csv("DocEntities.csv")
    if not rows:
        return
    log.info(f"导入 DocEntity 节点：{len(rows)} 条")
    for row in rows:
        row["since_int"] = int(row["since"]) if (row.get("since") or "").strip() else None
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:DocEntity {uid: r.entity_uid})
            SET n.name              = r.entity_name,
                n.layer_key         = r.layer_key,
                n.file_uid          = r.file_uid,
                n.summary           = r.summary,
                n.doc_meta          = r.doc_meta,
                n.is_deprecated     = (r.is_deprecated = '1'),
                n.is_system         = (r.is_system = '1'),
                n.error_code_count  = toInteger(r.error_code_count),
                n.api_versions      = r.api_versions,
                n.since             = r.since_int,
                n.namespace         = r.namespace
            """,
            rows=batch,
        )


def import_content_sections(session):
    rows = read_csv("ContentSections.csv")
    if not rows:
        return
    log.info(f"导入 Section 节点：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:Section {uid: r.section_uid})
            SET n.title        = r.title_clean,
                n.file_uid     = r.file_uid,
                n.layer_key    = r.layer_key,
                n.summary      = r.summary,
                n.text_json    = r.text_json,
                n.tables_json  = r.tables_json,
                n.lists_json   = r.lists_json,
                n.codes_json   = r.codes_json,
                n.others_json  = r.others_json,
                n.namespace    = r.namespace
            """,
            rows=batch,
        )


def import_doc_apis(session):
    rows = read_csv("DocAPIs.csv")
    if not rows:
        return
    log.info(f"导入 API 节点：{len(rows)} 条")
    for row in rows:
        row["since_int"] = int(row["since"]) if (row.get("since") or "").strip() else None
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:API {uid: r.api_uid})
            SET n.name             = r.title,
                n.summary          = r.summary,
                n.api_kind         = r.api_kind,
                n.layer_key        = r.layer_key,
                n.file_uid         = r.file_uid,
                n.source_section   = r.source_section_uid,
                n.text_json        = r.text_json,
                n.params_json      = r.params_json,
                n.returns_json     = r.returns_json,
                n.error_codes_json = r.error_codes_json,
                n.other_tables_json = r.other_tables_json,
                n.lists_json       = r.lists_json,
                n.codes_json       = r.codes_json,
                n.others_json      = r.others_json,
                n.since            = r.since_int,
                n.namespace        = r.namespace
            """,
            rows=batch,
        )


def import_doc_attributes(session):
    rows = read_csv("DocAttributes.csv")
    if not rows:
        return
    log.info(f"导入 Attribute 节点：{len(rows)} 条")
    for row in rows:
        row["since_int"] = int(row["since"]) if (row.get("since") or "").strip() else None
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:Attribute {uid: r.attribute_uid})
            SET n.name        = r.title,
                n.summary     = r.summary,
                n.file_uid    = r.file_uid,
                n.layer_key   = r.layer_key,
                n.text_json   = r.text_json,
                n.tables_json = r.tables_json,
                n.lists_json  = r.lists_json,
                n.codes_json  = r.codes_json,
                n.others_json = r.others_json,
                n.since       = r.since_int,
                n.namespace   = r.namespace
            """,
            rows=batch,
        )


def import_doc_events(session):
    rows = read_csv("DocEvents.csv")
    if not rows:
        return
    log.info(f"导入 Event 节点：{len(rows)} 条")
    for row in rows:
        row["since_int"] = int(row["since"]) if (row.get("since") or "").strip() else None
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:Event {uid: r.event_uid})
            SET n.name        = r.title,
                n.summary     = r.summary,
                n.file_uid    = r.file_uid,
                n.layer_key   = r.layer_key,
                n.text_json   = r.text_json,
                n.tables_json = r.tables_json,
                n.lists_json  = r.lists_json,
                n.codes_json  = r.codes_json,
                n.others_json = r.others_json,
                n.since       = r.since_int,
                n.namespace   = r.namespace
            """,
            rows=batch,
        )


def import_doc_types(session):
    rows = read_csv("DocTypes.csv")
    if not rows:
        return
    log.info(f"导入 Type 节点：{len(rows)} 条")
    for row in rows:
        row["since_int"] = int(row["since"]) if (row.get("since") or "").strip() else None
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:Type {uid: r.type_uid})
            SET n.name             = r.title,
                n.summary          = r.summary,
                n.file_uid         = r.file_uid,
                n.layer_key        = r.layer_key,
                n.text_json        = r.text_json,
                n.properties_json  = r.properties_json,
                n.enum_values_json = r.enum_values_json,
                n.other_tables_json = r.other_tables_json,
                n.lists_json       = r.lists_json,
                n.codes_json       = r.codes_json,
                n.others_json      = r.others_json,
                n.since            = r.since_int,
                n.namespace        = r.namespace
            """,
            rows=batch,
        )


def import_doc_examples(session):
    rows = read_csv("DocExamples.csv")
    if not rows:
        return
    log.info(f"导入 Example 节点：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:Example {uid: r.example_uid})
            SET n.title    = r.title,
                n.name     = r.title,
                n.file_uid = r.file_uid,
                n.layer_key = r.layer_key,
                n.summary  = left(r.summary, 240),
                n.code     = r.code,
                n.language = r.language,
                n.namespace = r.namespace
            """,
            rows=batch,
        )


def import_doc_error_codes(session):
    rows = read_csv("DocErrorCodes.csv")
    if not rows:
        return
    log.info(f"导入 ErrorCode 节点：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:ErrorCode {uid: r.error_uid})
            SET n.code     = r.code,
                n.name     = r.code,
                n.message  = r.message,
                n.summary  = left(r.message, 240),
                n.file_uid = r.file_uid,
                n.layer_key = r.layer_key,
                n.namespace = r.namespace
            """,
            rows=batch,
        )


def import_doc_modules(session):
    rows = read_csv("DocModules2Import.csv")
    if not rows:
        return
    log.info(f"导入 Module 节点：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:Module {uid: r.module_uid})
            SET n.code     = r.code,
                n.file_uid = r.file_uid,
                n.layer_key = r.layer_key,
                n.namespace = r.namespace
            """,
            rows=batch,
        )


def import_attribute_items(session):
    """Import ATTRIBUTE_ITEM nodes from ContentNodes.csv."""
    rows = read_csv("ContentNodes.csv")
    if not rows:
        return
    attr_items = [r for r in rows if r.get("node_type", "").strip() == "ATTRIBUTE_ITEM"]
    if not attr_items:
        return
    log.info(f"导入 AttributeItem 节点：{len(attr_items)} 条")
    for batch in batched(attr_items, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MERGE (n:AttributeItem {uid: r.uid})
            SET n.name     = r.name,
                n.file_uid = r.file_uid,
                n.layer_key = r.layer_key,
                n.payload  = r.payload_json,
                n.namespace = r.namespace
            """,
            rows=batch,
        )


def backfill_import_from_modules(session):
    """Parse import statements from Module.code and backfill import_kind / import_from.

    A custom component library goes through the register_lib, build_layered_graph,
    and neo4j_import chain: its "import module" sections become Module nodes whose
    code field holds the full import statement, for example
    "import { X } from '@ohos.vcl.VariantAdapters'". The matching DocEntity rows,
    however, never get import_kind or import_from set. Official components get them
    from graph_gap_backfill, which reads the .d.ts index, but a custom library has no
    such step. The retrieval layer's _node_context renders the import hint from a
    DocEntity's import_kind and import_from, so when they are missing the model
    cannot see the import path and has to guess.

    This pass extracts import_from (the module path inside the quotes) from
    Module.code with a regex and backfills it onto the Module node itself and onto
    the DocEntity linked through HAS_MODULE, together with that entity's
    API/Event/Type children. Official components are unaffected because their
    Module.code is empty and the query skips them.
    """
    import re as _re

    # Read Module nodes and parse the from '...' part of their code
    rows = session.run(
        "MATCH (m:Module) WHERE m.code IS NOT NULL AND m.code <> '' "
        "AND COALESCE(m.import_from, '') = '' "
        "RETURN m.uid AS uid, m.code AS code"
    )
    updates = []
    for r in rows:
        code = r["code"] or ""
        m = _re.search(r"from\s+['\"]([^'\"]+)['\"]", code)
        if not m:
            continue
        updates.append((r["uid"], m.group(1)))

    if not updates:
        log.info("回填 import_from：无待回填的 Module 节点")
        return

    log.info(f"回填 import_from：{len(updates)} 个 Module 节点")
    for uid, imp_from in updates:
        # 1. Backfill the Module node itself
        session.run(
            "MATCH (m:Module {uid: $uid}) SET m.import_kind = 'module', m.import_from = $imp",
            uid=uid, imp=imp_from,
        )
        # 2. Backfill the linked DocEntity (the owner end of the HAS_MODULE edge)
        session.run(
            "MATCH (c:DocEntity)-[:HAS_MODULE]->(m:Module {uid: $uid}) "
            "SET c.import_kind = 'module', c.import_from = $imp",
            uid=uid, imp=imp_from,
        )
        # 3. Propagate to the DocEntity's API/Event/Type children (as official fix_import_form)
        session.run(
            "MATCH (c:DocEntity)-[:HAS_MODULE]->(m:Module {uid: $uid}) "
            "MATCH (c)-[:HAS_API|HAS_EVENT|HAS_TYPE]->(x) "
            "WHERE x.import_kind IS NULL "
            "SET x.import_kind = 'module', x.import_from = $imp",
            uid=uid, imp=imp_from,
        )


# ── Relationship import ─────────────────────────────────────────────────

def import_structure_edges(session):
    rows = read_csv("StructureEdges.csv")
    if not rows:
        return
    log.info(f"导入结构层关系：{len(rows)} 条")
    for batch in batched(rows, BATCH_SIZE):
        session.run(
            """
            UNWIND $rows AS r
            MATCH (a {uid: r.from_uid})
            MATCH (b {uid: r.to_uid})
            MERGE (a)-[:CONTAINS]->(b)
            """,
            rows=batch,
        )


# Relationship types allowed in the content layer; kept in sync with build_layered_graph.py
ALLOWED_CONTENT_REL_TYPES = frozenset({
    "DESCRIBES",
    "HAS_SECTION",
    "HAS_MODULE",
    "HAS_TYPE",
    "HAS_EXAMPLE",
    "HAS_API",
    "MAY_THROW",
    "HAS_EVENT",
    "HAS_INSTANCE",
    "HAS_ATTRIBUTE",
    "HAS_DETAIL",
})


def import_content_edges(session):
    rows = read_csv("ContentEdges.csv")
    if not rows:
        return
    log.info(f"导入内容层关系：{len(rows)} 条，按类型分批...")

    # Group edges by relationship type
    by_type: dict[str, list] = {}
    for r in rows:
        by_type.setdefault(r["edge_type"], []).append(r)

    for rel_type, rel_rows in by_type.items():
        if rel_type not in ALLOWED_CONTENT_REL_TYPES:
            log.warning(f"  跳过未知关系类型（不在白名单）：{rel_type}")
            continue
        log.info(f"  {rel_type}: {len(rel_rows)} 条")
        # rel_type passed the allowlist check, so interpolating it into the Cypher string is safe
        cypher = f"""
            UNWIND $rows AS r
            MATCH (a {{uid: r.from_uid}})
            MATCH (b {{uid: r.to_uid}})
            MERGE (a)-[:{rel_type}]->(b)
        """
        for batch in batched(rel_rows, BATCH_SIZE):
            session.run(cypher, rows=batch)


# ── Verification ──────────────────────────────────────────────────────────

def verify(session):
    result = session.run(
        "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS cnt ORDER BY cnt DESC"
    )
    log.info("=== 导入验证 ===")
    total = 0
    for record in result:
        log.info(f"  {record['label']:20s}: {record['cnt']}")
        total += record["cnt"]
    log.info(f"  {'合计':20s}: {total}")


# ── Main flow ────────────────────────────────────────────────────────────

def wait_for_neo4j(driver, retries=30, delay=5):
    """Wait for Neo4j to become reachable, since Docker startup is delayed."""
    for i in range(retries):
        try:
            driver.verify_connectivity()
            log.info("Neo4j 连接成功")
            return
        except Exception as e:
            log.warning(f"Neo4j 尚未就绪（{i+1}/{retries}）：{e}")
            time.sleep(delay)
    raise RuntimeError("Neo4j 连接超时，放弃导入")


def main():
    log.info(f"连接 Neo4j：{NEO4J_URI}")
    log.info(f"CSV 目录：{CSV_DIR}")

    if not CSV_DIR.exists():
        raise FileNotFoundError(f"CSV 目录不存在：{CSV_DIR}")

    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASS))
    wait_for_neo4j(driver)

    with driver.session() as session:
        # 1. Set up the schema
        setup_schema(session)

        # 2. Import nodes; order matters, upper layers before lower ones
        import_structure_nodes(session)
        import_doc_files(session)
        import_doc_entities(session)
        import_content_sections(session)
        import_doc_apis(session)
        import_doc_attributes(session)
        import_doc_events(session)
        import_doc_types(session)
        import_doc_examples(session)
        import_doc_error_codes(session)
        import_doc_modules(session)
        import_attribute_items(session)

        # 3. Import relationships
        import_structure_edges(session)
        import_content_edges(session)

        # 3.5 Backfill import_kind/import_from; this needs the HAS_MODULE edges to exist
        backfill_import_from_modules(session)

        # 4. Verify
        verify(session)

    driver.close()
    log.info("Neo4j 导入完成")


if __name__ == "__main__":
    main()
