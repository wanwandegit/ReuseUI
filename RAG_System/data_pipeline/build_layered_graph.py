import os
import sys
import json
import logging
import argparse
import re
from pathlib import Path
from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

# Project modules
from graph_build.markdown_parser import MarkdownParser
from graph_build.graph_structure_to_csv import build_csv as build_structure_csv

# ========== Core configuration ==========
# Project root (RAG_System/)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Logging setup; it must run first because later error checks use the logger.
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger("GraphBuilder")

# Document index file name, set through the README_FILE env var (for example Readme-CN.md)
README_FILE = os.getenv("README_FILE")
if not README_FILE:
    logger.error("未设置 README_FILE 环境变量，请先在 .env 中配置")
    logger.error("  格式: README_FILE=Readme-CN.md")
    sys.exit(1)

# Directory holding the Readme, set through the DOCS_ROOT env var or the --docs-root CLI flag
def _get_readme_dir() -> str:
    docs = os.getenv("DOCS_ROOT")
    if not docs:
        logger.error("未设置 DOCS_ROOT 环境变量，请先在 .env 中配置")
        logger.error("  格式: DOCS_ROOT=<你的文档目录路径>")
        sys.exit(1)
    return docs

# Graph output directory, configured through the GRAPH_DIR/GRAPH_NAME env vars
GRAPH_NAME = os.getenv("GRAPH_NAME", "arkui")
GRAPH_DIR = os.path.join(PROJECT_ROOT, os.getenv("GRAPH_DIR") or "")
if not os.getenv("GRAPH_DIR"):
    logger.error("未设置 GRAPH_DIR 环境变量，请先在 .env 中配置")
    sys.exit(1)
OUTPUT_ROOT = os.path.join(GRAPH_DIR, GRAPH_NAME)

class LayeredGraphBuilder:
    def __init__(self):
        # Initialize the Markdown parser
        self.md_parser = MarkdownIt("commonmark").enable('table')
        self._readme_link_re = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
        self._html_comment_re = re.compile(r"<!--.*?-->")

    def _get_node_content(self, node: SyntaxTreeNode):
        """
        Extract a node's text and link, returning (text, href).
        Uses a standard depth-first traversal so children are not visited twice,
        which would duplicate text such as "UI界面UI界面" (a doubly-joined UI label).
        """
        text_parts = []
        href = None
        
        def traverse(n):
            nonlocal href
            # 1. Extract the link; markdown-it folds link_open/link_close into type='link'
            if n.type == 'link':
                current_href = n.attrs.get('href', '')
                if current_href:
                    href = current_href
            
            # 2. Extract text from leaf nodes
            if n.type in ['text', 'code_inline']:
                if n.content:
                    text_parts.append(n.content)
            
            # 3. Recurse into child nodes
            if hasattr(n, 'children'):
                for child in n.children:
                    traverse(child)

        traverse(node)
        return "".join(text_parts).strip(), href

    def _parse_tree_recursive(self, parent_list: SyntaxTreeNode) -> list:
        """Recursively parse the table-of-contents tree."""
        result = []
        if not hasattr(parent_list, 'children'):
            return result

        for item in parent_list.children:
            if item.tag != 'li': continue

            # 1. Parse this item's content (its paragraph)
            para = next((c for c in item.children if c.tag == 'p'), None)
            if not para: continue
            
            name, raw_link = self._get_node_content(para)
            if not name: continue # skip empty entries
            
            # 2. Check for a sublist (ul/ol)
            sub_list = next((c for c in item.children if c.tag in ['ul', 'ol']), None)
            
            # Branch: directory node versus file node
            if sub_list:
                # Directory node
                # A directory keeps only a name and its children; it drops the current file path.
                children_data = self._parse_tree_recursive(sub_list)
                if children_data:
                    result.append({
                        "name": name,
                        "children": children_data
                    })
            else:
                # File node
                # A file needs a path and no children key.
                # Filter: the item must have a link and point to a .md file.
                if raw_link and raw_link.endswith('.md'):
                    # Resolve the path: the base directory plus the relative link
                    rel_path = os.path.normpath(raw_link).replace("\\", "/")
                    full_path = os.path.normpath(os.path.join(_get_readme_dir(), raw_link))
                    filename = os.path.basename(full_path)

                    result.append({
                        "name": name,
                        "rel_path": rel_path,
                        "filename": filename,
                        "path": os.path.abspath(full_path)
                    })
        
        return result

    def _parse_readme_lines(self, readme_text: str) -> list:
        """
        The table of contents in Readme-CN.md mixes in HTML comments such as
        <!--Del--> and uses deep indentation, and markdown-it sometimes parses
        nested lists incompletely (typically the Class list under UIContext).

        This line-level list parser provides a more robust index source:
        - recognize entries that start with "- "
        - build the tree from indentation, without relying on CommonMark's strict
          indentation rules
        - turn [text](path.md) links into FILE nodes and everything else into DIR
          nodes
        """
        root: list = []
        stack: list[tuple[int, list]] = [(-1, root)]  # (indent, children_list)

        for raw_line in (readme_text or "").splitlines():
            stripped = raw_line.lstrip()
            if not stripped.startswith("- "):
                continue
            if stripped.startswith("<!--"):
                continue

            indent = len(raw_line) - len(stripped)
            content = stripped[2:].strip()  # strip "- "
            content = self._html_comment_re.sub("", content).strip()
            if not content:
                continue

            name = content
            href = None
            m = self._readme_link_re.search(content)
            if m:
                name = (m.group(1) or "").strip()
                href = (m.group(2) or "").strip()

            # Also accept the occasional "Text: path.md" form.
            if not href:
                m2 = re.search(r":\\s*([^\\s]+?\\.md)(?:\\s|$)", content)
                if m2:
                    href = m2.group(1).strip()

            if href and "#" in href:
                href = href.split("#", 1)[0]

            while len(stack) > 1 and indent <= stack[-1][0]:
                stack.pop()
            parent_children = stack[-1][1]

            # Create the node with a children list in every case
            node = {"name": name, "children": []}
            
            if href and href.endswith(".md"):
                rel_path = os.path.normpath(href).replace("\\\\", "/")
                full_path = os.path.normpath(os.path.join(_get_readme_dir(), href))
                node.update({
                    "rel_path": rel_path,
                    "filename": os.path.basename(full_path),
                    "path": os.path.abspath(full_path),
                })
                
            parent_children.append(node)
            stack.append((indent, node["children"]))    # every node is pushed

        return root

    def _find_category_children(self, tree: list, predicate) -> list:
        for n in tree:
            if not isinstance(n, dict):
                continue
            name = str(n.get("name") or "")
            if predicate(name):
                return n.get("children") or []
        return []

    def parse_structure(self) -> dict:
        """Parse the Readme into a structure tree."""
        readme_path = os.path.join(_get_readme_dir(), README_FILE)
        if not os.path.exists(readme_path):
            logger.error(f"Readme not found: {readme_path}")
            sys.exit(1)

        logger.info(f"Reading structure from: {readme_path}")
        readme_text = Path(readme_path).read_text(encoding="utf-8")
        tree = self._parse_readme_lines(readme_text)

        structure = {"API": [], "Component": [], "ErrorCode": []}
        structure["API"] = self._find_category_children(tree, lambda n: "ArkTS API" in n)
        # A non-ArkTS custom library (React and so on) uses a bare "组件" (component)
        # as its top-level README category, from the lang != arkts branch of
        # write_readme, distinct from the "ArkTS组件" (ArkTS component) category of
        # the official and custom ArkTS libraries. Matching is exact so other
        # categories are not caught by mistake.
        structure["Component"] = self._find_category_children(
            tree, lambda n: ("ArkTS组件" in n) or (str(n).strip() == "组件")
            or (("ArkTS" in n) and ("组件" in n)))
        # Line-level parsing strips HTML comments, so only the heading text is matched here
        structure["ErrorCode"] = self._find_category_children(tree, lambda n: str(n).strip() == "错误码")

        logger.info("Parsing category tree: API...")
        logger.info("Parsing category tree: Component...")
        logger.info("Parsing category tree: ErrorCode...")
        return structure

    def _collect_files(self, tree_nodes: list) -> list:
        """Flatten a tree of nodes into the list of file paths to process."""
        files = []
        for node in tree_nodes:
            # 1. Independent check: a node with a valid file path is a Markdown file to parse.
            if node.get("path"):
                files.append(node["path"])
            
            # 2. Independent check: a node with a children list is recursed into; this
            # is not exclusive with check 1.
            if node.get("children") and isinstance(node["children"], list):
                files.extend(self._collect_files(node["children"]))
                
        return files

    def build(self, *, skip_structure_csv: bool = False, limit: int | None = None) -> bool:
        """Run the build pipeline. Returns True on success and False on failure, including
        silent failures, so main can exit non-zero."""
        logger.info("Step 1: Parsing Readme structure...")
        structure = self.parse_structure()
        
        # Save the structure index (a JSON tree)
        struct_file = os.path.join(OUTPUT_ROOT, "graph_structure.json")
        try:
            with open(struct_file, 'w', encoding='utf-8') as f:
                json.dump(structure, f, indent=2, ensure_ascii=False)
            logger.info(f"Structure index saved: {struct_file}")
        except IOError as e:
            logger.error(f"Failed to save structure file: {e}")
            return False

        # Extra preprocessing: turn graph_structure.json into a CSV that separates a
        # structure layer from a content layer, feeding the layered graph.
        # This step re-parses the Markdown files and emits typed nodes by section_kind
        # (API/Attribute/Event/Example/Type/Module/Instance/ErrorCode/Section).
        if not skip_structure_csv:
            try:
                out_dir = Path(OUTPUT_ROOT) / "structure_csv"
                namespace = os.getenv("NAMESPACE", "") or ""
                if namespace:
                    logger.info(f"Namespace: {namespace}")
                build_structure_csv(Path(struct_file), out_dir, Path(_get_readme_dir()), limit=limit, namespace=namespace)
                logger.info(f"Structure CSV exported: {out_dir}")
            except Exception as e:
                logger.error(f"Failed to export structure CSV: {e}")
                return False
        return True

if __name__ == "__main__":
    # Make sure the graph_build package is importable
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    
    argp = argparse.ArgumentParser(description="Build layered knowledge graph artifacts from MD docs.")
    argp.add_argument("--structure-only", action="store_true", help="Only parse Readme-CN.md and write graph_structure.json.")
    argp.add_argument("--skip-structure-csv", action="store_true", help="Skip structure_csv export.")
    argp.add_argument("--docs-root", default=None, help="文档根目录（通过 DOCS_ROOT 环境变量或 --docs-root 指定）")
    argp.add_argument("--limit", type=int, default=None, help="Limit number of md files processed (smoke test).")
    args = argp.parse_args()

    if args.docs_root:
        os.environ["DOCS_ROOT"] = args.docs_root

    try:
        builder = LayeredGraphBuilder()
        if args.structure_only:
            structure = builder.parse_structure()
            struct_file = os.path.join(OUTPUT_ROOT, "graph_structure.json")
            with open(struct_file, "w", encoding="utf-8") as f:
                json.dump(structure, f, indent=2, ensure_ascii=False)
            print(f"Structure index saved: {struct_file}")
            raise SystemExit(0)

        ok = builder.build(skip_structure_csv=args.skip_structure_csv, limit=args.limit)
        if not ok:
            logger.error("Build failed (see logs above).")
            sys.exit(1)
        print("\n Build Complete. Check logs for details.")
    except SystemExit:
        raise
    except Exception as main_e:
        logger.critical(f"Critical failure: {main_e}")
        sys.exit(1)
