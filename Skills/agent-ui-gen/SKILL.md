---
name: agent-ui-gen
description: Generate HarmonyOS ArkUI (ArkTS) project code from a UI design (.sketch + PNG screenshot) entirely inside the agent tool — no CLI, no SDK access. Use when model access is ONLY available through the agent tool (like Claude Desktop, no command line) and the user provides a design file + screenshot and wants runnable ArkTS code. Main agent orchestrates; sub-agents do all model work; stages exchange files.
---

# 设计稿 → ArkTS 代码（纯 agent 工具内执行）

把 UI 设计稿（`.sketch` + PNG 截图）转成可编译的 HarmonyOS ArkUI（ArkTS）工程。

## 硬约束

1. **模型只能通过本 agent 工具提供**：不得用命令行调用模型，不得 SDK/API 直连，不得尝试用命令行启动任何脚本或子 agent。
2. **需要模型推理的步骤一律交给子 agent**，主 agent 只消费结果文件——子 agent 的读图/推理过程不进主上下文。
3. **阶段之间只通过文件交接**：每阶段产出文件，下一阶段读文件续跑。
4. 纯本地、确定性步骤（结构解析、格式合并）可自己用文件/代码能力完成，或使用环境已有的工具脚本；不要臆造产物结构。

## 输入

- 设计稿 `.sketch` + 同一页面的截图 `.png`（用户提供）

## 执行流程

按顺序执行以下阶段。每阶段结束后检查产物文件存在再进下一阶段。

### 阶段 1：感知解析（纯本地，不调模型）

把 `.sketch` 解析成图层树。`.sketch` 本质是 zip 内含 JSON 的包：先按 zip 解开，从其中 JSON 提取页面图层。

- 输出文件：`<out>/ui_tree.json`
- 节点必须含：`name`、`_class`、`x/y/width/height`（bbox）、`_source.guid`、`_page_ir_node_id`
- 保存树层级结构（`children` 字段）

### 阶段 2：语义标注（多模态，交给子 agent）

这一步需要看截图判断视觉语义，主 agent 不要自己做。

**步骤 A — 准备标注输入（纯本地）**：按 ui_tree.json 里每个节点的 bbox，从整页截图裁剪出该节点的小图；生成一份节点清单文件。产出：
- `<out>/annotate_work/nodes.json`：节点清单（每条含 `id`/`bbox`/`name`/`_class`/`depth`/`parent_id`/`text`）
- `<out>/annotate_work/nodes/<id>.png`：逐节点裁剪图

**步骤 B — 启动标注子 agent**：用自然语言把以下任务交给一个子 agent，模板在 `Skills/agent-ui-gen/tasks/annotate.md`，让它读该模板 + 上面的工作目录，逐节点看图标注，产出 `<out>/annotate_work/annotations.jsonl`，并回报一行摘要（`标注完成：N 节点，命中组件 M 个 → 文件路径`）。**等它的摘要即可，不要读标注过程。**

**步骤 C — 合并标注（纯本地）**：把 annotations.jsonl 按节点 id 合并回 ui_tree.json，产出标准标注树 `<out>/tagged_tree.json`（节点含 `semantic_label`/`semantic_role`/`content_kind`/`kg_component`/`semantic_confidence`/`semantic_evidence`/`annotation_node_id`）。

### 阶段 3：树抽象（可跳过，简单页面直接进阶段 4）

如果页面嵌套复杂，启动一个子 agent（模板 `tasks/abstract.md`）做布局推断：按 bbox 反推 Row/Column/Stack，合并无实质内容的容器，把 `kg_component` 命中的节点标为叶子。产出 `<out>/abstracted_tree.json`。

### 阶段 4：代码生成（交给子 agent）

启动代码生成子 agent（模板 `tasks/generate.md`）：读标注树，按布局生成 ArkTS 页面与组件。组件 API 不确定时查本地组件文档（`RAG_System/data_pipeline/docs/custom/<lib>/`），不要臆造属性。产出 `<out>/ArkUI_Project/` 工程。

### 阶段 5：编译验证与修复（交给子 agent）

若环境配了 DevEco 工具链则编译工程；失败则启动修复子 agent（模板 `tasks/fix.md`）按错误列表修代码，直到编译通过或错误收敛。

## 产物清单

- `<out>/ui_tree.json` → 阶段 1
- `<out>/annotate_work/nodes.json` + `nodes/*.png` → 阶段 2 输入
- `<out>/annotate_work/annotations.jsonl` → 阶段 2 子 agent 输出
- `<out>/tagged_tree.json` → 阶段 2 产物（标注结果，可复用续跑）
- `<out>/abstracted_tree.json` → 阶段 3 产物（可选）
- `<out>/ArkUI_Project/` → 阶段 4 产物（DevEco 工程）

## 注意

- 子 agent 回报固定为"一行摘要 + 结果文件路径"，主 agent 不展开读子 agent 中间推理
- 组件 API 以本地组件文档为准，不臆造属性
- 已标注过的设计稿可复用 `<out>/tagged_tree.json` 直接进阶段 3，跳过阶段 2
