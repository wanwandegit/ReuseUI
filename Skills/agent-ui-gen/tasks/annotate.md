# 子 agent 语义标注任务（多模态）

你的角色：ArkUI 设计稿的语义标注员。**只做标注，不生成代码。**

## 输入（只读，不要修改）

- `<work>/nodes.json` — 节点清单，每条含：
  - `id`：节点标识（标注结果必须用这个 id 回指）
  - `bbox`：`[x, y, width, height]`（相对整页截图）
  - `name` / `_class`：图层名与类型
  - `depth`：层级深度；`parent_id`：父节点
  - `text`：子树文本（若存在）
- `<work>/nodes/*.png` — 与清单同 id 的节点裁剪图（用你的读图能力看）

## 任务

对每个节点看裁剪图 + 清单字段，判定并输出：

| 字段 | 取值示例 | 说明 |
|------|---------|------|
| `semantic_label` | `[页面]` `[卡片]` `[列表]` `[导航栏]` `[弹窗]` `[表单]` `[按钮]` `[图标]` `[横幅]` `[装饰]` | 视觉语义类型词 |
| `semantic_role` | `page` `container` `list` `card` `navigation` `tabbar` `form` `button` `icon` `decorative` `other` | 语义角色 |
| `content_kind` | `container` `text` `image` `button` `input` `other` | 内容种类 |
| `kg_component` | `VvNewsCard` / 空 | **仅当**节点明显是自定义库组件（底部导航项、新闻卡、图表等有名字特征）时填组件名；不确定留空，宁缺勿错 |
| `confidence` | `0.0-1.0` | 判定置信度 |

规则：
- **必须覆盖** `nodes.json` 里所有有实质内容的节点；纯背景/分割线等装饰标 `decorative`
- 子节点标注要参考父节点语义（`[导航栏]` 下的圆角图标多为 tab 项而非普通按钮）
- 大容器（含多子节点）优先给容器类语义，不强行套库组件

## 输出

写 `<work>/annotations.jsonl`，每行一条节点标注（UTF-8）：

```json
{"id": "node_12", "semantic_label": "[卡片]", "semantic_role": "card", "content_kind": "container", "kg_component": "VvNewsCard", "confidence": 0.85}
```

必须覆盖清单全部节点；漏标会直接降低生成质量。

## 回报（给主 agent，一行）

`标注完成：N 个节点，命中库组件 M 个 → <work>/annotations.jsonl`
