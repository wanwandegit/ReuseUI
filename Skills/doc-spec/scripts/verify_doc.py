#!/usr/bin/env python3
"""Document-spec verification script: check whether MD files meet the pipeline parsing requirements.

ERROR (exit 1): problems that break parsing or drop nodes
WARN  (exit 0): problems that do not affect parsing but are worth improving

Usage:
  python verify_doc.py <file.md>            # check a single file
  python verify_doc.py <file.md> --readme   # check Readme-CN.md
  python verify_doc.py <dir> --batch        # batch-check every .md under a directory
"""

import os
import re
import sys
from pathlib import Path

REQUIRED_H2_KEYWORDS = [
    "示例", "example", "开发示例",
    "属性", "attribute",
    "接口", "api", "方法",
    "事件", "event", "回调",
    "导入模块", "import",
    "错误码", "error code", "异常",
    "返回值", "参数",
]


def _kw(title):
    """Check whether an H2 heading is recognized by the parser"""
    clean = re.sub(r"<[^>]+>", "", title).lower()
    if any(kw in clean for kw in REQUIRED_H2_KEYWORDS):
        return True
    if "(" in clean and ")" in clean:
        return True
    first_ascii = re.match(r"^##\s*([A-Za-z0-9_+]+)", title)
    first_word = first_ascii.group(1) if first_ascii else ""
    if re.match(r"^[a-z][A-Za-z0-9_.]*$", first_word):
        return True
    if re.match(r"^[A-Z][A-Za-z0-9_]*[0-9+]*$", first_word):
        return True
    return False


def check_doc(filepath, is_readme=False):
    """Returns (errors: list[str], warnings: list[str])"""
    if not os.path.exists(filepath):
        return [f"文件不存在: {filepath}"], []

    with open(filepath, encoding="utf-8", errors="replace") as f:
        content = f.read()
    lines = content.split("\n")

    errors, warnings = [], []
    p = str(filepath)

    # -- Encoding --
    try:
        with open(filepath, encoding="utf-8") as f:
            f.read()
    except UnicodeDecodeError:
        errors.append("编码不是 UTF-8（解析器无法读取）")
        return errors, warnings

    if is_readme:
        # -- Readme-CN.md checks --
        has_cat = {"api": False, "component": False, "error": False}
        has_md_link = False
        for line in lines:
            s = line.strip()
            if "ArkTS API" in s:
                has_cat["api"] = True
            if ("ArkTS组件" in s) or ("ArkTS" in s and "组件" in s):
                has_cat["component"] = True
            if s == "错误码":
                has_cat["error"] = True
            if re.match(r"^\s*-\s*\[.+\]\(.+\.md\)", s):
                has_md_link = True
            if re.match(r"^\s*\d+[\.\)]\s", s):
                errors.append(f"使用了数字编号，应使用 '- ': {s[:60]}")
        if not any(has_cat.values()):
            errors.append("顶级条目不含 'ArkTS API' / 'ArkTS组件' / '错误码' 关键词（解析器无法识别分类）")
        if not has_md_link:
            errors.append("未找到 .md 文件链接（格式: [名称](路径.md)）")
    else:
        # -- Entity document checks --
        # H1
        h1_count = sum(1 for line in lines if line.startswith("# ") and not line.startswith("## "))
        if h1_count == 0:
            errors.append("缺少 H1 标题（解析器无法提取实体名）")
        elif h1_count > 1:
            warnings.append(f"有 {h1_count} 个 H1，只识别第一个")

        # H2
        h2_titles = [line.strip() for line in lines if line.startswith("## ") and not line.startswith("### ")]
        if not h2_titles:
            errors.append("缺少 H2 章节（至少需要一个）")
        else:
            for title in h2_titles:
                if not _kw(title):
                    warnings.append(f"H2 \"{title[:60]}\" 不含关键词 → 归类 OTHER（不生成内容节点，不影响入图）")

        # Tables
        tables = re.findall(r"^\|(.+)\|\n\|[-| ]+\|\n((?:^\|.+\|\n?)+)", content, re.MULTILINE)
        for header_line, _ in tables:
            headers = [h.strip() for h in header_line.split("|") if h.strip()]
            h_str, h = " ".join(headers), " ".join(headers).lower()
            ok = False
            if "错误码" in h_str or "错误信息" in h_str or "error" in h:
                ok = True
            elif ("参数名" in h_str or "参数" in h_str) and ("类型" in h_str or "type" in h):
                ok = True
            elif "返回值" in h_str:
                ok = True
            elif (("类型" in h_str or "type" in h) and ("说明" in h_str or "description" in h) and len(headers) <= 3):
                ok = True
            elif ("名称" in h_str or "字段" in h_str) and ("类型" in h_str or "type" in h) and ("可选" in h_str or "只读" in h_str or "默认" in h_str):
                ok = True
            elif ("值" in h_str or "value" in h) and ("说明" in h_str or "description" in h):
                ok = True
            if not ok:
                warnings.append(f"表格表头未匹配已知类型，不会被分类: {headers[:5]}")

        # Code blocks
        blocks = re.findall(r"^```(\w*)$", content, re.MULTILINE)
        no_lang = [b for b in blocks if not b]
        if no_lang:
            warnings.append(f"有 {len(no_lang)} 个代码块缺少语言标记（不影响解析）")

    # -- Version format (warning only; does not affect basic parsing) --
    bad = re.findall(r"(?<!API )version[=:\s]*\d+", content, re.IGNORECASE)
    for m in bad[:3]:
        if "API version" not in m:
            warnings.append(f"发现非标准版本格式 \"{m}\"，建议用 \"API version N\"")
    bad2 = re.findall(r"API\s+\d+(?!\s*version)", content)
    for m in bad2[:3]:
        warnings.append(f"发现非标准版本格式 \"{m}\"，建议用 \"API version N\"")

    return errors, warnings


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    target = sys.argv[1]
    is_readme = "--readme" in sys.argv
    is_batch = "--batch" in sys.argv

    targets = list(Path(target).rglob("*.md")) if is_batch else [Path(target)]
    total_e, total_w = 0, 0
    for t in targets:
        readme = is_readme or t.name == "Readme-CN.md"
        errors, warnings = check_doc(str(t), readme)
        if errors or warnings:
            print(f"\n{'='*60}\n  {t.name}\n{'='*60}")
        for e in errors:
            print(f"  [ERROR] {e}"); total_e += 1
        for w in warnings:
            print(f"  [WARN]  {w}"); total_w += 1

    print(f"\n检查 {len(targets)} 个文件: {total_e} 个错误, {total_w} 个警告")
    sys.exit(1 if total_e > 0 else 0)


if __name__ == "__main__":
    main()
