"""Compile-Fix loop using Anthropic SDK (tool-use).

Orchestration:
  1. Compile with hvigorw → collect errors
  2. Rule-based fixes handle deterministic issues (fence leak, import, typos)
  3. If errors remain, LLM uses read_file/edit_file/write_file/kg_query tools to fix
  4. Re-compile → repeat until clean or max iterations reached
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from Agent.compilation.compiler import ProjectCompiler
from Agent.compilation.models import CompileError, CompileResult, FixResult

log = logging.getLogger(__name__)

MAX_FIX_ITERATIONS = 3


class CompileFixer:
    """Compile → Claude Code CLI fix → re-compile loop."""

    def __init__(self, compiler: ProjectCompiler, sdk_version: str = ""):
        self.compiler = compiler
        self.sdk_version = sdk_version

    def run(self, project_dir: Path, initial_result: CompileResult | None = None) -> FixResult:
        """Execute the fix loop.

        Args:
            project_dir: Path to the ArkUI_Project directory.
            initial_result: If provided, skip the first compile and use this result.
        """
        result = initial_result or self.compiler.compile(project_dir)
        if result.success:
            return FixResult(fixed=True, iterations=0)

        # Preprocess: fix known deterministic compilation issues (for example the
        # @Prop backgroundColor clash with the base class)
        self._preprocess_known_issues(project_dir, result.errors)

        # Recompile once after the rule-based fixes: if the rules alone fix every
        # error, return immediately rather than spending an LLM call. Otherwise the
        # LLM receives the *new* error list from after the rule fixes, so it does
        # not spin on stale errors the rules already resolved (observed: when a
        # missing-import error for VvBottomTabItem was fixed by the rule layer, the
        # LLM fix round was not needed at all).
        result = self.compiler.compile(project_dir)
        if result.success:
            log.info("规则层修复后重编译通过，无需 LLM 修复")
            return FixResult(fixed=True, iterations=0)

        for i in range(1, MAX_FIX_ITERATIONS + 1):
            log.info("Fix iteration %d/%d — %d errors", i, MAX_FIX_ITERATIONS, len(result.errors))

            fixed = self._invoke_claude_fix(project_dir, result.errors)
            if not fixed:
                log.warning("Claude Code CLI fix did not apply changes")
                # Still try re-compiling in case partial fixes were made

            result = self.compiler.compile(project_dir)
            if result.success:
                log.info("All compilation errors fixed after %d iteration(s)", i)
                return FixResult(fixed=True, remaining_errors=[], iterations=i)

            # Back off between iterations: LLM fixes may be throttled, so allow
            # some recovery time; this also avoids spinning on an unchanged error
            # list (a quick cooldown when neither rules nor the LLM can fix it).
            if i < MAX_FIX_ITERATIONS:
                import time as _time
                delay = 3 * i
                log.info("Fix iteration %d 未通过，等待 %ds 后重试...", i, delay)
                _time.sleep(delay)

        log.warning("Fix loop exhausted (%d iterations), %d errors remain", MAX_FIX_ITERATIONS, len(result.errors))
        return FixResult(fixed=False, remaining_errors=result.errors, iterations=MAX_FIX_ITERATIONS)

    def _preprocess_known_issues(self, project_dir: Path, errors: list[CompileError]) -> None:
        """Preprocess known deterministic compilation issues before the LLM fixes.

        Rule-based fixes (zero cost, fully reliable) run in order:
        1. `@Prop backgroundColor` clashes with an ArkUI base class -> rename to bgColor.
        2. Hex color values of 10+ digits are truncated to a legal length.
        3. ``` code fences leaking into .ets files (from truncated generation) -> cleaned up.
        4. Common API name typos (HorizontalAlignment -> HorizontalAlign) -> corrected.
        5. Missing component imports in a page -> added automatically.
        6. Export symbols missing from an already-imported module (VvBottomTabItem
           with Cannot find name) -> added to that module's import braces.
        7. A gradient object {angle, colors} passed to a color property (fill/
           fontColor and the like) -> downgraded to a solid color.
        8. Members with the same name as an ArkUI base class (onClick/enabled/
           backgroundColor and the like) -> deterministically renamed.
        9. A struct name matching a @Component decorator or built-in component
           (Type 'typeof X' has no call signatures) -> deterministically renamed
           X -> XView.
        10. A @Prop-decorated function-typed variable (10905363) -> drop @Prop and
            downgrade to a plain member.
        11. A plain string spanning physical lines (Unterminated string literal)
            -> escape the newline as ``\\n``.
        """
        self._fix_bgcolor_conflict(project_dir, errors)
        self._fix_invalid_colors(project_dir)
        self._fix_fence_leak(project_dir)
        self._fix_multiline_strings(project_dir, errors)
        self._fix_common_typos(project_dir)
        self._fix_missing_imports(project_dir)
        self._fix_missing_type_imports(project_dir)
        self._fix_gradient_on_color(project_dir)
        self._fix_reserved_member_conflict(project_dir, errors)
        self._fix_decorator_name_conflict(project_dir, errors)
        self._fix_prop_on_function(project_dir, errors)

    def _fix_bgcolor_conflict(self, project_dir: Path, errors: list[CompileError]) -> None:
        """Fix the @Prop backgroundColor clash with the base class."""
        # Collect every backgroundColor-clash error and extract the component name
        bg_conflict_files: set[str] = set()
        bg_pattern = re.compile(
            r"Property 'backgroundColor' in type '(\w+)' is not assignable"
        )
        for err in errors:
            m = bg_pattern.search(err.message)
            if m:
                comp_name = m.group(1)
                bg_conflict_files.add(comp_name)

        if not bg_conflict_files:
            return

        log.info("预处理: 检测到 %d 个组件含 backgroundColor 属性冲突", len(bg_conflict_files))

        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                stem = fpath.stem
                if stem not in bg_conflict_files:
                    continue

                content = fpath.read_text(encoding="utf-8")
                if "@Prop backgroundColor" not in content and "backgroundColor: ResourceColor" not in content:
                    continue

                new_content = content
                # 1. Replace the @Prop declaration (@Prop backgroundColor: ResourceColor)
                new_content = re.sub(
                    r'@Prop\s+backgroundColor\s*:\s*ResourceColor',
                    '@Prop bgColor: ResourceColor',
                    new_content,
                )
                # 2. Replace plain member declarations (backgroundColor: ResourceColor = ...)
                new_content = re.sub(
                    r'(?<!@Prop\s)backgroundColor\s*:\s*ResourceColor',
                    'bgColor: ResourceColor',
                    new_content,
                )
                # 3. Replace this.backgroundColor -> this.bgColor (references in build())
                new_content = new_content.replace("this.backgroundColor", "this.bgColor")

                if new_content != content:
                    fpath.write_text(new_content, encoding="utf-8")
                    log.info("预处理修复: %s 中 @Prop backgroundColor → bgColor", fpath)

    def _fix_invalid_colors(self, project_dir: Path) -> None:
        """Fix invalid color values generated by the LLM (10+ digit hex colors).

        The LLM occasionally prepends 00 to an ARGB color, for example
        #002A0718 -> #00002A0718 (10 digits). ArkUI accepts only 6-digit (RGB)
        or 8-digit (ARGB) hex colors, and over-long values cause rendering
        problems. The fix truncates a hex color with more than 8 digits after #
        to its first 8 digits.
        """
        color_pattern = re.compile(r'#([0-9a-fA-F]{9,})')
        fixed_count = 0
        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                content = fpath.read_text(encoding="utf-8")
                new_content = color_pattern.sub(lambda m: '#' + m.group(1)[:8], content)
                if new_content != content:
                    fpath.write_text(new_content, encoding="utf-8")
                    fixed_count += 1
                    log.info("预处理修复: %s 中无效颜色值已截断", fpath)
        if fixed_count:
            log.info("颜色值修复: %d 个文件已更新", fixed_count)

    # ── Deterministic rule-layer fixes ────────────────────────────

    def _fix_fence_leak(self, project_dir: Path) -> None:
        """Clean up a leaked ``` fence on the first line of an .ets file.

        When the model's generation output is truncated, a
        ```component_file:xxx.ets marker can remain on the first line and cause an
        'Unterminated template literal' syntax error.
        """
        fixed_count = 0
        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                content = fpath.read_text(encoding="utf-8")
                lines = content.split("\n")
                if not lines:
                    continue
                first = lines[0].strip()
                if first.startswith("```"):
                    lines = lines[1:]
                    fpath.write_text("\n".join(lines), encoding="utf-8")
                    fixed_count += 1
                    log.info("预处理修复: %s 清理首行代码围栏标记", fpath)
        if fixed_count:
            log.info("围栏泄漏清理: %d 个文件已更新", fixed_count)

    def _fix_multiline_strings(
        self, project_dir: Path, errors: list[CompileError]
    ) -> None:
        """Fix the LLM writing visual line breaks directly inside single- or double-quoted strings."""
        if not any("Unterminated string literal" in err.message for err in errors):
            return
        from Agent.arkts_sanitize import escape_multiline_string_literals
        fixed_count = 0
        for fpath in project_dir.rglob("*.ets"):
            if not fpath.is_file():
                continue
            content = fpath.read_text(encoding="utf-8")
            new_content = escape_multiline_string_literals(content)
            if new_content != content:
                fpath.write_text(new_content, encoding="utf-8")
                fixed_count += 1
                log.info("预处理修复: %s 普通字符串物理换行 → \\n", fpath)
        if fixed_count:
            log.info("多行字符串修复: %d 个文件已更新", fixed_count)

    # Map of common ArkTS API name typos (the LLM occasionally writes
    # HorizontalAlignment for HorizontalAlign, or VerticalAlignment for VerticalAlign)
    _COMMON_API_TYPOS = {
        "HorizontalAlignment": "HorizontalAlign",
        "VerticalAlignment": "VerticalAlign",
        "FlexAlignment": "FlexAlign",
        "TextAlignment": "TextAlign",
        "ImageFit": "ImageFit",  # placeholder: ImageFit exists; kept to show the map is extensible
    }

    def _fix_common_typos(self, project_dir: Path) -> None:
        """Correct common ArkTS API name typos."""
        # Only fix real typos in the map (skip placeholders such as ImageFit, where key == value)
        typo_map = {k: v for k, v in self._COMMON_API_TYPOS.items() if k != v}
        if not typo_map:
            return
        fixed_count = 0
        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                content = fpath.read_text(encoding="utf-8")
                new_content = content
                for wrong, right in typo_map.items():
                    new_content = new_content.replace(wrong, right)
                if new_content != content:
                    fpath.write_text(new_content, encoding="utf-8")
                    fixed_count += 1
                    log.info("预处理修复: %s API 名拼写纠正", fpath)
        if fixed_count:
            log.info("API 名拼写纠正: %d 个文件已更新", fixed_count)

    def _fix_missing_imports(self, project_dir: Path) -> None:
        """Automatically add component imports missing from a page.

        When the model writes `StatusBar()` directly but omits the import, the
        page fails to compile with 'Cannot find name'. Scan the PascalCase
        component names called in the page code; if the component file exists
        under components/ and the page does not import it, add the import.
        """
        pages_dir = project_dir / "entry" / "src" / "main" / "ets" / "pages"
        comps_dir = project_dir / "entry" / "src" / "main" / "ets" / "components"
        if not pages_dir.is_dir() or not comps_dir.is_dir():
            return
        known = {p.stem for p in comps_dir.glob("*.ets")}
        if not known:
            return
        fixed_count = 0
        for page_file in pages_dir.glob("*.ets"):
            content = page_file.read_text(encoding="utf-8")
            # Names already imported
            imported = set()
            for m in re.finditer(r"import\s*\{([^}]+)\}\s*from", content):
                for name in m.group(1).split(","):
                    name = name.strip()
                    if name:
                        imported.add(name)
            # Structs declared in this file
            declared = {m.group(1) for m in re.finditer(r"\b(?:export\s+)?struct\s+(\w+)", content)}
            # PascalCase component names called
            used = {m.group(1) for m in re.finditer(r"\b([A-Z][A-Za-z0-9_]*)\s*\(", content)}
            missing = sorted(name for name in (used - imported - declared) if name in known)
            if not missing:
                continue
            new_imports = "\n".join(
                f"import {{ {name} }} from '../components/{name}'" for name in missing
            )
            lines = content.split("\n")
            insert_idx = 0
            while insert_idx < len(lines) and lines[insert_idx].strip().startswith("import "):
                insert_idx += 1
            lines[insert_idx:insert_idx] = [new_imports]
            page_file.write_text("\n".join(lines), encoding="utf-8")
            fixed_count += 1
            log.info("预处理修复: %s 自动补充 import %s", page_file.name, ", ".join(missing))
        if fixed_count:
            log.info("页面 import 补全: %d 个文件已更新", fixed_count)

    def _fix_missing_type_imports(self, project_dir: Path) -> None:
        """Add export symbols missing from an already-imported module (Cannot find name 'X').

        When the model writes a library-component wrapper it often imports the
        main component but misses its helper types (observed: VvCommunityBottomTabs.ets
        missed the VvBottomTabItem import and reported four 'Cannot find name'
        errors, previously fixable only in an LLM fix round).
        Rule: if a file uses a PascalCase symbol X, X is a class/struct/enum/
        interface exported by a local module, and that module is already imported
        by this file, add X to that import's braces. Only already-imported modules
        are touched and no new import is created, so there is no collateral damage.
        """
        ets_root = project_dir / "entry" / "src" / "main" / "ets"
        if not ets_root.is_dir():
            return
        all_files = [p for p in ets_root.rglob("*.ets") if p.is_file()]

        # Index: exported symbol name -> defining file (first wins on duplicates, for determinism)
        exports: dict[str, Path] = {}
        for f in all_files:
            try:
                text = f.read_text(encoding="utf-8")
            except OSError:
                continue
            for m in re.finditer(
                r"export\s+(?:abstract\s+)?(?:class|struct|enum|interface)\s+(\w+)", text
            ):
                exports.setdefault(m.group(1), f)
        if not exports:
            return

        fixed_count = 0
        for f in all_files:
            try:
                text = f.read_text(encoding="utf-8")
            except OSError:
                continue
            # Local relative import statements: (start, end, brace contents, module path, [imported names])
            statements: list[tuple[int, int, str, str, list[str]]] = []
            for m in re.finditer(
                r"import\s*\{([^}]+)\}\s*from\s*['\"](\.{1,2}/[^'\"]+)['\"]", text
            ):
                names = [n.split(" as ")[0].strip() for n in m.group(1).split(",")]
                statements.append((m.start(), m.end(), m.group(1), m.group(2), [n for n in names if n]))
            if not statements:
                continue
            imported_all = {n for st in statements for n in st[4]}
            # Symbols declared in this file do not count as missing
            declared = set(re.findall(r"\b(?:class|struct|enum|interface)\s+(\w+)", text))
            # Usage sites: new X( instantiation plus X[]/X: type references (PascalCase only)
            used = set(re.findall(r"\bnew\s+([A-Z]\w*)\s*\(", text))
            used.update(m.group(1) for m in re.finditer(r"\b([A-Z][A-Za-z0-9_]*)\s*[\[\]<>=:]", text))
            missing = sorted(n for n in (used - imported_all - declared) if n in exports)

            # For each missing symbol, find the import statement that already
            # pulls in its defining file, then add the name there
            add: dict[int, list[str]] = {}
            for name in missing:
                src = exports[name]
                if src.resolve() == f.resolve():
                    continue
                for idx, (_s, _e, _names, module, _) in enumerate(statements):
                    target = (f.parent / module).resolve()
                    if target == src.resolve() or target.with_suffix(".ets") == src.resolve():
                        add.setdefault(idx, []).append(name)
                        break
            if not add:
                continue

            # Rewrite from last to first so earlier offsets stay valid
            for idx in sorted(add, key=lambda i: statements[i][0], reverse=True):
                s, e, names_str, module, _ = statements[idx]
                extra = ", ".join(dict.fromkeys(add[idx]))
                new_stmt = f"import {{ {names_str}, {extra} }} from '{module}'"
                text = text[:s] + new_stmt + text[e:]
            f.write_text(text, encoding="utf-8")
            fixed_count += 1
            log.info("预处理修复: %s 补全已 import 模块的导出符号 %s",
                     f.relative_to(ets_root), ", ".join(sorted({x for v in add.values() for x in v})))
        if fixed_count:
            log.info("导出符号补全: %d 个文件已更新", fixed_count)

    # A gradient object { angle, colors: [...] } passed to a property that only
    # accepts ResourceColor. In ArkUI .fill() / .fontColor() / .backgroundColor()
    # / .color() accept only solid colors (string | Resource | Color); gradients
    # require the .linearGradient() modifier. The LLM occasionally applies the
    # linearGradient argument shape to .fill(), producing
    # "Argument of type '{ angle...; colors... }' is not assignable to parameter
    # of type 'ResourceColor'". hvigor reports this error without file:line (it
    # prints <build>:0:0), so the fixer LLM cannot locate it even after eight
    # search rounds, hence the rule-layer fallback.
    # Fix: downgrade to the first color in the colors array (a solid color) so
    # compilation succeeds.
    _GRADIENT_ON_COLOR_RE = re.compile(
        r'(\.(?:fill|fontColor|backgroundColor|color)\s*\(\s*)'
        r'\{\s*angle\s*:[^}]*?colors\s*:\s*\[\s*\[\s*(\'[^\']+\'|"[^"]+"|#\w+)\s*,'
        r'[^]]*\]\s*[^)]*\}\s*\)',
        re.DOTALL,
    )

    def _fix_gradient_on_color(self, project_dir: Path) -> None:
        """Downgrade a gradient object wrongly passed to a color property into a solid color."""
        fixed_count = 0
        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                content = fpath.read_text(encoding="utf-8")
                new_content = self._GRADIENT_ON_COLOR_RE.sub(
                    lambda m: f"{m.group(1)}{m.group(2)})", content
                )
                if new_content != content:
                    fpath.write_text(new_content, encoding="utf-8")
                    fixed_count += 1
                    log.info("预处理修复: %s 渐变对象传给颜色属性 → 降级纯色", fpath)
        if fixed_count:
            log.info("渐变颜色降级: %d 个文件已更新", fixed_count)

    def _fix_reserved_member_conflict(self, project_dir: Path, errors: list[CompileError]) -> None:
        """Fix member-name clashes with an ArkUI base class (10505001).

        When an @Component struct declares a member with the same name as a base
        class member (CommonMethod/CustomComponent), compilation reports
        "Property 'xxx' in type 'Comp' is not assignable to the same property in
        base type 'CustomComponent'". hvigor gives the exact component and member
        names, but the LLM fixer often misreads this as a usage problem because
        onClick is a legal ArkUI property, and cannot fix it even after eight
        search rounds (observed in 04_login). Deterministic renaming from a fixed
        map is more reliable than the LLM.
        """
        # Shares the same reserved-name set and rename targets with
        # processor._sanitize_reserved_members, provided by
        # RAG_System.src.utils.reserved_names so distillation, copying and repair stay consistent.
        from RAG_System.src.utils.reserved_names import is_reserved, sanitize_struct_members
        # Extract the component name from the error message (this error carries
        # one; the bgcolor clash goes through _fix_bgcolor_conflict, while the
        # shape here is "Property 'onClick' in type 'HcNewsCardVariantAdapter' ...")
        conflict = re.compile(r"Property '(\w+)' in type '(\w+)' is not assignable")
        targets: dict[str, set[str]] = {}  # member -> {struct_names}
        for err in errors:
            m = conflict.search(err.message)
            if m and is_reserved(m.group(1)):
                targets.setdefault(m.group(1), set()).add(m.group(2))

        if not targets:
            return

        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                content = fpath.read_text(encoding="utf-8")
                # Rename only when the file declares one of the target structs,
                # to avoid touching same-named .onClick() chains in other files;
                # sanitize changes only member declarations and this.<member> references
                if not any(re.search(rf"\bstruct\s+{re.escape(s)}\b", content) for s in {
                    s for names in targets.values() for s in names
                }):
                    continue
                new_content = sanitize_struct_members(content)
                if new_content != content:
                    fpath.write_text(new_content, encoding="utf-8")
                    log.info("预处理修复: %s 保留成员冲突重命名 %s", fpath, sorted(targets))

    def _fix_decorator_name_conflict(self, project_dir: Path, errors: list[CompileError]) -> None:
        """Fix a struct name matching a @Component decorator (10505001).

        A generated struct name can collide with an ArkUI decorator or built-in
        component name (for example a struct Component matching @Component), and
        compilation reports:
          "Unable to resolve signature of class decorator when called as an
           expression. Type 'typeof Component' has no call signatures."
        The LLM fixer often misjudges this ("Component is a legal concept") and
        spins. Extract the conflicting struct name from the error, rename X ->
        XView deterministically, and update imports and call sites project-wide.
        """
        conflict = re.compile(r"Type 'typeof (\w+)' has no call signatures")
        names: set[str] = set()
        for err in errors:
            m = conflict.search(err.message)
            if m:
                names.add(m.group(1))
        if not names:
            return

        for old in sorted(names):
            new = f"{old}View"
            for root, _dirs, files in os.walk(str(project_dir)):
                for f in files:
                    if not f.endswith(".ets"):
                        continue
                    fpath = Path(root) / f
                    content = fpath.read_text(encoding="utf-8")
                    changed = False
                    # Rename the struct declaration
                    if re.search(rf"\bstruct\s+{re.escape(old)}\b", content):
                        content = re.sub(
                            rf"\b(struct\s+){re.escape(old)}\b",
                            rf"\g<1>{new}",
                            content,
                        )
                        changed = True
                    # Keep the import name and path in sync (import { X } from '../components/X')
                    if re.search(rf"\bimport\s*\{{[^}}]*\b{re.escape(old)}\b", content):
                        content = re.sub(
                            rf"\bimport\s*\{{[^}}]*\b{re.escape(old)}\b[^}}]*\}}\s*from\s*['\"]([^'\"]+)['\"]",
                            lambda m: (
                                f"import {{ {new} }} from "
                                f"'{re.sub(r'\b' + re.escape(old) + r'\b', new, m.group(1))}'"
                            ),
                            content,
                        )
                        changed = True
                    # Component call X( -> XView(; the (?<!@) lookbehind skips the @Component decorator itself
                    if re.search(rf"(?<!@)\b{re.escape(old)}\s*\(", content):
                        content = re.sub(
                            rf"(?<!@)\b{re.escape(old)}\s*\(",
                            f"{new}(",
                            content,
                        )
                        changed = True
                    if changed:
                        fpath.write_text(content, encoding="utf-8")
                        log.info("预处理修复: %s 中 struct %s → %s", fpath, old, new)

    def _fix_prop_on_function(self, project_dir: Path, errors: list[CompileError]) -> None:
        """Fix a @Prop-decorated function-typed variable (10905363).

        The LLM often adds @Prop to a callback member (for example
        @Prop onChange: (i: number) => void), but ArkTS V1 @Prop does not support
        function types and compilation reports:
          "The V1 decorator '@Prop' cannot be applied to a Function-type variable 'x'"
        Deterministic fix: extract the variable name from the error and remove the
        @Prop decorator before its declaration, leaving a plain member whose
        callback semantics are unchanged.
        """
        conflict = re.compile(
            r"The V1 decorator '@Prop' cannot be applied to a Function-type variable '(\w+)'"
        )
        names: set[str] = set()
        for err in errors:
            m = conflict.search(err.message)
            if m:
                names.add(m.group(1))
        if not names:
            return

        for root, _dirs, files in os.walk(str(project_dir)):
            for f in files:
                if not f.endswith(".ets"):
                    continue
                fpath = Path(root) / f
                content = fpath.read_text(encoding="utf-8")
                changed = False
                for name in names:
                    # @Prop onChange: (index: number) => void = () => {}
                    # becomes onChange: (index: number) => void = () => {}
                    if re.search(rf"@Prop\s+{re.escape(name)}\s*:", content):
                        content = re.sub(
                            rf"@Prop\s+({re.escape(name)}\s*:)",
                            rf"\g<1>",
                            content,
                        )
                        changed = True
                if changed:
                    fpath.write_text(content, encoding="utf-8")
                    log.info("预处理修复: %s 中 @Prop 函数变量降级为普通成员 %s",
                             fpath, sorted(names))

    def _invoke_claude_fix(self, project_dir: Path, errors: list[CompileError]) -> bool:
        """Call the LLM through the Anthropic SDK to fix compilation errors.

        The model has read_file/edit_file/write_file/kg_query tools, so it can
        read and precisely edit project files. Whether the edits took effect is
        verified by recompiling in run(), not by trusting the model's final text.
        If the model unexpectedly emits a ```file:path``` fence, _apply_model_files
        writes it to disk as a fallback.
        """
        from Agent.claude_cli.client import build_fix_generator

        error_summary = self._format_errors(errors)

        user_prompt = (
            f"项目目录: {project_dir}\n"
            f"SDK API 版本: {self.sdk_version or 'unknown'}\n\n"
            f"请用 read_file 读取有编译错误的文件，用 edit_file 精确修改，"
            f"必要时用 kg_query 查询正确的 API 签名后再修复。"
            f"只修改有错误的文件，不要改动无错误的代码。\n\n"
            f"以下是项目的 ArkTS 编译错误列表，请逐个修复：\n\n{error_summary}")

        generator = build_fix_generator(use_skills=False, add_dir=project_dir)
        log.info("Invoking Claude CLI for fix...")
        try:
            result = generator.generate_sync("", user_prompt)
            # With keep_tools=True the model may exhaust max_turns without
            # emitting final text, yet it may already have finished editing files
            # with edit_file; run() recompiles to verify.
            if not result.strip():
                log.info("Claude CLI 用尽 turn（无最终输出），将重新编译验证是否已修复")
                return True
            # Fallback: if the model emits fixed content as a file fence, write it to disk too
            written = self._apply_model_files(result, project_dir)
            log.info("Claude CLI fix 完成，%s", f"{written} 个 file 围栏写入" if written else "模型输出为文本说明")
            return True
        except Exception as e:
            log.warning("Claude CLI fix 失败: %s", e)
            return False

    _FILE_FENCE_RE = re.compile(r"```file:(\S+?\.ets)\s*\n(.*?)(?:```|$)", re.DOTALL)

    def _apply_model_files(self, model_output: str, project_dir: Path) -> int:
        """Parse a ```file:path``` fence from the model output and write it to disk.

        Returns the number of files actually written. The path is relative to the
        project root, validated against path traversal.
        """
        project_root = project_dir.resolve()
        written = 0
        for m in self._FILE_FENCE_RE.finditer(model_output):
            rel_path = m.group(1).strip()
            code = m.group(2).strip().replace("\r", "")
            if not code:
                continue
            # Safety check: only .ets files that resolve inside the project directory
            target = (project_root / rel_path).resolve()
            try:
                target.relative_to(project_root)
            except ValueError:
                log.warning("跳过越界文件路径: %s", rel_path)
                continue
            if target.suffix != ".ets":
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(code, encoding="utf-8")
            written += 1
            log.info("LLM 修复写入: %s (%d chars)", target, len(code))
        if not written:
            log.warning("模型输出中未解析到任何 file 围栏（%d chars），未写入文件", len(model_output))
        return written

    
    
    
    def _format_errors(self, errors: list[CompileError]) -> str:
        lines = []
        for i, err in enumerate(errors, 1):
            lines.append(f"{i}. {err.file_path}:{err.line}:{err.column} — {err.message}")
        return "\n".join(lines)
