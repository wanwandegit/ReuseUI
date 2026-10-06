"""Tree-abstraction stage prompt templates

A binary classification task submitted to the LLM: decide whether each UI node
should stand on its own as a separate code block.

Criteria:
- block: holds meaningful UI content, so a matching code snippet is generated
- none:  a pure container, decoration, or too fine-grained to stand alone, so no
         code is generated and the parent absorbs it

The output format is single-line JSON so that _extract_json can parse it.
"""

ABSTRACTION_SYSTEM = (
    "你是 ArkUI 前端代码生成专家，负责分析 UI 组件树并识别代码块粒度。"
    "只输出 JSON 格式结果。"
)

ABSTRACTION_PROMPT = """\
【任务】
分析以下组件节点及其子组件，判断该节点是否应作为一个独立的代码块：
- "block"：包含有意义的 UI 内容，生成对应的代码片段
- "none"：不在代码中独立出现，由父组件消化（纯容器、装饰元素、过细碎片）

【当前节点】
- 名称: {node_name}
- 类型: {node_class}
- 语义标注: {semantic_label}
- 尺寸: {width} x {height}
- 子组件数量: {child_count}
- 库组件匹配: {kg_info}

【子组件语义标注】
{child_labels}

【判定标准】
标为 "block"：
- 包含文本、图标、按钮等功能性内容的区域（搜索框、卡片、列表项、导航栏）
- 有明确视觉边界的 UI 分组（卡片区、列表区、标题区）
- 子节点语义标注表明有具体内容（非空标签）
- 【重要】如果「库组件匹配」字段不为空，说明 matching 阶段已识别此节点为指定库组件，
  应优先标为 "block" 并使用 kg_component 的名称作为 code_block_name，
  以便后续阶段直接引用库组件，避免重复生成。

标为 "none"：
- 纯布局容器（仅排列子元素，自身无视觉内容）
- 装饰性元素（分割线、背景层）
- 过于细碎的元素（单个图标、纯文本标签，语义标注为空）

【输出格式】
严格按以下 JSON 输出，不要添加任何解释：
{{"code_block_type": "block"/"none", "code_block_name": "PascalCase名称或null", "reason": "15字以内"}}

【命名规则】
code_block_name 应体现该节点的具体功能/位置，避免过于泛化：
- 好：TopSearchBar（顶部搜索）、AvatarStack（头像组）、CategoryCard（分类卡片）
- 差：SearchBox（泛化，多个不同节点都会叫这名）、Container、Wrapper
- 同一页面可能有多个相似组件，名称要带区分性修饰词（位置/用途）
- 如果「库组件匹配」字段指定了组件名，应直接使用该名称

【示例】
输入：导航栏，含返回按钮+标题+菜单图标
输出：{{"code_block_type": "block", "code_block_name": "NavBar", "reason": "含功能性导航内容"}}

输入：热门推荐区域，含标题+横向滑动卡片列表
输出：{{"code_block_type": "block", "code_block_name": "HotsSection", "reason": "含完整卡片布局"}}

输入：纯背景容器，无子内容
输出：{{"code_block_type": "none", "code_block_name": null, "reason": "纯装饰容器"}}\
"""
