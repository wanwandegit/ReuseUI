"""Deterministic ArkTS text cleanup shared by the generation and compilation stages."""

from __future__ import annotations


def escape_multiline_string_literals(code: str) -> str:
    """Escape physical newlines inside single- and double-quoted strings as ``\n``.

    A newline is rewritten only when the matching closing quote can be found on the
    next physical line. Template strings are left untouched, and a genuinely
    truncated output whose closing quote is missing is not guessed at; it is left to
    the integrity gate or the compilation repair.
    """
    out: list[str] = []
    index = 0
    quote = ""
    escaped = False
    line_comment = False
    block_comment = False
    while index < len(code):
        char = code[index]
        nxt = code[index + 1] if index + 1 < len(code) else ""
        if line_comment:
            out.append(char)
            if char == "\n":
                line_comment = False
            index += 1
            continue
        if block_comment:
            out.append(char)
            if char == "*" and nxt == "/":
                out.append(nxt)
                block_comment = False
                index += 2
            else:
                index += 1
            continue
        if quote:
            if char in "\r\n" and quote in ("'", '"'):
                line_end = index + 1
                if char == "\r" and nxt == "\n":
                    line_end += 1
                next_breaks = [p for p in (
                    code.find("\n", line_end), code.find("\r", line_end)
                ) if p >= 0]
                next_end = min(next_breaks) if next_breaks else len(code)
                following = code[line_end:next_end]
                # Only when an unescaped closing quote of the same kind sits on the
                # next line is this a multi-line ordinary string that the model
                # wrote for visual wrapping.
                has_closer = False
                escaped_next = False
                for item in following:
                    if escaped_next:
                        escaped_next = False
                    elif item == "\\":
                        escaped_next = True
                    elif item == quote:
                        has_closer = True
                        break
                if has_closer:
                    out.append("\\n")
                    index = line_end
                    continue
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            index += 1
            continue
        if char == "/" and nxt == "/":
            out.extend((char, nxt))
            line_comment = True
            index += 2
            continue
        if char == "/" and nxt == "*":
            out.extend((char, nxt))
            block_comment = True
            index += 2
            continue
        if char in ("'", '"', "`"):
            quote = char
        out.append(char)
        index += 1
    return "".join(out)

