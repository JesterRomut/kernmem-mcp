"""TOML-backed prompt configuration loader for mem-mcp."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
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
)
RESOURCE_NAMES = ("root_index",)
SERVER_KEYS = ("instructions", "append_root_view", "root_view_max_chars", "root_view_heading")
TOP_LEVEL_SECTIONS = ("server", "resources", "tools")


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
    resources: dict[str, str]
    tools: dict[str, str]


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

    if "resources" in overlay:
        res_tbl = overlay["resources"]
        if not isinstance(res_tbl, dict):
            raise PromptConfigError(f"[resources] in '{source}' must be a TOML table.")
        unknown_res = sorted(set(res_tbl.keys()) - set(RESOURCE_NAMES))
        if unknown_res:
            raise PromptConfigError(
                f"Unknown key(s) under [resources] in '{source}': {', '.join(unknown_res)}. "
                f"Allowed keys: {', '.join(RESOURCE_NAMES)}."
            )
        for key, val in res_tbl.items():
            if not isinstance(val, str):
                raise PromptConfigError(f"[resources].{key} in '{source}' must be a string.")
            state["resources"][key] = val.strip()

    if "tools" in overlay:
        tools_tbl = overlay["tools"]
        if not isinstance(tools_tbl, dict):
            raise PromptConfigError(f"[tools] in '{source}' must be a TOML table.")
        unknown_tools = sorted(set(tools_tbl.keys()) - set(TOOL_NAMES))
        if unknown_tools:
            raise PromptConfigError(
                f"Unknown key(s) under [tools] in '{source}': {', '.join(unknown_tools)}. "
                f"Allowed keys: {', '.join(TOOL_NAMES)}."
            )
        for key, val in tools_tbl.items():
            if not isinstance(val, str):
                raise PromptConfigError(f"[tools].{key} in '{source}' must be a string.")
            state["tools"][key] = val.strip()


def _validate_complete(state: dict[str, Any], source: Path) -> None:
    missing: list[str] = []
    for key in SERVER_KEYS:
        if key not in state:
            missing.append(f"server.{key}")
    for key in RESOURCE_NAMES:
        if key not in state["resources"]:
            missing.append(f"resources.{key}")
    for key in TOOL_NAMES:
        if key not in state["tools"]:
            missing.append(f"tools.{key}")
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
        "resources": {},
        "tools": {},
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
        resources=state["resources"],
        tools=state["tools"],
    )
