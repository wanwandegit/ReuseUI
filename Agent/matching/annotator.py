"""MLLM semantic annotator: calls a multimodal LLM to annotate component screenshots.

Annotator is the core of the matching module. It:
1. receives a component screenshot (bytes) and a list of child-component labels
2. builds a prompt (with child reference information and dedup/correction rules)
3. annotates through the SDK multimodal call (generate_with_image) in
   Agent/claude_cli/client.py
4. cleans the response and extracts a semantic_label in the standard format

Label format: `[组件类型](视觉特征; 布局关系)`
Core rules: deduplicate (a parent never repeats child information), correct (a parent
fixes child errors), and stay concise.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

PROMPT_TEMPLATE = """【角色】
你是UI语义标注专家，为代码生成模型提供简洁、结构化的组件描述。

【任务】
分析提供的UI截图，生成一个紧凑的语义标签，用于前端代码生成。

【输出格式】
严格使用以下格式（不要换行，不要解释）：
`[组件类型](视觉特征; 布局关系)`

组件类型：页面/导航栏/搜索框/按钮/卡片/列表/文本/图标/容器/装饰线等
视觉特征：颜色、形状、关键图标、文本内容等（简洁描述）
布局关系：仅当有多个子组件时描述（横向/纵向/网格）

【颜色描述规则 - 严格执行】
颜色分两类，必须分别标注，不得混淆：
- 背景色：组件容器的填充色。若【已知色数据】给出了 backgroundColor/linearGradient，直接采用，不得依据截图自行判断背景色。
- 文字色：文字的颜色。文字色通常不在色数据中，需依据截图判断。
- 输出格式：`背景=白; 文字=深色` 或 `背景=渐变(#0093E9→#80D0C7); 文字=白`
- 已知色数据为空时，才依据截图判断背景色；若截图背景为白色，标注 `背景=白`。
- 绝不可把文字色当作背景色描述（这是高频错误：深色文字在白底上，应标"背景=白; 文字=深色"，而非"深色背景"）。

【核心规则 - 严格执行】
1. 去重原则（最重要）：
   - 子组件已描述的细节，父节点绝对禁止重复
   - 父节点只补充：整体结构名称、统一样式、布局方向；如部分子组件描述缺失/有误，父节点可以进行补充/更正

2. 简洁原则：
   - 禁止枚举子组件内容（如"包含A、B、C、D"）
   - 使用概括性词汇（如"学科标签网格"而非"高中语文、高中生物..."）
   - 图标只描述类型（如"书本图标"），不描述绘制细节

3. 信息长度原则：
   - 在保证信息完整的前提下尽可能缩短描述
   - 装饰性元素简短标注（如"[装饰线](灰色水平线)"），无需展开
   - 文本内容保留核心词，去除冗余修饰

4. 修正原则（重要）：
   - 子组件的标注仅作为参考，可能因局部视野限制而有误
   - 父节点基于完整截图视野，如发现子组件描述错误，应在父节点描述中予以更正
   - 父节点的描述以当前截图为准，不受子组件错误影响

【示例】
叶子节点（无子组件）：
输入：截图显示一个黑色放大镜图标
输出：`[图标](背景=透明; 放大镜)`

父节点（有子组件）：
已知子组件：`[图标](黄色; 三角尺)`、`[文本](学习尺笔)`
输入：截图显示上述元素横向排列，白色背景，深色文字
输出：`[图标文本组](背景=白; 文字=深色; 横向排列)`

复杂容器：
已知子组件：六个学科卡片（子节点已描述各自颜色）
输入：截图显示3行2列的卡片排列，含渐变背景
输出：`[卡片网格](背景=渐变(#0093E9→#80D0C7); 3x2)`

装饰元素：
输入：截图显示一条1px的灰色水平分隔线
输出：`[装饰线](背景=透明; 灰色水平线)`

【当前上下文】
{child_context}

【当前节点信息】
{node_info}

{page_context}

{structure_info}

【已知色数据】
{color_info}

【要求】
基于截图内容，严格按格式输出标签。颜色优先采用【已知色数据】，数据为空时再依据截图判断。禁止输出格式外的任何文字。"""


def _describe_layer_colors(fills: list) -> str:
    """Render layer.fills into a human-readable color description injected into the
    annotator prompt.

    This lets the multimodal LLM take the known background color directly instead of
    mistaking text color for background color (for example, dark text on white described
    as a dark background). When fills is empty it returns a marker meaning "none", so the
    LLM judges the background from the screenshot.
    """
    if not fills:
        return "无（依据截图判断背景色）"
    descs = []
    for f in fills:
        if not isinstance(f, dict):
            continue
        if "backgroundColor" in f:
            descs.append(f"backgroundColor={f['backgroundColor']}")
        if "linearGradient" in f:
            lg = f["linearGradient"]
            colors = lg.get("colors", [])
            descs.append(f"linearGradient({'→'.join(colors)})")
        if "image_ref" in f:
            descs.append(f"image={f['image_ref']}")
    return "; ".join(descs) if descs else "无（依据截图判断背景色）"


class Annotator:
    """Multimodal LLM semantic annotator.

    Uses an asyncio.Semaphore to bound concurrency and keeps an image cache to avoid
    annotating the same image twice.
    """

    def __init__(
        self,
        generator=None,
        max_concurrent: int = 5,
    ):
        # Multimodal call through the Anthropic SDK in Agent/claude_cli/client.py
        self.generator = generator
        self.max_concurrent = max_concurrent

        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._request_count = 0
        self._image_cache: Dict[int, str] = {}

    async def annotate(
        self,
        image_bytes: bytes,
        child_labels: List[str],
        layer: Dict,
        depth: int = 0,
        structure_desc: str = "",
        page_context: str = "",
    ) -> Tuple[Optional[str], str]:
        """Annotate a single component screenshot.

        Args:
            image_bytes: cropped component screenshot as PNG bytes
            child_labels: list of child semantic_labels (as reference context)
            layer: raw layer info (for size checks and similar)
            depth: current node depth (currently unused)
            structure_desc: structural hint (geometry inference: N children in a
                horizontal/vertical arrangement) that helps the multimodal model avoid
                local-view errors such as misreading a row of digits as a navigation bar
            page_context: whole-page annotation result (page-level semantics) used as
                context for the current node, helping local annotation understand which
                page the node is on

        Returns:
            a (semantic_label, raw_response) tuple
            semantic_label: standard format such as `[导航栏](横向排列; 白色背景)`; None for
                a component that is too small
            raw_response: the LLM's raw response text
        """
        if not image_bytes:
            return None, ""

        self._request_count += 1
        req_id = self._request_count

        cache_key = hash(image_bytes)
        cached = self._image_cache.get(cache_key)
        if cached is not None:
            return cached, ""

        # Build the prompt
        valid_children = [l for l in child_labels if l and l != "未知组件"]
        if len(valid_children) > 10:
            child_summary = valid_children[:10] + [f"...等{len(valid_children)}个子组件"]
        else:
            child_summary = valid_children

        if child_summary:
            ctx = "子组件参考信息（可能因局部视野有误，父节点可基于完整截图更正）：\n"
            ctx += "\n".join(f"- {c}" for c in child_summary)
            ctx += "\n\n【去重与修正】基于当前完整截图描述，禁止重复子组件正确信息，更正错误信息。"
        else:
            ctx = "该节点为叶子节点（无子组件），直接描述截图内容。"

        # Text nodes are annotated directly, skipping the image read: the text is already
        # in the tree, and reading the image would only invite visual hallucination (for
        # example guessing "Логин" as an icon). The format stays [组件类型](视觉特征) for
        # downstream compatibility.
        if layer.get("_class") == "text" and layer.get("text"):
            label = f"[文本]({layer.get('text')})"
            return label, label

        # Non-text nodes: inject the node name into the prompt to help recognition (rather than guessing from a small screenshot alone)
        node_info = f"该节点在图层面板中的名称是「{layer.get('name', '未知')}」，可作为识别参考，但以截图实际内容为准。"

        # Build the known-color data: extract backgroundColor/linearGradient/image_ref from
        # layer.fills and feed it to the LLM so it does not mistake text color for
        # background color (a known background color is taken directly, not guessed).
        color_info = _describe_layer_colors(layer.get("fills", []))

        page_ctx = ""
        if page_context:
            page_ctx = (
                "【页面上下文】整页标注为：" + page_context +
                "。这是该节点所在的整页语义，请结合整页语境判断当前节点，勿与整页结构冲突。"
            )

        prompt = PROMPT_TEMPLATE.format(
            child_context=ctx, node_info=node_info,
            color_info=color_info, structure_info=structure_desc,
            page_context=page_ctx,
        )

        print(f"[annotate] 等待 semaphore: {layer.get('name', '?')}", file=sys.stderr)
        async with self._semaphore:
            print(f"[annotate] 拿到 semaphore: {layer.get('name', '?')}", file=sys.stderr)
            # Retries are handled entirely inside generator.generate_with_image (with
            # exponential backoff and proper logging); no outer retry is added here, since
            # stacking an outer retry on the inner one multiplies the worst-case latency
            # and token use per node.
            try:
                print(f"[annotate] 发起 LLM: {layer.get('name', '?')}", file=sys.stderr)
                raw_response = await asyncio.to_thread(
                    self.generator.generate_with_image, prompt, image_bytes,
                    node_name=layer.get("name", "?"),
                )
                print(f"[annotate] LLM 返回 {len(raw_response)} 字符: {layer.get('name', '?')}", file=sys.stderr)
                result = self._clean_result(raw_response.strip())

                if result and result not in {"处理失败组件", "未知组件", ""}:
                    self._image_cache[cache_key] = result
                return result, raw_response
            except Exception as e:
                # Inner retries exhausted and still failing: log it and return empty, do not swallow silently
                print(f"[annotate] 标注失败（内层重试已耗尽）: {layer.get('name', '?')} — {e}", file=sys.stderr)
                return None, ""

    @staticmethod
    def _clean_result(result: str) -> str:
        if not result:
            return result
        result = re.sub(r"<\|[^|]+\|>", "", result).strip()
        if "`" in result:
            match = re.search(r"`([^`]+)`", result)
            if match:
                return f"`{match.group(1)}`"
        if not result.startswith("["):
            match = re.search(r"\[", result)
            if match:
                result = result[match.start():]
            else:
                result = f"[组件]{result}"
        return result.strip()
