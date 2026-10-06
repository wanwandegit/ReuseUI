"""doc-spec standard Markdown generator.

Uses the Skills/doc-spec output format as the contract and programmatically
generates component documents that build_layered_graph.py can parse: an H1
entity name, a first-paragraph description, keyword-bearing H2 sections and
keyword table headers.

Contract check: python Skills/doc-spec/scripts/verify_doc.py <file.md>
"""

from __future__ import annotations

from pathlib import Path


def _esc_cell(v) -> str:
    """Escape a table cell: remove newlines and pipes so the Markdown table stays intact."""
    return str(v or "").replace("|", "\\|").replace("\n", " ").replace("\r", " ").strip()


def component_md(
    name: str,
    description: str,
    module: str,
    attributes=None,
    events=None,
    types=None,
    examples=None,
    kind: str = "",
    interfaces=None,
    enums=None,
    role: str = "",
) -> str:
    """Generate a single component document (doc-spec standard format).

    attributes: [(name, type, required(bool), default, desc)]
    events:     [(name, signature_desc)]
    types:      [(type_name, [(value, desc)])]
    examples:   [code_str]
    kind:       declaration kind (builder/component/custom_dialog/reexport/element/
                unknown); generates the "组件类型" (component type) section, from
                which the LLM decides direct call vs instantiation.
    interfaces: [ComponentInterface-like]; each renders as its own H2 (PascalCase
                title), with a field table header "名称|类型|必填|默认|说明"
                (name|type|required|default|description) that the parsing side
                reads as TYPE and stores as PROPERTY in properties_json.
    enums:      [ComponentEnum-like]; each renders as its own H2 (PascalCase
                title), with a value table header "值|说明" (value|description)
                that the parsing side reads as ENUM and stores in
                enum_values_json.
    """
    attributes = attributes or []
    events = events or []
    types = types or []
    examples = examples or []
    interfaces = interfaces or []
    enums = enums or []
    # react: props declared as JSX fields (`type: ButtonType`); otherwise an
    # ArkUI chainable attribute setter (`type(value: T)`).
    react_props = kind == "react"

    lines = []
    if role == "wrapper":
        # Machine-readable role marker: markdown_parser._extract_doc_meta reads
        # it into doc_meta, and matching uses it to skip forwarding shells so
        # that only real components are matched.
        lines.append("<!--Role: wrapper-->")
        lines.append("")
    lines.append(f"# {name}")
    lines.append("")
    lines.append(description.strip() or f"{name} 自定义组件。")
    lines.append("")

    if kind:
        # Component type section: the declaration kind and how to call it, the
        # most important input for generation. The build pipeline does not map
        # this heading in _normalize_section_key, so it becomes an OTHER
        # Section, but the text still lands as a document-layer node in the
        # vector database and stays retrievable.
        from .arkts_utils import _kind_call_hint, _kind_display
        lines.append("## 组件类型")
        lines.append("")
        lines.append(f"本组件为 {_kind_display(kind)}。")
        lines.append("")
        lines.append(_kind_call_hint(kind))
        lines.append("")

    if module:
        lines.append("## 导入模块")
        lines.append("")
        lines.append("```ts")
        lines.append(module)
        lines.append("```")
        lines.append("")

    if attributes:
        lines.append("## 属性")
        lines.append("")
        for a_name, a_type, required, default, desc in attributes:
            # Match the official format: one H3 subsection, signature line and
            # parameter table per attribute, so the build pipeline creates a
            # separate Attribute node for each (instead of an aggregated
            # AttributeItem).
            lines.append(f"### {a_name}")
            lines.append("")
            lines.append(f"{a_name}: {a_type}" if react_props else f"{a_name}(value: {a_type})")
            if desc:
                lines.append("")
                lines.append(desc)
            lines.append("")
            lines.append("**参数：** ")
            lines.append("")
            lines.append("| 参数名 | 类型 | 必填 | 说明 |")
            lines.append("|--------|------|------|------|")
            lines.append(
                f"| value | {_esc_cell(a_type)} | {'是' if required else '否'} | "
                f"{_esc_cell(default or '-')} |"
            )
            lines.append("")

    if events:
        lines.append("## 事件")
        lines.append("")
        for e_name, sig in events:
            lines.append(f"### {e_name}")
            lines.append("")
            # react: JSX callback props; otherwise an ArkUI chainable event setter
            lines.append(f"{e_name}: {sig}" if react_props else f"{e_name}({sig})")
            lines.append("")

    if types:
        lines.append("## 类型")
        lines.append("")
        for type_name, values in types:
            lines.append(f"### {type_name}")
            lines.append("")
            lines.append("| 值 | 说明 |")
            lines.append("|----|------|")
            for v, desc in values:
                lines.append(f"| {_esc_cell(v)} | {_esc_cell(desc)} |")
            lines.append("")

    # interfaces / enums: each renders as its own H2 (PascalCase title) and goes
    # down the parsing side's TYPE branch. Do not use a "## 类型" (type) umbrella
    # heading: _normalize_section_key("类型") returns OTHER and
    # _looks_like_type_title("类型") is False, so the whole block would land in
    # OTHER and lose the Type nodes.
    if interfaces:
        for it in interfaces:
            lines.append(f"## {_esc_cell(it.name)}")
            lines.append("")
            if getattr(it, "description", ""):
                lines.append(it.description.strip())
                lines.append("")
            lines.append("**参数：**")
            lines.append("")
            lines.append("| 名称 | 类型 | 必填 | 默认 | 说明 |")
            lines.append("|------|------|------|------|------|")
            for f in it.fields:
                lines.append(
                    f"| {_esc_cell(f.name)} | {_esc_cell(f.type)} | "
                    f"{'是' if f.required else '否'} | {_esc_cell(f.default or '-')} | "
                    f"{_esc_cell(f.description)} |"
                )
            lines.append("")

    if enums:
        for en in enums:
            lines.append(f"## {_esc_cell(en.name)}")
            lines.append("")
            if getattr(en, "description", ""):
                lines.append(en.description.strip())
                lines.append("")
            lines.append("| 值 | 说明 |")
            lines.append("|----|------|")
            for v in en.values:
                lines.append(f"| {_esc_cell(v.value)} | {_esc_cell(v.description)} |")
            lines.append("")

    if examples:
        lines.append("## 示例")
        lines.append("")
        for code in examples:
            lines.append("```ts")
            lines.append(code.strip())
            lines.append("```")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_component_doc(out_dir: Path, name: str, md: str) -> Path:
    """Write one component document and return its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{name}.md"
    p.write_text(md, encoding="utf-8")
    return p


def write_readme(out_dir: Path, components, lang: str = "arkts") -> None:
    """Generate Readme-CN.md; lang picks the category label ("ArkTS组件" for arkts, else "组件")."""
    out_dir.mkdir(parents=True, exist_ok=True)
    category = "ArkTS组件" if (lang or "arkts") == "arkts" else "组件"
    lines = ["# 自定义组件库", "", f"- {category}"]
    for name in sorted(set(components)):
        lines.append(f"  - [{name}]({name}.md)")
    (out_dir / "Readme-CN.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
