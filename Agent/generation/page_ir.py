"""Whole-page generation intermediate representation (PageIR) and the responsive
layout contract.

PageIR does not depend on a model: it derives whole-page constraints
deterministically from the Sketch geometry of a CodeBlockNode, the matching
results, and layout inference. When a screenshot exists it is used for visual
correction; when no screenshot exists, PageIR is itself the complete structural
input for whole-page generation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from Agent.generation.models import CodeBlockNode


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _bbox(props: dict) -> list[float]:
    return [
        round(_number(props.get("x")), 2),
        round(_number(props.get("y")), 2),
        round(_number(props.get("width")), 2),
        round(_number(props.get("height")), 2),
    ]


_VISUAL_KEYS = {
    "name", "_class", "x", "y", "width", "height", "text", "fills",
    "style", "opacity", "rotation", "borderRadius", "hasClippingMask",
    "semantic_label", "semantic_role", "content_kind", "semantic_layout",
    "semantic_child_kinds", "semantic_child_roles", "icon_hint", "sub_nodes",
    # Generation-critical fields inside fills/style. image_ref must be kept, so
    # that PageIR does not end up with fills:[{}] and force the whole-page model
    # to guess images from solid color blocks.
    "image_ref", "color", "backgroundColor", "fillType", "gradient",
    "stops", "position", "enabled", "isEnabled", "fontSize", "fontFamily",
    "fontWeight", "textColor", "alignment", "borders", "shadows", "radius",
}


def _visual_summary(value: Any) -> Any:
    """Keep the fields needed for visual generation and drop large metadata
    blocks such as source/debug/decision."""
    if isinstance(value, list):
        return [_visual_summary(v) for v in value]
    if not isinstance(value, dict):
        return value
    result: dict[str, Any] = {}
    for key, item in value.items():
        if key not in _VISUAL_KEYS:
            continue
        cleaned = _visual_summary(item)
        if cleaned not in (None, "", [], {}):
            result[key] = cleaned
    return result


def _axis_clusters(values: list[float], tolerance: float = 6.0) -> int:
    clusters: list[float] = []
    for value in sorted(values):
        if not clusters or abs(value - clusters[-1]) > tolerance:
            clusters.append(value)
    return len(clusters)


def _infer_collection(props: dict) -> dict:
    """Infer Grid/horizontal-list from the geometry of direct child groups, as a
    responsive container hint."""
    groups = []
    for item in props.get("sub_nodes", []) or []:
        if not isinstance(item, dict) or str(item.get("_class") or "").lower() != "group":
            continue
        x, y, w, h = _bbox(item)
        if w > 0 and h > 0:
            groups.append((x, y, w, h))
    if len(groups) < 2:
        return {}
    x_count = _axis_clusters([g[0] for g in groups])
    y_count = _axis_clusters([g[1] for g in groups])
    if len(groups) >= 4 and x_count >= 2 and y_count >= 2:
        return {
            "pattern": "grid",
            "phone_columns": x_count,
            "tablet_columns": min(len(groups), max(x_count * 2, x_count)),
        }
    if x_count >= 2 and y_count == 1:
        return {"pattern": "horizontal_list", "item_count": len(groups)}
    if y_count >= 2 and x_count == 1:
        return {"pattern": "vertical_list", "item_count": len(groups)}
    return {}


def collect_image_assets(props: Any) -> list[dict]:
    """Recursively extract image assets from the visual subtree and emit a
    resource contract that ArkUI can use directly."""
    assets: list[dict] = []
    seen: set[str] = set()

    def walk(value: Any, owner_name: str = "", owner_bbox: list[float] | None = None) -> None:
        if isinstance(value, list):
            for item in value:
                walk(item, owner_name, owner_bbox)
            return
        if not isinstance(value, dict):
            return
        current_name = str(value.get("name") or owner_name)
        current_bbox = _bbox(value) if any(k in value for k in ("x", "y", "width", "height")) else owner_bbox
        for fill in value.get("fills", []) or []:
            if not isinstance(fill, dict) or not fill.get("image_ref"):
                continue
            image_ref = Path(str(fill["image_ref"])).name
            if image_ref in seen:
                continue
            seen.add(image_ref)
            assets.append({
                "node_name": current_name,
                "image_ref": image_ref,
                "resource_name": Path(image_ref).stem,
                "arkui_resource": f"$r('app.media.{Path(image_ref).stem}')",
                "source_bbox_vp": current_bbox,
                "required": True,
            })
        for key, item in value.items():
            if key != "fills" and isinstance(item, (dict, list)):
                walk(item, current_name, current_bbox)

    walk(props)
    return assets


def _responsive_contract(
    props: dict,
    parent_bbox: list[float],
    fixed_layer: str = "",
) -> dict:
    x, y, w, h = _bbox(props)
    px, py, pw, ph = parent_bbox
    pw = max(pw, 1.0)
    ph = max(ph, 1.0)
    left = x - px
    right = px + pw - (x + w)
    top = y - py
    bottom = py + ph - (y + h)
    full_width = w / pw >= 0.80
    centered = abs((left + w / 2) - pw / 2) <= max(4.0, pw * 0.03)
    overflow_x = left < -1 or right < -1
    overflow_y = top < -1 or bottom < -1

    if fixed_layer:
        position = "fixed"
    elif overflow_x or overflow_y:
        position = "flow_with_overflow"
    else:
        position = "flow"

    if overflow_x:
        width_mode = "intrinsic_scroll_content"
    elif full_width or (left <= pw * 0.08 and right <= pw * 0.08):
        width_mode = "stretch"
    elif centered:
        width_mode = "centered"
    else:
        width_mode = "intrinsic"

    anchors = []
    if fixed_layer == "top":
        anchors = ["top", "left", "right"]
    elif fixed_layer == "bottom":
        anchors = ["bottom", "left", "right"]
    else:
        if left <= pw * 0.08:
            anchors.append("left")
        if right <= pw * 0.08:
            anchors.append("right")
        if centered:
            anchors.append("center_x")

    return {
        "source_bbox_vp": [x, y, w, h],
        "normalized_bbox": [
            round(left / pw, 4), round(top / ph, 4),
            round(w / pw, 4), round(h / ph, 4),
        ],
        "position": position,
        "anchors": anchors,
        "width_mode": width_mode,
        "height_mode": "aspect" if w > 0 and h > 0 and not fixed_layer else "fixed_or_safe_area",
        "aspect_ratio": round(w / h, 4) if w > 0 and h > 0 else None,
        "overflow_x": "scroll" if overflow_x else "clip",
        "overflow_y": "scroll" if overflow_y else "clip",
        "margins_vp": {
            "left": round(left, 2), "right": round(right, 2),
            "top": round(top, 2), "bottom": round(bottom, 2),
        },
        "safe_area": fixed_layer or "content",
    }


def _unit_ir(node: CodeBlockNode, parent_bbox: list[float]) -> dict:
    props = node.visual_props or {}
    bbox = _bbox(props)
    contract = _responsive_contract(props, parent_bbox, node.fixed_layer)
    collection = _infer_collection(props)
    result: dict[str, Any] = {
        "name": node.name,
        "source_node_id": node.source_node_id,
        "component_name": _component_filename(node),
        "type": node.code_block_type,
        "semantic_label": node.semantic_label,
        "layout": node.layout or {"type": "stack"},
        "responsive": contract,
        "visual": _visual_summary(props),
    }
    if collection:
        result["collection"] = collection
    image_assets = collect_image_assets(props)
    if image_assets:
        result["image_assets"] = image_assets
    if node.fixed_layer:
        result["fixed_layer"] = node.fixed_layer
    if node.kg_component:
        result["resolved_component"] = {
            "library": node.kg_lib,
            "component": node.kg_component,
            "slot_assignment": node.slot_assignment or node.resolved_component.get("slot_assignment", {})
            if isinstance(node.resolved_component, dict) else node.slot_assignment,
        }
    if node.children:
        next_parent = bbox if bbox[2] > 0 and bbox[3] > 0 else parent_bbox
        result["children"] = [_unit_ir(child, next_parent) for child in node.children]
    return result


def _component_filename(node: CodeBlockNode) -> str:
    from Agent.generation.prompt_builder import _safe_filename
    return _safe_filename(node.name)


def build_page_ir(root: CodeBlockNode) -> dict:
    """Build the whole-page PageIR; the output can be written to disk and injected
    into a prompt directly."""
    viewport = _bbox(root.visual_props or {})
    if viewport[2] <= 0 or viewport[3] <= 0:
        viewport = [0.0, 0.0, 375.0, 812.0]
    return {
        "schema_version": "1.0",
        "page": root.name,
        "viewport_vp": {"x": viewport[0], "y": viewport[1],
                        "width": viewport[2], "height": viewport[3]},
        "adaptation": {
            "reference_width_vp": viewport[2],
            "phone_width_range_vp": [320, 480],
            "tablet_breakpoint_vp": 600,
            "rules": [
                "页面区域用 anchor/flow/grid 约束，不按整屏统一缩放",
                "字体使用 fp，文本容器允许内容高度，避免大字体截断",
                "图片保持 aspectRatio 并使用 ImageFit.Cover",
                "固定栏适配系统安全区；重复内容优先 Grid/List",
                "绝对 position 仅用于局部 Stack 内叠层",
            ],
        },
        "page_layout": {
            "reference_composition": "stack",
            "inferred_responsive_flow": root.layout or {"type": "stack"},
            "rule": "参考屏幕先按 source_bbox_vp 还原；仅在屏幕尺寸变化时应用响应式 flow",
        },
        "units": [_unit_ir(child, viewport) for child in root.children],
    }


def _component_api_context(root: CodeBlockNode) -> list[dict]:
    from Agent.generation.prompt_builder import _component_import_module, _load_component_doc
    specs: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def walk(node: CodeBlockNode) -> None:
        if node.kg_component:
            key = (node.kg_lib, node.kg_component)
            if key not in seen:
                seen.add(key)
                specs.append({
                    "library": node.kg_lib,
                    "component": node.kg_component,
                    "import_module": _component_import_module(node.kg_lib, node.kg_component),
                    "doc": _load_component_doc(node.kg_lib, node.kg_component),
                })
        for child in node.children:
            walk(child)

    walk(root)
    return specs


def build_whole_page_prompt(root: CodeBlockNode, page_ir: dict, *, has_image: bool) -> str:
    """Build the whole-page generation prompt. Component APIs are pre-injected so
    a multimodal call can run without tools."""
    component_names = [_component_filename(child) for child in root.children]
    resolved_names = [
        child.kg_component for child in root.children if child.kg_component
    ]
    image_note = (
        "已附整页视觉参考图；以 PageIR 的几何为硬约束，以图片校正颜色、裁剪、图标和整体观感。"
        if has_image else
        "没有独立截图；以 Sketch 派生 PageIR/visual 字段为唯一视觉事实，不得自行重排。"
    )
    parts = [
        "【任务】一次生成完整 HarmonyOS ArkUI 页面及其必要组件文件。",
        image_note,
        "",
        "【PageIR：硬约束】",
        json.dumps(page_ir, ensure_ascii=False, indent=2),
        "",
        "【已匹配组件 API】",
        json.dumps(_component_api_context(root), ensure_ascii=False, indent=2),
        "",
        "【响应式与视觉要求】",
        "1. 参考宽度下严格还原 source_bbox_vp；不同宽度按 responsive anchors/width_mode/collection 适配。",
        "2. 页面优先用 Stack 保留区块全局位置；Row/Column/Grid/List 用于区块内部响应式排列。",
        "3. overflow_x=scroll 的区块必须使用横向 List/Scroll，不能用大于 100% 的宽度假装滚动。",
        "4. top/bottom fixed_layer 放在内容层之外并适配安全区；不得覆盖正文。",
        "5. source_facts.image_assets 以及每个 unit.image_assets 中 required=true 的图片都必须逐一使用给定 arkui_resource；禁止用渐变、Emoji、纯色块或网络图代替。",
        "6. 图片使用 Image(arkui_resource).objectFit(ImageFit.Cover)，并保留圆角、裁剪与 source_bbox_vp 对应关系。",
        "7. 自定义组件按注入 API 复用；若属性无法表达局部样式，用薄 wrapper 适配，不重写库内部实现。",
        "8. 字体使用 fp；手机使用流式宽度，Grid 在 >=600vp 时可增加列数并限制内容最大宽度。",
        "9. generation_constraints.overlays 的 front_node 必须在 back_node 之后绘制；clip_node 存在时必须在对应局部 Stack 开启裁剪。匹配组件只能替换内容实现，不得改变外层 bbox。",
        "",
        "【输出协议】",
        f"1. 首先输出主页面裸代码块 ```arkts```：@Entry @Component struct 名为 `{_component_filename(root)}`。",
        "2. 自定义直接子区块输出独立 ```component_file:Name.ets```，代码必须是 @Component export struct。",
        "3. resolved_component 已匹配的库组件优先在主页面按注入模块直接 import/call，不得复制其实现或强制套空 wrapper。",
        "4. 主页面必须 import 并引用所有直接子区块；不要输出解释、JSON 或 interface_json。",
        "5. 禁止在组件文件写 @Entry；禁止省略 build()；禁止输出未闭合围栏。",
        f"6. 预期直接子组件名：{', '.join(component_names) if component_names else '无（允许页面内联）'}。",
        f"7. 可直接复用的库组件：{', '.join(resolved_names) if resolved_names else '无'}。",
    ]
    return "\n".join(parts)
