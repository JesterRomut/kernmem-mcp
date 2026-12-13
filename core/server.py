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
from .vault import MemoryVault, VaultError


def _build_instructions(vault: MemoryVault) -> str:
    base = (
        "You have access to a hierarchical Markdown memory vault. "
        "At the start of a session (or before reading/updating memory for the first time), "
        "call mem_read(path=\"\") to inspect the root INDEX.md rules and live top-level index.\n"
        "Core rules:\n"
        "1. Directory indexes are generated LIVE from each note's YAML frontmatter "
        "(aliases and description). Do NOT manually write or maintain child index tables in INDEX.md.\n"
        "2. Every note (and every subdirectory's INDEX.md) should start with YAML frontmatter:\n"
        "   ---\n"
        "   aliases:\n"
        "     - <display name, nickname, or numeric ID>\n"
        "   description: <one-line summary>\n"
        "   ---\n"
        "3. Prefer mem_patch over mem_write(overwrite=true) for existing files to avoid losing older memories. "
        "To patch a directory's INDEX.md frontmatter directly, call mem_read('<dir>/INDEX.md') first.\n"
        "4. Use mem_search when looking up a user ID, nickname, group ID, or meme across the vault.\n"
        "5. When a single .md file grows large enough to need sub-files, call mem_promote to turn "
        "foo.md into foo/INDEX.md (preserving its frontmatter) and update [[wikilinks]] automatically.\n"
        "6. Single source of truth: store each fact only in its primary note (e.g. personal traits in "
        "user/, group-specific memes in group/) and link via [[wikilinks]] instead of duplicating "
        "details across files. mem_read automatically appends read-only backlinks when other notes "
        "reference the current one."
    )
    try:
        root_view = vault.read("", include_backlinks=False).strip()
    except VaultError:
        root_view = ""
    if root_view:
        preview = root_view[:3000]
        return f"{base}\n\n--- Current Root View ---\n{preview}"
    return base


def create_server(
    root: str | Path,
    strict_naming: bool = True,
    strict_frontmatter: bool = True,
    max_index_entries: int = 100,
    max_backlinks: int = 20,
) -> MCPServer:
    vault = MemoryVault(
        root=root,
        strict_naming=strict_naming,
        strict_frontmatter=strict_frontmatter,
        max_index_entries=max_index_entries,
        max_backlinks=max_backlinks,
    )
    mcp = MCPServer(
        name="mem-mcp",
        version=__version__,
        instructions=_build_instructions(vault),
    )

    read_only_annotations = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    write_annotations = ToolAnnotations(read_only_hint=False, open_world_hint=False)

    @mcp.resource("memory://index", name="root-index", mime_type="text/markdown")
    def root_index_resource() -> str:
        """Root INDEX.md overview plus live auto-generated top-level index."""
        return vault.read("")

    @mcp.tool(annotations=read_only_annotations)
    def mem_read(
        path: str = "",
        max_entries: int | None = None,
        include_backlinks: bool = True,
    ) -> str:
        """Read a Markdown note, or a directory's INDEX.md overview + live frontmatter index.

        IMPORTANT: Call mem_read(path="") FIRST at the beginning of a conversation (or before
        your first memory lookup/write) to load the root rules and top-level index.

        When path is a directory (e.g. "", "user"), returns that directory's INDEX.md overview
        followed by an auto-generated table built from every child's YAML frontmatter
        (aliases & description). To read raw YAML frontmatter of a directory's INDEX.md for
        patching, pass "<dir>/INDEX.md" explicitly.

        When include_backlinks is true (default) and other notes link to this note via
        [[wikilinks]], a read-only backlinks section is appended at the bottom (not part of
        the file content — do not include it in mem_patch).

        Args:
            path: Relative path inside the vault (e.g. "", "group", "group.md", "user",
                  "user/INDEX.md", "user/kernschmelze"). Empty string "" reads the vault root.
            max_entries: Optional cap on rows shown in a directory's auto-generated index.
            include_backlinks: Append read-only backlinks from other notes (default true).
        """
        try:
            return vault.read(
                path,
                max_entries=max_entries,
                include_backlinks=include_backlinks,
            )
        except VaultError as exc:
            return f"Error: {exc}"

    @mcp.tool(annotations=read_only_annotations)
    def mem_search(
        query: str,
        path: str = "",
        regex: bool = False,
        max_results: int = 30,
    ) -> str:
        """Search memory Markdown files (including frontmatter aliases & description).

        Use this to quickly locate a user ID, nickname, group ID, or specific meme anywhere in
        the vault without browsing every directory manually.

        Args:
            query: Keyword or regex pattern to search for (case-insensitive).
            path: Optional subdirectory or file path to restrict the search scope.
            regex: Treat query as a regular expression when true; literal substring when false.
            max_results: Maximum number of matching lines to return (default 30).
        """
        try:
            hits = vault.search(query=query, path=path, regex=regex, max_results=max_results)
        except VaultError as exc:
            return f"Error: {exc}"
        if not hits:
            return f"No matches found for {query!r}."
        lines = [f"{h.path}:{h.line}: {h.text}" for h in hits]
        return "\n".join(lines)

    @mcp.tool(annotations=write_annotations)
    def mem_patch(
        path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> str:
        """Apply a surgical text patch to an existing memory file (or directory's INDEX.md).

        Always prefer mem_patch over mem_write(overwrite=true) when updating existing notes so
        unrelated memories are never accidentally dropped. Validates YAML frontmatter syntax
        before saving. Call mem_read first (or mem_read('<dir>/INDEX.md') for raw INDEX.md
        frontmatter) to inspect the exact current text.

        Args:
            path: Relative file path (e.g. "group.md", "user/INDEX.md") or directory path
                  (patches that directory's INDEX.md).
            old_text: Exact existing text snippet to replace (must be unique unless replace_all=true).
            new_text: Replacement text (use empty string "" to delete old_text).
            replace_all: Replace every occurrence of old_text when true (default false).
        """
        try:
            return vault.patch(
                path=path,
                old_text=old_text,
                new_text=new_text,
                replace_all=replace_all,
            )
        except VaultError as exc:
            return f"Error: {exc}"

    @mcp.tool(annotations=write_annotations)
    def mem_write(
        path: str,
        content: str,
        overwrite: bool = False,
    ) -> str:
        """Create a new Markdown memory file (or explicitly overwrite an existing one).

        Every non-root file must include valid YAML frontmatter with 'aliases' and 'description'
        when strict frontmatter is enabled; directory indexes are generated automatically from
        frontmatter, so you do NOT need to manually edit the parent directory's INDEX.md table.

        Args:
            path: Relative path to the Markdown file (e.g. "user/alice.md", "group/foo/INDEX.md").
                  The ".md" suffix is added automatically if omitted.
            content: Full UTF-8 Markdown content to write (starting with YAML frontmatter).
            overwrite: Must be true to replace an existing non-empty file. Defaults to false
                       to prevent accidental memory loss (prefer mem_patch for edits).
        """
        try:
            return vault.write(path=path, content=content, overwrite=overwrite)
        except VaultError as exc:
            return f"Error: {exc}"

    @mcp.tool(annotations=write_annotations)
    def mem_promote(path: str) -> str:
        """Promote a single Markdown file 'foo.md' into a nested directory 'foo/INDEX.md'.

        Use this when a topic, group, or user note grows large enough to split into sub-notes.
        Preserves the file's YAML frontmatter (so the parent directory's live index updates
        seamlessly) and automatically rewrites matching [[wikilinks]] from [[foo]] to [[foo/INDEX]].

        Args:
            path: Relative path to the existing .md file to promote (e.g. "group.md" or "group").
        """
        try:
            result = vault.promote(path=path)
        except VaultError as exc:
            return f"Error: {exc}"
        lines = [f"Promoted '{result.old_path}' -> '{result.new_path}'."]
        if result.updated_links:
            lines.append("Updated wikilinks:")
            for rel, count in result.updated_links:
                lines.append(f"- {rel} ({count} link(s))")
        else:
            lines.append("No wikilinks needed updating.")
        return "\n".join(lines)

    @mcp.tool(annotations=read_only_annotations)
    def mem_tree(path: str = "", max_depth: int = 3) -> str:
        """Display a compact tree of directories and Markdown files in the memory vault.

        Args:
            path: Optional subdirectory to inspect (default "" for vault root).
            max_depth: Maximum folder depth to display (default 3).
        """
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
        )
    except VaultError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    if transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport=transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
