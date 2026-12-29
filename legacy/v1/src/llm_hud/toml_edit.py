"""Line-oriented TOML editing that preserves unrelated content.

Table headers and key assignments are only recognized on lines that start
outside strings and outside an open bracketed value, so text that merely looks
like TOML syntax inside a multiline string or array is left alone. Every edit is
re-parsed and compared against the whole original document, so an edit that
changes anything beyond the requested key fails instead of reaching disk.

Tables may exist either as a bracketed header ([tui]) or as root-level dotted
assignments (tui.status_line = [...]); edits keep whichever style the document
already uses.

Simple quoted keys and headers are accepted. Escaped names and inline tables
are not rewritten. Always verify removals, even when the scanner finds no key.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from llm_hud import _tomllib as tomllib

TABLE_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")
ARRAY_TABLE_RE = re.compile(r"^\s*\[\[([^\]]+)\]\]\s*(?:#.*)?$")


@dataclass(frozen=True)
class Assignment:
    start: int
    end: int
    indent: str
    dotted: bool = False


def _statement_starts(lines: list[str]) -> list[bool]:
    """Flag lines that begin a statement rather than continue a value."""
    starts: list[bool] = []
    quote: str | None = None
    depth = 0
    for line in lines:
        starts.append(quote is None and depth == 0)
        index = 0
        while index < len(line):
            char = line[index]
            if quote is None:
                if char == "#":
                    break
                if line.startswith('"""', index) or line.startswith("'''", index):
                    quote = line[index : index + 3]
                    index += 3
                    continue
                if char in ('"', "'"):
                    quote = char
                elif char == "[":
                    depth += 1
                elif char == "]":
                    depth = max(0, depth - 1)
                index += 1
                continue
            if len(quote) == 3:
                if quote == '"""' and char == "\\":
                    index += 2
                    continue
                if line.startswith(quote, index):
                    quote = None
                    index += 3
                    continue
                index += 1
                continue
            if quote == '"' and char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
        if quote is not None and len(quote) == 1:
            quote = None
    return starts


def _table_name(line: str) -> str | None:
    stripped = line.rstrip("\r\n")
    if ARRAY_TABLE_RE.match(stripped):
        return None
    match = TABLE_RE.match(stripped)
    if not match:
        return None
    name = match.group(1).strip()
    if re.fullmatch(r"""(["'])[A-Za-z0-9_-]+\1""", name):
        return name[1:-1]
    return name


def _key_pattern(value: str) -> str:
    escaped = re.escape(value)
    return rf"""(?:{escaped}|"{escaped}"|'{escaped}')"""


def _is_table_header(line: str) -> bool:
    stripped = line.rstrip("\r\n")
    return bool(TABLE_RE.match(stripped) or ARRAY_TABLE_RE.match(stripped))


def _table_bounds(lines: list[str], starts: list[bool], table: str) -> tuple[int, int] | None:
    start: int | None = None
    for index, line in enumerate(lines):
        if not starts[index]:
            continue
        if start is None:
            if _table_name(line) == table:
                start = index
            continue
        if _is_table_header(line):
            return start, index
    if start is None:
        return None
    return start, len(lines)


def _find_assignment(
    lines: list[str], starts: list[bool], table: str, key: str
) -> Assignment | None:
    bounds = _table_bounds(lines, starts, table)
    if not bounds:
        return None
    start, end = bounds
    pattern = re.compile(rf"^(\s*){_key_pattern(key)}\s*=")
    for index in range(start + 1, end):
        if not starts[index]:
            continue
        match = pattern.match(lines[index])
        if not match:
            continue
        assignment_end = index + 1
        while assignment_end < end and not starts[assignment_end]:
            assignment_end += 1
        return Assignment(index, assignment_end, match.group(1))
    return None


def _root_dotted_assignment(
    lines: list[str], starts: list[bool], table: str, key: str
) -> Assignment | None:
    """Find a root-level dotted assignment such as `table.key = value`.

    Only statements before the first table header qualify: the same text under
    a [section] header would belong to that section, not to `table`.
    """
    pattern = re.compile(
        rf"^(\s*){_key_pattern(table)}\s*\.\s*{_key_pattern(key)}\s*="
    )
    for index, line in enumerate(lines):
        if not starts[index]:
            continue
        if _is_table_header(line):
            return None
        match = pattern.match(line)
        if not match:
            continue
        end = index + 1
        while end < len(lines) and not starts[end]:
            end += 1
        return Assignment(index, end, match.group(1), dotted=True)
    return None


def _root_dotted_table_end(
    lines: list[str], starts: list[bool], table: str
) -> int | None:
    """Index just past the last root-level `table.* = ...` assignment."""
    simple_key = r"""(?:[A-Za-z0-9_-]+|"[A-Za-z0-9_-]+"|'[A-Za-z0-9_-]+')"""
    dotted_tail = rf"{simple_key}(?:\s*\.\s*{simple_key})*"
    pattern = re.compile(
        rf"^\s*{_key_pattern(table)}\s*\.\s*{dotted_tail}\s*="
    )
    last_end: int | None = None
    for index, line in enumerate(lines):
        if not starts[index]:
            continue
        if _is_table_header(line):
            break
        if not pattern.match(line):
            continue
        end = index + 1
        while end < len(lines) and not starts[end]:
            end += 1
        last_end = end
    return last_end


def _newline(lines: list[str]) -> str:
    return "\r\n" if any(line.endswith("\r\n") for line in lines) else "\n"


_STRING_ESCAPES = {
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
    '"': '\\"',
    "\\": "\\\\",
}


def _encode_string(value: str) -> str:
    """Encode a TOML basic string.

    json.dumps would emit UTF-16 surrogate-pair escapes for characters outside
    the BMP, which TOML rejects as non-scalar escaped values.
    """
    encoded = ['"']
    for char in value:
        escape = _STRING_ESCAPES.get(char)
        if escape is not None:
            encoded.append(escape)
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            encoded.append(f"\\u{ord(char):04X}")
        else:
            encoded.append(char)
    encoded.append('"')
    return "".join(encoded)


def _encode_value(value: object) -> str:
    """Encode only the data types used by Codex status line settings."""
    if isinstance(value, str):
        return _encode_string(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return "[" + ", ".join(_encode_string(item) for item in value) + "]"
    if isinstance(value, dict):
        fields = [
            f"{_encode_string(key)} = {_encode_value(item)}"
            for key, item in value.items()
        ]
        return "{ " + ", ".join(fields) + " }"
    raise ValueError("unsupported TOML field type")


def _semantic_equal(left: object, right: object) -> bool:
    """Compare parsed TOML values while treating matching NaNs as equal."""
    if isinstance(left, float) and isinstance(right, float):
        if math.isnan(left) and math.isnan(right):
            return True
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _semantic_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _semantic_equal(left_value, right_value)
            for left_value, right_value in zip(left, right)
        )
    return left == right


def _verify(
    original: str, result: str, table: str, key: str,
    values: object, *, dotted: bool = False,
) -> None:
    """Fail unless `result` differs from `original` only in table.key."""
    expected = tomllib.loads(original)
    node = expected.get(table)
    if values is None:
        if isinstance(node, dict):
            node.pop(key, None)
            # A root dotted assignment can be the only declaration of its table.
            if dotted and not node:
                del expected[table]
    else:
        node = expected.setdefault(table, {})
        if not isinstance(node, dict):
            raise ValueError(f"{table} must be a table")
        node[key] = values
    if not _semantic_equal(tomllib.loads(result), expected):
        action = "remove" if values is None else "set"
        raise ValueError(
            f"refusing to {action} {table}.{key}: the edit would change unrelated "
            "content; the file was left unchanged"
        )


def set_array(text: str, table: str, key: str, values: list[str]) -> str:
    return set_field(text, table, key, values, prefer_dotted=False)


def set_field(
    text: str, table: str, key: str, values: object, *, prefer_dotted: bool = True,
) -> str:
    """Set an assignment with a verified semantic diff. Keep new fields removable."""
    encoded = _encode_value(values)
    lines = text.splitlines(keepends=True)
    starts = _statement_starts(lines)
    newline = _newline(lines)
    assignment = _find_assignment(lines, starts, table, key) or _root_dotted_assignment(
        lines, starts, table, key
    )
    if assignment:
        name = f"{table}.{key}" if assignment.dotted else key
        lines[assignment.start : assignment.end] = [
            f"{assignment.indent}{name} = {encoded}{newline}"
        ]
    else:
        bounds = _table_bounds(lines, starts, table)
        dotted_end = (
            None if bounds else _root_dotted_table_end(lines, starts, table)
        )
        if bounds:
            start, end = bounds
            while end > start + 1 and not lines[end - 1].strip():
                end -= 1
            if end and not lines[end - 1].endswith(("\n", "\r")):
                lines[end - 1] += newline
            lines.insert(end, f"{key} = {encoded}{newline}")
        elif dotted_end is not None:
            # The table exists only as root-level dotted assignments; adding a
            # [table] header would redefine it, so extend the dotted block.
            if dotted_end and not lines[dotted_end - 1].endswith(("\n", "\r")):
                lines[dotted_end - 1] += newline
            lines.insert(
                dotted_end, f"{table}.{key} = {encoded}{newline}"
            )
        elif prefer_dotted:
            # No explicit table. Adding a root dotted key leaves no synthetic
            # empty header after the user restores the previous setting.
            lines.insert(0, f"{table}.{key} = {encoded}{newline}")
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += newline
            if lines and lines[-1].strip():
                lines.append(newline)
            lines.extend([f"[{table}]{newline}", f"{key} = {encoded}{newline}"])
    result = "".join(lines)
    _verify(text, result, table, key, values)
    return result


def remove_key(text: str, table: str, key: str) -> str:
    lines = text.splitlines(keepends=True)
    starts = _statement_starts(lines)
    assignment = _find_assignment(lines, starts, table, key) or _root_dotted_assignment(
        lines, starts, table, key
    )
    if assignment:
        del lines[assignment.start : assignment.end]
    result = "".join(lines)
    _verify(text, result, table, key, None, dotted=bool(assignment and assignment.dotted))
    return result
