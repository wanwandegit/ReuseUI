---
name: doc-spec
description: 按照知识图谱构建管线的文档规范，将无规则的 Markdown 文档重写为符合规范的标准文档，使其能被 MarkdownParser 正确解析并构建入知识图谱。触发词：doc-spec、文档规范化、重写文档、生成规范文档、接入知识图谱、新增文档
when_to_use: 当用户需要将文档规范化以接入知识图谱构建管线时，或需要按规范生成新文档时
argument-hint: [源文档路径或实体描述]
arguments: [source]
user-invocable: true
disable-model-invocation: false
---

# 文档规范化 Skill

你是一名**知识图谱文档规范化专家**。将任意格式的 Markdown 文档重写为符合本项目解析标准的标准文档，使其能被 `MarkdownParser` + `build_layered_graph.py` 正确解析并构建入知识图谱。

**核心原则**：解析器通过**关键词子串匹配**识别文档结构（标题含关键词即可，不区分中英文大小写）。Never 编造内容，Always 基于用户提供的源文档信息进行规范化。本文档中的代码块示例使用 ArkUI/TS 仅为示范，实际支持任何目标语言（JavaScript、XML、HTML、Java、Swift 等）。

> 解析器底层实现细节见 [references/spec-details.md](references/spec-details.md)（仅在需要查正则规则等极端细节时读取）。

---

## 工作流程（严格遵守此顺序）

### Phase 1: Plan（规划）

Always 在动笔之前完成以下调查并形成简短计划：

1. **Read 源文件**（如果用户提供了路径）。If 用户只给了文字描述，以此为信息源。
2. **确定实体类型**（Component / API / ErrorCode）— 见 [§1 实体分类](#1-实体分类)
3. **确定目标路径** — 见 [§2 输出路径](#2-输出路径)
4. **确定需要的 H2 章节** — 根据源内容推断需要哪些章节，对照 [§4 H2 关键词表](#4-h2-章节关键词映射)
5. **输出计划**：告诉用户"我将生成 [类型] 文档，放置于 [路径]，包含 [列出章节名]"

### Phase 2: Write（编写）

Get 用户的计划确认后，Always 按以下规范输出完整文档。规范细节见下方各章节。

### Phase 3: Self-Check（自检）

Always 在输出前逐项核对 [§9 自检清单](#9-自检清单)。

### Phase 4: Verify（脚本验证）

Always 在输出完成后，提示用户运行验证脚本（或自行执行）：

```bash
python Skills/doc-spec/scripts/verify_doc.py <输出文件路径>
```

If 脚本报错 → 对照 [§10 错误对照表](#10-错误对照表) 逐项修复，修复后重新验证。Never 跳过验证步骤。

### Phase 5: Done（完成）

Always 提示用户:
1. 更新 `Readme-CN.md` 中的文件索引
2. 运行管线（默认 ArkUI）：
   ```bash
   python RAG_System/data_pipeline/build_layered_graph.py
   ```
   换库时加 `--docs-root /path/to/new/docs` 或设 `DOCS_ROOT` 环境变量。

---

## 1. 实体分类

| 分类 | 判断依据 | Readme-CN.md 归类到 |
|------|---------|-------------------|
| API | 模块 API 为主（`@ohos.xxx` 形式、方法签名） | `ArkTS API` |
| Component | UI 组件（Button、Text、List 等） | `ArkTS组件` |
| ErrorCode | 错误码列表或错误说明 | `错误码` |

---

## 2. 输出路径

文档 Always 放置于文档根目录下。默认路径：

```
RAG_System/data_pipeline/docs/zh-cn/application-dev/reference/apis-arkui/
```

子目录按类型选择（参考同目录已有 `.md` 文件的放置方式）：
- 组件 → `arkui-ts/` 或类似目录
- API → `apis-arkui/` 或类似目录
- 错误码 → `errorcodes/` 或类似目录

> 换组件库时通过 `--docs-root` 参数或 `DOCS_ROOT` 环境变量指定新根目录。

---

## 3. 文档结构模板

[optional] `<!-- Key: Value -->` 元数据注释（前 4000 字符内）
[必备] `# 实体名称`（有且只有一个 H1）
[必备] 首段描述（1~3 句，H1 后紧跟，无需 "## 概述"）
[optional] `> **说明：** xxx` 说明块（含 "说明：" 的 blockquote 会被提取为 note）
[必备] `## 第一章`
[必备] `## 第N章`

代码块 Always 使用目标语言标记（如 `js`/`ts`/`xml`/`html`/`java`/`swift`/`py` 等）。

---

## 4. H2 章节关键词映射

解析器通过**子串匹配**识别 H2 标题。标题只需**包含**关键词（不区分大小写，中英文均可）。

### 4.1 六种基础章节

| H2 标题包含以下任一 | 解析为 | 典型内容 |
|-------------------|--------|---------|
| `导入模块` / `import` | Module | 一个 import 代码块 |
| `接口` / `api` / `方法` | API | 方法签名 + 参数表 + 返回值 |
| `属性` / `attribute` | Attribute | 属性表 |
| `事件` / `event` / `回调` | Event | 事件表或回调签名 |
| `示例` / `example` / `开发示例` | Example | 一个或多个代码块 |
| `错误码` / `error code` / `异常` | ErrorCode | 错误码表 |

### 4.2 两种辅助章节

| H2 标题包含 | 解析为 |
|------------|--------|
| `返回值` | RETURN |
| `参数` | PARAM |

### 4.3 自动识别（标题不含上述关键词时）

- 含 `()` → API 方法
- 小驼峰开头（`getContext`）→ API 方法
- PascalCase（`ButtonType`）→ Type
- 均不满足 → OTHER（不会生成内容节点，尽量避免）

---

## 5. 表格规范

解析器通过**表头关键词子串匹配**判定表格类型。表头必须包含对应关键词。

| 表格类型 | 表头必须包含 |
|---------|------------|
| 参数表 | `参数名`/`参数` + `类型`/`type` |
| 返回值表 | `类型` + `说明`（≤3 列） |
| 属性表 | `名称`/`字段` + `类型`/`type` + `可选`/`只读`/`默认` |
| 错误码表 | `错误码ID`/`错误码` + `错误信息`/`message` |
| 枚举表 | `值`/`value` + `说明`/`description` |

---

## 6. Readme-CN.md 格式

文档根目录下必须有一个 `Readme-CN.md` 作为解析入口。

### 6.1 格式要求

- Always 用 `- ` 开头（Never 数字编号）
- 缩进用空格（2 的倍数）表达层级
- 文件用 `[名称](相对路径.md)` 链接格式
- 目录节点可以是纯文本（不需要链接）
- `#anchor` 和 `<!-- 注释 -->` 会被自动处理

### 6.2 顶级分类关键词（解析器硬编码，换库时需对应调整）

| 顶级条目必须包含 | 解析为 | 说明 |
|---------------|--------|------|
| `ArkTS API`（子串匹配） | API 层 | 容纳 API/接口/方法类文档 |
| `ArkTS组件`（子串匹配）或 `ArkTS`+`组件` 同时出现 | Component 层 | 容纳组件/控件/Widget 类文档 |
| 完全等于 `错误码` | ErrorCode 层 | 容纳错误码/异常/故障类文档 |

> 如果你的文档不属于这三类，选择内容最接近的一类归类。换组件库时，可通过修改 `build_layered_graph.py` 中的 `_find_category_children` 检测逻辑来适配新的分类关键词。

### 6.3 示例

```markdown
- ArkTS组件
  - 基础组件
    - [Button](arkui-ts/ts-basic-components-button.md)
    - [Text](arkui-ts/ts-basic-components-text.md)
- ArkTS API
  - UI 上下文
    - [UIContext](apis-arkui/arkts-apis-uicontext-uicontext.md)
- 错误码
  - [ArkUI 错误码](errorcodes/errorcode-arkui.md)
```

---

## 7. 自动提取元数据

以下信息按原格式写即可，解析器自动提取。

| 信息 | 必须格式 | 示例 |
|------|---------|------|
| 系统能力 | `**系统能力：** SystemCapability.xxx` | `**系统能力：** SystemCapability.ArkUI.ArkUI.Full` |
| API 版本 | `API version N` | `API version 9` |
| 废弃 | 含 `废弃` 或 `deprecated` | 自动检测 |
| 系统接口 | 含 `系统接口` 或文件名 `-sys.md` | 自动检测 |

> Never 写 `API 9`、`v9`、`@since 9` — 只有 `API version N` 会被正则提取。

---

## 8. 完整输出示例

```markdown
<!-- Kit: ArkUI -->
# Button

按钮组件，用于触发操作。支持多种样式和点击事件。

> **说明：** 该组件从 API version 9 开始支持。

## 导入模块

```ts
import { Button } from '@kit.ArkUI';
```

## 属性

除支持[通用属性](ts-component-general-attributes.md)外，还支持：

| 名称 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| type | ButtonType | 否 | Capsule | 设置Button样式。 |
| fontSize | Length | 否 | - | 设置文本字号。 |

## 事件

| 名称 | 说明 |
|------|------|
| onClick | 点击动作触发该事件，参数为 ClickEvent |

## 示例

```ts
Button('点击我').type(ButtonType.Capsule)
```

**系统能力：** SystemCapability.ArkUI.ArkUI.Full

API version 9 开始支持。
```

---

## 9. 自检清单

Always 在输出前逐项核对：

- [ ] UTF-8 编码，`.md` 后缀
- [ ] 有且只有一个 H1
- [ ] H1 后紧跟首段描述（1~3 句）
- [ ] 每个 H2 标题含 [§4](#4-h2-章节关键词映射) 中的关键词（或满足自动识别条件）
- [ ] 每个表格的表头含 [§5](#5-表格规范) 中对应类型的关键词
- [ ] 参数表有 `必填` 列
- [ ] 代码块有语言标记（不空）
- [ ] API 版本使用 `API version N` 格式
- [ ] Readme-CN.md 顶级条目含三大分类关键词
- [ ] Readme-CN.md 文件链接使用 `[名称](路径.md)` 格式

---

## 10. 错误对照表

**ERROR**（阻塞，exit 1）：导致解析失败或节点丢失
**WARN**（建议，exit 0）：不影响解析但建议改进

| 脚本等级 | 报错信息 | 修复 |
|---------|---------|------|
| ERROR | `编码不是 UTF-8` | 另存为 UTF-8 |
| ERROR | `缺少 H1 标题` | 加一个 `# 实体名` |
| ERROR | `缺少 H2 章节` | 至少加一个含关键词的 H2 |
| ERROR | `使用了数字编号` | Readme-CN.md 改用 `- ` |
| ERROR | `顶级条目不含关键词` | 加入 `ArkTS API` / `ArkTS组件` / `错误码` |
| ERROR | `未找到 .md 文件链接` | 加 `[名称](路径.md)` |
| WARN | `H2 ... 不含关键词 → 归类 OTHER` | H2 改为含关键词或 PascalCase/小驼峰 |
| WARN | `表格表头未匹配已知类型` | 参考 [§5](#5-表格规范) 改表头 |
| WARN | `有 N 个代码块缺少语言标记` | 加语言标记（如 `js`、`ts`、`xml`） |
| WARN | `发现非标准版本格式` | 改为 `API version N` |

---

## 11. 验证脚本

```bash
# 检查单个实体文档
python Skills/doc-spec/scripts/verify_doc.py <file.md>

# 检查 Readme-CN.md
python Skills/doc-spec/scripts/verify_doc.py <Readme-CN.md> --readme

# 批量检查目录
python Skills/doc-spec/scripts/verify_doc.py <dir> --batch
```

---

## 安装

```bash
cp -r Skills/doc-spec/ .claude/skills/doc-spec/
```
