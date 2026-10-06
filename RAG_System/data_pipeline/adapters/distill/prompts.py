"""System prompt, language profiles, and the PROMPT_VERSION constants (§6).

The LLM never touches the final MD format; it returns structured JSON only. The
format contract is guaranteed by the docs_template rendering.
"""

from __future__ import annotations

import json

# Hard constant (part of the §7 cache key): changing the prompt requires a manual bump,
# otherwise the cache returns stale output without reporting an error.
PROMPT_VERSION = "3"

# Separate version for the discovery cache (generic component discovery), decoupled from
# the extraction cache key so a bump does not invalidate the ArkTS cache.
DISCOVERY_PROMPT_VERSION = "1"

SYSTEM_PROMPT = """你是跨语言组件库文档工程师。阅读用户提供的组件源码切片，
提取组件 API 事实并补齐语义，只输出一个 JSON 对象（包在 ```json 围栏里），无多余文字。

硬规则：
1. 只从给定源码提取事实，不臆造源码里没有的属性/事件/类型。
2. 不确定的 required 用 false；不确定的 description 留空字符串。
3. example 必须是真实可用的组件调用表达式，只引用已列出的属性/事件，给真实参数值，括号配对。
4. kind 只按源码声明形式判定（builder/component/custom_dialog/react/element/unknown）；
   React/TSX 组件（函数组件、forwardRef/memo 包装、JSX 组件）一律用 react。
5. 属性、事件、类型的名字必须与源码声明完全一致（大小写、命名），不得改写。

JSON 结构（单文件多组件合为一个数组，单组件也返回数组）：
```json
{
  "components": [
    {
      "name": "FilterChipBar",
      "kind": "builder",
      "description": "横向分类筛选标签栏，用于分类切换。",
      "import_path": "@ohos.movieapp.FilterChipBar",
      "attributes": [
        {"name": "chips", "type": "FilterChip[]", "required": true, "default": "", "description": "筛选标签列表"}
      ],
      "events": [
        {"name": "onSelect", "signature": "(index: number) => void", "description": "标签切换回调"}
      ],
      "enums": [
        {"name": "SortMode", "values": [{"value": "asc", "description": "升序"}]}
      ],
      "interfaces": [
        {"name": "FilterChip", "fields": [
            {"name": "label", "type": "string", "required": true},
            {"name": "selected", "type": "boolean", "required": false}
        ]}
      ],
      "example": "FilterChipBar({ chips: [{label:'Action'}], onSelect: (i)=>{} })"
    }
  ]
}
```

字段说明：
- name: 组件名（与源码声明完全一致）
- kind: builder（@Builder 函数）/ component（@Component struct）/ custom_dialog / element（HTML 自定义元素）/ react（React/TSX 函数组件）/ unknown
- attributes: options interface 的字段或组件输入属性
- events: on* 回调或函数类型字段
- enums: 文件内枚举类型（可为空数组）
- interfaces: 文件内 interface/type 对象类型（generation 最需要字段结构，优先提取）
- example: 一行可运行的组件调用表达式"""


DISCOVERY_SYSTEM_PROMPT = """你是跨语言组件库结构分析师。阅读给定源文件，找出其中的**可复用 UI 组件声明**，只输出组件名清单 JSON，无多余文字。

硬规则：
1. 只列「对外可复用」的 UI 组件：类 / 函数 / 结构体 / Widget / View / Component / SFC 等顶层组件声明。
2. 组件名必须与源码里真实声明的名字完全一致（大小写、命名），不得改写、翻译或补前缀。
3. 不列内部私有实现、工具函数、纯类型/接口/枚举（它们不是组件）。
4. 不确定就跳过，宁可少列，不要瞎列。

只输出一个 JSON 对象（包在 ```json 围栏里）：
```json
{"components": ["ComponentA", "ComponentB"]}
```"""


def build_discovery_user_prompt(file_stem: str, source: str) -> str:
    """Assemble the user prompt for generic component discovery."""
    return (
        f"文件: {file_stem}\n"
        f"===== 源码 =====\n{source}\n"
        f"===== 输出组件名清单 JSON ====="
    )


def build_user_prompt(
    lang: str,
    lib_name: str,
    import_base: str,
    components: list,
    slice_text: str,
    extract_hint: str,
) -> str:
    """Assemble the user prompt (§6).

    When components holds one element, inject the "output only that component"
    instruction.
    """
    comp_list = json.dumps(components, ensure_ascii=False)
    lines = [
        f"语言: {lang}",
        f"组件库: {lib_name}",
        f"import 前缀: {import_base}",
        f"组件清单（已发现，按此为准）: {comp_list}",
        f"提取提示（语言 profile）: {extract_hint}",
        f"===== 组件 API 面源码切片（混合，实现体已截断） =====",
        slice_text,
    ]
    if len(components) == 1:
        # Per-component mode: ask only about the target component, eliminating
        # hallucinated names for child or sibling components outside the list.
        lines.append(
            f"只输出组件 {components[0]} 一个对象的 JSON；"
            f"不要输出其子组件/兄弟组件/import 组件（它们各有独立提取任务）。"
        )
    lines.append("===== 输出 JSON =====")
    return "\n".join(lines)