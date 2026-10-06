"""
Enhanced graph retriever: knowledge-graph recall driven by query intent, multiple
keywords, and structured filters.

Beyond the original GraphRetriever, it adds:
1. Parallel multi-keyword full-text search (each entry of graph_keywords is searched
   and the results are merged)
2. Node-type filtering (only node types relevant to the intent are searched)
3. Layer filtering (only the Component layer or the API layer)
4. Exact entity-name matching (entity names extracted from graph_keywords are matched
   exactly first)
5. Two-hop expansion (intents such as examples and error codes need cross-node
   association)
6. Intent-based result reranking
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Set

log = logging.getLogger(__name__)

_JSON_COLS = (
    'text_json', 'tables_json', 'params_json', 'returns_json', 'error_codes_json',
    'other_tables_json', 'properties_json', 'enum_values_json',
    'lists_json', 'codes_json', 'others_json',
)


def _render_value(v):
    # render dict as key: value lines, list item per line, others as str
    if v is None:
        return ''
    if isinstance(v, dict):
        return '\n'.join(f'{k}: {_render_value(x)}' for k, x in v.items())
    if isinstance(v, list):
        return '\n'.join(_render_value(x) for x in v)
    return str(v)


def _node_context(row):
    # assemble rich node context: name + import hint + common hint + summary + json cols
    parts = []
    name = row.get('name') or ''
    if name:
        parts.append(name)
    node_type = str(row.get('node_type') or row.get('labels') or '').lower()
    # import-form hint: global means no import needed; module gives the import statement.
    # Rendered only for importable node types; attribute/event children use the owner name
    # in place of their own.
    ikind = (row.get('import_kind') or '').strip()
    if ikind and node_type in ('docentity', 'type', 'api', 'event'):
        frm = (row.get('import_from') or '').strip()
        owner = (row.get('owner_name') or '').strip()
        if ikind == 'global':
            parts.append(f'[import] {owner or name} 是全局声明，无需 import')
        elif ikind == 'module' and frm:
            imp_name = owner or (name if not re.search(r"[\((']", name) else '')
            if imp_name:
                parts.append(f"[import] 需 import：import {{ {imp_name} }} from '{frm}'")
            else:
                parts.append(f'[import] 需 import（模块：{frm}）')
        elif ikind == 'module':
            parts.append('[import] 需 import（来源见官方文档「导入模块」章节）')
    # common-attribute hint
    if node_type == 'commonattribute':
        parts.append(f'[通用属性] {name} 是通用属性，多数组件可直接挂载使用，具体以组件文档为准')
    summary = row.get('summary') or ''
    if summary:
        parts.append(summary)
    for col in _JSON_COLS:
        raw = row.get(col) or ''
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            data = raw
        label = col.replace('_json', '')
        parts.append(f'{label}:\n' + _render_value(data))
    code = row.get('code') or ''
    if code:
        parts.append('code:\n' + code)
    message = row.get('message') or ''
    if message:
        parts.append('message:\n' + message)
    return '\n\n'.join(p for p in parts if p)


class EnhancedGraphRetriever:
    """
    Enhanced graph retriever.

    Relation to the original GraphRetriever:
    - reuses the same Neo4j connection parameters and initialization
    - adds retrieve_with_understanding() (accepts a query-understanding result)
    - keeps the original retrieve() so it can replace GraphRetriever seamlessly
    """

    def __init__(
        self,
        neo4j_uri: str,
        neo4j_username: str,
        neo4j_password: str,
        max_hops: int = 1,
        top_k: int = 5,
        target_api_version: int = 0,
    ):
        self.uri = neo4j_uri
        self.username = neo4j_username
        self.password = neo4j_password
        # Association expansion is a fixed single hop (see _get_expand_types). Only two
        # values are meaningful: >=1 expands one hop, 0 does not expand; multi-hop
        # expansion has been removed.
        self.max_hops = max_hops
        self.top_k = top_k
        # Target SDK API version: interfaces with since > target are down-weighted and flagged
        self.target_api_version = target_api_version
        self.driver = None

    async def initialize(self) -> None:
        """Open the Neo4j connection"""
        from neo4j import GraphDatabase

        log.info(f"连接 Neo4j：{self.uri}")
        self.driver = GraphDatabase.driver(
            self.uri, auth=(self.username, self.password)
        )
        self.driver.verify_connectivity()
        log.info("增强版图谱检索器就绪")

    async def close(self) -> None:
        if self.driver:
            self.driver.close()
            self.driver = None

    # ── Original interface (kept compatible)────────────────────────

    async def retrieve(self, query: str, max_hops: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Compatible with the original GraphRetriever interface.
        Turns the query string directly into a single-keyword search.
        """
        if not self.driver:
            log.error("图谱检索器未初始化")
            return []

        try:
            with self.driver.session() as session:
                entities = self._fulltext_search(session, query, node_types=[], layer_keys=[])
                return self._expand_and_collect(
                    session, entities, expand=self.max_hops >= 1
                )
        except Exception as e:
            log.error(f"图谱检索失败：{e}")
            return []

    # ── Enhanced interface (takes the understanding result)─────

    async def retrieve_with_understanding(
        self,
        understanding,  # the query-understanding result (no type annotation, to avoid a circular import)
        max_hops: int | None = None,
        namespaces: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Multi-path knowledge-graph recall over the query-understanding result; returns
        the fused, de-duplicated list.

        Recall strategy:
        Step 1: exact entity matching (an exact name query for each recognized entity)
        Step 2: multi-keyword full-text search (the graph_keywords list searched in
                parallel and merged)
        Step 3: node-type filtering (filter_node_types narrows the range)
        Step 4: association expansion (fixed single hop; max_hops=0 disables it)
        Step 5: intent reranking (the most relevant node types first)
        """
        from src.retriever.query_understanding import QueryIntent

        if not self.driver:
            log.error("图谱检索器未初始化")
            return []

        try:
            with self.driver.session() as session:
                all_entities: List[Dict] = []
                seen_uids: Set[str] = set()

                # ── Step 0: exact numeric match for error codes (error_code intent only)
                # Error-code queries often contain a 6-digit number (120006/106103);
                # full-text tokenization is weak on bare digits, so a regex extracts the
                # digit string and matches ErrorCode node names exactly or by prefix.
                if understanding.intent == QueryIntent.ERROR_CODE:
                    code_hits = self._error_code_lookup(session, understanding.original_query)
                    for hit in code_hits:
                        uid = hit.get("uid", "")
                        if uid and uid not in seen_uids:
                            seen_uids.add(uid)
                            hit["match_type"] = "error_code"
                            all_entities.append(hit)

                # ── Step 1: exact entity matching (locate the bearer node by entity kind, not bound by the intent filter)
                # Entity names are usually component/API names, and their bearer node is a
                # DocEntity/API/Type etc. rather than the intent's filtered type. Using
                # filter_node_types directly (e.g. ['Event'] for event_query) would filter
                # out a component entity like List, so the component could not be located
                # and expansion would return another component's event/attribute.
                _KIND_TO_BEARER = {
                    "component": ["DocEntity", "Section"],
                    "api": ["API", "DocEntity"],
                    "type": ["Type", "DocEntity"],
                    # CommonAttribute: the common-attribute node that lets an
                    # attribute query such as "Column width" reach the bearer node
                    "attribute": ["Attribute", "AttributeItem", "CommonAttribute", "DocEntity"],
                    "event": ["Event", "DocEntity"],
                    "module": ["Module", "DocEntity"],
                }
                for ent in understanding.entities[:3]:
                    # Exact matching a module entity (e.g. @ohos.vcl.SixthVisualVariants)
                    # always fails: a Module node's name is the full import line
                    # ("import { X } from '@ohos.vcl.Y'"), never the bare specifier.
                    # Skipping it avoids wasting one of the entities[:3] exact-match
                    # slots (otherwise the real component entity falls past third place
                    # and its exact hit is lost).
                    if ent.kind == "module":
                        continue
                    bearer_types = _KIND_TO_BEARER.get(ent.kind, ["DocEntity", "API", "Type"])
                    exact_hits = self._exact_name_search(
                        session,
                        name=ent.name,
                        node_types=bearer_types,
                        layer_keys=understanding.filter_layer_keys,
                        namespaces=namespaces,
                        preferred_namespaces=understanding.preferred_namespaces,
                    )
                    for hit in exact_hits:
                        uid = hit.get("uid", "")
                        if uid and uid not in seen_uids:
                            seen_uids.add(uid)
                            hit["match_type"] = "exact"
                            hit["score"] = min(hit.get("score", 0.8) + 0.15, 1.0)
                            all_entities.append(hit)

                # ── Step 2: multi-keyword full-text search
                for keyword in understanding.graph_keywords[:6]:
                    hits = self._fulltext_search(
                        session,
                        query=keyword,
                        node_types=understanding.filter_node_types,
                        layer_keys=understanding.filter_layer_keys,
                        namespaces=namespaces,
                    )
                    for hit in hits:
                        uid = hit.get("uid", "")
                        if uid and uid not in seen_uids:
                            seen_uids.add(uid)
                            hit["match_type"] = "fulltext"
                            all_entities.append(hit)
                        elif uid in seen_uids:
                            # Several keywords hit the same entity -> boost its score
                            for existing in all_entities:
                                if existing.get("uid") == uid:
                                    existing["score"] = min(existing.get("score", 0.5) + 0.05, 1.0)
                                    break

                # No entity matched; fall back to the original query
                if not all_entities:
                    fallback_hits = self._fulltext_search(
                        session,
                        query=understanding.original_query,
                        node_types=[],
                        layer_keys=[],
                        namespaces=namespaces,
                    )
                    for hit in fallback_hits:
                        uid = hit.get("uid", "")
                        if uid and uid not in seen_uids:
                            seen_uids.add(uid)
                            all_entities.append(hit)

                if not all_entities:
                    return []

                # ── Step 3 & 4: expand associated nodes
                # Expansion is a fixed single hop (multi-hop has been removed; see
                # _get_expand_types); max_hops is only a switch: 0 disables expansion and
                # any other value means a single hop.
                if max_hops is not None and max_hops > 1:
                    log.debug("max_hops=%s 已忽略：图谱扩展固定单跳", max_hops)
                expand_types = self._get_expand_types(understanding.intent)
                results = self._expand_and_collect(
                    session,
                    entities=all_entities[: self.top_k * 2],
                    expand=(max_hops is None or max_hops >= 1),
                    expand_types=expand_types,
                    existing_uids=seen_uids,
                )

                # ── Step 5: intent reranking
                results = self._rerank_by_intent(results, understanding)

                # ── Step 6: target API version down-weighting (flag interfaces with since > target)
                results = self._apply_version_policy(results)

                log.debug(
                    f"增强图谱检索：实体={len(all_entities)}，"
                    f"扩展后={len(results)}，"
                    f"意图={understanding.intent.value}"
                )
                return results[: self.top_k * 2]  # return extra candidates for the fusion layer to filter

        except Exception as e:
            log.error(f"增强图谱检索失败：{e}")
            return []

    # ── Search sub-methods────────────────────────────────────────────────

    def _fulltext_search(
        self,
        session,
        query: str,
        node_types: List[str],
        layer_keys: List[str],
        namespaces: Optional[List[str]] = None,
    ) -> List[Dict]:
        """
        Full-text index search with node-type, layer, and namespace filtering.

        An empty node_types does not filter by type (searches every indexed node).
        A non-empty namespaces searches those namespaces only (e.g. ['custom:advanced_ui']);
        note that queryNodes' limit truncates by Lucene score before the WHERE clause, so
        narrow filters need a larger limit.
        """
        safe_query = self._escape_fulltext(query)
        if not safe_query:
            return []

        # Build the filter clauses (WITH...WHERE rather than a bare WHERE, to avoid clause issues after CALL)
        filter_clauses = []
        if node_types:
            type_checks = " OR ".join(f"n:{t}" for t in node_types)
            filter_clauses.append(f"({type_checks})")
        if layer_keys:
            layer_list = "[" + ", ".join(f'"{k}"' for k in layer_keys) + "]"
            filter_clauses.append(f"COALESCE(n.layer_key, '') IN {layer_list}")
        if namespaces:
            ns_list = "[" + ", ".join(f'"{k}"' for k in namespaces) + "]"
            filter_clauses.append(f"COALESCE(n.namespace, 'official') IN {ns_list}")

        filter_str = ("WHERE " + " AND ".join(filter_clauses)) if filter_clauses else ""

        # Normalize the raw Lucene score to [0,1] so it can be fused with the vector
        # side's score (1-dist)
        # The full-text index covers: DocEntity|Section|API|Attribute|Event|Type|Example|ErrorCode|Module|Instance|AttributeItem
        cypher = f"""
        CALL db.index.fulltext.queryNodes('entity_search', $q, {{limit: $k}})
        YIELD node AS n, score
        WITH n, score
        {filter_str}
        RETURN
            COALESCE(n.uid, '') AS uid,
            COALESCE(n.name, n.title, '') AS name,
            COALESCE(n.summary, '') AS summary,
            COALESCE(n.text_json, '') AS text_json,
            COALESCE(n.tables_json, '') AS tables_json,
            COALESCE(n.params_json, '') AS params_json,
            COALESCE(n.returns_json, '') AS returns_json,
            COALESCE(n.error_codes_json, '') AS error_codes_json,
            COALESCE(n.other_tables_json, '') AS other_tables_json,
            COALESCE(n.properties_json, '') AS properties_json,
            COALESCE(n.enum_values_json, '') AS enum_values_json,
            COALESCE(n.lists_json, '') AS lists_json,
            COALESCE(n.codes_json, '') AS codes_json,
            COALESCE(n.others_json, '') AS others_json,
            COALESCE(n.code, '') AS code,
            COALESCE(n.message, '') AS message,
            COALESCE(n.import_kind, '') AS import_kind,
            COALESCE(n.import_from, '') AS import_from,
            COALESCE(n.owner_name, '') AS owner_name,
            COALESCE(n.since, 0) AS since,
            COALESCE(n.layer_key, '') AS layer_key,
            COALESCE(n.namespace, 'official') AS namespace,
            COALESCE(n.file_uid, '') AS file_uid,
            labels(n)[0] AS node_type,
            score
        ORDER BY score DESC
        """
        try:
            # With a narrow namespace filter, enlarge the limit so official results do not push out custom hits before the WHERE clause
            k = self.top_k * 6 if namespaces else self.top_k * 3
            result = session.run(cypher, q=safe_query, k=k)
            rows = [dict(r) for r in result]
            # Normalize the raw Lucene score to [0,1): 1 - exp(-raw/3)
            # raw=6 -> 0.86, raw=3 -> 0.63, raw=1 -> 0.28, preserving separation in the
            # same range as the vector side's 1-dist
            for r in rows:
                raw = r.get("score") or 0.0
                r["score"] = 1.0 - pow(2.718281828, -raw / 3.0)
            return rows
        except Exception as e:
            log.warning(f"全文检索失败（{e}），尝试模糊匹配")
            return self._fuzzy_name_search(session, query, node_types, layer_keys)

    def _exact_name_search(
        self,
        session,
        name: str,
        node_types: List[str],
        layer_keys: List[str],
        namespaces: Optional[List[str]] = None,
        preferred_namespaces: Optional[List[str]] = None,
    ) -> List[Dict]:
        """
        Exact name matching (case-insensitive).
        Used first to locate recognized entities in the graph.
        With no node type given, it is limited to the node types the full-text index
        covers (DocEntity/API/Attribute/Event/Type/Example/ErrorCode), avoiding a
        whole-graph scan over unrelated nodes such as StructureNode and DocFile.
        """
        # Default to node types that hold semantic content (matching the entity_search
        # full-text index)
        # Actual graph labels: StructureNode/DocFile/DocEntity/Section/API/Attribute/AttributeItem/Event/Type/Example/ErrorCode/Module/Instance
        effective_types = node_types if node_types else ["DocEntity", "Section", "API", "Attribute", "AttributeItem", "CommonAttribute", "Event", "Type", "Example", "ErrorCode", "Module", "Instance"]
        type_checks = " OR ".join(f"n:{t}" for t in effective_types)
        where_parts = [
            f"({type_checks})",
            "toLower(COALESCE(n.name, n.title, '')) = toLower($name)",
        ]
        if layer_keys:
            layer_list = "[" + ", ".join(f'"{k}"' for k in layer_keys) + "]"
            where_parts.append(f"COALESCE(n.layer_key, '') IN {layer_list}")
        if namespaces:
            ns_list = "[" + ", ".join(f'"{k}"' for k in namespaces) + "]"
            where_parts.append(f"COALESCE(n.namespace, 'official') IN {ns_list}")

        # Explicit ordering for same-named components (official vs custom): the preferred
        # namespace first (done inside Cypher, so Python sorting cannot be cut off by
        # LIMIT)
        order_by = ""
        if preferred_namespaces:
            pref = preferred_namespaces[0]
            order_by = (
                " ORDER BY CASE WHEN COALESCE(n.namespace, 'official') = "
                f"'{pref}' THEN 0 ELSE 1 END"
            )

        cypher = f"""
        MATCH (n)
        WHERE {" AND ".join(where_parts)}
        RETURN
            COALESCE(n.uid, '') AS uid,
            COALESCE(n.name, n.title, '') AS name,
            COALESCE(n.summary, '') AS summary,
            COALESCE(n.text_json, '') AS text_json,
            COALESCE(n.tables_json, '') AS tables_json,
            COALESCE(n.params_json, '') AS params_json,
            COALESCE(n.returns_json, '') AS returns_json,
            COALESCE(n.error_codes_json, '') AS error_codes_json,
            COALESCE(n.other_tables_json, '') AS other_tables_json,
            COALESCE(n.properties_json, '') AS properties_json,
            COALESCE(n.enum_values_json, '') AS enum_values_json,
            COALESCE(n.lists_json, '') AS lists_json,
            COALESCE(n.codes_json, '') AS codes_json,
            COALESCE(n.others_json, '') AS others_json,
            COALESCE(n.code, '') AS code,
            COALESCE(n.message, '') AS message,
            COALESCE(n.import_kind, '') AS import_kind,
            COALESCE(n.import_from, '') AS import_from,
            COALESCE(n.owner_name, '') AS owner_name,
            COALESCE(n.since, 0) AS since,
            COALESCE(n.layer_key, '') AS layer_key,
            COALESCE(n.namespace, 'official') AS namespace,
            COALESCE(n.file_uid, '') AS file_uid,
            labels(n)[0] AS node_type,
            1.0 AS score
        {order_by}
        LIMIT $k
        """
        try:
            result = session.run(cypher, name=name, k=self.top_k)
            return [dict(r) for r in result]
        except Exception as e:
            log.warning(f"精确名称搜索失败（{e}）")
            return []

    def _error_code_lookup(self, session, query: str) -> List[Dict]:
        """
        Extract digit strings from the query and match ErrorCode node names exactly.
        An ErrorCode node's name is the error number itself (e.g. '106103'); full-text
        tokenization is weak on bare digits, so a direct name match is needed. A hit
        scores high (0.95).
        """
        codes = re.findall(r"\d{3,8}", query)
        if not codes:
            return []
        items: List[Dict] = []
        try:
            for code in codes[:3]:  # at most the first 3 digit strings
                cypher = """
                MATCH (n:ErrorCode)
                WHERE n.name = $code OR n.name STARTS WITH $code
                RETURN
                    COALESCE(n.uid, '') AS uid,
                    COALESCE(n.name, n.title, '') AS name,
                    COALESCE(n.summary, '') AS summary,
                    COALESCE(n.text_json, '') AS text_json,
                    COALESCE(n.tables_json, '') AS tables_json,
                    COALESCE(n.params_json, '') AS params_json,
                    COALESCE(n.returns_json, '') AS returns_json,
                    COALESCE(n.error_codes_json, '') AS error_codes_json,
                    COALESCE(n.other_tables_json, '') AS other_tables_json,
                    COALESCE(n.properties_json, '') AS properties_json,
                    COALESCE(n.enum_values_json, '') AS enum_values_json,
                    COALESCE(n.lists_json, '') AS lists_json,
                    COALESCE(n.codes_json, '') AS codes_json,
                    COALESCE(n.others_json, '') AS others_json,
                    COALESCE(n.code, '') AS code,
                    COALESCE(n.message, '') AS message,
                    COALESCE(n.layer_key, '') AS layer_key,
                    labels(n)[0] AS node_type
                LIMIT 5
                """
                result = session.run(cypher, code=code)
                for r in result:
                    uid = r.get("uid") or ""
                    if uid:
                        items.append({
                            "uid": uid,
                            "name": r.get("name", ""),
                            "summary": r.get("summary", ""),
                            "layer_key": r.get("layer_key", ""),
                            "node_type": r.get("node_type", "ErrorCode"),
                            "score": 0.95,
                            "message": r.get("message", ""),
                        })
        except Exception as e:
            log.warning(f"错误码查询失败（{e}）")
        return items

    def _fuzzy_name_search(
        self,
        session,
        query: str,
        node_types: List[str],
        layer_keys: List[str],
        namespaces: Optional[List[str]] = None,
    ) -> List[Dict]:
        """Fuzzy-match fallback for when the full-text index is unavailable."""
        where_parts = ["toLower(COALESCE(n.name, n.title, '')) CONTAINS toLower($q)"]
        # Same node types the entity_search full-text index covers
        node_labels = node_types if node_types else ["DocEntity", "Section", "API", "Attribute", "AttributeItem", "CommonAttribute", "Event", "Type", "Example", "ErrorCode", "Module", "Instance"]
        label_check = " OR ".join(f"n:{t}" for t in node_labels)
        where_parts.insert(0, f"({label_check})")
        if layer_keys:
            layer_list = "[" + ", ".join(f'"{k}"' for k in layer_keys) + "]"
            where_parts.append(f"COALESCE(n.layer_key, '') IN {layer_list}")
        if namespaces:
            ns_list = "[" + ", ".join(f'"{k}"' for k in namespaces) + "]"
            where_parts.append(f"COALESCE(n.namespace, 'official') IN {ns_list}")

        cypher = f"""
        MATCH (n)
        WHERE {" AND ".join(where_parts)}
        RETURN
            COALESCE(n.uid, '') AS uid,
            COALESCE(n.name, n.title, '') AS name,
            COALESCE(n.summary, '') AS summary,
            COALESCE(n.text_json, '') AS text_json,
            COALESCE(n.tables_json, '') AS tables_json,
            COALESCE(n.params_json, '') AS params_json,
            COALESCE(n.returns_json, '') AS returns_json,
            COALESCE(n.error_codes_json, '') AS error_codes_json,
            COALESCE(n.other_tables_json, '') AS other_tables_json,
            COALESCE(n.properties_json, '') AS properties_json,
            COALESCE(n.enum_values_json, '') AS enum_values_json,
            COALESCE(n.lists_json, '') AS lists_json,
            COALESCE(n.codes_json, '') AS codes_json,
            COALESCE(n.others_json, '') AS others_json,
            COALESCE(n.code, '') AS code,
            COALESCE(n.message, '') AS message,
            COALESCE(n.import_kind, '') AS import_kind,
            COALESCE(n.import_from, '') AS import_from,
            COALESCE(n.owner_name, '') AS owner_name,
            COALESCE(n.since, 0) AS since,
            COALESCE(n.layer_key, '') AS layer_key,
            COALESCE(n.namespace, 'official') AS namespace,
            labels(n)[0] AS node_type,
            0.3 AS score
        LIMIT $k
        """
        try:
            result = session.run(cypher, q=query, k=self.top_k * 2)
            return [dict(r) for r in result]
        except Exception as e:
            log.error(f"模糊匹配也失败：{e}")
            return []

    def _expand_and_collect(
        self,
        session,
        entities: List[Dict],
        expand: bool = True,
        expand_types: Optional[List[str]] = None,
        existing_uids: Optional[Set[str]] = None,
    ) -> List[Dict]:
        """
        Single-hop expansion of the retrieved entities, collecting associated nodes.

        Args:
            entities: the retrieved entities
            expand: whether to expand (False returns only the matched entities)
            expand_types: target node types for expansion (None means the defaults)
            existing_uids: uids already seen (used for de-duplication)
        """
        seen = set(existing_uids or set())
        results: List[Dict] = []

        for entity in entities:
            uid = entity.get("uid", "")
            if not uid:
                continue

            # Add the entity itself
            # Note: existing_uids only de-duplicates the expanded associated nodes; the
            # entity itself (found in Step 1/2) must be added unconditionally when it is
            # not already in results
            already_in_results = any(r["id"] == uid for r in results)
            if not already_in_results:
                results.append({
                    "id": uid,
                    "text": _node_context(entity)[:2000],
                    "title": entity.get("name", ""),
                    "type": (entity.get("node_type") or "entity").lower(),
                    "score": entity.get("score", 0.5),
                    "source": "graph",
                    "metadata": {
                        "uid": uid,
                        "layer_key": entity.get("layer_key", ""),
                        "namespace": entity.get("namespace") or "official",
                        "match_type": entity.get("match_type", "fulltext"),
                        "since": entity.get("since", 0),
                        "file_uid": entity.get("file_uid", ""),
                    },
                })
            # Add uid to seen so expanded nodes do not repeat
            seen.add(uid)

            if not expand:
                continue

            # Single-hop expansion: child score inherits the parent entity's score (fine-tuned by relation type inside _expand_one_hop)
            parent_score = entity.get("score", 0.5)
            expanded_1 = self._expand_one_hop(session, uid, expand_types, parent_score=parent_score)
            for item in expanded_1:
                if item["id"] not in seen:
                    seen.add(item["id"])
                    results.append(item)

        return results

    def _expand_one_hop(
        self,
        session,
        uid: str,
        expand_types: Optional[List[str]] = None,
        parent_score: float = 0.5,
    ) -> List[Dict]:
        """
        One-hop expansion: fetch an entity's associated nodes.

        A None expand_types uses the default expansion type set.
        A child score inherits the parent entity's score (x inherit) so expanded nodes
        rank in the same band as full-text/vector hits and low-scoring expansions are
        not pushed out of the top-k during fusion. inherit is fine-tuned by relation
        type.
        """
        if expand_types:
            type_filter = " OR ".join(f"n:{t}" for t in expand_types)
            # The nesting-constraint edge is always allowed: NESTED_IN's target is a
            # DocEntity, but the expand_types of intents like HOW_TO_USE exclude
            # DocEntity and would filter it out. NESTED_IN is passed explicitly so a
            # strong constraint such as "Path must nest in Shape" survives the intent
            # policy.
            type_filter = f"({type_filter}) OR type(r) = 'NESTED_IN'"
        else:
            # Default expansion types
            type_filter = (
                "n:DocEntity OR n:Section OR n:API OR n:Attribute OR n:AttributeItem "
                "OR n:Event OR n:Example OR n:Module OR n:Type OR n:ErrorCode OR n:Instance OR n:StructureNode"
            )

        cypher = f"""
        MATCH (e {{uid: $uid}})-[r]->(n)
        WHERE {type_filter}
        RETURN
            n.uid AS uid,
            COALESCE(n.title, n.name, '') AS name,
            CASE WHEN n.summary IS NULL OR n.summary = ''
                 THEN COALESCE(n.code, '') ELSE n.summary END AS summary,
            COALESCE(n.text_json, '') AS text_json,
            COALESCE(n.tables_json, '') AS tables_json,
            COALESCE(n.params_json, '') AS params_json,
            COALESCE(n.returns_json, '') AS returns_json,
            COALESCE(n.error_codes_json, '') AS error_codes_json,
            COALESCE(n.other_tables_json, '') AS other_tables_json,
            COALESCE(n.properties_json, '') AS properties_json,
            COALESCE(n.enum_values_json, '') AS enum_values_json,
            COALESCE(n.lists_json, '') AS lists_json,
            COALESCE(n.codes_json, '') AS codes_json,
            COALESCE(n.others_json, '') AS others_json,
            COALESCE(n.code, '') AS code,
            COALESCE(n.import_kind, '') AS import_kind,
            COALESCE(n.import_from, '') AS import_from,
            COALESCE(n.owner_name, '') AS owner_name,
            COALESCE(n.since, 0) AS since,
            labels(n)[0] AS node_type,
            type(r) AS rel_type,
            COALESCE(e.name, e.title, '') AS source_name,
            COALESCE(n.layer_key, '') AS layer_key,
            COALESCE(n.namespace, 'official') AS namespace,
            COALESCE(n.file_uid, '') AS file_uid
        LIMIT 12
        """
        try:
            result = session.run(cypher, uid=uid)
            items = []
            for r in result:
                node_uid = r.get("uid") or ""
                if not node_uid:
                    continue
                text = _node_context(r)[:2000]
                # Expanded-node score: inherits the parent entity's score (x inherit) so
                # expansions rank in the same band as full-text/vector hits and
                # low-scoring ones are not pushed out of the top-k during fusion. inherit
                # is fine-tuned by relation type.
                rel = (r.get("rel_type") or "").upper()
                if rel in ("HAS_API", "HAS_ATTRIBUTE", "HAS_EVENT", "HAS_TYPE", "HAS_EXAMPLE", "DEFINES", "CONTAINS_API"):
                    inherit = 0.6
                elif rel == "NESTED_IN":
                    # The nesting constraint is strong (e.g. Path must nest in Shape); give it the highest inherit weight
                    inherit = 0.7
                elif rel in ("CONTAINS", "CHILD_OF", "PART_OF", "BELONGS_TO"):
                    inherit = 0.45
                else:
                    inherit = 0.55
                node_score = min(1.0, parent_score * inherit)
                # Nesting constraint: render "X must nest inside Y" explicitly into the
                # text so the generation/repair LLM reads the direction directly rather
                # than two flat node names.
                # Edge direction (child)-[:NESTED_IN]->(parent):
                #   - e (the queried entity, the start of MATCH (e)-[r]->(n)) = child, its
                #     name comes from source_name
                #   - n (the associated node, the end of MATCH) = parent, its name from name
                if rel == "NESTED_IN":
                    child_name = (r.get("source_name") or "").strip()
                    parent_name = (r.get("name") or "").strip()
                    nest_hint = f"[嵌套约束] {child_name} 必须作为 {parent_name} 的子组件使用"
                    text = nest_hint + "\n" + text
                items.append({
                    "id": node_uid,
                    "text": text[:2000],
                    "title": r.get("name", ""),
                    "type": (r.get("node_type") or "section").lower(),
                    "score": node_score,
                    "source": "graph",
                    "metadata": {
                        "uid": node_uid,
                        "rel_type": r.get("rel_type", ""),
                        "parent_uid": uid,
                        "layer_key": r.get("layer_key", ""),
                        "namespace": r.get("namespace") or "official",
                        "since": r.get("since", 0),
                        "file_uid": r.get("file_uid", ""),
                    },
                })
            return items
        except Exception as e:
            log.warning(f"扩展实体 {uid} 失败：{e}")
            return []

    # ── Policy and reranking────────────────────────────────────────────

    @staticmethod
    def _get_expand_types(intent) -> Optional[List[str]]:
        """
        Decide the target node types for single-hop expansion from the query intent.

        Expansion is fixed at one hop (single-hop expansion); multi-hop expansion, once
        used for HOW_TO_USE / EXAMPLE_REQUEST / LAYOUT_RELATION, has been removed.
        Multi-hop pulled second-hop neighbors into the candidates whose parent score
        was repeatedly decayed by 0.7, so they never ranked high yet still crowded the
        top-k; measured single-hop and multi-hop retrieval were about equal, so
        everything is unified to a single hop.

        Returns:
            expand_types (None means _expand_one_hop's default type set)
        """
        from src.retriever.query_understanding import QueryIntent

        strategy_map = {
            # intent -> expansion node types
            QueryIntent.HOW_TO_USE:      ["Section", "Example", "API", "Attribute"],
            # API_SIGNATURE queries (parameters/signature/declaration form): attribute
            # tables, event callbacks, types, and examples are all parts of a signature.
            # Expanding only API/Section filtered out a custom library component's
            # Attribute / Event / Example, so a signature query returned no signature at
            # all and the model fell back to hand-writing the component.
            QueryIntent.API_SIGNATURE:   ["API", "Section", "Attribute", "AttributeItem", "Event", "Type", "Example"],
            QueryIntent.ATTRIBUTE_QUERY: ["Attribute", "AttributeItem", "Type", "Section"],
            QueryIntent.EVENT_QUERY:     ["Event", "Section"],
            QueryIntent.ERROR_CODE:      ["ErrorCode", "DocEntity", "Section", "API"],
            QueryIntent.EXAMPLE_REQUEST: ["Example", "Section"],
            QueryIntent.LAYOUT_RELATION: ["Attribute", "AttributeItem", "Section", "Example"],
            QueryIntent.CONCEPT_EXPLAIN: ["Section"],
            QueryIntent.UNKNOWN:         None,
        }
        return strategy_map.get(intent)

    @staticmethod
    def _rerank_by_intent(
        results: List[Dict],
        understanding,
    ) -> List[Dict]:
        """
        Rerank the retrieval results by intent.

        Rules:
        1. the node type that best matches the intent gets a bonus
        2. a node containing an entity name gets a bonus
        3. example nodes come first when needs_example=True
        """
        from src.retriever.query_understanding import QueryIntent

        # Intent-preferred node type -> bonus weight (keys lowercased, compared to node_type.lower())
        priority_types_bonus: dict = {
            QueryIntent.HOW_TO_USE:      {"example": 0.15, "section": 0.10, "docentity": 0.08},
            # API_SIGNATURE (parameters/signature/declaration form): attribute tables,
            # event callbacks, types, and examples are all parts of a signature.
            # Scoring only api/section let official "interface" docs (api +0.20) beat
            # the expanded Attribute/Event/Example nodes (inherit score 0.6), so a custom
            # library component's signature never reached the top-k. The signature nodes
            # get an equal bonus so they compete with api on the same level.
            QueryIntent.API_SIGNATURE:   {"api": 0.20, "attributeitem": 0.20, "attribute": 0.20, "event": 0.15, "type": 0.15, "example": 0.10, "section": 0.08},
            QueryIntent.ATTRIBUTE_QUERY: {"attributeitem": 0.25, "attribute": 0.20, "type": 0.15},
            QueryIntent.EVENT_QUERY:     {"event": 0.20},
            QueryIntent.ERROR_CODE:      {"errorcode": 0.25},
            QueryIntent.EXAMPLE_REQUEST: {"example": 0.30},
            QueryIntent.LAYOUT_RELATION: {"attribute": 0.15, "example": 0.10},
            QueryIntent.CONCEPT_EXPLAIN: {"docentity": 0.15, "section": 0.10},
        }
        bonus_map = priority_types_bonus.get(understanding.intent, {})
        entity_names_lower = {e.name.lower() for e in understanding.entities}

        for item in results:
            bonus = 0.0
            node_type = (item.get("type") or "").lower()

            # Node-type bonus
            for t_key, b in bonus_map.items():
                if t_key.lower() in node_type:
                    bonus += b
                    break

            # Entity-name match bonus
            item_title = (item.get("title") or "").lower()
            if any(name in item_title for name in entity_names_lower):
                bonus += 0.10

            # Example priority
            if understanding.needs_example and "example" in node_type:
                bonus += 0.20

            # Nesting-constraint priority: NESTED_IN is a strong constraint (e.g. Path
            # must nest in Shape) but scores nothing on the vector side and gets diluted
            # out of the top-k during fusion. An explicit bonus keeps the strong
            # constraint from being drowned by weakly related docentity nodes such as
            # generic interfaces or generic events.
            rel_type = ((item.get("metadata") or {}).get("rel_type") or "").upper()
            if rel_type == "NESTED_IN":
                bonus += 0.20

            item["score"] = min(1.0, item.get("score", 0.0) + bonus)

        return sorted(results, key=lambda x: x.get("score", 0), reverse=True)

    def _apply_version_policy(self, results: List[Dict]) -> List[Dict]:
        """Target SDK API version down-weighting: interfaces with since > target lose
        score and get a text warning.

        The graph mixes interfaces from several versions (8+/9+/.../24+), and the version
        information is scattered across name suffixes and summary text, so it cannot be
        filtered by target SDK. since is now a structured field: an interface above the
        target version (TARGET_API_VERSION, default 0 = off) is not hard-filtered (which
        could return nothing) but down-weighted to 0.3 with an explicit risk warning.
        """
        if not self.target_api_version:
            return results
        target = self.target_api_version
        for item in results:
            since = (item.get("metadata") or {}).get("since")
            if not since:
                continue
            try:
                since = int(since)
            except (TypeError, ValueError):
                continue
            if since > target:
                item["score"] = item.get("score", 0.5) * 0.3
                item["text"] = (
                    f"[版本提示] 该接口自 API {since} 引入，超出目标 SDK API {target}，"
                    "请勿直接使用（可查询替代接口）\n" + (item.get("text") or "")
                )
        return results

    # ── Utility methods───────────────────────────────────────────────────

    @staticmethod
    def _escape_fulltext(query: str) -> str:
        """Escape special characters for the Neo4j full-text index."""
        if not query:
            return ""
        # Neo4j Lucene special characters
        special_chars = r'+-&|!(){}[]^"~*?:\/'
        result = []
        for ch in query:
            if ch in special_chars:
                result.append("\\" + ch)
            else:
                result.append(ch)
        return "".join(result)
