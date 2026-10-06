from typing import Dict, List, Tuple, Union, Optional
from collections import defaultdict
from pathlib import Path
from markdown_it import MarkdownIt
from markdown_it.token import Token
from markdown_it.tree import SyntaxTreeNode
import json
import re

class MarkdownParser:
    """Markdown document parser"""
    
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.md = MarkdownIt("commonmark").enable('table')
        self.tree: Optional[SyntaxTreeNode] = None
        self.sections = defaultdict(list)
        self.raw_text: str = ""
        self._doc_meta: Dict[str, str] = {}
        self._derived: Dict[str, object] = {}
        self._html_tag_re = re.compile(r"<[^>]+>")
        
    def _build_tree(self):
        """Build the syntax tree"""
        with open(self.file_path, "r", encoding="utf-8") as f:
            self.raw_text = f.read()
        tokens = self.md.parse(self.raw_text)
        self.tree = SyntaxTreeNode(tokens)

        if not self.tree or not self.tree.children:
            print("无法抽象为AST树。")
            return

    def _node_text(self, node: Optional[SyntaxTreeNode]) -> str:
        """
        Extract plain text from a SyntaxTreeNode subtree as far as possible.

        Note: markdown-it tree nodes represent some line breaks and inline HTML tags
        (such as <br/> or <sup>) as different token types. This does a lightweight
        "textualization" to improve extraction quality for tables, lists, and similar
        structures.
        """
        if node is None:
            return ""

        parts: List[str] = []

        def walk(n: SyntaxTreeNode) -> None:
            # Common text tokens
            if getattr(n, "type", None) in {"text", "code_inline"}:
                c = getattr(n, "content", "") or ""
                if c:
                    parts.append(str(c))
                return

            # Line break / HTML (commonly <br/>, <sup>xx+</sup>)
            if getattr(n, "type", None) in {"softbreak", "hardbreak"}:
                parts.append("\n")
                return
            if getattr(n, "type", None) == "html_inline":
                html = str(getattr(n, "content", "") or "")
                if "<br" in html.lower():
                    parts.append("\n")
                # Other html_inline (such as <sup>) affects heading cleaning inside headings, so it is not concatenated here
                return

            # Recurse
            for ch in getattr(n, "children", []) or []:
                walk(ch)

        walk(node)
        text = "".join(parts)
        # Collapse whitespace: keep newlines but squeeze runs of spaces so table cells do not show odd gaps
        text = re.sub(r"[ \t\u00A0]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    def _clean_heading_text(self, text: str) -> str:
        if not text:
            return ""
        # Strip HTML tags such as <sup> while keeping their text (for example 23+)
        cleaned = self._html_tag_re.sub("", text)
        cleaned = re.sub(r"[ \t\u00A0]+", " ", cleaned)
        return cleaned.strip()

    def _derive_entity_names(self, name: str) -> Dict[str, object]:
        """
        Derive the primary entity's set of candidate names from the H1 title, for later
        section matching and graph alignment.

        Common formats:
        - component class: ArcButton
        - module page: @ohos.xxx (alias)
        """
        raw = (name or "").strip()
        qualified = ""
        alias = ""

        m = re.match(r"^\s*(@[^\s(]+)\s*\(\s*([^)]+?)\s*\)\s*$", raw)
        if m:
            qualified = m.group(1).strip()
            alias = m.group(2).strip()

        # Some titles may look like "@ohos.xxx (yyy) ..." with an extra suffix
        if not qualified and raw.startswith("@"):
            qualified = raw.split()[0].strip()

        names: List[str] = []
        for cand in (raw, qualified, alias):
            cand = (cand or "").strip()
            if cand and cand not in names:
                names.append(cand)

        return {
            "raw": raw,
            "qualified": qualified or raw,
            "alias": alias or "",
            "candidates": names,
        }

    def _extract_doc_meta(self) -> Dict[str, str]:
        """
        Extract document-header meta (HTML comment blocks), for example:
        <!--Kit: xxx-->
        <!--Subsystem: xxx-->
        <!--Owner: ...-->
        """
        meta: Dict[str, str] = {}
        if not self.raw_text:
            return meta

        # Scan only the opening portion to avoid the cost of a full-file regex
        head = self.raw_text[:4000]
        for m in re.finditer(r"^<!--\s*([^:>]+?)\s*:\s*(.*?)\s*-->$", head, flags=re.MULTILINE):
            key = m.group(1).strip()
            val = m.group(2).strip()
            if key and val:
                meta[key] = val
        return meta

    def _extract_capabilities_versions(self) -> Dict[str, object]:
        """
        Extract constraint information such as system capability, atomic service API, and
        API version. These are key fields for graph constraint generation and must be
        extracted structurally rather than left only in note/metadata.
        """
        result: Dict[str, object] = {
            "system_capabilities": [],
            "atomic_service_api_text": None,
            "api_versions": [],
        }
        if not self.raw_text:
            return result

        text = self.raw_text

        # System capability: **系统能力：** SystemCapability.xxx
        caps = re.findall(r"\*\*系统能力：\*\*\s*([^\n\r]+)", text)
        caps = [c.strip() for c in caps if c.strip()]
        if caps:
            # Deduplicate, preserving order
            seen = set()
            uniq = []
            for c in caps:
                if c not in seen:
                    seen.add(c)
                    uniq.append(c)
            result["system_capabilities"] = uniq

        # Atomic service API: **原子化服务API：** starting from API version 12 ...
        m = re.search(r"\*\*原子化服务API：\*\*\s*([^\n\r]+)", text)
        if m:
            result["atomic_service_api_text"] = m.group(1).strip()

        # API version: may appear multiple times, collect all numbers
        versions = re.findall(r"API\s*version\s*(\d+)", text, flags=re.IGNORECASE)
        if versions:
            result["api_versions"] = sorted({int(v) for v in versions})

        return result

    def _extract_component_info(self) -> Dict[str, str]:
        """Extract basic component information"""
        info = {"name": "", "description": [], "note": []}
        in_note = False
        
        for node in self.tree.children:
            # Extract component name (H1)
            if node.tag == 'h1' and hasattr(node, 'children'):
                info["name"] = self._clean_heading_text(self._node_text(node))
            
            # Extract description (first paragraph after H1)
            elif node.tag == 'p' and not info["description"] and hasattr(node, 'children'):
                txt = self._node_text(node)
                if txt:
                    info["description"] = [txt]

            # Extract a list in the description (ul/ol)
            elif node.tag in ['ul', 'ol'] and not info["description"]:
                list_items = []
                for child in node.children:    # bullet_list -> list_item -> paragraph -> inline
                    if child.tag == 'li' and hasattr(child, 'children'):
                        item_txt = self._node_text(child)
                        if item_txt:
                            list_items.append(item_txt)
                if list_items:
                    info["description"] = ["\n".join(list_items)]  # join list items with newlines

            # Extract notes (blockquote)
            elif node.tag == 'blockquote':
                for node_child in getattr(node, "children", []) or []:
                    child_txt = self._node_text(node_child)
                    if child_txt and "说明：" in child_txt:
                        in_note = True
                        continue
                    if not in_note:
                        continue

                    if node_child.tag == 'p':
                        if child_txt:
                            info["note"].append(child_txt)
                    elif node_child.tag in ['ul', 'ol']:  # handle a list inside a note
                        list_items = []
                        for li_child in getattr(node_child, "children", []) or []:
                            if li_child.tag == 'li':
                                li_txt = self._node_text(li_child)
                                if li_txt:
                                    list_items.append(li_txt)
                        if list_items:
                            info["note"].append("\n".join(list_items))  # join list items with newlines
            
            # Stop collecting basic description at H2
            elif node.tag == 'h2':
                break
                
        info["description"] = " ".join(info["description"])
        info["note"] = " ".join(info["note"])
        return info

    def _normalize_section_title(self, title: str) -> str:
        """
        Normalize a section title, so that "example / attribute / interface / event /
        imported module / error code" are extracted consistently across documents.
        Note: this returns a canonical key and does not change the original title (the
        original title is still kept in sections).
        """
        if not title:
            return "OTHER"

        t = title.strip().lower()
        mapping = [
            ("示例", "EXAMPLE"),
            ("example", "EXAMPLE"),
            ("开发示例", "EXAMPLE"),
            ("属性", "ATTRIBUTE"),
            ("attribute", "ATTRIBUTE"),
            ("接口", "API"),
            ("api", "API"),
            ("方法", "API"),
            ("事件", "EVENT"),
            ("event", "EVENT"),
            ("回调", "EVENT"),
            ("导入模块", "MODULE"),
            ("import", "MODULE"),
            ("错误码", "ERROR_CODE"),
            ("error code", "ERROR_CODE"),
            ("异常", "ERROR_CODE"),
            ("返回值", "RETURN"),
            ("参数", "PARAM"),
        ]
        for k, v in mapping:
            if k in t:
                return v
        return "OTHER"

    def _extract_error_codes_from_sections(self, sections: Dict[str, list]) -> List[Dict[str, str]]:
        """
        Extract error-code tables from sections as far as possible:
        - the title contains "错误码", or
        - a header field such as "错误码ID" appears in the section content, or
        - an error-code topic document (errorcode-*.md) whose H2 title is itself of the
          form "100017 描述": such sections are paragraph-style (**错误信息** plus English
          text, or **错误描述** plus Chinese text) with no table. For a section whose
          title is a numeric code, take the code from the title and the message from the
          paragraph.
        Returns: [{code, message, section_title}...]
        """
        error_codes: List[Dict[str, str]] = []
        _ERRCODE_TITLE_RE = re.compile(r"^(\d{5,6})\s+\S")

        def parse_table(table_rows: List[Dict[str, str]], section_title: str):
            for row in table_rows:
                # Common headers: error code ID / error message
                code = None
                msg = None
                for k, v in row.items():
                    kk = str(k).strip().lower()
                    if "错误码" in kk and ("id" in kk or "编号" in kk):
                        code = str(v).strip()
                    if "错误" in kk and ("信息" in kk or "message" in kk):
                        msg = str(v).strip()
                if code and msg:
                    error_codes.append({"code": code, "message": msg, "section_title": section_title})

        def parse_paragraph_errorcode(section_title: str, items: list):
            """Paragraph-style error-code section: title "100017 描述", content **错误信息**/<msg>/..."""
            m = _ERRCODE_TITLE_RE.match(section_title)
            if not m:
                return
            code = m.group(1)
            # Take the first non-marker text after **错误信息** as the message; fall back to
            # the first after **错误描述**; then fall back to the title's description part
            message = ""
            texts = [str(it.get("content", "")).strip()
                     for it in (items or [])
                     if isinstance(it, dict) and it.get("type") == "text"]
            # Skip the ** marker ** lines and find the first real text
            marker_idx = -1
            for idx, t in enumerate(texts):
                if "错误信息" in t or "错误描述" in t:
                    marker_idx = idx
                    continue
                if marker_idx >= 0 and t:
                    message = t
                    break
            if not message:
                # Fallback: the first non-marker text
                for t in texts:
                    if t and not t.startswith("**"):
                        message = t
                        break
            if not message:
                # Fallback: the title's description part (drop the leading numeric code)
                message = re.sub(r"^\d{5,6}\s+", "", section_title).strip()
            if code and message:
                error_codes.append({"code": code, "message": message, "section_title": section_title})

        for section_title, items in sections.items():
            normalized = self._normalize_section_title(section_title)
            # Priority: a paragraph-style error code whose title is a numeric code (the errorcode-*.md genre)
            if _ERRCODE_TITLE_RE.match(section_title):
                parse_paragraph_errorcode(section_title, items or [])
            for item in items or []:
                if isinstance(item, dict) and item.get("type") == "table":
                    table_rows = item.get("content") or []
                    if not isinstance(table_rows, list) or not table_rows:
                        continue

                    # Parse only for an "error code section" or a table whose header has an error-code field
                    if normalized == "ERROR_CODE":
                        parse_table(table_rows, section_title)
                        continue

                    headers = set()
                    for row in table_rows:
                        if isinstance(row, dict):
                            for k in row.keys():
                                headers.add(str(k))
                    header_text = " ".join(headers)
                    if "错误码" in header_text and ("错误信息" in header_text or "ID" in header_text or "id" in header_text.lower()):
                        parse_table(table_rows, section_title)

        # Deduplicate (the same code+message may repeat across overloaded methods)
        seen = set()
        uniq = []
        for e in error_codes:
            key = (e.get("code"), e.get("message"))
            if key not in seen:
                seen.add(key)
                uniq.append(e)
        return uniq

    def _parse_table(self, node: SyntaxTreeNode) -> List[Dict]:
        """Parse table data"""
        table_data = []
        headers = []
        
        if not hasattr(node, 'children'):
            return table_data
        
        # Extract the header row
        thead = next((n for n in node.children if n.tag == 'thead'), None)
        if thead and hasattr(thead, 'children'):
            header_row = next((n for n in thead.children if n.tag == 'tr'), None)
            if header_row and hasattr(header_row, 'children'):
                headers = []
                for cell in header_row.children:
                    if cell.tag != 'th':
                        continue
                    h = self._node_text(cell)
                    headers.append(h)

        # Extract the table body
        tbody = next((n for n in node.children if n.tag == 'tbody'), None)
        if tbody and hasattr(tbody, 'children'):
            for row in tbody.children:
                if row.tag == 'tr' and hasattr(row, 'children'):
                    cells = []
                    for cell in row.children:
                        if cell.tag != 'td':
                            continue
                        cells.append(self._node_text(cell))
                    if len(cells) == len(headers):
                        table_data.append(dict(zip(headers, cells)))
        
        return table_data

    def _parse_code_blocks(self, node: SyntaxTreeNode) -> List[Dict]:
        """Parse code blocks"""
        if not hasattr(node, 'children'):
            return []
        
        return [{
            "language": n.info.strip(),
            "content": n.content.strip()
        } for n in node.children if n.tag == 'code_block' and hasattr(n, 'info') and hasattr(n, 'content')]

    def _parse_section(self, section_node: SyntaxTreeNode) -> Union[List, Dict]:
        """Parse section content"""
        content = []
        current_subsection = None
        
        if not hasattr(section_node, 'children'):
            return content
        
        for node in section_node.children:
            # Parse a subsection (H3)
            if node.tag == 'h3' and hasattr(node, 'children'):
                if current_subsection:
                    content.append(current_subsection)
                current_subsection = {
                    "title": self._clean_heading_text(self._node_text(node)),
                    "content": []
                }
            
            # Parse a table
            elif node.tag == 'table':
                table_data = self._parse_table(node)
                if table_data:
                    entry = {"type": "table", "content": table_data}
                    if current_subsection:
                        current_subsection["content"].append(entry)
                    else:
                        content.append(entry)
            
            # Parse a code block
            elif node.tag == 'code':
                code = {
                    "type": "code",
                    "language": node.info.strip() if hasattr(node, 'info') else None,
                    "content": node.content.strip() if hasattr(node, 'content') else None
                }
                if current_subsection:
                    current_subsection["content"].append(code)
                else:
                    content.append(code)
            
            # Parse a paragraph
            elif node.tag == 'p' and hasattr(node, 'children'):
                # Walk all inline children of the paragraph
                for child in node.children:
                    if child.type == 'inline':
                        # Handle plain text content
                        text = child.content.strip()
                        if text:
                            entry = {"type": "text", "content": text}
                            if current_subsection:
                                current_subsection["content"].append(entry)
                            else:
                                content.append(entry)
            
            # Parse a list
            elif node.tag in ['ul', 'ol'] and hasattr(node, 'children'):
                items = []
                for li in node.children:
                    if li.tag != 'li':
                        continue
                    # Extract not just the text but also, if present, the first hyperlink
                    li_txt = self._node_text(li)
                    href = None
                    # Walk looking for a link_open token
                    def find_href(n):
                        if getattr(n, 'type', None) == 'link_open':
                            return dict(n.attrs).get('href')
                        for child in getattr(n, 'children', []) or []:
                            res = find_href(child)
                            if res: return res
                        return None
                    
                    href = find_href(li)
                    
                    if li_txt:
                        if href:
                            # Store as a complex structure to keep the link
                            items.append({"text": li_txt, "href": href})
                        else:
                            items.append(li_txt)
                            
                if items:
                    entry = {"type": "list", "items": items}
                    if current_subsection:
                        current_subsection["content"].append(entry)
                    else:
                        content.append(entry)
        
        if current_subsection:
            content.append(current_subsection)
        
        return content

    def parse(self) -> Dict:
        """Parse the document into structured data"""
        self._build_tree()
        
        if not self.tree or not hasattr(self.tree, 'children'):
            return {}

        # Document meta and constraint fields
        self._doc_meta = self._extract_doc_meta()
        self._derived["capabilities_versions"] = self._extract_capabilities_versions()
        self._derived["is_system_api"] = bool(re.search(r"系统接口|仅限系统应用", self.raw_text)) or "-sys.md" in self.file_path.lower()
        self._derived["is_deprecated"] = bool(re.search(r"废弃|停止维护|deprecated", self.raw_text, flags=re.IGNORECASE))
        
        # Extract basic information
        component_info = self._extract_component_info()
        self._derived["entity_names"] = self._derive_entity_names(component_info["name"])
        result = {
            "component": component_info["name"],
            "description": component_info["description"],
            "note": component_info["note"],
            "sections": {},
            "doc_meta": self._doc_meta,
            "derived": self._derived,
        }

        # Precompute all H2 heading nodes and their positions
        heading_nodes = []
        for idx, node in enumerate(self.tree.children):
            if node.tag == 'h2' and node.map:
                heading_nodes.append((
                    idx,  # node index
                    node.tag,
                    node.map[0],  # start line number
                    self._clean_heading_text(self._node_text(node))
                ))

        # Iterate over and process each H2 section
        for i, (idx, tag, start_line, title) in enumerate(heading_nodes):
            
            # Determine where the content ends
            end_line = self.tree.children[-1].map[0]
            if i+1 < len(heading_nodes):
                end_line = heading_nodes[i+1][2]

            # Collect the nodes within the range
            section_nodes = []
            for node in self.tree.children[idx+1:]:  # start from the node after the H2
                node_start = node.map[0]
                if node.tag in ['h1', 'h2'] or node_start > end_line:
                    break
                section_nodes.append(node)
            
            # Create a virtual container and parse it
            virtual_parent = SyntaxTreeNode([])
            virtual_parent.children = section_nodes
            result["sections"][title] = self._parse_section(virtual_parent)

        # Derive the error-code list from sections (for later graph constraints/validation)
        result["derived"]["error_codes"] = self._extract_error_codes_from_sections(result["sections"])

        # Extract image references
        result["figures"] = self._extract_figures()

        return result

    def _extract_figures(self) -> list[dict]:
        """Extract all image references `![alt](path)` from the raw Markdown"""
        figures = []
        md_dir = Path(self.file_path).parent
        for m in re.finditer(r'!\[([^\]]*)\]\(([^)]+)\)', self.raw_text):
            alt = m.group(1).strip()
            rel = m.group(2).strip()
            if rel.startswith(("http://", "https://", "data:")):
                continue
            abs_path = (md_dir / rel).resolve()
            if abs_path.exists():
                figures.append({"alt": alt, "rel_path": rel, "abs_path": str(abs_path)})
        return figures

    def to_json(self, indent: int = 2) -> str:
        """Output as JSON"""
        return json.dumps(self.parse(), indent=indent, ensure_ascii=False)


if __name__ == "__main__":

    # Test file path - adjust to your setup
    file_path = "data_pipeline/graph_build/test.md"

    parser = MarkdownParser(file_path)

    json_result = parser.to_json()
    print(json_result)

    # Write to a JSON file (adjust the path to your setup)
    output_path = "data_pipeline/graph_build/markdown_parser_test.json"
    with open(output_path, 'w') as f:
        f.write(json_result)
        


