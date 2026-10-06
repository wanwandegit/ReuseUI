"""RAG System main entry point.

A retrieval-augmented document question-answering system: retrieval runs
locally and generation is delegated to a unified Provider. Supports a single
query (--query) and an interactive CLI (the default, or --interactive).

Every LLM call goes through the Provider abstraction in
Agent/claude_cli/client.py, which targets an Anthropic-protocol endpoint
directly and reads ANTHROPIC_* credentials from the project-root .env.
"""

import asyncio
import logging
import os
import sys
from typing import Optional

# Make the src-level modules importable no matter how the script is launched.
_src_dir = os.path.dirname(os.path.abspath(__file__))
_app_dir = os.path.dirname(_src_dir)
_proj_root = os.path.dirname(_app_dir)  # reuseui project root
for _p in (_proj_root, _app_dir, _src_dir):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import click

from Agent.claude_cli.client import ClaudeCLI
from src.config.settings import settings
from src.utils.logger import setup_logging, get_logger
from src.retriever.vector_retriever import VectorRetriever
from src.retriever.enhanced_graph_retriever import EnhancedGraphRetriever
from src.retriever.query_understanding import QueryUnderstanding, build_llm_interpreter

log = get_logger(__name__)


# ── RAG core ───────────────────────────────────────────────────────────────

class RAGSystem:
    """RAG system core: vector retrieval, knowledge-graph retrieval, and LLM
    generation via the Claude Code CLI."""

    _SYSTEM_PROMPT = (
        "你是 ArkUI/ArkTS 开发专家。请严格依据参考文档作答："
        "优先复用文档中的 API 名称、属性签名与事件回调；"
        "生成代码须符合 ArkTS 严格模式（对象字面量需显式类型、无隐式 any）；"
        "若参考文档不足以解答，请明确说明缺失部分，勿臆造 API。"
    )

    def __init__(self):
        self.vector: Optional[VectorRetriever] = None
        self.graph: Optional[EnhancedGraphRetriever] = None
        self.query_understanding: Optional[QueryUnderstanding] = None
        self.llm: Optional[ClaudeCLI] = None

    async def initialize(self) -> None:
        log.info("初始化 RAG 系统...")

        # Vector retriever
        self.vector = VectorRetriever(
            vector_db_path=settings.vector_db_abs,
            top_k=settings.top_k,
        )
        await self.vector.initialize()

        # Enhanced knowledge-graph retriever
        self.graph = EnhancedGraphRetriever(
            neo4j_uri=settings.neo4j_uri,
            neo4j_username=settings.neo4j_username,
            neo4j_password=settings.neo4j_password,
            max_hops=settings.max_hops,
            top_k=settings.top_k,
            target_api_version=settings.target_api_version,
        )
        await self.graph.initialize()

        # Query understanding: rule layer by default; RAG_QU_LLM=1 adds the LLM interpreter.
        _llm_interpreter = build_llm_interpreter()
        self.query_understanding = QueryUnderstanding(
            custom_components=settings.custom_component_namespaces,
            llm_client=_llm_interpreter,
        )
        log.info(
            "查询理解：%s",
            "规则层 + LLM 解释器（RAG_QU_LLM=1）" if _llm_interpreter else "规则层（默认，不花模型调用）",
        )

        # LLM generator, invoked through the Claude Code CLI rather than a vendor API.
        self.llm = ClaudeCLI(max_turns=1, timeout=120)

        log.info("RAG 系统初始化完成")

    async def query(
        self,
        question: str,
        top_k: int | None = None,
        max_hops: int | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        namespaces: Optional[list] = None,
    ) -> dict:
        """Run one query and return a result dict. None-valued arguments fall back
        to the global configuration.

        namespaces: restrict retrieval to these namespaces (for example
        ["custom:advanced_ui"]); None searches every namespace.
        """
        if not question.strip():
            raise ValueError("查询不能为空")

        log.info(f"查询：{question}")

        # 1. Query understanding (intent, entity extraction, query rewrite)
        understanding = await self.query_understanding.run(question)
        log.info(
            f"意图识别：{understanding.intent.value}（置信度 {understanding.intent_confidence:.2f}），"
            f"实体：{[e.name for e in understanding.entities]}，"
            f"图谱关键词：{understanding.graph_keywords}"
        )

        # 2. Dual retrieval: the rewritten query drives vectors, the understanding drives the graph
        k = top_k if top_k is not None else settings.top_k
        v_where = {"namespace": {"$in": namespaces}} if namespaces else None
        v_results = await self.vector.retrieve(understanding.vector_query, top_k=k, where=v_where)
        g_results = await self.graph.retrieve_with_understanding(
            understanding, max_hops=max_hops, namespaces=namespaces
        )

        # 3. Fuse and de-duplicate
        combined = self._fuse(v_results, g_results, top_k=k, understanding=understanding)

        # 4. LLM generation via the Claude Code CLI
        answer = await self._generate(question, combined, understanding)

        return {
            "question": question,
            "answer": answer,
            "intent": understanding.intent.value,
            "intent_confidence": understanding.intent_confidence,
            "entities": [e.name for e in understanding.entities],
            "vector_hits": len(v_results),
            "graph_hits": len(g_results),
            "context_used": len(combined),
        }

    # ── Prompt construction ────────────────────────────────────────

    def _build_context(self, context: list) -> str:
        """Assemble retrieved items into the reference-document text."""
        parts = []
        for i, item in enumerate(context, 1):
            title = item.get("title", "")
            text = item.get("text", "")
            src = item.get("source", "")
            ns = (item.get("metadata") or {}).get("namespace", "")
            label = src if (not ns or ns == "official") else f"{src}|{ns}"
            parts.append(f"[{i}] ({label}) {title}\n{text}")
        return "\n\n".join(parts) if parts else "（未检索到相关文档）"

    def _build_prompt(self, question: str, context_text: str) -> str:
        return (
            f"你是一个 ArkUI/ArkTS 开发专家。请根据以下参考文档，回答用户的问题。\n"
            f"如果需要生成代码，请生成完整的、可运行的代码，并添加必要注释。\n"
            f"\n参考文档：\n{context_text}\n\n"
            f"用户问题：{question}\n\n"
            f"请直接给出解答或代码，不需要重复问题。"
        )

    # ── LLM generation (Claude Code CLI) ───────────────────────

    async def _generate(self, question: str, context: list, understanding=None) -> str:
        """Generate code or an answer through the Claude Code CLI."""
        context_text = self._build_context(context)
        prompt = self._build_prompt(question, context_text)
        try:
            return await self.llm.generate(self._SYSTEM_PROMPT, prompt)
        except Exception as e:
            log.error(f"LLM 生成失败: {e}")
            return f"生成失败：{e}"

    def _fuse(self, v_results: list, g_results: list, top_k: int | None = None, understanding=None) -> list:
        """Weighted fusion: rank by final_score and take the top k.

        Weights are fixed at vector 0.5 and graph 0.5.
        """
        vector_w, graph_w = 0.5, 0.5

        merged: dict = {}

        for item in v_results:
            uid = item.get("id", "")
            if uid not in merged:
                merged[uid] = {**item, "vector_score": item.get("score", 0), "graph_score": 0}
            else:
                merged[uid]["vector_score"] = max(merged[uid]["vector_score"], item.get("score", 0))

        for item in g_results:
            uid = item.get("id", "")
            if uid not in merged:
                merged[uid] = {**item, "vector_score": 0, "graph_score": item.get("score", 0)}
            else:
                merged[uid]["graph_score"] = max(merged[uid]["graph_score"], item.get("score", 0))

        # Prefer custom components: items in preferred_namespaces get a boost,
        # so a custom component outranks a same-named official one.
        preferred = getattr(understanding, "preferred_namespaces", None) or []
        for uid, item in merged.items():
            ns = (item.get("metadata") or {}).get("namespace", "")
            boost = 0.3 if preferred and ns in preferred else 0.0
            final = item["vector_score"] * vector_w + item["graph_score"] * graph_w + boost
            # A module node is a bare import statement (for example
            # "import { X } from '@ohos.vcl.Y'"). It carries no information, yet
            # it matches the query text almost verbatim (queries often contain
            # @ohos.vcl.X) and scores 0.87~0.90 on the vector side, pushing the
            # informative signature nodes (properties, events, examples) out of
            # the top k. Down-weight it rather than delete it, so the import
            # path stays reachable without occupying a high rank.
            node_type = (item.get("type") or "").lower()
            if node_type == "module":
                final *= 0.2
            item["final_score"] = final

        ranked = sorted(merged.values(), key=lambda x: x["final_score"], reverse=True)
        k = top_k if top_k is not None else settings.top_k
        return ranked[:k]

    
    async def close(self) -> None:
        if self.vector:
            await self.vector.close()
        if self.graph:
            await self.graph.close()


# ── CLI ───────────────────────────────────────────────────────────────────────

def print_result(result: dict) -> None:
    click.echo("\n" + "=" * 60)
    click.echo(f"问题：{result['question']}")
    # Show the intent-recognition result
    if "intent" in result:
        entities_str = "、".join(result.get("entities", [])) or "无"
        click.echo(
            f"意图：{result['intent']}（置信度 {result.get('intent_confidence', 0):.0%}）"
            f"  实体：{entities_str}"
        )
    click.echo(f"检索：向量 {result['vector_hits']} 条，图谱 {result['graph_hits']} 条，送入 LLM {result['context_used']} 条")
    click.echo("-" * 60)
    click.echo(result["answer"])
    click.echo("=" * 60 + "\n")


@click.command()
@click.option("--query", "-q", default=None, help="单次查询内容")
@click.option("--interactive", "-i", is_flag=True, help="进入交互模式（默认行为）")
@click.option("--debug", is_flag=True, help="开启 DEBUG 日志")
def main(query: Optional[str], interactive: bool, debug: bool) -> None:
    """RAG System: document question answering and code generation."""
    if debug:
        os.environ["LOG_LEVEL"] = "DEBUG"
    setup_logging()

    async def run():
        rag = RAGSystem()
        await rag.initialize()
        try:
            if query:
                result = await rag.query(query)
                print_result(result)
            else:
                # Interactive mode
                click.echo("欢迎使用 RAG 系统（输入 quit 退出）")
                click.echo("-" * 60)
                while True:
                    try:
                        q = click.prompt("\n请输入问题", default="", show_default=False).strip()
                    except (EOFError, KeyboardInterrupt):
                        click.echo("\n再见！")
                        break
                    if not q or q.lower() in ("quit", "exit", "q"):
                        click.echo("再见！")
                        break
                    try:
                        result = await rag.query(q)
                        print_result(result)
                    except Exception as e:
                        click.echo(f"错误：{e}")
        finally:
            await rag.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
