"""MCP server (SDK v2) exposing frontmatter-indexed hierarchical Markdown memory tools."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from . import __version__
from .prompts import PromptConfig, PromptConfigError, load_prompts
from .vault import MemoryVault, VaultError


def _build_instructions(vault: MemoryVault, prompts: PromptConfig) -> str:
    base = prompts.instructions
    if not prompts.append_root_view:
        return base
    try:
        root_view = vault.read("", include_backlinks=False, relative_time=False).strip()
    except VaultError:
        root_view = ""
    if not root_view:
        return base
    preview = (
        root_view[: prompts.root_view_max_chars]
        if prompts.root_view_max_chars > 0
        else root_view
    )
    heading = prompts.root_view_heading
    root_block = f"{heading}\n{preview}" if heading else preview
    return f"{base}\n\n{root_block}" if base else root_block


def create_server(
    root: str | Path,
    strict_naming: bool = True,
    strict_frontmatter: bool = True,
    max_index_entries: int | None = None,
    max_backlinks: int | None = None,
    max_read_lines: int | None = None,
    prompts_path: str | Path | None = None,
) -> MCPServer:
    prompts = load_prompts(prompts_path)
    vault = MemoryVault(
        root=root,
        strict_naming=strict_naming,
        strict_frontmatter=strict_frontmatter,
        max_index_entries=max_index_entries,
        max_backlinks=max_backlinks,
        max_read_lines=max_read_lines,
        prompts=prompts,
    )
    mcp = MCPServer(
        name="mem-mcp",
        version=__version__,
        instructions=_build_instructions(vault, prompts),
    )

    read_only_annotations = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    write_annotations = ToolAnnotations(read_only_hint=False, open_world_hint=False)
    destructive_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        open_world_hint=False,
    )

    def _format_error(exc: VaultError) -> str:
        return prompts.render_message("error_prefix", error=exc)

    def _append_updated_links(lines: list[str], updated_links: list[tuple[str, int]]) -> None:
        if updated_links:
            lines.append(prompts.render_message("updated_links_header"))
            for rel, count in updated_links:
                lines.append(prompts.render_message("updated_links_item", path=rel, count=count))
        else:
            lines.append(prompts.render_message("no_links_updated"))

    @mcp.resource(
        "memory://index",
        name="root-index",
        description=prompts.resources["root_index"],
        mime_type="text/markdown",
    )
    def root_index_resource() -> str:
        return vault.read("")

    @mcp.tool(description=prompts.tools["mem_read"], annotations=read_only_annotations)
    def mem_read(
        path: str = "",
        offset: int = 1,
        limit: int | None = None,
        max_entries: int | None = None,
        include_backlinks: bool = True,
    ) -> str:
        try:
            return vault.read(
                path,
                offset=offset,
                limit=limit,
                max_entries=max_entries,
                include_backlinks=include_backlinks,
            )
        except VaultError as exc:
            return _format_error(exc)

    @mcp.tool(description=prompts.tools["mem_search"], annotations=read_only_annotations)
    def mem_search(
        query: str,
        path: str = "",
        regex: bool = False,
        max_results: int | None = None,
        context_lines: int = 0,
    ) -> str:
        try:
            result = vault.search_detailed(
                query=query,
                path=path,
                regex=regex,
                max_results=max_results,
                context_lines=context_lines,
            )
        except VaultError as exc:
            return _format_error(exc)
        return vault.render_search_result(result, query=query)

    @mcp.tool(description=prompts.tools["mem_patch"], annotations=write_annotations)
    def mem_patch(
        path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> str:
        try:
            return vault.patch(
                path=path,
                old_text=old_text,
                new_text=new_text,
                replace_all=replace_all,
            )
        except VaultError as exc:
            return _format_error(exc)

    @mcp.tool(description=prompts.tools["mem_write"], annotations=write_annotations)
    def mem_write(
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> str:
        try:
            return vault.write(path=path, content=content, overwrite=overwrite)
        except VaultError as exc:
            return _format_error(exc)

    @mcp.tool(description=prompts.tools["mem_move"], annotations=write_annotations)
    def mem_move(src: str, dst: str) -> str:
        try:
            result = vault.move(src=src, dst=dst)
        except VaultError as exc:
            return _format_error(exc)
        lines = [
            prompts.render_message(
                "move_done", old_path=result.old_path, new_path=result.new_path
            )
        ]
        if result.removed_empty_dir:
            lines.append(
                prompts.render_message("removed_empty_dir", path=result.removed_empty_dir)
            )
        _append_updated_links(lines, result.updated_links)
        if result.missing_indexes:
            lines.append(
                prompts.render_message(
                    "missing_indexes_reminder", paths=", ".join(result.missing_indexes)
                )
            )
        return "\n".join(lines)

    @mcp.tool(description=prompts.tools["mem_delete"], annotations=destructive_annotations)
    def mem_delete(
        path: str,
        redirect_to: str | None = None,
        force: bool = False,
    ) -> str:
        try:
            result = vault.delete(path=path, redirect_to=redirect_to, force=force)
        except VaultError as exc:
            return _format_error(exc)
        if result.trash_path:
            lines = [
                prompts.render_message(
                    "delete_done", path=result.deleted_path, trash_path=result.trash_path
                )
            ]
        else:
            lines = [
                prompts.render_message("delete_empty_dir_done", path=result.deleted_path)
            ]
        if result.removed_empty_dir:
            lines.append(
                prompts.render_message("removed_empty_dir", path=result.removed_empty_dir)
            )
        if result.redirected_to:
            lines.append(
                prompts.render_message("redirected_links", target=result.redirected_to)
            )
            _append_updated_links(lines, result.updated_links)
        return "\n".join(lines)

    @mcp.tool(description=prompts.tools["mem_tree"], annotations=read_only_annotations)
    def mem_tree(path: str = "", max_depth: int | None = None) -> str:
        try:
            return vault.list_tree(path=path, max_depth=max_depth)
        except VaultError as exc:
            return _format_error(exc)

    @mcp.tool(description=prompts.tools["mem_recent"], annotations=read_only_annotations)
    def mem_recent(
        path: str = "",
        days: int | None = None,
        limit: int | None = None,
    ) -> str:
        try:
            return vault.list_recent(path=path, days=days, limit=limit)
        except VaultError as exc:
            return _format_error(exc)

    return mcp


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _resolve_optional_int_env(cli_val: int | None, env_name: str) -> int | None:
    if cli_val is not None:
        return cli_val
    raw = os.environ.get(env_name)
    if raw is None or raw.strip() == "":
        return None
    return int(raw)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="mem-mcp",
        description="Headless frontmatter-indexed hierarchical Markdown memory MCP server.",
    )
    parser.add_argument(
        "--root",
        default=os.environ.get("MEM_MCP_ROOT"),
        help="Path to the Markdown memory vault root directory (or set MEM_MCP_ROOT).",
    )
    parser.add_argument(
        "--prompts",
        default=os.environ.get("MEM_MCP_PROMPTS"),
        help="Optional path to a custom TOML prompts file (overrides default prompts.toml; or set MEM_MCP_PROMPTS).",
    )
    parser.add_argument(
        "--no-strict-naming",
        action="store_true",
        default=not _parse_bool_env("MEM_MCP_STRICT_NAMING", True),
        help="Disable lowerCamelCase filename validation for newly created files.",
    )
    parser.add_argument(
        "--no-strict-frontmatter",
        action="store_true",
        default=not _parse_bool_env("MEM_MCP_STRICT_FRONTMATTER", True),
        help="Do not require YAML frontmatter when creating new files.",
    )
    parser.add_argument(
        "--max-index-entries",
        type=int,
        default=None,
        help="Override default maximum entries in a directory index (falls back to MEM_MCP_MAX_INDEX_ENTRIES or prompts.toml [limits]).",
    )
    parser.add_argument(
        "--max-backlinks",
        type=int,
        default=None,
        help="Override default maximum backlinks appended to mem_read (falls back to MEM_MCP_MAX_BACKLINKS or prompts.toml [limits]).",
    )
    parser.add_argument(
        "--max-read-lines",
        type=int,
        default=None,
        help="Override default maximum lines returned for a single file (falls back to MEM_MCP_MAX_READ_LINES or prompts.toml [limits]).",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default=os.environ.get("MEM_MCP_TRANSPORT", "stdio"),
        help="MCP transport mode (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("MEM_MCP_HOST", "127.0.0.1"),
        help="Bind host for sse / streamable-http transports (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("MEM_MCP_PORT", "8765")),
        help="Bind port for sse / streamable-http transports (default: 8765).",
    )
    args = parser.parse_args(argv)

    if not args.root:
        parser.error("--root or MEM_MCP_ROOT is required.")

    transport: Literal["stdio", "sse", "streamable-http"] = args.transport
    try:
        mcp = create_server(
            root=args.root,
            strict_naming=not args.no_strict_naming,
            strict_frontmatter=not args.no_strict_frontmatter,
            max_index_entries=_resolve_optional_int_env(
                args.max_index_entries, "MEM_MCP_MAX_INDEX_ENTRIES"
            ),
            max_backlinks=_resolve_optional_int_env(
                args.max_backlinks, "MEM_MCP_MAX_BACKLINKS"
            ),
            max_read_lines=_resolve_optional_int_env(
                args.max_read_lines, "MEM_MCP_MAX_READ_LINES"
            ),
            prompts_path=args.prompts,
        )
    except (VaultError, PromptConfigError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    if transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport=transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
