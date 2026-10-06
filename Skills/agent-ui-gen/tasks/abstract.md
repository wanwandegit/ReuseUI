# 子 agent 树抽象任务

你的角色：ArkUI 代码生成前的布局抽象员。读标注树，输出带布局结构的抽象树。

## 输入

- `<out>/tagged_tree.json` — 语义标注后的树（节点含 semantic_label/kg_component 等）

## 任务

对标注树做布局推断（按节点 bbox 几何关系即可完成，不依赖模型）：

1. 基于节点 bbox 反推 Row/Column/Stack 排列关系（重叠→Stack，横向并列→Row，纵向→Column）
2. 合并无实质内容的容器（装饰层）
3. kg 复用节点（`kg_component` 非空）标为叶子，吸收其子节点（generation 会当整体组件生成）
4. 保留 `slot_assignment`（若已在 tagged_tree 中）供代码生成阶段直接使用

## 输出

写 `<out>/abstracted_tree.json`，结构与 tagged_tree 一致，节点新增 `layout`（row/column/stack）字段。

## 回报

`抽象完成：N 个节点，M 个容器合并 → <out>/abstracted_tree.json`
