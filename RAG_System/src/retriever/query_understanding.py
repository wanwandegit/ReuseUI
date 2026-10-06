"""
Query understanding: intent classification, query rewriting and graph keyword expansion.

The default interpreter is the rule layer and costs no model call. Setting
RAG_QU_LLM to 1 additionally enables the LLM interpreter (see the LLM layer
section below), which extracts the same fields more precisely; it stays off by
default because it turns a single query from milliseconds into tens of seconds.

Flow:
    raw user query
        │
        ├── IntentClassifier.classify()      -> intent type and confidence
        │
        ├── QueryTransformer.transform()     -> structured query object
        │     ├── extract target entity names (component / API)
        │     ├── extract attribute / method names of interest
        │     └── build the graph keyword list
        │
        └── QueryUnderstanding.run()         -> public entry point, returns UnderstandingResult

Usage (integrated in RAGSystem.query()):

    from retriever.query_understanding import QueryUnderstanding, build_llm_interpreter

    qu = QueryUnderstanding(llm_client=build_llm_interpreter())
    result = await qu.run(question)

    # retrieve from the graph with the expanded keywords
    graph_results = await self.graph.retrieve_with_understanding(result)
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

log = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
# Data structures
# ──────────────────────────────────────────────────────────────────────────────


class QueryIntent(str, Enum):
    """Query intent types"""

    # How to use a component (most common)
    HOW_TO_USE = "how_to_use"
    # Look up the parameters, return value and signature of an API / method
    API_SIGNATURE = "api_signature"
    # Look up a property (style / configuration / enum)
    ATTRIBUTE_QUERY = "attribute_query"
    # Look up an event (callback signature / trigger condition)
    EVENT_QUERY = "event_query"
    # Look up the meaning of an error code, and how to resolve it
    ERROR_CODE = "error_code"
    # Needs a complete code example
    EXAMPLE_REQUEST = "example_request"
    # Relationship between components / parent-child layout
    LAYOUT_RELATION = "layout_relation"
    # Concept explanation / "what is"
    CONCEPT_EXPLAIN = "concept_explain"
    # Cannot be classified
    UNKNOWN = "unknown"


@dataclass
class EntityMention:
    """An entity mentioned in the query"""

    name: str          # entity name (component name / API name), e.g. "Button", "getRectangleById"
    kind: str          # "component" | "api" | "attribute" | "event" | "type" | "module"
    raw_text: str      # the original text inside the query
    lib: str = ""      # matched custom component library namespace (e.g. "custom:advanced_ui"; empty means official)


@dataclass
class UnderstandingResult:
    """Query understanding result, used by downstream retrieval and generation"""

    # Original query
    original_query: str

    # Intent
    intent: QueryIntent
    intent_confidence: float          # 0~1

    # Entities
    entities: List[EntityMention]     # main entity list (highest priority first)

    # Expanded retrieval terms (used by the full-text index and vector retrieval)
    graph_keywords: List[str]         # keywords for the graph's full-text index
    vector_query: str                 # rewritten query for vector retrieval (more complete, less ambiguous)

    # Structured filters (optional, used in a Cypher WHERE clause)
    filter_node_types: List[str]      # node types to retrieve, e.g. ["API", "Attribute"]
    filter_layer_keys: List[str]      # layers to retrieve, e.g. ["Component"]

    # Whether a code example is needed
    needs_example: bool

    # Custom component library namespace (used to rank retrieval; empty means all, official priority unchanged)
    preferred_namespaces: List[str] = field(default_factory=list)

    # Whether this understanding actually used the LLM (False means rule layer only, or the LLM was skipped or failed and fell back)
    # Logging and diagnostics only; the fusion layer always weights equally and does not change weights from this.
    llm_used: bool = False

    # Debug info: the raw LLM response (non-empty only when llm_used=True)
    raw_llm_response: str = ""


# ──────────────────────────────────────────────────────────────────────────────
# Rule layer: lightweight local recognition (no LLM, fast; complements and backs up the LLM parse)
# ──────────────────────────────────────────────────────────────────────────────

# Common component names (PascalCase), used by the rule layer
_KNOWN_COMPONENTS = {
    "Button", "Text", "Image", "Column", "Row", "Stack", "Flex",
    "List", "Grid", "Scroll", "Tabs", "TabContent", "Navigator",
    "Input", "TextInput", "TextArea", "Toggle", "Checkbox", "Radio",
    "Slider", "Rating", "Select", "DatePicker", "TimePicker",
    "Dialog", "AlertDialog", "ActionSheet", "Menu", "MenuItem",
    "Progress", "LoadingProgress", "DataPanel",
    "Canvas", "XComponent", "Web",
    "RelativeContainer", "SideBarContainer", "WaterFlow",
    "Divider", "Blank", "Spacer",
    "Badge", "Chip", "Marquee", "Search", "Stepper",
    "Panel", "BottomTabBarItem",
    "NavDestination", "Navigation", "NavRouter",
    "ArcButton", "ArcList", "ArcSlider",
}

# Common API module names
_KNOWN_API_MODULES = {
    "UIContext", "ComponentUtils", "OverlayManager",
    "AtomicServiceBar", "ComponentSnapshot",
    "router", "promptAction", "animator",
    "mediaquery", "font", "measure",
}

# Intent keywords (Chinese and English), used by rule classification
_INTENT_RULES: List[Tuple[QueryIntent, List[str]]] = [
    (QueryIntent.HOW_TO_USE,       ["怎么用", "怎么使用", "如何使用", "怎么实现", "如何实现", "怎么写", "如何写", "how to use", "how to"]),
    (QueryIntent.API_SIGNATURE,    ["参数", "返回值", "签名", "接口", "方法签名", "声明形式", "声明", "导入", "import", "parameter", "return", "signature", "api"]),
    (QueryIntent.ATTRIBUTE_QUERY,  ["属性", "样式", "设置", "配置", "取值", "枚举", "attribute", "style", "property"]),
    (QueryIntent.EVENT_QUERY,      ["事件", "回调", "监听", "触发", "点击", "滑动", "event", "callback", "onclick", "onchange"]),
    (QueryIntent.ERROR_CODE,       ["错误码", "报错", "error code", "错误", "异常", "exception", "失败"]),
    (QueryIntent.EXAMPLE_REQUEST,  ["示例", "例子", "demo", "代码示例", "sample", "example", "展示", "演示"]),
    (QueryIntent.LAYOUT_RELATION,  ["布局", "嵌套", "父子", "对齐", "排列", "layout", "align", "flex", "grid"]),
    (QueryIntent.CONCEPT_EXPLAIN,  ["是什么", "什么是", "介绍", "概念", "what is", "explain", "definition"]),
]

# Intent -> preferred full-text node types
# Full-text index coverage: DocEntity|Section|API|Attribute|AttributeItem|Event|Type|Example|ErrorCode|Module|Instance
_INTENT_TO_NODE_TYPES: dict[QueryIntent, List[str]] = {
    QueryIntent.HOW_TO_USE:       ["DocEntity", "Example"],
    QueryIntent.API_SIGNATURE:    ["API", "DocEntity"],
    QueryIntent.ATTRIBUTE_QUERY:  ["Attribute", "AttributeItem", "Type"],
    QueryIntent.EVENT_QUERY:      ["Event"],
    QueryIntent.ERROR_CODE:       ["ErrorCode", "DocEntity"],
    QueryIntent.EXAMPLE_REQUEST:  ["Example"],
    QueryIntent.LAYOUT_RELATION:  ["DocEntity", "Attribute"],
    QueryIntent.CONCEPT_EXPLAIN:  ["DocEntity", "Section"],
    QueryIntent.UNKNOWN:          [],
}

# Intent -> LLM generation hint (used by rag_engine)
GEN_HINTS: dict[QueryIntent, str] = {
    QueryIntent.HOW_TO_USE:       "请给出使用步骤和完整的示例代码。",
    QueryIntent.API_SIGNATURE:    "请重点说明接口签名、参数类型和返回值。",
    QueryIntent.ATTRIBUTE_QUERY:  "请重点说明属性的类型、取值范围和默认值。",
    QueryIntent.EVENT_QUERY:      "请重点说明事件的回调函数签名和触发条件。",
    QueryIntent.ERROR_CODE:       "请解释错误码的含义并给出解决建议。",
    QueryIntent.EXAMPLE_REQUEST:  "请重点给出完整的、可运行的代码示例。",
    QueryIntent.LAYOUT_RELATION:  "请重点说明组件间的布局关系和嵌套规则。",
    QueryIntent.CONCEPT_EXPLAIN:  "请给出清晰的概念解释和适用场景。",
    QueryIntent.UNKNOWN:          "",
}


def _rule_classify_intent(query: str) -> Tuple[QueryIntent, float]:
    """
    Quickly classify intent with keyword rules.
    Returns (intent, confidence), where confidence reflects the match strength
    (0.5 to 0.8, while an LLM result is 0.9).
    """
    q_lower = query.lower()
    scores: dict[QueryIntent, int] = {}
    for intent, keywords in _INTENT_RULES:
        cnt = sum(1 for kw in keywords if kw in q_lower)
        if cnt > 0:
            scores[intent] = scores.get(intent, 0) + cnt

    if not scores:
        return QueryIntent.UNKNOWN, 0.3

    best_intent = max(scores, key=lambda k: scores[k])
    # Estimate confidence from the number of matches
    confidence = min(0.5 + scores[best_intent] * 0.1, 0.8)
    return best_intent, confidence


def _rule_extract_entities(query: str) -> List[EntityMention]:
    """
    Rule-layer entity extraction:
    1. Match known component names (case-sensitive PascalCase words)
    2. Match known API module names
    3. Match lower camelCase method names (e.g. getRectangleById)
    4. Match module names of the form @ohos.xxx
    """
    entities: List[EntityMention] = []
    seen: set[str] = set()

    def _add(name: str, kind: str, raw: str):
        if name not in seen:
            seen.add(name)
            entities.append(EntityMention(name=name, kind=kind, raw_text=raw))

    # 1. Known components (word-boundary match, so "Tabs" cannot match inside "VvCommunityBottomTabs")
    for comp in _KNOWN_COMPONENTS:
        if re.search(rf'\b{re.escape(comp)}\b', query):
            _add(comp, "component", comp)

    # 2. Known API modules
    for mod in _KNOWN_API_MODULES:
        if mod.lower() in query.lower():
            _add(mod, "api", mod)

    # 3. Lower camelCase method names (e.g. getRectangleById, getComponentUtils)
    camel_methods = re.findall(r'\b([a-z][a-zA-Z0-9]{2,})\b', query)
    for m in camel_methods:
        if len(m) > 3 and any(c.isupper() for c in m[1:]):
            _add(m, "api", m)

    # 4. @ohos.xxx module references
    ohos_mods = re.findall(r'(@ohos\.[a-zA-Z0-9_.]+)', query)
    for m in ohos_mods:
        _add(m, "module", m)

    # 5. Any PascalCase word (not matched to a known component)
    pascal_words = re.findall(r'\b([A-Z][a-zA-Z0-9]{2,})\b', query)
    for w in pascal_words:
        if w not in seen and w not in {"API", "ArkUI", "ArkTS", "HarmonyOS"}:
            _add(w, "component", w)  # conservatively treat it as a component

    return entities


def _build_graph_keywords(
    query: str,
    entities: List[EntityMention],
    intent: QueryIntent,
) -> List[str]:
    """
    Build the keyword list used by the graph's full-text index.
    Strategy:
    1. Entity names (highest priority)
    2. Technical terms in the query (stopwords removed)
    3. Intent-related semantic words
    """
    keywords: List[str] = []
    seen: set[str] = set()

    def _add_kw(kw: str):
        kw = kw.strip()
        if kw and kw not in seen and len(kw) > 1:
            seen.add(kw)
            keywords.append(kw)

    # 1. Entity names (most important)
    for ent in entities:
        _add_kw(ent.name)

    # 2. Intent semantic words
    intent_semantic: dict[QueryIntent, List[str]] = {
        QueryIntent.HOW_TO_USE:      ["示例", "使用"],
        QueryIntent.API_SIGNATURE:   ["接口", "参数", "返回值"],
        QueryIntent.ATTRIBUTE_QUERY: ["属性"],
        QueryIntent.EVENT_QUERY:     ["事件", "回调"],
        QueryIntent.ERROR_CODE:      ["错误码"],
        QueryIntent.EXAMPLE_REQUEST: ["示例", "代码"],
        QueryIntent.LAYOUT_RELATION: ["布局", "属性"],
        QueryIntent.CONCEPT_EXPLAIN: [],
    }
    for kw in intent_semantic.get(intent, []):
        _add_kw(kw)

    # 3. Extract technical nouns from the query (common stopwords removed)
    _stopwords = {
        "的", "了", "是", "在", "和", "有", "与", "对", "从", "或", "但",
        "如何", "怎么", "什么", "怎样", "为什么", "是否", "可以", "需要",
        "how", "what", "why", "can", "should", "use", "is", "are", "the",
        "a", "an", "to", "for", "in", "on", "at", "of",
    }
    # Extract Chinese terms (2 to 6 characters)
    cn_terms = re.findall(r'[\u4e00-\u9fff]{2,6}', query)
    for t in cn_terms:
        if t not in _stopwords:
            _add_kw(t)

    # Extract English technical words (2+ characters)
    en_terms = re.findall(r'[A-Za-z]{2,}', query)
    for t in en_terms:
        if t.lower() not in _stopwords and t not in {"ArkUI", "ArkTS"}:
            _add_kw(t)

    return keywords[:10]  # at most 10 keywords, to keep the full-text index from getting too broad


def _build_vector_query(
    query: str,
    entities: List[EntityMention],
    intent: QueryIntent,
) -> str:
    """
    Build a rewritten query for vector retrieval:
    rewrite a vague colloquial query into a more complete technical description so
    that vector similarity retrieval works better.
    """
    entity_names = " ".join(e.name for e in entities[:3]).strip()

    if entity_names:
        intent_prefix: dict[QueryIntent, str] = {
            QueryIntent.HOW_TO_USE:       f"如何使用 {entity_names} 组件",
            QueryIntent.API_SIGNATURE:    f"{entity_names} 接口参数返回值",
            QueryIntent.ATTRIBUTE_QUERY:  f"{entity_names} 属性配置",
            QueryIntent.EVENT_QUERY:      f"{entity_names} 事件回调",
            QueryIntent.ERROR_CODE:       f"{entity_names} 错误码",
            QueryIntent.EXAMPLE_REQUEST:  f"{entity_names} 示例代码",
            QueryIntent.LAYOUT_RELATION:  f"{entity_names} 布局属性",
            QueryIntent.CONCEPT_EXPLAIN:  f"{entity_names} 介绍说明",
            QueryIntent.UNKNOWN:          query,
        }
    else:
        # Insert no empty name when there is no entity; use the intent semantic prefix directly
        intent_prefix = {
            QueryIntent.HOW_TO_USE:       "组件使用方法示例",
            QueryIntent.API_SIGNATURE:    "接口参数返回值签名",
            QueryIntent.ATTRIBUTE_QUERY:  "属性配置取值范围",
            QueryIntent.EVENT_QUERY:      "事件回调触发条件",
            QueryIntent.ERROR_CODE:       "错误码含义解决方案",
            QueryIntent.EXAMPLE_REQUEST:  "示例代码",
            QueryIntent.LAYOUT_RELATION:  "布局属性嵌套关系",
            QueryIntent.CONCEPT_EXPLAIN:  "概念说明介绍",
            QueryIntent.UNKNOWN:          query,
        }

    prefix = intent_prefix.get(intent, query)
    # Merge the prefix with the original query (to avoid losing the original semantics)
    if prefix and prefix != query:
        return f"{prefix}\n{query}"
    return query


# ──────────────────────────────────────────────────────────────────────────────
# LLM layer: model-driven query understanding (optional, off by default)
# ──────────────────────────────────────────────────────────────────────────────
#
# The rule layer above is the default interpreter. Setting RAG_QU_LLM to 1 makes
# long queries additionally run an LLM that extracts the same fields more precisely
# (intent, entities, graph keywords, vector query, node-type filter, example need). It costs tens of seconds per query, so it is off by default.
#
# Reliability contract: LLM output is always treated as untrusted input. A JSON parse
# failure, a missing field or a wrong type falls back to the rule-layer result field by field; an exception also falls back and never aborts retrieval.

_LLM_SYSTEM_PROMPT = """你是一个文档检索专家，负责理解用户的查询意图。

请分析用户查询，以 JSON 格式返回以下信息（不要包含任何 markdown 代码块标记）：
{
  "intent": "<意图类型>",
  "intent_confidence": <0到1的浮点数>,
  "entities": [
    {"name": "<实体名>", "kind": "<component|api|attribute|event|type|module>", "raw_text": "<原文>"}
  ],
  "graph_keywords": ["<关键词1>", "<关键词2>"],
  "vector_query": "<重写后的检索查询>",
  "filter_node_types": ["<节点类型>"],
  "needs_example": <true|false>
}

意图类型枚举（选其一）：
- how_to_use: 询问如何使用某个组件或功能
- api_signature: 查询接口/方法的签名、参数、返回值
- attribute_query: 查询组件属性、样式、枚举值
- event_query: 查询事件回调
- error_code: 查询错误码含义
- example_request: 需要代码示例
- layout_relation: 布局/嵌套/排列相关
- concept_explain: 概念解释
- unknown: 无法归类

节点类型（filter_node_types 从以下选择，仅限全文索引 entity_search 覆盖的类型）：
DocEntity, API, Attribute, AttributeItem, Event, Type, Example, ErrorCode, Module, Instance, Section

graph_keywords 规则：
- 最多 8 个
- 优先包含实体名（组件名/API 名）
- 包含能缩小检索范围的关键词
- 不含无意义停用词

vector_query 规则：
- 重写为更完整的技术性描述句
- 包含提取到的实体名
- 长度 20~80 字"""

# Whitelist for filter_node_types, kept in sync with the prompt above and with the
# node types the full-text index actually covers. A type outside the whitelist (a hallucination) is dropped when the result is collected.
_ALLOWED_FILTER_NODE_TYPES = {
    "DocEntity", "API", "Attribute", "AttributeItem", "Event",
    "Type", "Example", "ErrorCode", "Module", "Instance", "Section",
}

# Queries shorter than this use the rule layer directly: the rules already suffice
# for a short query such as "Button 属性" and an extra model call is not worth it.
_LLM_QUERY_LENGTH_THRESHOLD = 15


def build_llm_interpreter():
    """Build the LLM interpreter client according to the RAG_QU_LLM switch; return
    None when it is off (the default).

    The returned object must provide `async generate(system_prompt, user_prompt) -> str`,
    implemented by Agent.claude_cli.client.ClaudeCLI (it goes through the project's
    single provider rather than starting another SDK client).

    The import is deferred: on the default (no-LLM) path this module never loads the
    Agent-side dependency.
    """
    from Agent.claude_cli.client import _cfg_bool, build_query_understanding_generator

    if not _cfg_bool("RAG_QU_LLM", False):
        return None
    return build_query_understanding_generator()


def _strip_code_fence(text: str) -> str:
    """Strip the markdown fence the model may add (the prompt forbids it, but does not guarantee it)."""
    text = text.strip()
    text = re.sub(r'^```[A-Za-z]*\s*', '', text)
    text = re.sub(r'\s*```$', '', text)
    return text.strip()


async def _llm_understand(query: str, llm_client) -> Optional[Tuple[dict, str]]:
    """Call the LLM for query understanding. Returns (parsed_dict, raw_text); returns
    None on any failure.

    A failure falls back to the rule layer, so the caller need not distinguish the
    failure reason.
    """
    try:
        raw = await llm_client.generate(_LLM_SYSTEM_PROMPT, f"用户查询：{query}")
    except Exception as e:
        log.warning("LLM 查询理解调用失败，回退规则层：%s", e)
        return None

    raw = _strip_code_fence(raw or "")
    if not raw:
        log.warning("LLM 查询理解返回空文本，回退规则层")
        return None

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        log.warning("LLM 查询理解 JSON 解析失败（%s），原文：%s", e, raw[:200])
        return None

    if not isinstance(parsed, dict):
        log.warning("LLM 查询理解返回非对象 JSON（%s），回退规则层", type(parsed).__name__)
        return None

    return parsed, raw


# ──────────────────────────────────────────────────────────────────────────────
# Main interface
# ──────────────────────────────────────────────────────────────────────────────


class QueryUnderstanding:
    """
    Main query-understanding class.

    Two modes:
    1. Rules only (no LLM, default): no model call, suited to short queries and
       latency-sensitive paths
    2. Rules plus LLM: more accurate for longer queries, suited to complex or
       ambiguous queries (must be enabled explicitly)

    Example:
        qu = QueryUnderstanding(custom_components={"Chip": "custom:advanced_ui"})
        result = await qu.run("Button 的 onClick 事件怎么用？")

        # enable the LLM layer (off by default, needs RAG_QU_LLM=1)
        qu = QueryUnderstanding(llm_client=build_llm_interpreter())
    """

    def __init__(
        self,
        custom_components: Optional[dict] = None,
        llm_client=None,
        use_llm: bool = True,
        llm_query_length_threshold: int = _LLM_QUERY_LENGTH_THRESHOLD,
    ):
        """
        Args:
            custom_components: registry of custom components, {component name: namespace} (e.g. {"Chip": "custom:advanced_ui"})
            llm_client: LLM interpreter client (the return value of build_llm_interpreter()); None means rule layer only
            use_llm: whether the LLM layer may be used (still needs an llm_client to take effect)
            llm_query_length_threshold: only run the LLM once the query reaches this length (rules suffice for short queries)
        """
        self.custom_components = custom_components or {}
        self.llm_client = llm_client
        self.use_llm = bool(use_llm and llm_client is not None)
        self.llm_threshold = llm_query_length_threshold

    async def run(self, query: str, allow_llm: bool = True) -> UnderstandingResult:
        """
        Run query understanding and return an UnderstandingResult.

        Strategy:
        - The rule layer always runs first: it is both the default path for short
          queries and the fallback for the LLM layer
        - The LLM layer runs only when enabled and the query is long enough; on
          failure it silently falls back to the rule layer

        allow_llm=False forces the rule layer only, for callers whose endpoint
        contract forbids the LLM (the /retrieve endpoint switches to it when
        KG_QUERY_NO_LLM=1, and evaluation scripts rely on it for pure retrieval
        measurement). The argument can only disable, never enable the LLM layer when
        self.use_llm is False.
        """
        query = query.strip()
        if not query:
            return self._empty_result(query)

        # Rule layer
        rule_intent, rule_confidence = _rule_classify_intent(query)
        rule_entities = _rule_extract_entities(query)

        # LLM layer (optional)
        llm_data: Optional[dict] = None
        raw_llm: str = ""
        if allow_llm and self.use_llm and len(query) >= self.llm_threshold:
            llm_result = await _llm_understand(query, self.llm_client)
            if llm_result is not None:
                llm_data, raw_llm = llm_result

        # Fusion: prefer the LLM result when present, fall back field by field to the rule layer
        if llm_data:
            intent, confidence, entities = self._parse_llm_result(
                llm_data, rule_intent, rule_confidence, rule_entities
            )
            graph_keywords = (
                self._clean_str_list(llm_data.get("graph_keywords"))
                or _build_graph_keywords(query, entities, intent)
            )
            vector_query = (
                str(llm_data.get("vector_query") or "").strip()
                or _build_vector_query(query, entities, intent)
                or query
            )
            filter_node_types = (
                self._clean_node_types(llm_data.get("filter_node_types"))
                or _INTENT_TO_NODE_TYPES.get(intent, [])
            )
            needs_example = bool(llm_data.get("needs_example")) if isinstance(
                llm_data.get("needs_example"), bool
            ) else intent == QueryIntent.EXAMPLE_REQUEST
        else:
            intent, confidence, entities = rule_intent, rule_confidence, rule_entities
            graph_keywords = _build_graph_keywords(query, entities, intent)
            vector_query = _build_vector_query(query, entities, intent) or query
            filter_node_types = _INTENT_TO_NODE_TYPES.get(intent, [])
            needs_example = intent == QueryIntent.EXAMPLE_REQUEST

        # Layer filter: inferred from the entity kind
        filter_layer_keys = self._infer_layer_keys(entities)

        # Custom library matching: on a registry hit, set entity.lib and collect
        # preferred_namespaces (after fusion, so entities extracted by the LLM also pass through)
        preferred_namespaces: List[str] = []
        if self.custom_components:
            for ent in entities:
                ns = self.custom_components.get(ent.name)
                if ns:
                    ent.lib = ns
                    if ns not in preferred_namespaces:
                        preferred_namespaces.append(ns)

        return UnderstandingResult(
            original_query=query,
            intent=intent,
            intent_confidence=confidence,
            entities=entities,
            graph_keywords=graph_keywords,
            vector_query=vector_query,
            filter_node_types=filter_node_types,
            filter_layer_keys=filter_layer_keys,
            preferred_namespaces=preferred_namespaces,
            needs_example=needs_example,
            llm_used=bool(llm_data),
            raw_llm_response=raw_llm[:4000],
        )

    # ── Internal helpers ────────────────────────────────────────────────

    @staticmethod
    def _parse_llm_result(
        data: dict,
        fallback_intent: QueryIntent,
        fallback_confidence: float,
        fallback_entities: List[EntityMention],
    ) -> Tuple[QueryIntent, float, List[EntityMention]]:
        """Parse the JSON returned by the LLM; on a missing or invalid field, fall back to the rule-layer result."""
        # Intent: keep the rule-layer judgment when the LLM gives no usable value; never be worse than the rules
        try:
            intent = QueryIntent(str(data.get("intent", "")).strip())
        except ValueError:
            intent = QueryIntent.UNKNOWN
        if intent == QueryIntent.UNKNOWN:
            intent = fallback_intent

        try:
            confidence = float(data.get("intent_confidence"))
        except (TypeError, ValueError):
            confidence = fallback_confidence
        confidence = min(max(confidence, 0.0), 1.0)

        # Entities
        entities: List[EntityMention] = []
        seen: set[str] = set()
        raw_entities = data.get("entities")
        if isinstance(raw_entities, list):
            for e in raw_entities:
                if not isinstance(e, dict):
                    continue
                name = str(e.get("name") or "").strip()
                kind = str(e.get("kind") or "component").strip()
                raw_text = str(e.get("raw_text") or name).strip()
                if name and name not in seen:
                    seen.add(name)
                    entities.append(EntityMention(name=name, kind=kind, raw_text=raw_text))
        if not entities:
            entities = fallback_entities

        return intent, confidence, entities

    @staticmethod
    def _clean_str_list(value) -> List[str]:
        """Turn the LLM's string list into a stripped, de-duplicated list (a non-list or empty list returns [] to fall back to the rules)."""
        if not isinstance(value, list):
            return []
        out: List[str] = []
        seen: set[str] = set()
        for item in value:
            s = str(item).strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @staticmethod
    def _clean_node_types(value) -> List[str]:
        """Drop node types outside the whitelist (hallucinations)."""
        return [t for t in QueryUnderstanding._clean_str_list(value)
                if t in _ALLOWED_FILTER_NODE_TYPES]

    @staticmethod
    def _infer_layer_keys(entities: List[EntityMention]) -> List[str]:
        """Infer which graph layer to retrieve from the entity types.

        A lower camelCase entity (justifyContent, onScroll, ...) may be an API method
        or a component property (property nodes live on the Component layer), and too
        narrow a layer filter would drop Attribute nodes on the Component layer. So a
        lower camelCase entity also allows the Component layer.
        """
        kinds = {e.kind for e in entities}
        layers = []
        if "component" in kinds:
            layers.append("Component")
        if "api" in kinds or "module" in kinds:
            layers.append("API")
        for e in entities:
            if e.name and e.name[0].islower() and "Component" not in layers:
                layers.append("Component")
        return layers if layers else []

    @staticmethod
    def _empty_result(query: str) -> UnderstandingResult:
        return UnderstandingResult(
            original_query=query,
            intent=QueryIntent.UNKNOWN,
            intent_confidence=0.0,
            entities=[],
            graph_keywords=[],
            vector_query=query,
            filter_node_types=[],
            filter_layer_keys=[],
            needs_example=False,
        )
