"""Lightweight, dependency-free YAML frontmatter parser and validator for mem_mcp."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

KEY_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(.*)$")


class FrontmatterError(ValueError):
    """Raised when Markdown YAML frontmatter is missing or malformed."""


@dataclass(frozen=True)
class FrontmatterData:
    aliases: list[str] = field(default_factory=list)
    description: str = ""
    fields: dict[str, Any] = field(default_factory=dict)
    has_frontmatter: bool = False
    warning: str | None = None


def _strip_inline_comment(raw: str) -> str:
    """Remove an unquoted trailing YAML comment (# ...) from a scalar value."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(raw):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#" and (idx == 0 or raw[idx - 1].isspace()):
                return raw[:idx].rstrip()
    return raw.rstrip()


def _parse_scalar(raw: str, *, strict: bool, lineno: int) -> str:
    text = _strip_inline_comment(raw.strip())
    if text == "":
        return ""
    if text.startswith('"'):
        if len(text) < 2 or not text.endswith('"'):
            raise FrontmatterError(f"Line {lineno}: unclosed double-quoted string.")
        inner = text[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
                out.append(mapping.get(nxt, nxt))
                i += 2
            else:
                out.append(ch)
                i += 1
        return "".join(out)
    if text.startswith("'"):
        if len(text) < 2 or not text.endswith("'"):
            raise FrontmatterError(f"Line {lineno}: unclosed single-quoted string.")
        return text[1:-1].replace("''", "'")
    if strict and (": " in text or text.endswith(":")):
        raise FrontmatterError(
            f"Line {lineno}: unquoted ':' inside value {text!r}. "
            "Wrap the value in double quotes (e.g. description: \"QQ群: 聊天群\")."
        )
    return text


def _parse_flow_list(raw: str, *, strict: bool, lineno: int) -> list[str]:
    text = _strip_inline_comment(raw.strip())
    if not (text.startswith("[") and text.endswith("]")):
        raise FrontmatterError(f"Line {lineno}: malformed inline list {text!r} (missing closing ']').")
    inner = text[1:-1].strip()
    if not inner:
        return []

    items: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if in_double:
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
                buf.append(ch)
            elif ch == "'":
                in_single = True
                buf.append(ch)
            elif ch == ",":
                token = "".join(buf).strip()
                if token:
                    items.append(_parse_scalar(token, strict=strict, lineno=lineno))
                elif strict:
                    raise FrontmatterError(f"Line {lineno}: empty element in inline list.")
                buf = []
            else:
                buf.append(ch)
    if in_single or in_double:
        raise FrontmatterError(f"Line {lineno}: unclosed quote inside inline list.")
    tail = "".join(buf).strip()
    if tail:
        items.append(_parse_scalar(tail, strict=strict, lineno=lineno))
    return items


def _split_frontmatter_lines(lines: list[str]) -> tuple[list[str] | None, int, bool]:
    """Return (yaml_lines, body_start_index, unclosed_delimiter)."""
    if not lines:
        return None, 0, False
    first = lines[0].lstrip("\ufeff").strip()
    if first != "---":
        return None, 0, False
    for idx in range(1, len(lines)):
        marker = lines[idx].strip()
        if marker in ("---", "..."):
            return lines[1:idx], idx + 1, False
    return None, 0, True


def _parse_yaml_block(yaml_lines: list[str], *, strict: bool) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    current_list_key: str | None = None
    idx = 0
    while idx < len(yaml_lines):
        lineno = idx + 2
        raw_line = yaml_lines[idx]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue

        if raw_line.startswith((" ", "\t")) or stripped.startswith("-"):
            if stripped.startswith("-") and (len(stripped) == 1 or stripped[1].isspace()):
                if current_list_key is None:
                    raise FrontmatterError(
                        f"Line {lineno}: list item without a preceding key."
                    )
                item_raw = stripped[1:].strip()
                val = _parse_scalar(item_raw, strict=strict, lineno=lineno)
                existing = fields.get(current_list_key)
                if not isinstance(existing, list):
                    existing = []
                    fields[current_list_key] = existing
                if val != "":
                    existing.append(val)
                idx += 1
                continue
            if strict:
                raise FrontmatterError(
                    f"Line {lineno}: unexpected indented line {raw_line!r}. "
                    "Use flat key: value pairs or '- item' lists in frontmatter."
                )
            idx += 1
            continue

        current_list_key = None
        match = KEY_LINE_RE.match(raw_line)
        if not match:
            if strict:
                raise FrontmatterError(f"Line {lineno}: invalid YAML line {raw_line!r}.")
            idx += 1
            continue

        key = match.group(1)
        rest = match.group(2).strip()
        rest_no_comment = _strip_inline_comment(rest)

        if rest_no_comment == "":
            fields[key] = []
            current_list_key = key
        elif rest_no_comment.startswith("["):
            fields[key] = _parse_flow_list(rest_no_comment, strict=strict, lineno=lineno)
        else:
            fields[key] = _parse_scalar(rest_no_comment, strict=strict, lineno=lineno)
        idx += 1
    return fields


def _extract_aliases(fields: dict[str, Any], *, strict: bool) -> list[str]:
    raw = fields.get("aliases")
    if raw is None:
        raw = fields.get("alias")
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str):
        val = raw.strip()
        if not val:
            return []
        return [val]
    if strict:
        raise FrontmatterError("'aliases' must be a YAML list of strings.")
    return []


def _extract_description(fields: dict[str, Any], *, strict: bool) -> str:
    raw = fields.get("description")
    if raw is None:
        return ""
    if isinstance(raw, list):
        if len(raw) == 0:
            return ""
        if strict:
            raise FrontmatterError("'description' must be a single string, not a list.")
        return " ".join(str(x).strip() for x in raw if str(x).strip())
    return str(raw).strip()


def parse_frontmatter(text: str, *, strict: bool = False) -> tuple[FrontmatterData, str]:
    """Parse YAML frontmatter and return (FrontmatterData, body_without_frontmatter)."""
    norm = text.replace("\r\n", "\n")
    lines = norm.split("\n")
    yaml_lines, body_start, unclosed = _split_frontmatter_lines(lines)
    if unclosed:
        if strict:
            raise FrontmatterError("Unclosed YAML frontmatter: missing closing '---' line.")
        return (
            FrontmatterData(has_frontmatter=True, warning="unclosed frontmatter"),
            norm,
        )
    if yaml_lines is None:
        return FrontmatterData(has_frontmatter=False), norm

    try:
        fields = _parse_yaml_block(yaml_lines, strict=strict)
        aliases = _extract_aliases(fields, strict=strict)
        description = _extract_description(fields, strict=strict)
    except FrontmatterError as exc:
        if strict:
            raise
        return (
            FrontmatterData(has_frontmatter=True, warning=str(exc)),
            "\n".join(lines[body_start:]).lstrip("\n"),
        )

    body = "\n".join(lines[body_start:]).lstrip("\n")
    return (
        FrontmatterData(
            aliases=aliases,
            description=description,
            fields=fields,
            has_frontmatter=True,
        ),
        body,
    )


def read_frontmatter_head(path: Path, max_lines: int = 80) -> FrontmatterData:
    """Fast-read only the frontmatter block at the top of a Markdown file."""
    collected: list[str] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            first_line = handle.readline()
            if not first_line:
                return FrontmatterData(has_frontmatter=False)
            if first_line.lstrip("\ufeff").strip() != "---":
                return FrontmatterData(has_frontmatter=False)
            collected.append(first_line.rstrip("\r\n"))
            for _ in range(max_lines - 1):
                line = handle.readline()
                if not line:
                    break
                stripped_line = line.rstrip("\r\n")
                collected.append(stripped_line)
                if stripped_line.strip() in ("---", "..."):
                    break
    except (OSError, UnicodeDecodeError) as exc:
        return FrontmatterData(has_frontmatter=False, warning=str(exc))

    data, _ = parse_frontmatter("\n".join(collected), strict=False)
    return data


def validate_frontmatter(text: str, *, require_frontmatter: bool = True) -> FrontmatterData:
    """Validate frontmatter syntax (and presence when required) before writing."""
    data, _ = parse_frontmatter(text, strict=True)
    if require_frontmatter and not data.has_frontmatter:
        raise FrontmatterError(
            "Missing YAML frontmatter. Start the file with:\n"
            "---\n"
            "aliases:\n"
            "  - <name or ID>\n"
            "description: <one-line summary>\n"
            "---"
        )
    return data
