"""TOML-backed prompt and message template configuration loader for mem-mcp."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import string
import tomllib
from typing import Any

TOOL_NAMES = (
    "mem_read",
    "mem_search",
    "mem_patch",
    "mem_write",
    "mem_move",
    "mem_delete",
    "mem_tree",
    "mem_recent",
)
RESOURCE_NAMES = ("root_index",)
SERVER_KEYS = ("instructions", "append_root_view", "root_view_max_chars", "root_view_heading")
LIMIT_KEYS: dict[str, int] = {
    "max_read_lines": 1,
    "max_index_entries": 1,
    "max_backlinks": 1,
    "backlink_snippet_max_chars": 0,
    "search_max_results": 1,
    "search_max_hits_per_file": 0,
    "search_snippet_max_chars": 0,
    "tree_max_depth": 1,
    "recent_default_days": 0,
    "recent_max_results": 1,
}
TOP_LEVEL_SECTIONS = ("server", "limits", "resources", "tools", "messages", "errors")

MESSAGE_PLACEHOLDERS: dict[str, frozenset[str]] = {
    "error_prefix": frozenset({"error"}),
    "dir_header": frozenset({"path"}),
    "dir_aliases": frozenset({"aliases"}),
    "dir_description": frozenset({"description"}),
    "dir_missing_index": frozenset(),
    "file_header": frozenset({"path", "total_lines", "updated"}),
    "file_empty": frozenset(),
    "file_range_more": frozenset({"start", "end", "total", "next_offset"}),
    "file_range_end": frozenset({"start", "end", "total"}),
    "index_heading": frozenset(),
    "index_empty": frozenset(),
    "index_table_header": frozenset(),
    "index_table_separator": frozenset(),
    "index_missing_note": frozenset(),
    "index_truncated": frozenset({"shown", "total"}),
    "index_size_dir": frozenset({"count"}),
    "index_size_file": frozenset({"count"}),
    "time_just_now": frozenset(),
    "time_minutes_ago": frozenset({"n"}),
    "time_hours_ago": frozenset({"n"}),
    "time_days_ago": frozenset({"n"}),
    "time_months_ago": frozenset({"n"}),
    "time_years_ago": frozenset({"n"}),
    "frontmatter_warning": frozenset({"warning"}),
    "backlinks_banner": frozenset(),
    "backlinks_item": frozenset({"path", "line", "text"}),
    "backlinks_truncated": frozenset({"shown", "total"}),
    "tree_missing_index": frozenset(),
    "recent_header_days": frozenset({"path", "days"}),
    "recent_header_all": frozenset({"path"}),
    "recent_empty_days": frozenset({"days"}),
    "recent_empty_all": frozenset(),
    "recent_truncated": frozenset({"shown", "total"}),
    "search_no_matches": frozenset({"query"}),
    "search_path_match": frozenset(),
    "search_hit": frozenset({"path", "line", "text"}),
    "search_context": frozenset({"path", "line", "text"}),
    "search_file_more": frozenset({"path", "more"}),
    "search_truncated": frozenset({"shown", "total", "files"}),
    "patch_done": frozenset({"path", "count"}),
    "write_created": frozenset({"path"}),
    "write_overwrote": frozenset({"path"}),
    "missing_indexes_reminder": frozenset({"paths"}),
    "move_done": frozenset({"old_path", "new_path"}),
    "delete_done": frozenset({"path", "trash_path"}),
    "delete_empty_dir_done": frozenset({"path"}),
    "removed_empty_dir": frozenset({"path"}),
    "redirected_links": frozenset({"target"}),
    "updated_links_header": frozenset(),
    "updated_links_item": frozenset({"path", "count"}),
    "no_links_updated": frozenset(),
}

ERROR_PLACEHOLDERS: dict[str, frozenset[str]] = {
    "path_empty": frozenset(),
    "invalid_dir_name": frozenset({"segment"}),
    "file_must_be_md": frozenset({"filename"}),
    "invalid_file_name": frozenset({"filename"}),
    "invalid_relative_path": frozenset({"path"}),
    "hidden_path_denied": frozenset({"path"}),
    "path_escapes_root": frozenset({"path"}),
    "path_not_found": frozenset({"path"}),
    "max_entries_invalid": frozenset(),
    "offset_invalid": frozenset(),
    "limit_invalid": frozenset(),
    "offset_out_of_range": frozenset({"path", "offset", "total_lines"}),
    "max_depth_invalid": frozenset(),
    "days_invalid": frozenset(),
    "max_results_invalid": frozenset(),
    "context_lines_invalid": frozenset(),
    "search_query_empty": frozenset(),
    "search_invalid_regex": frozenset({"error"}),
    "patch_old_text_empty": frozenset(),
    "patch_dir_missing_index": frozenset({"path"}),
    "patch_not_found": frozenset({"path"}),
    "patch_backlinks_hint": frozenset(),
    "patch_multiple_matches": frozenset({"count", "path"}),
    "write_target_is_dir": frozenset({"path"}),
    "write_exists_non_empty": frozenset({"path"}),
    "move_root_forbidden": frozenset(),
    "move_root_index_forbidden": frozenset(),
    "move_dst_empty": frozenset(),
    "move_same_path": frozenset({"path"}),
    "move_dir_into_self": frozenset({"src", "dst"}),
    "move_dst_exists": frozenset({"dst"}),
    "move_unsupported_type": frozenset(),
    "move_dst_is_dir": frozenset({"dst", "filename"}),
    "move_demote_non_empty": frozenset({"src", "dst", "dir_path", "entries"}),
    "delete_root_forbidden": frozenset(),
    "delete_dir_non_empty": frozenset({"path", "entries"}),
    "delete_dir_more_suffix": frozenset({"more"}),
    "delete_redirect_only_for_file": frozenset(),
    "delete_root_index_forbidden": frozenset(),
    "delete_unsupported_type": frozenset(),
    "delete_redirect_dir_missing_index": frozenset({"path"}),
    "delete_redirect_same_file": frozenset(),
    "delete_blocked_by_backlinks_header": frozenset({"path", "total"}),
    "delete_blocked_by_backlinks_more": frozenset({"more"}),
    "delete_blocked_by_backlinks_hint": frozenset(),
    "invalid_frontmatter": frozenset({"path", "error"}),
    "fm_unclosed_double_quote": frozenset({"line"}),
    "fm_unclosed_single_quote": frozenset({"line"}),
    "fm_unquoted_colon": frozenset({"line", "value"}),
    "fm_malformed_inline_list": frozenset({"line", "value"}),
    "fm_empty_inline_list_item": frozenset({"line"}),
    "fm_unclosed_quote_in_list": frozenset({"line"}),
    "fm_list_item_without_key": frozenset({"line"}),
    "fm_unexpected_indent": frozenset({"line", "raw_line"}),
    "fm_invalid_yaml_line": frozenset({"line", "raw_line"}),
    "fm_aliases_must_be_list": frozenset(),
    "fm_description_must_be_string": frozenset(),
    "fm_unclosed": frozenset(),
    "fm_unclosed_short": frozenset(),
    "fm_missing": frozenset(),
}

_FORMATTER = string.Formatter()


def _resolve_default_prompts_path() -> Path:
    repo_candidate = Path(__file__).resolve().parents[1] / "prompts.toml"
    if repo_candidate.is_file():
        return repo_candidate
    pkg_candidate = Path(__file__).resolve().parent / "prompts.toml"
    if pkg_candidate.is_file():
        return pkg_candidate
    return repo_candidate


DEFAULT_PROMPTS_PATH = _resolve_default_prompts_path()


class PromptConfigError(ValueError):
    """Raised when a prompts TOML file cannot be read or fails validation."""


@dataclass(frozen=True)
class PromptConfig:
    instructions: str
    append_root_view: bool
    root_view_max_chars: int
    root_view_heading: str
    limits: dict[str, int]
    resources: dict[str, str]
    tools: dict[str, str]
    messages: dict[str, str]
    errors: dict[str, str]

    def render_message(self, key: str, /, **kwargs: Any) -> str:
        """Render a template from [messages] using {var} placeholders."""
        return self.messages[key].format_map(kwargs)

    def render_error(self, key: str, /, **kwargs: Any) -> str:
        """Render a template from [errors] using {var} placeholders."""
        return self.errors[key].format_map(kwargs)


def _validate_template_placeholders(
    template: str,
    allowed: frozenset[str],
    *,  # keyword-only
    section: str,
    key: str,
    source: Path,
) -> None:
    try:
        parsed = list(_FORMATTER.parse(template))
    except ValueError as exc:
        raise PromptConfigError(
            f"Invalid format string in [{section}].{key} of '{source}': {exc}. "
            "Escape literal braces as '{{' and '}}'."
        ) from exc

    unknown: list[str] = []
    for _, field_name, _, _ in parsed:
        if field_name is None:
            continue
        if field_name == "" or "." in field_name or "[" in field_name or field_name not in allowed:
            unknown.append(field_name or "<empty>")
    if unknown:
        allowed_text = ", ".join(sorted(allowed)) if allowed else "(none)"
        raise PromptConfigError(
            f"Invalid placeholder(s) in [{section}].{key} of '{source}': "
            f"{', '.join(unknown)}. Allowed placeholders: {allowed_text}."
        )


def _load_toml_file(file_path: Path) -> dict[str, Any]:
    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        raise PromptConfigError(f"Cannot read prompts config '{file_path}': {exc}") from exc
    try:
        data = tomllib.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PromptConfigError(f"Invalid TOML in prompts config '{file_path}': {exc}") from exc
    if not isinstance(data, dict):
        raise PromptConfigError(f"Prompts config '{file_path}' must be a TOML table.")
    return data


def _apply_string_section(
    dest: dict[str, str],
    overlay: dict[str, Any],
    *,  # keyword-only
    section: str,
    allowed_keys: tuple[str, ...] | dict[str, frozenset[str]],
    placeholder_schema: dict[str, frozenset[str]] | None,
    source: Path,
) -> None:
    if section not in overlay:
        return
    tbl = overlay[section]
    if not isinstance(tbl, dict):
        raise PromptConfigError(f"[{section}] in '{source}' must be a TOML table.")
    allowed_set = set(allowed_keys)
    unknown = sorted(set(tbl.keys()) - allowed_set)
    if unknown:
        raise PromptConfigError(
            f"Unknown key(s) under [{section}] in '{source}': {', '.join(unknown)}. "
            f"Allowed keys: {', '.join(sorted(allowed_set))}."
        )
    for key, val in tbl.items():
        if not isinstance(val, str):
            raise PromptConfigError(f"[{section}].{key} in '{source}' must be a string.")
        cleaned = val.strip()
        if placeholder_schema is not None:
            _validate_template_placeholders(
                cleaned,
                placeholder_schema[key],
                section=section,
                key=key,
                source=source,
            )
        dest[key] = cleaned


def _apply_overlay(state: dict[str, Any], overlay: dict[str, Any], source: Path) -> None:
    unknown_top = sorted(set(overlay.keys()) - set(TOP_LEVEL_SECTIONS))
    if unknown_top:
        raise PromptConfigError(
            f"Unknown top-level section(s) in '{source}': {', '.join(unknown_top)}. "
            f"Allowed sections: {', '.join(TOP_LEVEL_SECTIONS)}."
        )

    if "server" in overlay:
        server_tbl = overlay["server"]
        if not isinstance(server_tbl, dict):
            raise PromptConfigError(f"[server] in '{source}' must be a TOML table.")
        unknown_server = sorted(set(server_tbl.keys()) - set(SERVER_KEYS))
        if unknown_server:
            raise PromptConfigError(
                f"Unknown key(s) under [server] in '{source}': {', '.join(unknown_server)}. "
                f"Allowed keys: {', '.join(SERVER_KEYS)}."
            )
        if "instructions" in server_tbl:
            val = server_tbl["instructions"]
            if not isinstance(val, str):
                raise PromptConfigError(f"[server].instructions in '{source}' must be a string.")
            state["instructions"] = val.strip()
        if "append_root_view" in server_tbl:
            val = server_tbl["append_root_view"]
            if not isinstance(val, bool):
                raise PromptConfigError(
                    f"[server].append_root_view in '{source}' must be a boolean."
                )
            state["append_root_view"] = val
        if "root_view_max_chars" in server_tbl:
            val = server_tbl["root_view_max_chars"]
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise PromptConfigError(
                    f"[server].root_view_max_chars in '{source}' must be a non-negative integer."
                )
            state["root_view_max_chars"] = val
        if "root_view_heading" in server_tbl:
            val = server_tbl["root_view_heading"]
            if not isinstance(val, str):
                raise PromptConfigError(
                    f"[server].root_view_heading in '{source}' must be a string."
                )
            state["root_view_heading"] = val.strip()

    if "limits" in overlay:
        limits_tbl = overlay["limits"]
        if not isinstance(limits_tbl, dict):
            raise PromptConfigError(f"[limits] in '{source}' must be a TOML table.")
        unknown_limits = sorted(set(limits_tbl.keys()) - set(LIMIT_KEYS.keys()))
        if unknown_limits:
            raise PromptConfigError(
                f"Unknown key(s) under [limits] in '{source}': {', '.join(unknown_limits)}. "
                f"Allowed keys: {', '.join(sorted(LIMIT_KEYS.keys()))}."
            )
        for key, val in limits_tbl.items():
            min_val = LIMIT_KEYS[key]
            if isinstance(val, bool) or not isinstance(val, int) or val < min_val:
                bound_desc = "positive integer (>= 1)" if min_val == 1 else f"integer (>= {min_val})"
                raise PromptConfigError(
                    f"[limits].{key} in '{source}' must be a {bound_desc}."
                )
            state["limits"][key] = val

    _apply_string_section(
        state["resources"],
        overlay,
        section="resources",
        allowed_keys=RESOURCE_NAMES,
        placeholder_schema=None,
        source=source,
    )
    _apply_string_section(
        state["tools"],
        overlay,
        section="tools",
        allowed_keys=TOOL_NAMES,
        placeholder_schema=None,
        source=source,
    )
    _apply_string_section(
        state["messages"],
        overlay,
        section="messages",
        allowed_keys=MESSAGE_PLACEHOLDERS,
        placeholder_schema=MESSAGE_PLACEHOLDERS,
        source=source,
    )
    _apply_string_section(
        state["errors"],
        overlay,
        section="errors",
        allowed_keys=ERROR_PLACEHOLDERS,
        placeholder_schema=ERROR_PLACEHOLDERS,
        source=source,
    )


def _validate_complete(state: dict[str, Any], source: Path) -> None:
    missing: list[str] = []
    for key in SERVER_KEYS:
        if key not in state:
            missing.append(f"server.{key}")
    for key in LIMIT_KEYS:
        if key not in state["limits"]:
            missing.append(f"limits.{key}")
    for key in RESOURCE_NAMES:
        if key not in state["resources"]:
            missing.append(f"resources.{key}")
    for key in TOOL_NAMES:
        if key not in state["tools"]:
            missing.append(f"tools.{key}")
    for key in MESSAGE_PLACEHOLDERS:
        if key not in state["messages"]:
            missing.append(f"messages.{key}")
    for key in ERROR_PLACEHOLDERS:
        if key not in state["errors"]:
            missing.append(f"errors.{key}")
    if missing:
        raise PromptConfigError(
            f"Missing required prompt config key(s) after loading '{source}': "
            + ", ".join(missing)
        )


def load_prompts(
    path: str | Path | None = None,
    *,
    default_path: str | Path | None = None,
) -> PromptConfig:
    """Load prompt settings from the default prompts.toml plus an optional custom TOML overlay."""
    base_path = (
        Path(default_path).expanduser().resolve()
        if default_path is not None
        else _resolve_default_prompts_path()
    )
    if not base_path.is_file():
        raise PromptConfigError(f"Default prompts config file not found: '{base_path}'")

    state: dict[str, Any] = {
        "limits": {},
        "resources": {},
        "tools": {},
        "messages": {},
        "errors": {},
    }
    _apply_overlay(state, _load_toml_file(base_path), base_path)

    if path is not None and str(path).strip() != "":
        custom_path = Path(path).expanduser().resolve()
        if not custom_path.is_file():
            raise PromptConfigError(f"Prompts config file not found: '{custom_path}'")
        if custom_path != base_path:
            _apply_overlay(state, _load_toml_file(custom_path), custom_path)

    _validate_complete(state, base_path)

    return PromptConfig(
        instructions=state["instructions"],
        append_root_view=state["append_root_view"],
        root_view_max_chars=state["root_view_max_chars"],
        root_view_heading=state["root_view_heading"],
        limits=state["limits"],
        resources=state["resources"],
        tools=state["tools"],
        messages=state["messages"],
        errors=state["errors"],
    )
