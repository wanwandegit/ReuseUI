---
name: ui-gen
description: Generate complete HarmonyOS ArkUI (ArkTS) code from a UI design file. Use when the user provides (or points to) a .sketch design file PLUS a PNG screenshot of an interface and wants runnable ArkTS code generated from it — e.g. "generate ArkTS code from this bank app design", "convert this UI design to HarmonyOS code", "run the full pipeline on this design". Runs the full perception→matching→generation→compilation pipeline and outputs an ArkUI_Project. Do NOT use for single-component API questions (use kg-query instead), or for design files without a matching PNG screenshot.
---

# UI 设计稿 → ArkTS 代码生成

将 UI 设计稿（`.sketch` + PNG 截图）转成完整的 HarmonyOS ArkUI（ArkTS）工程代码。
执行完整流水线：结构解析 → 语义标注 → 树抽象 → 代码生成 → 编译验证。

## 前置条件（先检查，缺一个就跑不完整）

1. **输入文件**：必须同时有 `.sketch` 设计稿和一张该页面的 PNG 截图（文件名可不同，但要属于同一设计）。
2. **kg_server 服务**：代码生成阶段需要查询知识图谱（Neo4j + ChromaDB）。用以下命令检查：
   ```bash
   curl -s http://127.0.0.1:8089/health
   ```
   返回 `{"status":"healthy",...}` 才可用。若服务未启动，先运行：
   ```bash
   docker start arkui_neo4j          # 启动 Neo4j（若容器存在）
   cd <项目根>/RAG_System && python scripts/kg_server.py &   # 启动检索服务
   ```
3. **DevEco Studio**：编译验证需要 `DEVECO_HOME` 指向 DevEco Studio 安装目录（`.env` 中配置）。

## 运行

用绝对路径调用脚本（脚本会自动定位项目根，从任意工作目录都能跑）：

```bash
python "<项目根>/Skills/ui-gen/scripts/ui_gen.py" \
  --sketch "<设计稿路径>.sketch" \
  --image "<截图路径>.png" \
  --output "<输出目录>" \
  --debug
```

参数说明：
- `--sketch`：.sketch 设计稿（必填）
- `--image`：该页面 PNG 截图（必填）
- `--output`：输出目录，生成 `<output>/ArkUI_Project/`（默认 `output`）
- `--debug`：调试模式，保存中间产物（tagged_tree、abstracted_tree、llm_calls 等）

## 执行流程与耗时

完整流程约 5–10 分钟（matching 多模态标注 + 分治代码生成较耗时）。如果只改了生成逻辑想跳过匹配阶段，可用 `--mode from_tagged --tagged-json <旧 tagged_tree.json>` 复用已有标注。

## 产物

- `<output>/ArkUI_Project/` — 可直接用 DevEco Studio 打开的工程（`entry/src/main/ets/` 下有页面和组件）
- `<output>/ui_tree.json` / `tagged_tree.json` / `abstracted_tree.json` / `code_tree.json` — 中间结构
- `<output>/debug/generation/llm_calls.jsonl` — 每次 LLM 调用的记录（含 prompt / 响应 / 是否命中 KG）

## 注意事项

- 生成阶段模型通过 `kg_query` tool 自主查询知识图谱获取组件 API 签名，**不要**手动替换或臆造组件属性。
- 编译修复是"规则层优先 + LLM 工具修复兜底"：确定性错误（缺 import、拼写、围栏泄漏）由规则自动修；规则修不掉的语义错误由模型用 read_file/edit_file 精确修改。
- 若输出目录已存在，会先清空旧的 `.ets` 再写入，避免残留。
