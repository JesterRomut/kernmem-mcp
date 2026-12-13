"""Core filesystem and Markdown hierarchy operations for mem_mcp."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import posixpath
import re
import tempfile
from typing import Iterable

from .frontmatter import (
    FrontmatterData,
    FrontmatterError,
    parse_frontmatter,
    read_frontmatter_head,
    validate_frontmatter,
)

CAMEL_SEGMENT_RE = re.compile(r"^[a-z][a-zA-Z0-9]*$")
WIKILINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")


class VaultError(ValueError):
    """Raised when a memory vault operation violates constraints or fails."""


@dataclass(frozen=True)
class SearchHit:
    path: str
    line: int
    text: str


@dataclass(frozen=True)
class PromoteResult:
    old_path: str
    new_path: str
    updated_links: list[tuple[str, int]]


@dataclass(frozen=True)
class IndexEntry:
    link: str
    aliases: list[str]
    description: str
    is_dir: bool
    note: str = ""


@dataclass(frozen=True)
class BacklinkHit:
    path: str
    line: int
    text: str


BACKLINKS_BANNER = "[Auto-generated Backlinks — read-only, not part of file content]"


def _split_wikilink(inner: str) -> tuple[str, str, str]:
    """Split wikilink body into (target, heading_suffix, alias_suffix)."""
    if "|" in inner:
        target_and_heading, alias_part = inner.split("|", 1)
        alias_suffix = f"|{alias_part}"
    else:
        target_and_heading = inner
        alias_suffix = ""
    if "#" in target_and_heading:
        link_target, heading_part = target_and_heading.split("#", 1)
        heading_suffix = f"#{heading_part}"
    else:
        link_target = target_and_heading
        heading_suffix = ""
    return link_target, heading_suffix, alias_suffix


def _normalize_rel_str(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/")
    if cleaned == ".":
        return ""
    return cleaned


def _is_hidden_parts(parts: Iterable[str]) -> bool:
    return any(part.startswith(".") for part in parts)


def _escape_md_cell(text: str) -> str:
    return " ".join(text.splitlines()).replace("|", "\\|").strip()


def _validate_camel_path(rel_posix: str, is_file: bool = True) -> None:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        raise VaultError("Path cannot be empty.")
    dirs = parts[:-1] if is_file else parts
    for seg in dirs:
        if not CAMEL_SEGMENT_RE.match(seg):
            raise VaultError(
                f"Directory name '{seg}' must be lowerCamelCase ASCII "
                r"(matching ^[a-z][a-zA-Z0-9]*$)."
            )
    if is_file:
        filename = parts[-1]
        if not filename.endswith(".md"):
            raise VaultError(f"Memory file '{filename}' must end with '.md'.")
        stem = filename[:-3]
        if stem != "INDEX" and not CAMEL_SEGMENT_RE.match(stem):
            raise VaultError(
                f"File name '{filename}' must be 'INDEX.md' or lowerCamelCase ASCII "
                r"(matching ^[a-z][a-zA-Z0-9]*\.md$)."
            )


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".mem_mcp_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class MemoryVault:
    """Sandboxed Markdown directory implementing frontmatter-indexed hierarchical memory."""

    def __init__(
        self,
        root: str | Path,
        strict_naming: bool = True,
        strict_frontmatter: bool = True,
        max_index_entries: int = 100,
        max_backlinks: int = 20,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.strict_naming = strict_naming
        self.strict_frontmatter = strict_frontmatter
        self.max_index_entries = max_index_entries
        self.max_backlinks = max_backlinks
        if not self.root.exists():
            raise VaultError(f"Memory vault root does not exist: {self.root}")
        if not self.root.is_dir():
            raise VaultError(f"Memory vault root is not a directory: {self.root}")

    def _resolve_inside(self, rel: str) -> Path:
        norm = _normalize_rel_str(rel)
        if norm == "":
            return self.root
        parts = norm.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise VaultError(f"Invalid relative path: '{rel}'")
        if _is_hidden_parts(parts):
            raise VaultError(f"Access to hidden path is not allowed: '{rel}'")
        candidate = (self.root / norm).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise VaultError(f"Path escapes vault root: '{rel}'") from exc
        return candidate

    def _to_rel_posix(self, path: Path) -> str:
        rel = path.resolve().relative_to(self.root).as_posix()
        return "" if rel == "." else rel

    def _resolve_readable_target(self, raw_path: str) -> tuple[Path, bool]:
        """Resolve a user/LLM path to (file_or_dir_path, is_directory)."""
        norm = _normalize_rel_str(raw_path)
        if norm == "":
            return self.root, True
        candidate = self._resolve_inside(norm)
        if candidate.is_dir():
            return candidate, True
        if candidate.is_file():
            return candidate, False
        if not norm.endswith(".md"):
            md_candidate = self._resolve_inside(f"{norm}.md")
            if md_candidate.is_file():
                return md_candidate, False
        raise VaultError(f"Memory path not found: '{raw_path}'")

    def _collect_index_entries(self, directory: Path) -> list[IndexEntry]:
        entries: list[IndexEntry] = []
        children = sorted(
            directory.iterdir(),
            key=lambda p: (not p.is_dir(), p.name.lower()),
        )
        for child in children:
            if child.name.startswith("."):
                continue
            if child.is_dir():
                idx_file = child / "INDEX.md"
                if idx_file.is_file():
                    meta = read_frontmatter_head(idx_file)
                    note = f"[frontmatter warning: {meta.warning}]" if meta.warning else ""
                    entries.append(
                        IndexEntry(
                            link=f"[[{child.name}/INDEX]]",
                            aliases=meta.aliases,
                            description=meta.description,
                            is_dir=True,
                            note=note,
                        )
                    )
                else:
                    entries.append(
                        IndexEntry(
                            link=f"[[{child.name}/INDEX]]",
                            aliases=[],
                            description="",
                            is_dir=True,
                            note="(missing INDEX.md)",
                        )
                    )
            elif child.is_file() and child.suffix.lower() == ".md" and child.name != "INDEX.md":
                meta = read_frontmatter_head(child)
                note = f"[frontmatter warning: {meta.warning}]" if meta.warning else ""
                entries.append(
                    IndexEntry(
                        link=f"[[{child.stem}]]",
                        aliases=meta.aliases,
                        description=meta.description,
                        is_dir=False,
                        note=note,
                    )
                )
        return entries

    def _render_index_table(self, entries: list[IndexEntry], max_entries: int) -> str:
        if not entries:
            return "## Index\n\n(no child notes or subdirectories yet)"
        total = len(entries)
        shown = entries[:max_entries]
        lines = [
            "## Index",
            "",
            "| 路径 | 别名 | 描述 |",
            "| --- | --- | --- |",
        ]
        for entry in shown:
            aliases_cell = _escape_md_cell(", ".join(entry.aliases))
            desc_parts = [p for p in (entry.description, entry.note) if p]
            desc_cell = _escape_md_cell(" ".join(desc_parts))
            lines.append(f"| {entry.link} | {aliases_cell} | {desc_cell} |")
        if total > max_entries:
            lines.append("")
            lines.append(
                f"*(Showing {max_entries} of {total} entries. "
                "Use mem_search to find specific entries.)*"
            )
        return "\n".join(lines)

    def _build_link_lookup(self) -> tuple[set[str], dict[str, str], dict[str, str]]:
        """Build lookup tables for resolving wikilinks across the vault."""
        all_files: set[str] = set()
        stem_counts: dict[str, list[str]] = {}
        dir_counts: dict[str, list[str]] = {}
        for md_file in self._iter_markdown_files(self.root):
            rel = self._to_rel_posix(md_file)
            all_files.add(rel)
            if md_file.name == "INDEX.md":
                if md_file.parent != self.root:
                    dir_name = md_file.parent.name
                    dir_counts.setdefault(dir_name, []).append(rel)
            else:
                stem_counts.setdefault(md_file.stem, []).append(rel)

        unique_stems = {k: v[0] for k, v in stem_counts.items() if len(v) == 1}
        unique_dirs = {
            k: v[0]
            for k, v in dir_counts.items()
            if len(v) == 1 and k not in stem_counts
        }
        return all_files, unique_stems, unique_dirs

    @staticmethod
    def _match_candidate_path(candidate_no_slash: str, all_files: set[str]) -> str | None:
        clean = candidate_no_slash.strip("/")
        if not clean or clean == ".":
            return None
        if clean.endswith(".md"):
            return clean if clean in all_files else None
        as_md = f"{clean}.md"
        if as_md in all_files:
            return as_md
        as_dir_index = f"{clean}/INDEX.md"
        if as_dir_index in all_files:
            return as_dir_index
        return None

    def _resolve_wikilink_target(
        self,
        source_dir_rel: str,
        raw_link_target: str,
        all_files: set[str],
        unique_stems: dict[str, str],
        unique_dirs: dict[str, str],
    ) -> str | None:
        norm = raw_link_target.strip().replace("\\", "/")
        if not norm:
            return None

        if norm.startswith("/"):
            return self._match_candidate_path(norm.lstrip("/"), all_files)

        # 1. Resolve relative to the citing note's directory
        joined = f"{source_dir_rel}/{norm}" if source_dir_rel else norm
        resolved = posixpath.normpath(joined)
        if resolved != ".." and not resolved.startswith("../"):
            if resolved.startswith("./"):
                resolved = resolved[2:]
            hit = self._match_candidate_path(resolved, all_files)
            if hit is not None:
                return hit

        # 2. Resolve relative to vault root (unless explicitly ./ or ../)
        if not norm.startswith(("./", "../")):
            hit = self._match_candidate_path(norm, all_files)
            if hit is not None:
                return hit

        # 3. Obsidian shortest-path unique basename fallback
        if "/" not in norm:
            stem = norm[:-3] if norm.endswith(".md") else norm
            if stem != "INDEX":
                if stem in unique_stems:
                    return unique_stems[stem]
                if stem in unique_dirs:
                    return unique_dirs[stem]
        return None

    def find_backlinks(
        self,
        path: str,
        max_results: int | None = None,
    ) -> tuple[list[BacklinkHit], int]:
        """Find all lines in other notes whose [[wikilink]] resolves to path."""
        cap = self.max_backlinks if max_results is None else max_results
        if cap < 1:
            raise VaultError("max_results must be >= 1.")

        target, is_dir = self._resolve_readable_target(path)
        if is_dir:
            index_file = target / "INDEX.md"
            if not index_file.is_file():
                return [], 0
            target_rel = self._to_rel_posix(index_file)
        else:
            target_rel = self._to_rel_posix(target)

        all_files, unique_stems, unique_dirs = self._build_link_lookup()
        hits: list[BacklinkHit] = []
        total = 0

        for md_file in self._iter_markdown_files(self.root):
            src_rel = self._to_rel_posix(md_file)
            if src_rel == target_rel:
                continue
            src_dir_rel = self._to_rel_posix(md_file.parent)
            try:
                text = md_file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if "[[" not in text:
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if "[[" not in line:
                    continue
                matched_line = False
                for match in WIKILINK_RE.finditer(line):
                    link_target, _, _ = _split_wikilink(match.group(1))
                    resolved = self._resolve_wikilink_target(
                        source_dir_rel=src_dir_rel,
                        raw_link_target=link_target,
                        all_files=all_files,
                        unique_stems=unique_stems,
                        unique_dirs=unique_dirs,
                    )
                    if resolved == target_rel:
                        matched_line = True
                        break
                if matched_line:
                    total += 1
                    if len(hits) < cap:
                        snippet = line.strip()
                        if len(snippet) > 160:
                            snippet = snippet[:157].rstrip() + "..."
                        hits.append(BacklinkHit(path=src_rel, line=lineno, text=snippet))
        return hits, total

    def _render_backlinks(self, hits: list[BacklinkHit], total: int) -> str:
        if not hits:
            return ""
        lines = ["---", BACKLINKS_BANNER]
        for hit in hits:
            lines.append(f"- {hit.path}:{hit.line} | {hit.text}")
        if total > len(hits):
            lines.append(
                f"*(Showing {len(hits)} of {total} backlinks. Use mem_search to find more.)*"
            )
        return "\n".join(lines)

    def read(
        self,
        path: str = "",
        max_entries: int | None = None,
        include_backlinks: bool = True,
    ) -> str:
        """Read a Markdown note, or a directory's INDEX.md overview + live frontmatter index."""
        limit = self.max_index_entries if max_entries is None else max_entries
        if limit < 1:
            raise VaultError("max_entries must be >= 1.")

        target, is_dir = self._resolve_readable_target(path)
        if is_dir:
            rel_dir = self._to_rel_posix(target) or "/"
            index_file = target / "INDEX.md"
            sections: list[str] = [f"# Directory: {rel_dir}"]

            if index_file.is_file():
                raw_index = index_file.read_text(encoding="utf-8")
                meta, body = parse_frontmatter(raw_index, strict=False)
                header_lines: list[str] = []
                if meta.aliases:
                    header_lines.append("Aliases: " + ", ".join(meta.aliases))
                if meta.description:
                    header_lines.append("Description: " + meta.description)
                if meta.warning:
                    header_lines.append(f"[frontmatter warning: {meta.warning}]")
                if header_lines:
                    sections.append("\n".join(header_lines))
                if body.strip():
                    sections.append(body.rstrip())
            else:
                sections.append("(missing INDEX.md in this directory)")

            entries = self._collect_index_entries(target)
            sections.append(self._render_index_table(entries, max_entries=limit))
            if include_backlinks and index_file.is_file():
                hits, total = self.find_backlinks(path)
                backlinks_block = self._render_backlinks(hits, total)
                if backlinks_block:
                    sections.append(backlinks_block)
            return "\n\n".join(sections)

        rel_file = self._to_rel_posix(target)
        content = target.read_text(encoding="utf-8")
        sections = [f"# File: {rel_file}", content.rstrip() if content else "(empty)"]
        if include_backlinks:
            hits, total = self.find_backlinks(rel_file)
            backlinks_block = self._render_backlinks(hits, total)
            if backlinks_block:
                sections.append(backlinks_block)
        return "\n\n".join(sections)

    def list_tree(self, path: str = "", max_depth: int = 3) -> str:
        """Render a compact tree of Markdown files and directories."""
        if max_depth < 1:
            raise VaultError("max_depth must be >= 1.")
        target, is_dir = self._resolve_readable_target(path)
        if not is_dir:
            return self._to_rel_posix(target)

        rel_root = self._to_rel_posix(target) or "/"
        lines: list[str] = [rel_root]

        def walk(curr: Path, depth: int, prefix: str) -> None:
            if depth > max_depth:
                return
            entries = [
                e
                for e in sorted(curr.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
                if not e.name.startswith(".")
                and (e.is_dir() or e.suffix.lower() == ".md")
            ]
            for idx, entry in enumerate(entries):
                is_last = idx == len(entries) - 1
                branch = "└── " if is_last else "├── "
                if entry.is_dir():
                    marker = "" if (entry / "INDEX.md").is_file() else " [missing INDEX.md]"
                    lines.append(f"{prefix}{branch}{entry.name}/{marker}")
                    if depth < max_depth:
                        ext = "    " if is_last else "│   "
                        walk(entry, depth + 1, prefix + ext)
                else:
                    lines.append(f"{prefix}{branch}{entry.name}")

        walk(target, 1, "")
        return "\n".join(lines)

    def _iter_markdown_files(self, base: Path) -> Iterable[Path]:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fname in sorted(filenames):
                if fname.startswith(".") or not fname.lower().endswith(".md"):
                    continue
                yield Path(dirpath) / fname

    def search(
        self,
        query: str,
        path: str = "",
        regex: bool = False,
        max_results: int = 30,
    ) -> list[SearchHit]:
        """Full-text search across Markdown files (including frontmatter aliases/description)."""
        if not query:
            raise VaultError("Search query cannot be empty.")
        if max_results < 1:
            raise VaultError("max_results must be >= 1.")

        target, is_dir = self._resolve_readable_target(path)
        flags = re.IGNORECASE
        try:
            pattern = re.compile(query if regex else re.escape(query), flags)
        except re.error as exc:
            raise VaultError(f"Invalid regular expression: {exc}") from exc

        files = self._iter_markdown_files(target) if is_dir else [target]
        hits: list[SearchHit] = []
        for md_file in files:
            rel = self._to_rel_posix(md_file)
            if pattern.search(rel):
                hits.append(SearchHit(path=rel, line=0, text="[path match]"))
                if len(hits) >= max_results:
                    return hits
            try:
                text = md_file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    hits.append(SearchHit(path=rel, line=lineno, text=line))
                    if len(hits) >= max_results:
                        return hits
        return hits

    def _validate_content_frontmatter(self, rel_posix: str, content: str, *, require: bool) -> FrontmatterData:
        try:
            return validate_frontmatter(content, require_frontmatter=require)
        except FrontmatterError as exc:
            raise VaultError(f"Invalid frontmatter for '{rel_posix}': {exc}") from exc

    def patch(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        """Surgically replace exact text inside an existing Markdown file."""
        if old_text == "":
            raise VaultError(
                "old_text cannot be empty. Provide an exact existing snippet to replace, "
                "or use mem_write for a brand-new/empty file."
            )
        target, is_dir = self._resolve_readable_target(path)
        if is_dir:
            target = target / "INDEX.md"
            if not target.is_file():
                raise VaultError(f"Directory '{path}' has no INDEX.md to patch.")

        rel = self._to_rel_posix(target)
        raw = target.read_text(encoding="utf-8")
        eol = "\r\n" if "\r\n" in raw and "\n" in raw else "\n"
        norm_raw = raw.replace("\r\n", "\n")
        norm_old = old_text.replace("\r\n", "\n")
        norm_new = new_text.replace("\r\n", "\n")

        count = norm_raw.count(norm_old)
        if count == 0:
            extra_hint = (
                " Note: the [Auto-generated Backlinks] section is read-only and not part of the file; "
                "omit it from old_text/new_text."
                if "[Auto-generated Backlinks" in norm_old
                else ""
            )
            raise VaultError(
                f"old_text not found in '{rel}'. "
                f"Call mem_read first to inspect the exact current content.{extra_hint}"
            )
        if count > 1 and not replace_all:
            raise VaultError(
                f"old_text matched {count} times in '{rel}'. "
                "Include more surrounding context for a unique match, or set replace_all=true."
            )

        if replace_all:
            updated = norm_raw.replace(norm_old, norm_new)
            replaced = count
        else:
            updated = norm_raw.replace(norm_old, norm_new, 1)
            replaced = 1

        # Validate frontmatter syntax; prevent accidentally stripping existing frontmatter
        had_frontmatter = norm_raw.lstrip("\ufeff").startswith("---\n") or norm_raw.lstrip("\ufeff") == "---"
        has_frontmatter_prefix = updated.lstrip("\ufeff").startswith("---")
        if had_frontmatter and self.strict_frontmatter and rel != "INDEX.md":
            self._validate_content_frontmatter(rel, updated, require=True)
        elif has_frontmatter_prefix:
            self._validate_content_frontmatter(rel, updated, require=False)

        if eol == "\r\n":
            updated = updated.replace("\n", "\r\n")
        _atomic_write_text(target, updated)
        return f"Patched '{rel}' ({replaced} replacement(s))."

    def write(self, path: str, content: str, overwrite: bool = False) -> str:
        """Create a new Markdown file, or explicitly overwrite an existing one."""
        norm = _normalize_rel_str(path)
        if not norm:
            raise VaultError("Path cannot be empty.")
        if not norm.endswith(".md"):
            norm = f"{norm}.md"

        target = self._resolve_inside(norm)
        existed = target.exists()
        if target.is_dir():
            raise VaultError(f"'{norm}' is a directory. Write to '{norm}/INDEX.md' instead.")
        if existed and not overwrite:
            existing_text = target.read_text(encoding="utf-8")
            if existing_text.strip():
                raise VaultError(
                    f"File '{norm}' already exists and is non-empty. Prefer mem_patch for "
                    "incremental updates, or pass overwrite=true if you truly intend to replace the entire file."
                )
        if not existed and self.strict_naming:
            _validate_camel_path(norm, is_file=True)

        norm_content = content.replace("\r\n", "\n")
        is_root_index = norm == "INDEX.md"
        require_fm = self.strict_frontmatter and not is_root_index
        if require_fm or norm_content.lstrip("\ufeff").startswith("---"):
            self._validate_content_frontmatter(norm, norm_content, require=require_fm)

        missing_indexes: list[str] = []
        curr = target.parent
        while curr != self.root and self.root in curr.parents:
            if not (curr / "INDEX.md").is_file() and target != (curr / "INDEX.md"):
                missing_indexes.append(self._to_rel_posix(curr / "INDEX.md"))
            curr = curr.parent

        _atomic_write_text(target, norm_content)
        action = "Overwrote" if existed else "Created"
        msg = f"{action} '{self._to_rel_posix(target)}'."
        if missing_indexes:
            missing_indexes.reverse()
            msg += " Reminder: create missing directory overview file(s): " + ", ".join(missing_indexes)
        return msg

    def promote(self, path: str) -> PromoteResult:
        """Promote 'foo.md' into 'foo/INDEX.md' (preserving frontmatter) and rewrite wikilinks."""
        target, is_dir = self._resolve_readable_target(path)
        if is_dir:
            raise VaultError(f"'{path}' is already a directory.")
        if target.name == "INDEX.md":
            raise VaultError("Cannot promote an INDEX.md file.")
        if target.suffix.lower() != ".md":
            raise VaultError("Only .md files can be promoted.")

        old_rel = self._to_rel_posix(target)
        stem_rel = old_rel[:-3]
        new_dir = target.parent / target.stem
        if new_dir.exists():
            raise VaultError(f"Target directory already exists: '{self._to_rel_posix(new_dir)}'")

        new_index = new_dir / "INDEX.md"
        new_dir.mkdir(parents=True, exist_ok=False)
        os.replace(target, new_index)
        new_rel = self._to_rel_posix(new_index)

        updated_links: list[tuple[str, int]] = []
        for md_file in self._iter_markdown_files(self.root):
            count = self._rewrite_wikilinks_in_file(md_file, old_stem_rel=stem_rel)
            if count > 0:
                updated_links.append((self._to_rel_posix(md_file), count))

        return PromoteResult(old_path=old_rel, new_path=new_rel, updated_links=updated_links)

    def _rewrite_wikilinks_in_file(self, md_file: Path, old_stem_rel: str) -> int:
        """Rewrite [[target]] links that point to old_stem_rel -> old_stem_rel/INDEX."""
        raw = md_file.read_text(encoding="utf-8")
        file_dir_rel = self._to_rel_posix(md_file.parent)
        old_basename = old_stem_rel.split("/")[-1]
        replacements = 0

        def replace_match(match: re.Match[str]) -> str:
            nonlocal replacements
            link_target, heading_suffix, alias_suffix = _split_wikilink(match.group(1))

            norm_target = link_target.strip().replace("\\", "/")
            if norm_target.endswith(".md"):
                norm_target = norm_target[:-3]
            norm_target_clean = norm_target.lstrip("/")
            if norm_target_clean.startswith("./"):
                norm_target_clean = norm_target_clean[2:]

            raw_dir_resolved = (
                f"{file_dir_rel}/{norm_target_clean}" if file_dir_rel else norm_target_clean
            )
            dir_resolved = posixpath.normpath(raw_dir_resolved)
            if dir_resolved.startswith("./"):
                dir_resolved = dir_resolved[2:]
            is_match = (
                norm_target_clean == old_stem_rel
                or dir_resolved == old_stem_rel
                or (
                    "/" not in norm_target_clean
                    and norm_target_clean == old_basename
                    and self._is_unique_stem(old_basename)
                )
            )
            if not is_match:
                return match.group(0)

            base_out = link_target.strip()
            if base_out.endswith(".md"):
                base_out = base_out[:-3]
            new_target = f"{base_out}/INDEX"
            replacements += 1
            return f"[[{new_target}{heading_suffix}{alias_suffix}]]"

        new_text = WIKILINK_RE.sub(replace_match, raw)
        if replacements > 0:
            _atomic_write_text(md_file, new_text)
        return replacements

    def _is_unique_stem(self, stem: str) -> bool:
        """Check if no other .md file shares the same basename (after promotion)."""
        matches = 0
        for md_file in self._iter_markdown_files(self.root):
            if md_file.stem == stem:
                matches += 1
        return matches == 0
