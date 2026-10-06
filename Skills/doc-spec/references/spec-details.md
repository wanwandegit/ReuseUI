# 图谱输入文档规范

> 版本：v1.1
> 适用范围：所有希望将自有文档接入本 RAG 图谱构建 Pipeline 的使用方
> 前提说明：本规范基于现有 `MarkdownParser` + `graph_structure_to_csv.py` 解析流程逆向推导，**无需修改解析代码**，按规范编写文档即可被系统正确处理。

---

## 一、接入流程概览

```
Step 1  按本规范准备文档目录（含 Readme-CN.md + 各实体 .md 文件）
Step 2  在 .env 中配置文档路径（DOCS_ROOT / README_FILE），不修改任何代码
Step 3  运行 python data_pipeline/build_layered_graph.py 构建图谱 CSV
Step 4  运行 python data_pipeline/neo4j_import.py 将 CSV 导入 Neo4j
Step 5  运行 python data_pipeline/embedding_ingest.py 构建向量库
```

> **.env 配置示例**：
> ```ini
> DOCS_ROOT=data_pipeline/docs/zh-cn/application-dev/reference/apis-arkui
> README_FILE=Readme-CN.md
> ```
> 所有路径均通过环境变量配置，**不需要修改任何 Python 源代码**。未配置时系统会明确报错提示。

---

## 二、全局约定

| 项目 | 规范 |
|------|------|
| 文件格式 | 标准 Markdown（CommonMark 规范），启用 GFM 表格扩展 |
| 文件编码 | UTF-8（无 BOM） |
| 换行符 | LF 或 CRLF 均可 |
| 文件后缀 | 必须为 `.md` |
| 文件粒度 | **一个 `.md` 文件对应一个实体**（组件 / API 模块 / 错误码集合），不可多实体合并 |

---

## 三、目录索引文件（Readme-CN.md）

### 3.1 作用

`Readme-CN.md` 是图谱构建的**入口索引**，系统通过该文件发现所有需要处理的 `.md` 文档，并确定它们在图谱中的层级分类。

### 3.2 文件位置

文档根目录（即 `DOCS_ROOT` 环境变量所指向的目录）下必须存在索引文件（由 `README_FILE` 环境变量指定，通常为 `Readme-CN.md`）。

目录布局示例：

    docs_root/
    ├── Readme-CN.md          ← 必须存在，位于根目录
    ├── arkui-ts/             ← 组件文档子目录（名称不强制）
    │   ├── ts-basic-components-button.md
    │   └── ts-basic-components-text.md
    ├── apis-arkui/           ← API 文档子目录（名称不强制）
    │   └── arkts-apis-uicontext.md
    └── errorcodes/           ← 错误码文档子目录（名称不强制）
        └── errorcodes-arkui.md

子目录名称不强制，系统以 `Readme-CN.md` 中的链接相对路径为准。

### 3.3 格式规范

`Readme-CN.md` 必须是一个**多级无序列表**，使用 `- ` 前缀标识条目，通过缩进（2 或 4 空格）表示层级关系。

**顶级分类标题必须含以下关键词之一：**

| 分类 | 关键词要求 | 对应图谱层 |
|------|-----------|-----------|
| API 层 | 条目名称中包含 `ArkTS API` | `API` |
| 组件层 | 条目名称中包含 `ArkTS组件`（或同时含 `ArkTS` 和 `组件`） | `Component` |
| 错误码层 | 条目名称**完全等于** `错误码` | `ErrorCode` |

**示例结构：**

    - ArkTS组件
      - 基础组件
        - [Button](./arkui-ts/ts-basic-components-button.md)
        - [Text](./arkui-ts/ts-basic-components-text.md)
      - 容器组件
        - [Column](./arkui-ts/ts-container-components-column.md)
    - ArkTS API
      - [ComponentUtils](./apis-arkui/arkts-apis-componentutils.md)
      - [UIContext](./apis-arkui/arkts-apis-uicontext.md)
    - 错误码
      - [ArkUI 错误码](./errorcodes/arkui-errorcodes.md)

### 3.4 文件链接规则

- 链接格式：`[显示名称](相对路径/文件名.md)`
- 路径基准：相对于 `Readme-CN.md` 所在目录
- 链接中可含 `#锚点`，系统会自动截断，只保留文件路径部分
- 不含链接的条目视为目录节点（不生成文件实体节点）
- HTML 注释 `<!-- ... -->` 会被自动过滤，可用于标注废弃条目

---

## 四、实体文档结构（单个 .md 文件）

### 4.1 文件命名建议

| 分类 | 命名格式 | 示例 |
|------|---------|------|
| ArkUI 组件 | `ts-<category>-<ComponentName>.md` | `ts-basic-components-button.md` |
| ArkTS API 模块 | `arkts-apis-<moduleName>.md` | `arkts-apis-componentutils.md` |
| 错误码 | `errorcodes-<domain>.md` | `errorcodes-arkui.md` |
| 系统接口 | 文件名中含 `-sys` | `arkts-apis-foo-sys.md` |

> 文件名中含 `-sys.md` 的文档，系统自动将 `is_system_api` 字段标记为 `true`。

### 4.2 整体结构（按此顺序）

文档结构必须按以下顺序排列（`[]` 表示可选）：

    [可选] <!-- 元数据注释（见第五节）-->
    # 实体名称（H1，必须唯一）
    [必须] 首段描述（H1 下第一个段落）
    [可选] > 说明块（blockquote）
    [必须] ## 章节1
    [可选] ## 章节2
    ...

---

## 五、文档头部元数据（可选但推荐）

在 H1 之前使用 HTML 注释标注元信息，格式为 `<!-- Key: Value -->` 单行形式：

    <!-- Kit: ArkUI -->
    <!-- Subsystem: ArkUI -->
    <!-- Owner: @username -->

| 字段 | 含义 | 是否必填 |
|------|------|---------|
| `Kit` | 所属 Kit 名称，如 `ArkUI` | 推荐 |
| `Subsystem` | 子系统名称 | 可选 |
| `Owner` / `Designer` / `Tester` | 角色账号 | 可选 |

---

## 六、H1 实体名称

- 每个文档**有且只有一个** H1 标题
- H1 即为该实体在图谱中的节点名称（`entity_name`）
- H1 必须位于文档最前面（元数据注释之后）

**格式 A：组件 / 类型名称（PascalCase）**

    # Button

    # ArcButtonProgressConfig

**格式 B：模块名称（含限定符 + 短别名）**

    # @ohos.arkui.componentUtils (componentUtils)

格式 B 中系统会自动提取：完整限定名 `@ohos.arkui.componentUtils`、短别名 `componentUtils`。

---

## 七、首段描述与说明块

**首段描述**：H1 之后、第一个 H2 之前的第一个段落，解析为实体的 `description`，应简洁概括该实体用途（1~3 句）。

**说明块**：紧接在描述之后、含"**说明：**"文字的 blockquote，解析为实体的 `note` 字段：

    > **说明：**
    >
    > - 本模块首批接口从 API version 10 开始支持。
    > - 后续版本新增接口采用上角标单独标记起始版本。

---

## 八、H2 章节类型与关键词映射

系统通过 H2 标题关键词自动识别章节类型，大小写不敏感，标题只需**包含**关键词即可。

| 章节类型 | H2 标题必须包含的关键词 | 生成图谱节点类型 |
|----------|----------------------|---------------|
| 导入模块 | `导入模块` 或 `import` | `Module` |
| 接口/API | `接口` 或 `api` | `API` |
| 属性 | `属性` 或 `attribute` | `Attribute` |
| 事件 | `事件` 或 `event` | `Event` |
| 示例 | `示例` 或 `example` | `Example` |
| 错误码 | `错误码` 或 `error code` | `ErrorCode` |
| 方法（自动识别） | H2 标题含 `()` 或小驼峰开头 | `API` |
| 类型（自动识别） | H2 标题为 PascalCase 类型名 | `Type` |

H2 内部支持段落、表格、代码块、列表、H3 子章节混合出现。

---

## 九、各章节内容规范

### 9.1 导入模块章节

H2 标题含"导入模块"或"import"，章节内写一个代码块（推荐语言标记 `ts` 或 `arkts`），每个 import 语句对应一个 `Module` 节点：

    ## 导入模块

    ```ts
    import { ComponentUtils } from '@kit.ArkUI';
    ```

### 9.2 接口/API 章节

H2 标题含"接口"或"api"，H3 标题写方法签名，下方依次写描述、系统能力、参数表、返回值表、错误码表、示例：

    ## 接口

    ### methodName(param: Type): ReturnType

    方法描述文字。

    **系统能力：** SystemCapability.ArkUI.ArkUI.Full

    **参数：**

    | 参数名 | 类型 | 必填 | 说明 |
    |--------|------|------|------|
    | param  | Type | 是   | 说明 |

    **返回值：**

    | 类型 | 说明 |
    |------|------|
    | ReturnType | 返回值说明 |

**系统自动提取的约束字段：**

| 字段 | 提取规则 |
|------|---------|
| `system_capabilities` | `**系统能力：**` 后的文本 |
| `atomic_service_api_text` | `**原子化服务API：**` 后的文本 |
| `api_versions` | 正则提取全文所有 `API version N` 中的 N |

**表格表头识别关键词：**

| 表头含关键词 | 识别为 |
|-------------|--------|
| `参数名` 或 `参数`（同时含 `类型` 列） | 参数表 |
| `返回值` | 返回值表 |
| `错误码ID`（同时含 `错误信息` 列） | 错误码表 |
| `名称` + `类型` + `可选/只读/默认` | 属性/字段表 |
| `值` + `说明` | 枚举值表 |

### 9.3 属性章节

H2 标题含"属性"或"attribute"，用 H3 区分每个属性，属性表用含 `名称`、`类型`、`可选/只读/默认` 关键词的表头：

    ## 属性

    ### attributeName

    属性描述。

    | 名称 | 类型 | 可选 | 默认值 | 说明 |
    |------|------|------|--------|------|
    | foo  | string | 否 | '' | 说明 |

### 9.4 事件章节

H2 标题含"事件"或"event"，H3 标题写事件方法签名：

    ## 事件

    ### onEventName(callback: Callback<EventType>)

    事件描述。

    **参数：**

    | 参数名 | 类型 | 必填 | 说明 |
    |--------|------|------|------|
    | callback | Callback<EventType> | 是 | 回调函数 |

### 9.5 示例章节

H2 标题含"示例"或"example"，每个代码块生成独立 `Example` 节点，推荐用 H3 区分多个示例：

    ## 示例

    ### 示例1（基本用法）

    示例描述文字。

    ```ts
    @Entry
    @Component
    struct ButtonExample {
      build() {
        Button('Click me')
          .onClick(() => { console.log('clicked') })
      }
    }
    ```

代码块语言标记推荐 `ts` 或 `arkts`。

### 9.6 错误码章节

H2 标题含"错误码"或"error code"，错误码表头必须含`错误码`+`ID/编号`列和`错误`+`信息/message`列：

    ## 错误码

    | 错误码ID | 错误信息 |
    |---------|---------|
    | 401     | Parameter error. |
    | 100001  | UI execution context not found. |

---

## 十、API Version 与废弃标注

### 10.1 API Version

系统从全文正则提取所有 `API version N` 模式，收集到 `api_versions` 数组：

    本模块首批接口从API version 10开始支持。

方法级版本用上角标（系统自动去除 HTML 标签）：

    ### getRectangleById<sup>11+</sup>

### 10.2 废弃标注

文档中含以下文字（不区分大小写），系统自动标记 `is_deprecated = true`：`废弃`、`停止维护`、`deprecated`。

### 10.3 系统接口

文档中含 `系统接口` 或 `仅限系统应用`，或文件名含 `-sys`，自动标记 `is_system_api = true`。

---

## 十一、配置文档路径

文档根目录和索引文件名通过 `.env` 环境变量配置，**无需修改任何 Python 源代码**：

```ini
# .env
DOCS_ROOT=data_pipeline/docs/zh-cn/application-dev/reference/apis-arkui
README_FILE=Readme-CN.md
```

| 变量 | 说明 | 示例 |
|------|------|------|
| `DOCS_ROOT` | 文档根目录（相对或绝对路径） | `data_pipeline/docs/...` |
| `README_FILE` | 目录索引文件名 | `Readme-CN.md` |

若未配置，`build_layered_graph.py` 会在启动时明确报错并提示所需变量。

---

## 十二、接入检查清单

满足以下所有条件后，执行 `python data_pipeline/build_layered_graph.py` 构建图谱。

**.env 配置**

- [ ] `DOCS_ROOT` 已指向文档根目录
- [ ] `README_FILE` 已指定索引文件名（通常为 `Readme-CN.md`）

**目录索引文件**

- [ ] 文档根目录下存在索引文件
- [ ] 使用 `- ` 列表条目，通过缩进表达层级
- [ ] 顶级条目包含 `ArkTS组件`、`ArkTS API` 或完全等于 `错误码` 的关键词
- [ ] 所有 `.md` 文件均通过 `[名称](相对路径.md)` 形式链接

**单个实体文档**

- [ ] 文件编码 UTF-8，后缀 `.md`
- [ ] 有且只有一个 H1（实体名称）
- [ ] H1 之后紧跟首段描述（至少一句话）
- [ ] 各章节用 H2 分隔，标题含规范关键词
- [ ] 参数表、返回值表、错误码表的表头符合规范关键词
- [ ] 代码块使用 `ts` 或 `arkts` 语言标记
- [ ] API version 使用 `API version N` 格式标注

---

## 十三、常见问题

**Q1：H2 章节没被识别为正确类型怎么办？**

检查 H2 标题是否含规范关键词。如"参数说明"不会被识别为参数类型，需作为接口章节下的子内容。如需扩展关键词映射，修改 `graph_build/markdown_parser.py` 中的 `_normalize_section_title()` 方法。

**Q2：方法级文档（每个方法单独一个 H2）如何处理？**

符合以下任一条件的 H2 标题会被自动识别为方法类型：含括号 `()` 的标题（如 `## getRectangleById(id: string)`）；小驼峰开头的单词（如 `## getContext`）；含实体名前缀加点（如 `## componentUtils.getRectangleById`）。

**Q3：多个文档引用同一实体，会重复入库吗？**

不会。系统使用基于文件路径的 SHA-1 UID 去重，同一文件重复运行不会产生重复节点。

**Q4：文档中有英文内容，会影响解析吗？**

不影响。关键词匹配不区分大小写，`attribute`/`属性`、`event`/`事件` 均可被正确识别。

**Q5：错误码是单独文件还是写在每个组件文件里？**

两种方式均支持：每个组件文件中的 `## 错误码` 章节会被聚合到该实体的错误码列表；独立的错误码文件在 `Readme-CN.md` 的 `错误码` 分类下也会被正常处理。

**Q6：ErrorCode 在哪里导出？**

错误码通过 `structure_csv/DocErrorCodes.csv` 导出。使用 `neo4j_import.py` 导入时会完整处理错误码节点。

---

## 十四、自动化工具：doc-spec Skill

项目提供了 Claude Code Skill `doc-spec`，可自动按照本规范将无规则文档重写为标准格式。

### 安装

```bash
# 项目级（推荐）
cp -r data_pipeline/skills/doc-spec/ .claude/skills/doc-spec/

# 个人级
cp -r data_pipeline/skills/doc-spec/ ~/.claude/skills/doc-spec/
```

### 使用

```bash
# 在 Claude Code 中调用
/doc-spec <源文档路径或实体描述>
```

Skill 会读取本规范、重写文档、提示放置位置，并用第十二节检查清单自检。详见 [skills/doc-spec/](./skills/doc-spec/)。
