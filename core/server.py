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
        root_view = vault.read("", include_backlinks=False).strip()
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
    max_index_entries: int = 100,
    max_backlinks: int = 20,
    prompts_path: str | Path | None = None,
) -> MCPServer:
    vault = MemoryVault(
        root=root,
        strict_naming=strict_naming,
        strict_frontmatter=strict_frontmatter,
        max_index_entries=max_index_entries,
        max_backlinks=max_backlinks,
    )
    prompts = load_prompts(prompts_path)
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
        max_entries: int | None = None,
        include_backlinks: bool = True,
    ) -> str:
        try:
            return vault.read(
                path,
                max_entries=max_entries,
                include_backlinks=include_backlinks,
            )
        except VaultError as exc:
            return f"Error: {exc}"

    @mcp.tool(description=prompts.tools["mem_search"], annotations=read_only_annotations)
    def mem_search(
        query: str,
        path: str = "",
        regex: bool = False,
        max_results: int = 30,
    ) -> str:
        try:
            hits = vault.search(query=query, path=path, regex=regex, max_results=max_results)
        except VaultError as exc:
            return f"Error: {exc}"
        if not hits:
            return f"No matches found for {query!r}."
        lines = [f"{h.path}:{h.line}: {h.text}" for h in hits]
        return "\n".join(lines)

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
            return f"Error: {exc}"

    @mcp.tool(description=prompts.tools["mem_write"], annotations=write_annotations)
    def mem_write(
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> str:
        try:
            return vault.write(path=path, content=content, overwrite=overwrite)
        except VaultError as exc:
            return f"Error: {exc}"

    @mcp.tool(description=prompts.tools["mem_move"], annotations=write_annotations)
    def mem_move(src: str, dst: str) -> str:
        try:
            result = vault.move(src=src, dst=dst)
        except VaultError as exc:
            return f"Error: {exc}"
        lines = [f"Moved '{result.old_path}' -> '{result.new_path}'."]
        if result.removed_empty_dir:
            lines.append(f"Removed now-empty directory '{result.removed_empty_dir}/'.")
        if result.updated_links:
            lines.append("Updated wikilinks:")
            for rel, count in result.updated_links:
                lines.append(f"- {rel} ({count} link(s))")
        else:
            lines.append("No wikilinks needed updating.")
        if result.missing_indexes:
            lines.append(
                "Reminder: create missing directory overview file(s): "
                + ", ".join(result.missing_indexes)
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
            return f"Error: {exc}"
        if result.trash_path:
            lines = [f"Deleted '{result.deleted_path}' (moved to '{result.trash_path}')."]
        else:
            lines = [f"Removed empty directory '{result.deleted_path}'."]
        if result.removed_empty_dir:
            lines.append(f"Removed now-empty directory '{result.removed_empty_dir}/'.")
        if result.redirected_to:
            lines.append(f"Redirected incoming links to '{result.redirected_to}'.")
            if result.updated_links:
                lines.append("Updated wikilinks:")
                for rel, count in result.updated_links:
                    lines.append(f"- {rel} ({count} link(s))")
            else:
                lines.append("No wikilinks needed updating.")
        return "\n".join(lines)

    @mcp.tool(description=prompts.tools["mem_tree"], annotations=read_only_annotations)
    def mem_tree(path: str = "", max_depth: int = 3) -> str:
        try:
            return vault.list_tree(path=path, max_depth=max_depth)
        except VaultError as exc:
            return f"Error: {exc}"

    return mcp


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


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
        default=int(os.environ.get("MEM_MCP_MAX_INDEX_ENTRIES", "100")),
        help="Default maximum entries returned in a directory's auto-generated index (default: 100).",
    )
    parser.add_argument(
        "--max-backlinks",
        type=int,
        default=int(os.environ.get("MEM_MCP_MAX_BACKLINKS", "20")),
        help="Default maximum backlinks appended to mem_read results (default: 20).",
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
            max_index_entries=args.max_index_entries,
            max_backlinks=args.max_backlinks,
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
