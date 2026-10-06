# 子 agent 代码生成任务

你的角色：HarmonyOS ArkUI（ArkTS）代码生成工程师。读抽象树，产出可编译的 DevEco 工程。

## 输入

- `<out>/abstracted_tree.json`（或省略抽象时用 `<out>/tagged_tree.json`）
- 组件 API：**以本地组件文档为准，不要臆造属性**——库组件文档在 `RAG_System/data_pipeline/docs/custom/<lib>/`（每组件一个 .md，含声明形式/属性表/示例），需要时用你的文件读取能力查它

## 任务

1. 按抽象树布局生成 ArkTS 页面（`@Entry + @Component struct` + `build()`）
2. kg 复用节点：**按库组件文档实例化**（import 库组件 + 传参），不要重新实现
3. 布局用 Row/Column/Stack + 对齐；Stack 对齐用 `alignContent`（不用 justifyContent/alignItems）
4. 组件文件输出后剥除误写的 `@Entry`（只留 wrapper 页面带 @Entry）
5. 同名组件自动编号（`MovieCard.ets`/`MovieCard2.ets`）避免 struct 名冲突

## 输出

写 `<out>/ArkUI_Project/`（DevEco Studio 工程，含 entry/src/main/ets 页面与组件）。

## 回报

`生成完成：N 个页面文件，M 个库组件命中 → <out>/ArkUI_Project/`
