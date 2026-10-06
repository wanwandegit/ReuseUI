"""Prompt construction for the divide-and-conquer generation stage, at CodeBlockNode granularity.

Divide-and-conquer generation runs bottom-up: children generate their code first, and when a
parent is generated its child-code section lists the child code directly, so nothing is written
back into visual_props.
Each block node is written to disk as its own component_file; a page node only imports and
references its child components and does not rewrite their implementations (rewriting would lose
the layout the children already computed exactly from the design coordinates).
"""

from __future__ import annotations

# ArkUI built-in component names, avoided in generated file and struct names (a clash fails compilation with "reserved tag name")
ARKUI_RESERVED_NAMES = frozenset({
    "Badge", "Navigation", "NavBar", "NavRouter", "List", "Grid", "GridItem",
    "Row", "Column", "Stack", "Flex", "Scroll", "ScrollBar", "Tabs", "TabBar",
    "TabContent", "ListItem", "ListItemGroup", "Text", "Image", "Button",
    "TextInput", "TextArea", "Search", "Checkbox", "Radio", "Switch", "Slider",
    "Progress", "LoadingProgress", "Panel", "Dialog", "Menu", "MenuItem",
    "MenuDivider", "Select", "Picker", "DatePicker", "TimePicker",
    "TextPicker", "CalendarPicker", "Rating", "Toggle", "Counter",
    "AlphabetIndexer", "Refresh", "Span", "ContainerSpan", "SymbolGlyph",
    "Video", "Web", "Canvas", "Shape", "Circle", "Ellipse", "Line",
    "Polyline", "Polygon", "Path", "Rect", "ImageSpan", "RichText",
    "Measurable", "Blank", "Divider", "Gauge", "LoadingProgress",
    "PatternLock", "PluginComponent", "QRCode", "RadioGroup",
    "RemoteWindow", "Sheet", "SideBarContainer", "Stepper", "StepperItem",
    "TextClock", "TextTimer", "XComponent", "FormComponent", "WaterFlow",
    # Decorator and compiler reserved names: when a struct shares a name with one of them,
    # the compiler resolves the decorator call as a reference to the struct
    # ("Type 'typeof Component' has no call signatures"), so they must be avoided too.
    "Component", "ComponentV2", "Entry", "Builder", "BuilderParam",
    "CustomDialog", "Observed", "ObservedV2", "State", "Prop", "Link",
    "Provide", "Consume", "Watch", "Reusable", "Preview", "Extend",
    "Styles", "StorageLink", "StorageProp", "LocalStorageLink",
    "LocalStorageProp", "Track", "Param", "Event",
})

import json
import re
from pathlib import Path

from Agent.generation.models import CodeBlockNode

# Custom component library import prefix convention (namespace -> @ohos prefix).
# Kept in sync with the import_base used when data_pipeline registers a library,
# so the reuse instruction derives the import path. Libraries not listed fall back to @ohos.<library name>.
# A library's own documented import statements take priority over this prefix.
_CUSTOM_LIB_IMPORT = {}

# Cache of the import map parsed from library docs: {namespace: {component name: @ohos module path}}.
# A component name may differ from its file name, so the actual import module follows
# the import statements recorded in the library docs, avoiding wrong paths in the reuse instruction.
_IMPORT_MAP_CACHE: dict[str, dict[str, str]] = {}

# Component documentation cache: {(namespace, component name): document text}.
# When generating a graph reuse node, the component document (declaration form,
# properties, examples) is injected into the prompt, so the model does not have to
# call kg_query on its own (which it often skips, reimplementing the component).
_COMPONENT_DOC_CACHE: dict[tuple[str, str], str] = {}

# Maximum length (characters) of the component document injected into the prompt; documents are 1 to 4 KB, so this only guards against abnormally large ones.
_MAX_COMPONENT_DOC_CHARS = 5000


def _load_component_import_map(namespace: str) -> dict[str, str]:
    """Parse the import lines of a library's documentation and return {component name: @ohos module path}.

    Parse each `import { A, B } from '@ohos.xxx.YYY'` line into a component-name to
    module-path map.
    """
    if not namespace or namespace in _IMPORT_MAP_CACHE:
        return _IMPORT_MAP_CACHE.get(namespace, {})
    lib_name = namespace.split(":")[-1] if ":" in namespace else namespace
    docs_dir = (
        Path(__file__).resolve().parent.parent.parent
        / "RAG_System" / "data_pipeline" / "docs" / "custom" / lib_name
    )
    mapping: dict[str, str] = {}
    if docs_dir.is_dir():
        _import_re = re.compile(r"import\s*\{([^}]+)\}\s*from\s*['\"](@ohos[^'\"]+)['\"]")
        for md in docs_dir.glob("*.md"):
            try:
                text = md.read_text(encoding="utf-8")
            except OSError:
                continue
            m = _import_re.search(text)
            if m:
                for comp in (x.strip() for x in m.group(1).split(",")):
                    if comp:
                        mapping[comp] = m.group(2)
    _IMPORT_MAP_CACHE[namespace] = mapping
    return mapping


def _load_component_doc(namespace: str, component: str) -> str:
    """Read a custom library component's doc-spec document (declaration form, properties, examples).

    Return an empty string when there is no hit, and the caller then skips the
    component API injection.
    """
    if not namespace or not component:
        return ""
    key = (namespace, component)
    if key in _COMPONENT_DOC_CACHE:
        return _COMPONENT_DOC_CACHE[key]
    lib_name = namespace.split(":")[-1] if ":" in namespace else namespace
    doc_file = (
        Path(__file__).resolve().parent.parent.parent
        / "RAG_System" / "data_pipeline" / "docs" / "custom" / lib_name
        / f"{component}.md"
    )
    text = ""
    if doc_file.is_file():
        try:
            text = doc_file.read_text(encoding="utf-8")
        except OSError:
            text = ""
    if len(text) > _MAX_COMPONENT_DOC_CHARS:
        text = text[:_MAX_COMPONENT_DOC_CHARS] + "\n...（文档过长已截断）"
    _COMPONENT_DOC_CACHE[key] = text
    return text


def _component_import_module(namespace: str, component: str) -> str:
    """Return the actual import module path of a custom library component (recorded in its
    document; the component name may differ from the file name).

    Fall back to the import prefix convention when there is no hit (component name equals file name).
    """
    mod = _load_component_import_map(namespace).get(component)
    if mod:
        return mod
    prefix = _CUSTOM_LIB_IMPORT.get(
        namespace, f"@ohos.{namespace.split(':')[-1] if namespace else 'custom'}."
    )
    return f"{prefix}{component}"


def _load_system_prompt() -> str:
    """Read the body of Agent/prompts/code-gen.md (frontmatter stripped) as the system prompt.

    It does not use --agent mode (which disables the Bash tool, so kg_query.py cannot be
    called); instead the same content is injected through --system-prompt, keeping Bash available.
    """
    md = Path(__file__).resolve().parent.parent.parent / "Agent" / "prompts" / "code-gen.md"
    text = md.read_text(encoding="utf-8")
    # Strip the frontmatter (the --- ... --- block)
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            text = text[end + 3:].strip()
    return text


SYSTEM_PROMPT = _load_system_prompt()



def _format_fills(fills: list) -> list:
    """Convert image_ref in fills to the $r('app.media.xxx') form and normalize linearGradient colors"""
    from pathlib import PurePath
    cleaned = []
    for f in fills:
        if isinstance(f, dict) and "image_ref" in f:
            name = PurePath(f["image_ref"]).stem
            cleaned.append({"$r": f"app.media.{name}"})
        elif isinstance(f, dict) and "linearGradient" in f:
            lg = f["linearGradient"]
            if isinstance(lg, dict) and "colors" in lg and isinstance(lg["colors"], list):
                colors = lg["colors"]
                if colors and isinstance(colors[0], str):
                    n = len(colors)
                    lg["colors"] = [
                        [c, round(i / (n - 1), 2) if n > 1 else 0.0]
                        for i, c in enumerate(colors)
                    ]
            cleaned.append(f)
        else:
            cleaned.append(f)
    return cleaned


def _format_visual_props(props: dict, compress_subnodes: bool = False) -> dict:
    """Recursively format visual_props, handling image_ref inside fills.

    Args:
        compress_subnodes: page-level compression; sub_nodes keep only the semantic
            overview (name/semantic_label/text/fills/kg_component/code_block_type) and
            drop x/y/width/height coordinates and deep nesting, which slims the page
            prompt substantially.
    """
    if not props:
        return props
    result = {}
    for k, v in props.items():
        if k == "fills" and isinstance(v, list):
            result[k] = _format_fills(v)
        elif k == "sub_nodes" and isinstance(v, list):
            # Drop nodes with hasClippingMask=true (a clipping-mask marker from the design
            # tool, not a real UI element, which the model would wrongly render as a colored overlay)
            filtered = [sn for sn in v if isinstance(sn, dict) and not sn.get("hasClippingMask")]
            if compress_subnodes:
                result[k] = [_compress_subnode(sn) for sn in filtered]
            else:
                result[k] = [_format_visual_props(sn) for sn in filtered]
        else:
            result[k] = v
    return result


# Fields kept when compressing a sub_node (to slim the page prompt)
_SUBNODE_KEEP_KEYS = (
    "name", "semantic_label", "text", "fills",
    "kg_component", "kg_lib", "code_block_type",
)


def _compress_subnode(sn: dict) -> dict:
    """Page-level sub_node compression: keep the semantic overview, drop coordinates and deep nesting.

    The dropped coordinate detail is carried by this node's layout plus the child code
    reference positioning, and page generation does not need duplicate raw pixel
    coordinates. fills keeps only non-empty entries (an actual background or gradient).
    """
    out: dict = {}
    for k in _SUBNODE_KEEP_KEYS:
        if k in sn:
            v = sn[k]
            if k == "fills":
                v = _format_fills(v) if v else None
                if not v:
                    continue
            out[k] = v
    return out


def _iter_unowned_associated_nodes(sub_nodes: list[dict]):
    """Recursively enumerate the substantive visual nodes on a page that no standalone block absorbed.

    Under the canonical matching-unit model, a none container such as the page background
    keeps nesting headings in sub_nodes at the second level or deeper. The page prompt
    only looked at the first level before, so it listed only Background and missed bare
    headings. Stop descending at a block to avoid lifting component-internal text to the
    page and rendering it twice.
    """
    stack = list(reversed(sub_nodes or []))
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        if node.get("code_block_type") == "block":
            continue

        text = str(node.get("text") or "").strip()
        label = str(node.get("semantic_label") or "")
        role = str(node.get("semantic_role") or "").lower()
        if text or role in {"text", "icon"} or "[图标" in label:
            yield node

        nested = node.get("sub_nodes")
        if isinstance(nested, list):
            stack.extend(reversed(nested))


def _safe_filename(name: str) -> str:
    """Turn a node name into a legal English PascalCase component file name.

    Reuses the split logic of code_tree._to_pascal; if the result contains no ASCII
    letter (e.g. an all-CJK or all-Cyrillic name), fall back to Component.
    If the result collides with an ArkUI built-in component or decorator reserved name
    (Badge, Navigation, Component, ...; Component is a decorator name and a struct of
    the same name fails with "Type 'typeof Component' has no call signatures"), append
    "Custom" to avoid the clash.
    """
    from Agent.generation.code_tree import _to_pascal
    pascal = _to_pascal(name)
    if not any(c.isascii() and c.isalpha() for c in pascal):
        pascal = "Component"
    # Avoid ArkUI built-in component and decorator reserved names (including the fallback name Component itself)
    if pascal in ARKUI_RESERVED_NAMES:
        return pascal + "Custom"
    return pascal


def _describe_fills(fills: list) -> str:
    """Turn a fills list into a human-readable description, used to annotate child backgrounds in the prompt."""
    descs = []
    for f in fills:
        if not isinstance(f, dict):
            continue
        if "backgroundColor" in f:
            descs.append(f"backgroundColor={f['backgroundColor']}")
        if "linearGradient" in f:
            lg = f["linearGradient"]
            colors = lg.get("colors", [])
            # A colors element may be a [color, position] pair (the ArkUI gradient
            # format), which plain join() rejects; take the first element (the color).
            color_strs = []
            for c in colors:
                if isinstance(c, (list, tuple)) and c:
                    color_strs.append(str(c[0]))
                else:
                    color_strs.append(str(c))
            descs.append(f"linearGradient({', '.join(color_strs)})")
        if "$r" in f:
            descs.append(f"image={f['$r']}")
    return "; ".join(descs) if descs else "无"


def _extract_export_structs(code: str) -> list[str]:
    """Extract the export struct names from a child's generated code, so the parent imports them accurately.

    Match `export struct Foo` / `@Component export struct Foo` and avoid the model
    referencing another name imported inside the child, which causes a "no exported
    member" compile error.
    """
    import re
    return [m.group(1) for m in re.finditer(r"export\s+struct\s+(\w+)", code)]


def _build_unified_prompt(node: CodeBlockNode) -> str:
    """Build the prompt for any node type.

    Structure: node info, then visual properties, then child code, then generation requirements.

    A graph reuse node (one with kg_component) is treated as a leaf: it only reuses the
    library component and injects no child code, child layout or child instructions, to
    avoid conflicting with the component-library reuse instruction. Child code is still
    shown to the parent page for reference positioning, but this node is not asked to
    implement the children.
    """
    parts = []
    is_kg_reuse = bool(node.kg_component)

    # ── Current node info ──
    if node.code_block_type == "page":
        parts.append("【当前页面】")
    else:
        parts.append("【当前片段】")
    parts.append(f"- 名称: {node.name}")
    parts.append(f"- 类型: {node.code_block_type}")
    if node.semantic_label:
        parts.append(f"- 语义: {node.semantic_label}")
    if node.generation_unit_id:
        parts.append(f"- 生成粒度: canonical MatchingUnit `{node.generation_unit_id}`"
                     f"（{node.generation_unit_kind or 'custom_block'}）")

    # ── Visual properties ──
    if node.visual_props:
        # Page-level sub_nodes are compressed: a page needs only the semantic overview,
        # not raw pixel coordinates, and compression shrinks the page prompt a lot.
        is_page = node.code_block_type == "page"
        visual = _format_visual_props(node.visual_props, compress_subnodes=is_page)
        parts.append("")
        parts.append("【视觉属性】")
        parts.append(json.dumps(visual, ensure_ascii=False, indent=2))

    # ── Child node code ──
    children_with_code = [c for c in node.children if c.generated_code]
    if children_with_code:
        # Count name occurrences for numbering
        name_counts: dict[str, int] = {}
        for child in children_with_code:
            name_counts[child.name] = name_counts.get(child.name, 0) + 1
        name_seen: dict[str, int] = {}

        parts.append("")
        parts.append("【子节点代码】")
        # Geometry of the current (parent) node, to convert child absolute coordinates to relative percentages
        pv = node.visual_props if isinstance(node.visual_props, dict) else {}
        p_x = pv.get("x"); p_y = pv.get("y")
        p_w = pv.get("width"); p_h = pv.get("height")
        # Layout type of the parent node (from layout_inference): decides how children are referenced
        layout = node.layout or {}
        layout_type = layout.get("type", "stack")
        for child in children_with_code:
            # Original child name (the design tool layer name)
            label = child.name
            count = name_seen.get(label, 0) + 1
            name_seen[label] = count
            if name_counts[label] > 1:
                label = f"{label}-{count}"
            parts.append(f"--- {label} ---")
            # Annotate the child's export struct name and file name so the parent imports it
            # accurately (a jump-level import of an inner name causes a "no exported member" error)
            struct_names = _extract_export_structs(child.generated_code)
            if struct_names:
                parts.append(f"import 用: import {{ {', '.join(struct_names)} }} from './{_safe_filename(child.name)}'")
            if child.semantic_label:
                parts.append(f"语义: {child.semantic_label}")
            # Fixed viewport layer (bottom/top bar): floating, does not scroll with content, highest zIndex
            child_fixed = getattr(child, "fixed_layer", "")
            if child_fixed:
                parts.append(f"【固定层】此子组件是{'底部' if child_fixed == 'bottom' else '顶部'}固定栏，"
                             f"必须悬浮在视口{'底' if child_fixed == 'bottom' else '顶'}部、"
                             f"不随内容滚动、显示在最上层（设 .zIndex(10) 或更高）")
            # Annotate the child's own fills so the model knows which level carries the background/gradient
            if child.visual_props:
                fills = child.visual_props.get("fills", [])
                if fills:
                    fills_desc = _describe_fills(fills)
                    parts.append(f"背景: {fills_desc}（此子组件自身已含该背景，引用时无需重复设置）")
            # Coordinate info and reference form, branching on layout type
            # - stack: inject a position percentage relative to the parent (absolute layout, pixel-faithful)
            # - row/column: inject size percentages only; the flow container places the child (no position)
            # - fixed layer: even under a scroll/flow parent, pin it to the viewport (highest zIndex)
            if child.visual_props:
                x = child.visual_props.get("x")
                y = child.visual_props.get("y")
                w = child.visual_props.get("width")
                h = child.visual_props.get("height")
                if x is not None and y is not None:
                    parts.append(f"原图坐标: x={x:.0f}, y={y:.0f}, w={w:.0f}, h={h:.0f}")
                    if (p_x is not None and p_y is not None
                            and p_w and p_h and p_w > 0 and p_h > 0
                            and w is not None and h is not None):
                        rw = w / p_w * 100
                        rh = h / p_h * 100
                        if layout_type == "stack" or child_fixed:
                            rx = (x - p_x) / p_w * 100
                            ry = (y - p_y) / p_h * 100
                            parts.append(f"引用定位(直接套用): .width('{rw:.1f}%').height('{rh:.1f}%')"
                                         f".position({{ x: '{rx:.1f}%', y: '{ry:.1f}%' }})")
                        else:
                            uniform = layout.get("uniform", False)
                            size_hint = "'1fr'" if uniform else f"'{rw:.1f}%'"
                            parts.append(f"引用尺寸: .width({size_hint}).height('{rh:.1f}%')"
                                         f"（位置由父级{layout_type.upper()}容器排布，勿设 position）")
            # A page node only assembles imports and does not inject the full child code:
            # full child code times many children makes the page prompt and output huge
            # and easily truncated by max_tokens. The page prompt needs only the import
            # hint and the reference positioning above; a block node still needs the full child code.
            if node.code_block_type != "page":
                parts.append(child.generated_code)
            parts.append("")

    # Flattened related nodes in visual_props.sub_nodes (page title, settings icon, a link,
    # ...) are not standalone child components but still must be generated. Recurse through
    # none containers; stop at a block, so component-internal content is not rendered twice.
    sub_nodes = node.visual_props.get("sub_nodes", []) if isinstance(node.visual_props, dict) else []
    associated_nodes = list(_iter_unowned_associated_nodes(sub_nodes))
    if associated_nodes:
        parts.append("")
        parts.append("【其他关联节点】")
        parts.append("以下节点未被任何子组件吸收，必须渲染为对应 Text/组件并按其坐标放置，不得省略。")
        for sn in associated_nodes:
            sn_name = sn.get("name", "?")
            sn_x = sn.get("x")
            sn_y = sn.get("y")
            sn_w = sn.get("width")
            sn_h = sn.get("height")
            sn_label = sn.get("semantic_label", "")
            sn_text = sn.get("text", "")
            if sn_x is not None and sn_y is not None:
                text_hint = f" 文本: {sn_text}" if sn_text else ""
                parts.append(f"- {sn_name}: 原图坐标 x={sn_x:.0f}, y={sn_y:.0f}, w={sn_w:.0f}, h={sn_h:.0f}"
                             f"{text_hint}"
                             f"{' 语义: ' + sn_label[:60] if sn_label else ''}")

    # ── Generation requirements ──
    # Layout type hint: which container lays out this node's children (from layout_inference)
    _layout = node.layout or {}
    _lt = _layout.get("type", "stack")
    _scroll = bool(_layout.get("scroll"))
    _has_fixed = any(getattr(c, "fixed_layer", "") for c in node.children)
    if _scroll:
        # Scrollable content layer: vertical flow wrapped in a Scroll; position has no
        # effect inside it. A fixed layer floats outside the Scroll (last in the Stack, highest zIndex).
        parts.append(
            "【本节点布局】本页面含可滚动内容层：用 `Scroll() { Column({ space: N }) { ... } }` 包裹"
            "**内容子组件**（列表/Feed/表单等纵向流式，只设尺寸不设 position，位置由 Column 自动排布）。"
            "若存在标记【固定层】的底部/顶部导航栏，则页面外层用 `Stack() { Scroll(){...}; 固定栏() }`，"
            "固定栏**放在 Scroll 之后**声明并设 `.zIndex(10)`，使其悬浮在视口、不随内容滚动、显示在最上层。"
        )
    elif _lt in ("row", "column"):
        _gap = _layout.get("gap", 0)
        _align = _layout.get("align", "center")
        _uniform = _layout.get("uniform", False)
        if _lt == "row":
            # Row.alignItems takes VerticalAlign (Top/Center/Bottom)
            # gap is set through the constructor parameter Row({space:N}) (more robust than .gap())
            _align_map = {"start": "VerticalAlign.Top", "center": "VerticalAlign.Center", "end": "VerticalAlign.Bottom"}
        else:
            # Column.alignItems takes HorizontalAlignment (Start/Center/End)
            _align_map = {"start": "HorizontalAlignment.Start", "center": "HorizontalAlignment.Center", "end": "HorizontalAlignment.End"}
        _ark_align = _align_map.get(_align, _align_map["center"])
        _container = _lt.capitalize() + "({ space: " + str(int(_gap)) + " }){...}.alignItems(" + _ark_align + ")"
        _size_rule = "子组件等宽，用 width('1fr') 均分" if _uniform else "子组件尺寸见【子节点代码】的「引用尺寸」"
        parts.append("【本节点布局】子组件按 " + _lt.upper() + " 流式排列：用 " + _container + " 容器包裹所有子组件；" + _size_rule + "；**不得用 Stack+position 定位子组件**，位置由容器自动排布")
    else:
        parts.append("【本节点布局】子组件用 Stack 绝对定位：按【子节点代码】的「引用定位」设 .position({x,y})，容器用 Stack(){...}.width('100%').height('100%')")
        if _has_fixed:
            parts.append("若存在标记【固定层】的子组件，它们在 Stack 中**最后声明**并设 `.zIndex(10)`，"
                         "悬浮在视口、显示在最上层（Stack 内靠后声明的元素天然盖住先声明的，zIndex 再显式抬高）")
    parts.append("【生成要求】")
    n = 1
    if node.kg_component:
        lib_mod = _component_import_module(node.kg_lib or "", node.kg_component)
        parts.append(f"{n}. 【组件库复用】本节点已匹配为自定义组件库 {node.kg_lib or '自定义'} 的 `{node.kg_component}`。"
                     f"请 `import {{ {node.kg_component} }} from '{lib_mod}'`。"
                     f"自定义组件代码格式不固定，请按该组件在库中的**实际声明形式**调用：\n"
                     f"  - 若是 **@Builder function**：在 build() 里**直接调用** `{node.kg_component}({{...可选参数}})`，"
                     f"**不能链式 .width()/.height()/.position()**（返回 void 编译报错），尺寸/位置用外层容器包裹；\n"
                     f"  - 若是 **@Component struct**：正常实例化 `{node.kg_component}()`，可链式设置属性。\n"
                     f"**不要重新实现 {node.kg_component} 的内部结构/样式**——复用库组件保持一致性。"
                     f"若本文件 struct 名与库组件同名（文件名约定要求），import 必须用别名避免声明冲突，"
                     f"如 `import {{ {node.kg_component} as {node.kg_component}Item }} from '{lib_mod}'`，"
                     f"build() 中实例化别名。"); n += 1
        # The component API document is injected directly (deterministic pre-retrieval,
        # zero LLM cost): declaration form, property table and examples are all given, so
        # the model instantiates from the document without deciding to call kg_query.
        doc = _load_component_doc(node.kg_lib or "", node.kg_component)
        if doc:
            parts.append("")
            parts.append(f"【组件 API】库组件 `{node.kg_component}` 的官方文档（声明形式/属性/示例，以此为准）：")
            parts.append(doc)
            parts.append("按上述文档的属性表实例化组件，把设计稿文本值传给对应属性；"
                         "示例中出现但 import 语句未列出的辅助类型/枚举（如 VvBottomTabItem）也需一并 import。")
    if node.code_block_type == "page":
        parts.append(f"{n}. 先输出主页面代码块(```arkts```)，包含 @Entry + @Component struct 与 build()，"
                     "并在 build() 中引用下面所有子片段/组件；此主页面代码块必须输出，不可省略"); n += 1
    elif node.code_block_type == "block":
        parts.append(f"{n}. 输出 @Component + export struct 声明的完整组件代码，struct 名必须为 `{_safe_filename(node.name)}`"
                     f"（与文件名一致，确保父节点 import 时 struct 名和文件 stem 匹配，否则报 'no exported member'），"
                     f"放在 ```component_file:{_safe_filename(node.name)}.ets``` 围栏中（首行写 ```component_file:{_safe_filename(node.name)}.ets，"
                     "下一行起直接写 ArkTS 代码，不要再嵌套 ```arkts 等内层围栏，最后用单个 ``` 闭合）"); n += 1
    else:
        parts.append(f"{n}. 输出 UI 布局代码片段"); n += 1
    parts.append(f"{n}. 样式需与视觉属性一致，【视觉属性】中的 fills 是设计稿的准确数据（backgroundColor/linearGradient/image_ref），以此为颜色/背景/渐变的标准来源"); n += 1
    if node.generation_unit_id and not node.kg_component:
        parts.append(f"{n}. 本节点是一个完整实例边界；基于本 Unit 的全部视觉属性一次性实现，"
                     "不要把内部普通图层重新拆成额外组件文件。只有【子节点代码】中明确列出的嵌套 Unit 才作为子组件引用"); n += 1
    parts.append(f'{n}. 【语义标签】中的颜色描述分两类：「背景=...」来自设计稿 fills 数据（可信，与【视觉属性】一致），'
                 '「文字=...」是多模态视觉判断（fills 通常无文字色数据，可参考）。'
                 '节点 visual_props 的 fills 为空时，不得编造 backgroundColor（保持透明/继承父级）；'
                 '文字色无数据时默认黑色（#000000），不得设为白色除非有深色背景衬底'); n += 1
    if children_with_code:
        parts.append(f"{n}. 子节点已封装为独立 @Component（见【子节点代码】），其内部布局/样式/坐标均已定稿。"
                     "父节点只能 import 并在 build() 中引用这些子组件，**严禁重写、改写或内联子组件的内部实现**——"
                     "重写会破坏子节点已按设计稿坐标精确计算的布局（位置、尺寸、颜色均会丢失）。"); n += 1
        parts.append(f"{n}. 按【本节点布局】指引引用子组件：流式布局(Row/Column)时只设尺寸(width/height 或 1fr)、不设 position，位置由容器排布；"
                     "Stack 绝对定位时按【子节点代码】的「引用定位」设 width+height+position 三件套。"
                     "**漏设 width/height 会导致子组件默认撑满、与相邻组件重叠粘连**；"
                     "本节点的宽高见【视觉属性】的 width/height 字段"); n += 1
        parts.append(f"{n}. 子组件的内部定位（其 build() 内部的 position）由子节点自己负责，父节点不得在引用时覆盖；"
                     "纯文本/图标类子组件（如标题、标签）不应在自身 build() 内设 position——"
                     "其位置由父节点的 position 决定，内部自设 position 会与父节点定位叠加导致错位"); n += 1
        parts.append(f"{n}. **只能引用【子节点代码】段明确列出的直接子组件**，不得引用子节点代码内部 import/使用的其他组件"
                     "（那些是子组件的内部实现细节，跳级引用会丢失中间层的背景/渐变/fills）。"
                     "若【子节点代码】中某子组件标注了「背景: backgroundColor=...」或「背景: linearGradient(...)」，"
                     "引用该子组件即继承其背景，不得改用其内部的无背景叶子组件替代"); n += 1
    parts.append(f"{n}. 所有 width/height 一律用百分比字符串（如 width('47.2%')），**禁止使用固定像素数字**"
                 "（如 width(60)）——固定像素在不同分辨率下不缩放，且与百分比定位混用会导致尺寸错乱。"
                 "字号 fontSize、描边 strokeWidth 等非布局属性可用数字，但容器/元素的宽高必须百分比"); n += 1
    parts.append(f"{n}. 布局方式由【本节点布局】决定：流式(Row/Column)时用对应容器包裹子组件并设 gap/alignItems，Stack 时用 Stack(){...}.width('100%').height('100%') 按坐标定位；position 的 x/y 值用百分比（如 position: {{ x: '8.8%', y: '1.8%' }}）；**容器宽高用 width('100%').height('100%')**；"
                 "**Stack 没有 justifyContent/alignItems 属性**（编译报 'Property does not exist on type StackAttribute'），"
                 "Stack 内子组件对齐/居中用 `.alignContent(Alignment.Center)` 或构造参数 `Stack({ alignContent: Alignment.Center })`"); n += 1
    parts.append(f"{n}. 图像资源可使用视觉属性或子节点代码中出现的 $r('app.media.xxx')，不得编造不存在的资源名；裁剪图片用clip直接加在Image上，不得在图片上方叠加带backgroundColor的遮罩层"); n += 1
    parts.append(f"{n}. Text 组件不应设置固定 width 和 height，让文字自适应宽度；如需限制行数用 .maxLines(1) + .textOverflow({{ overflow: TextOverflow.Ellipsis }})"); n += 1
    parts.append(f"{n}. 将 ArkTS 代码放在 ```arkts ... ``` 代码块内"); n += 1
    if node.code_block_type == "page":
        parts.append(f"{n}. 子节点已作为独立组件存在，主页面只需 import 并在 build() 中按坐标引用它们；"
                     "**不得再用 ```component_file``` 重新输出任何已存在的子组件文件**"
                     "（这会覆盖子节点已精生成的实现、丢失布局）。"
                     "仅在确有全新片段未被任何子节点覆盖时才输出新 component_file，且不得与已有组件同名；"
                     "主页面代码块必须输出，包含 @Entry + @Component struct 与 build() 引用所有子组件"); n += 1
    if node.code_block_type == "page" and children_with_code:
        parts.append(f"{n}. 【重要】必须引用【子节点代码】中列出的**所有**子组件，不得遗漏任何一个。每个子组件都需在build()中import并引用，漏引会导致该组件在渲染中缺失"); n += 1
    parts.append(f"{n}. 除代码外不输出解释")

    return "\n".join(parts)
