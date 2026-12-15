"""Core filesystem and Markdown hierarchy operations for mem_mcp."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import posixpath
import re
import shutil
import tempfile
import time
from typing import Iterable

from .frontmatter import (
    FrontmatterData,
    FrontmatterError,
    parse_frontmatter,
    read_frontmatter_head,
    validate_frontmatter,
)
from .prompts import PromptConfig, load_prompts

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
class SearchLine:
    path: str
    line: int
    text: str
    is_match: bool = True


@dataclass(frozen=True)
class SearchFileResult:
    path: str
    lines: list[SearchLine]
    total_hits: int
    shown_hits: int
    omitted_hits: int


@dataclass(frozen=True)
class SearchResult:
    files: list[SearchFileResult]
    shown_hits: int
    total_hits: int
    total_files: int


@dataclass(frozen=True)
class MoveResult:
    old_path: str
    new_path: str
    moved_files: list[tuple[str, str]]
    updated_links: list[tuple[str, int]]
    removed_empty_dir: str | None = None
    missing_indexes: list[str] | None = None


@dataclass(frozen=True)
class DeleteResult:
    deleted_path: str
    trash_path: str | None
    redirected_to: str | None
    updated_links: list[tuple[str, int]]
    removed_empty_dir: str | None = None


@dataclass(frozen=True)
class IndexEntry:
    link: str
    aliases: list[str]
    description: str
    is_dir: bool
    note: str = ""
    size_count: int = 0
    mtime: float | None = None


@dataclass(frozen=True)
class BacklinkHit:
    path: str
    line: int
    text: str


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


def _count_file_lines(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8")
        return len(text.splitlines())
    except UnicodeDecodeError:
        try:
            return len(path.read_bytes().splitlines())
        except OSError:
            return 0
    except OSError:
        return 0


def _safe_mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _truncate_snippet(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    return text[: max_chars - 3].rstrip() + "..."


def _make_search_snippet(
    line: str,
    patterns: list[re.Pattern[str]],
    max_chars: int,
) -> str:
    if max_chars <= 0 or len(line) <= max_chars:
        return line
    if max_chars <= 6:
        return line[:max_chars]
    match_start: int | None = None
    match_end: int | None = None
    for pat in patterns:
        m = pat.search(line)
        if m is not None and (match_start is None or m.start() < match_start):
            match_start = m.start()
            match_end = m.end()
    if match_start is None or match_end is None:
        return _truncate_snippet(line, max_chars)
    if match_end <= max_chars - 3:
        return line[: max_chars - 3] + "..."
    if len(line) - match_start <= max_chars - 3:
        return "..." + line[len(line) - (max_chars - 3) :]
    inner = max(1, max_chars - 6)
    win_start = max(0, match_start - inner // 3)
    win_end = win_start + inner
    if win_end > len(line):
        win_end = len(line)
        win_start = max(0, win_end - inner)
    return "..." + line[win_start:win_end] + "..."


def _frontmatter_end_line(lines: list[str]) -> int:
    """Return 1-based closing line number of YAML frontmatter, or 0 if absent."""
    if not lines or lines[0].lstrip("\ufeff").strip() != "---":
        return 0
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            return idx + 1
    return 0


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
        max_index_entries: int | None = None,
        max_backlinks: int | None = None,
        max_read_lines: int | None = None,
        backlink_snippet_max_chars: int | None = None,
        search_max_results: int | None = None,
        search_max_hits_per_file: int | None = None,
        search_snippet_max_chars: int | None = None,
        tree_max_depth: int | None = None,
        recent_default_days: int | None = None,
        recent_max_results: int | None = None,
        prompts: PromptConfig | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.strict_naming = strict_naming
        self.strict_frontmatter = strict_frontmatter
        self.prompts = prompts if prompts is not None else load_prompts()
        limits = self.prompts.limits
        self.max_index_entries = (
            limits["max_index_entries"] if max_index_entries is None else max_index_entries
        )
        self.max_backlinks = (
            limits["max_backlinks"] if max_backlinks is None else max_backlinks
        )
        self.max_read_lines = (
            limits["max_read_lines"] if max_read_lines is None else max_read_lines
        )
        self.backlink_snippet_max_chars = (
            limits["backlink_snippet_max_chars"]
            if backlink_snippet_max_chars is None
            else backlink_snippet_max_chars
        )
        self.search_max_results = (
            limits["search_max_results"] if search_max_results is None else search_max_results
        )
        self.search_max_hits_per_file = (
            limits["search_max_hits_per_file"]
            if search_max_hits_per_file is None
            else search_max_hits_per_file
        )
        self.search_snippet_max_chars = (
            limits["search_snippet_max_chars"]
            if search_snippet_max_chars is None
            else search_snippet_max_chars
        )
        self.tree_max_depth = (
            limits["tree_max_depth"] if tree_max_depth is None else tree_max_depth
        )
        self.recent_default_days = (
            limits["recent_default_days"] if recent_default_days is None else recent_default_days
        )
        self.recent_max_results = (
            limits["recent_max_results"] if recent_max_results is None else recent_max_results
        )
        if not self.root.exists():
            raise VaultError(f"Memory vault root does not exist: {self.root}")
        if not self.root.is_dir():
            raise VaultError(f"Memory vault root is not a directory: {self.root}")

    def _msg(self, key: str, /, **kwargs: object) -> str:
        return self.prompts.render_message(key, **kwargs)

    def _err(self, key: str, /, **kwargs: object) -> str:
        return self.prompts.render_error(key, **kwargs)

    def _validate_camel_path(self, rel_posix: str, is_file: bool = True) -> None:
        parts = [p for p in rel_posix.split("/") if p]
        if not parts:
            raise VaultError(self._err("path_empty"))
        dirs = parts[:-1] if is_file else parts
        for seg in dirs:
            if not CAMEL_SEGMENT_RE.match(seg):
                raise VaultError(self._err("invalid_dir_name", segment=seg))
        if is_file:
            filename = parts[-1]
            if not filename.endswith(".md"):
                raise VaultError(self._err("file_must_be_md", filename=filename))
            stem = filename[:-3]
            if stem != "INDEX" and not CAMEL_SEGMENT_RE.match(stem):
                raise VaultError(self._err("invalid_file_name", filename=filename))

    def _resolve_inside(self, rel: str) -> Path:
        norm = _normalize_rel_str(rel)
        if norm == "":
            return self.root
        parts = norm.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise VaultError(self._err("invalid_relative_path", path=rel))
        if _is_hidden_parts(parts):
            raise VaultError(self._err("hidden_path_denied", path=rel))
        candidate = (self.root / norm).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise VaultError(self._err("path_escapes_root", path=rel)) from exc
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
        raise VaultError(self._err("path_not_found", path=raw_path))

    def _count_dir_entries(self, directory: Path) -> int:
        count = 0
        try:
            for child in directory.iterdir():
                if child.name.startswith("."):
                    continue
                if child.is_dir():
                    count += 1
                elif child.is_file() and child.suffix.lower() == ".md" and child.name != "INDEX.md":
                    count += 1
        except OSError:
            return 0
        return count

    def _latest_dir_mtime(self, directory: Path) -> float | None:
        latest: float | None = None
        for md_file in self._iter_markdown_files(directory):
            mt = _safe_mtime(md_file)
            if mt is not None and (latest is None or mt > latest):
                latest = mt
        if latest is not None:
            return latest
        return _safe_mtime(directory)

    def _format_mtime(
        self,
        mtime: float | None,
        *,
        relative: bool = True,
        include_date: bool = False,
        now: float | None = None,
    ) -> str:
        if mtime is None:
            return "-"
        date_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
        if not relative:
            return date_str
        now_ts = time.time() if now is None else now
        delta = now_ts - mtime
        if delta < 60:
            rel_str = self._msg("time_just_now")
        elif delta < 3600:
            rel_str = self._msg("time_minutes_ago", n=int(delta // 60))
        elif delta < 86400:
            rel_str = self._msg("time_hours_ago", n=int(delta // 3600))
        elif delta < 30 * 86400:
            rel_str = self._msg("time_days_ago", n=int(delta // 86400))
        elif delta < 365 * 86400:
            rel_str = self._msg("time_months_ago", n=min(11, max(1, int(delta // (30 * 86400)))))
        else:
            rel_str = self._msg("time_years_ago", n=max(1, int(delta // (365 * 86400))))
        if include_date:
            return f"{date_str}，{rel_str}"
        return rel_str

    def _collect_index_entries(self, directory: Path) -> list[IndexEntry]:
        entries: list[IndexEntry] = []
        for child in directory.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_dir():
                idx_file = child / "INDEX.md"
                dir_count = self._count_dir_entries(child)
                dir_mtime = self._latest_dir_mtime(child)
                if idx_file.is_file():
                    meta = read_frontmatter_head(idx_file, errors=self.prompts.errors)
                    note = (
                        self._msg("frontmatter_warning", warning=meta.warning)
                        if meta.warning
                        else ""
                    )
                    entries.append(
                        IndexEntry(
                            link=f"{child.name}/",
                            aliases=meta.aliases,
                            description=meta.description,
                            is_dir=True,
                            note=note,
                            size_count=dir_count,
                            mtime=dir_mtime,
                        )
                    )
                else:
                    entries.append(
                        IndexEntry(
                            link=f"{child.name}/",
                            aliases=[],
                            description="",
                            is_dir=True,
                            note=self._msg("index_missing_note"),
                            size_count=dir_count,
                            mtime=dir_mtime,
                        )
                    )
            elif child.is_file() and child.suffix.lower() == ".md" and child.name != "INDEX.md":
                meta = read_frontmatter_head(child, errors=self.prompts.errors)
                note = (
                    self._msg("frontmatter_warning", warning=meta.warning)
                    if meta.warning
                    else ""
                )
                entries.append(
                    IndexEntry(
                        link=child.name,
                        aliases=meta.aliases,
                        description=meta.description,
                        is_dir=False,
                        note=note,
                        size_count=_count_file_lines(child),
                        mtime=_safe_mtime(child),
                    )
                )
        entries.sort(
            key=lambda e: (not e.is_dir, e.mtime is None, -(e.mtime or 0.0), e.link.lower())
        )
        return entries

    def _render_index_table(
        self,
        entries: list[IndexEntry],
        max_entries: int,
        *,
        relative_time: bool = True,
    ) -> str:
        heading = self._msg("index_heading")
        if not entries:
            return f"{heading}\n\n{self._msg('index_empty')}"
        total = len(entries)
        shown = entries[:max_entries]
        lines = [
            heading,
            "",
            self._msg("index_table_header"),
            self._msg("index_table_separator"),
        ]
        now = time.time()
        for entry in shown:
            aliases_cell = _escape_md_cell(", ".join(entry.aliases))
            desc_parts = [p for p in (entry.description, entry.note) if p]
            desc_cell = _escape_md_cell(" ".join(desc_parts))
            size_cell = (
                self._msg("index_size_dir", count=entry.size_count)
                if entry.is_dir
                else self._msg("index_size_file", count=entry.size_count)
            )
            updated_cell = self._format_mtime(entry.mtime, relative=relative_time, now=now)
            lines.append(
                f"| {entry.link} | {aliases_cell} | {desc_cell} | {size_cell} | {updated_cell} |"
            )
        if total > max_entries:
            lines.append("")
            lines.append(self._msg("index_truncated", shown=max_entries, total=total))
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
            raise VaultError(self._err("max_results_invalid"))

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
                        snippet = _truncate_snippet(line.strip(), self.backlink_snippet_max_chars)
                        hits.append(BacklinkHit(path=src_rel, line=lineno, text=snippet))
        return hits, total

    def _render_backlinks(self, hits: list[BacklinkHit], total: int) -> str:
        if not hits:
            return ""
        lines = ["---", self._msg("backlinks_banner")]
        for hit in hits:
            lines.append(
                self._msg("backlinks_item", path=hit.path, line=hit.line, text=hit.text)
            )
        if total > len(hits):
            lines.append(self._msg("backlinks_truncated", shown=len(hits), total=total))
        return "\n".join(lines)

    def read(
        self,
        path: str = "",
        offset: int = 1,
        limit: int | None = None,
        max_entries: int | None = None,
        include_backlinks: bool = True,
        relative_time: bool = True,
    ) -> str:
        """Read a Markdown note, or a directory's INDEX.md overview + live frontmatter index."""
        entry_limit = self.max_index_entries if max_entries is None else max_entries
        if entry_limit < 1:
            raise VaultError(self._err("max_entries_invalid"))
        if offset < 1:
            raise VaultError(self._err("offset_invalid"))
        line_limit = self.max_read_lines if limit is None else limit
        if line_limit < 1:
            raise VaultError(self._err("limit_invalid"))

        target, is_dir = self._resolve_readable_target(path)
        if is_dir:
            rel_dir = self._to_rel_posix(target) or "/"
            index_file = target / "INDEX.md"
            sections: list[str] = [self._msg("dir_header", path=rel_dir)]

            if index_file.is_file():
                raw_index = index_file.read_text(encoding="utf-8")
                meta, body = parse_frontmatter(
                    raw_index, strict=False, errors=self.prompts.errors
                )
                header_lines: list[str] = []
                if meta.aliases:
                    header_lines.append(
                        self._msg("dir_aliases", aliases=", ".join(meta.aliases))
                    )
                if meta.description:
                    header_lines.append(
                        self._msg("dir_description", description=meta.description)
                    )
                if meta.warning:
                    header_lines.append(
                        self._msg("frontmatter_warning", warning=meta.warning)
                    )
                if header_lines:
                    sections.append("\n".join(header_lines))
                if body.strip():
                    sections.append(body.rstrip())
            else:
                sections.append(self._msg("dir_missing_index"))

            entries = self._collect_index_entries(target)
            sections.append(
                self._render_index_table(
                    entries, max_entries=entry_limit, relative_time=relative_time
                )
            )
            if include_backlinks and index_file.is_file():
                hits, total = self.find_backlinks(path)
                backlinks_block = self._render_backlinks(hits, total)
                if backlinks_block:
                    sections.append(backlinks_block)
            return "\n\n".join(sections)

        rel_file = self._to_rel_posix(target)
        content = target.read_text(encoding="utf-8")
        all_lines = content.splitlines()
        total_lines = len(all_lines)
        updated_label = self._format_mtime(
            _safe_mtime(target),
            relative=relative_time,
            include_date=True,
        )
        header = self._msg(
            "file_header",
            path=rel_file,
            total_lines=total_lines,
            updated=updated_label,
        )
        if total_lines == 0:
            if offset > 1:
                raise VaultError(
                    self._err("offset_out_of_range", path=rel_file, offset=offset, total_lines=0)
                )
            sections = [header, self._msg("file_empty")]
        else:
            if offset > total_lines:
                raise VaultError(
                    self._err(
                        "offset_out_of_range",
                        path=rel_file,
                        offset=offset,
                        total_lines=total_lines,
                    )
                )
            start_idx = offset - 1
            end_idx = min(start_idx + line_limit, total_lines)
            sliced_body = "\n".join(all_lines[start_idx:end_idx])
            sections = [header, sliced_body]
            if end_idx < total_lines:
                sections.append(
                    self._msg(
                        "file_range_more",
                        start=offset,
                        end=end_idx,
                        total=total_lines,
                        next_offset=end_idx + 1,
                    )
                )
            elif offset > 1:
                sections.append(
                    self._msg(
                        "file_range_end",
                        start=offset,
                        end=end_idx,
                        total=total_lines,
                    )
                )
        if include_backlinks:
            hits, total = self.find_backlinks(rel_file)
            backlinks_block = self._render_backlinks(hits, total)
            if backlinks_block:
                sections.append(backlinks_block)
        return "\n\n".join(sections)

    def list_tree(self, path: str = "", max_depth: int | None = None) -> str:
        """Render a compact tree of Markdown files and directories."""
        depth_limit = self.tree_max_depth if max_depth is None else max_depth
        if depth_limit < 1:
            raise VaultError(self._err("max_depth_invalid"))
        target, is_dir = self._resolve_readable_target(path)
        if not is_dir:
            return self._to_rel_posix(target)

        rel_root = self._to_rel_posix(target) or "/"
        lines: list[str] = [rel_root]
        missing_marker = self._msg("tree_missing_index")

        def walk(curr: Path, depth: int, prefix: str) -> None:
            if depth > depth_limit:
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
                    has_idx = (entry / "INDEX.md").is_file()
                    suffix = "" if has_idx or not missing_marker else f" {missing_marker}"
                    lines.append(f"{prefix}{branch}{entry.name}/{suffix}")
                    if depth < depth_limit:
                        ext = "    " if is_last else "│   "
                        walk(entry, depth + 1, prefix + ext)
                else:
                    lines.append(f"{prefix}{branch}{entry.name}")

        walk(target, 1, "")
        return "\n".join(lines)

    def list_recent(
        self,
        path: str = "",
        days: int | None = None,
        limit: int | None = None,
        *,
        relative_time: bool = True,
    ) -> str:
        """List recently modified Markdown notes sorted newest-first."""
        window_days = self.recent_default_days if days is None else days
        if window_days < 0:
            raise VaultError(self._err("days_invalid"))
        result_limit = self.recent_max_results if limit is None else limit
        if result_limit < 1:
            raise VaultError(self._err("limit_invalid"))

        target, is_dir = self._resolve_readable_target(path)
        scope_label = self._to_rel_posix(target) or "/"
        files = list(self._iter_markdown_files(target)) if is_dir else [target]

        now = time.time()
        cutoff = now - window_days * 86400 if window_days > 0 else None

        candidates: list[tuple[float, str, Path]] = []
        for md_file in files:
            mtime = _safe_mtime(md_file)
            if mtime is None:
                continue
            if cutoff is not None and mtime < cutoff:
                continue
            candidates.append((mtime, self._to_rel_posix(md_file), md_file))

        candidates.sort(key=lambda item: (-item[0], item[1].lower()))

        header = (
            self._msg("recent_header_days", path=scope_label, days=window_days)
            if window_days > 0
            else self._msg("recent_header_all", path=scope_label)
        )
        if not candidates:
            empty_msg = (
                self._msg("recent_empty_days", days=window_days)
                if window_days > 0
                else self._msg("recent_empty_all")
            )
            return f"{header}\n\n{empty_msg}"

        total = len(candidates)
        shown = candidates[:result_limit]
        lines = [
            header,
            "",
            self._msg("index_table_header"),
            self._msg("index_table_separator"),
        ]
        for mtime, rel, md_file in shown:
            meta = read_frontmatter_head(md_file, errors=self.prompts.errors)
            note = (
                self._msg("frontmatter_warning", warning=meta.warning)
                if meta.warning
                else ""
            )
            aliases_cell = _escape_md_cell(", ".join(meta.aliases))
            desc_parts = [p for p in (meta.description, note) if p]
            desc_cell = _escape_md_cell(" ".join(desc_parts))
            size_cell = self._msg("index_size_file", count=_count_file_lines(md_file))
            updated_cell = self._format_mtime(mtime, relative=relative_time, now=now)
            lines.append(
                f"| {rel} | {aliases_cell} | {desc_cell} | {size_cell} | {updated_cell} |"
            )
        if total > result_limit:
            lines.append("")
            lines.append(self._msg("recent_truncated", shown=result_limit, total=total))
        return "\n".join(lines)

    def _iter_markdown_files(self, base: Path) -> Iterable[Path]:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fname in sorted(filenames):
                if fname.startswith(".") or not fname.lower().endswith(".md"):
                    continue
                yield Path(dirpath) / fname

    def _compile_search_patterns(self, query: str, regex: bool) -> list[re.Pattern[str]]:
        if regex:
            if not query:
                raise VaultError(self._err("search_query_empty"))
            try:
                return [re.compile(query, re.IGNORECASE)]
            except re.error as exc:
                raise VaultError(self._err("search_invalid_regex", error=exc)) from exc

        raw_terms = query.split()
        if not raw_terms:
            raise VaultError(self._err("search_query_empty"))
        seen: set[str] = set()
        patterns: list[re.Pattern[str]] = []
        for term in raw_terms:
            key = term.lower()
            if key in seen:
                continue
            seen.add(key)
            patterns.append(re.compile(re.escape(term), re.IGNORECASE))
        return patterns

    @staticmethod
    def _select_file_hit_lines(
        candidates: list[tuple[int, set[int]]],
        allowance: int,
    ) -> list[int]:
        if len(candidates) <= allowance:
            return [lineno for lineno, _ in candidates]
        covered: set[int] = set()
        chosen_indices: set[int] = set()
        while len(chosen_indices) < allowance:
            best_idx: int | None = None
            best_key: tuple[int, int, int] | None = None
            for idx, (lineno, terms) in enumerate(candidates):
                if idx in chosen_indices:
                    continue
                new_terms = len(terms - covered)
                key = (new_terms, len(terms), -lineno)
                if best_key is None or key > best_key:
                    best_key = key
                    best_idx = idx
            if best_idx is None:
                break
            chosen_indices.add(best_idx)
            covered.update(candidates[best_idx][1])
        return sorted(candidates[idx][0] for idx in chosen_indices)

    def search_detailed(
        self,
        query: str,
        path: str = "",
        regex: bool = False,
        max_results: int | None = None,
        context_lines: int = 0,
    ) -> SearchResult:
        """Ranked full-text search with multi-keyword AND, per-file cap, snippets, and context."""
        patterns = self._compile_search_patterns(query, regex=regex)
        result_limit = self.search_max_results if max_results is None else max_results
        if result_limit < 1:
            raise VaultError(self._err("max_results_invalid"))
        if context_lines < 0:
            raise VaultError(self._err("context_lines_invalid"))

        target, is_dir = self._resolve_readable_target(path)
        files = self._iter_markdown_files(target) if is_dir else [target]
        path_match_label = self._msg("search_path_match")
        term_count = len(patterns)

        matched_entries: list[
            tuple[int, float, str, list[str], list[tuple[int, set[int]]]]
        ] = []

        for md_file in files:
            rel = self._to_rel_posix(md_file)
            path_terms = {idx for idx, pat in enumerate(patterns) if pat.search(rel)}
            try:
                text = md_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            lines = text.splitlines()
            fm_end = _frontmatter_end_line(lines)

            candidates: list[tuple[int, set[int]]] = []
            if path_terms:
                candidates.append((0, path_terms))

            all_matched_terms: set[int] = set(path_terms)
            fm_matched_terms: set[int] = set()
            has_same_line_all = False
            content_hit_count = 0

            for lineno, line in enumerate(lines, start=1):
                line_terms = {idx for idx, pat in enumerate(patterns) if pat.search(line)}
                if not line_terms:
                    continue
                candidates.append((lineno, line_terms))
                all_matched_terms.update(line_terms)
                content_hit_count += 1
                if fm_end and lineno <= fm_end:
                    fm_matched_terms.update(line_terms)
                if term_count > 1 and len(line_terms) == term_count:
                    has_same_line_all = True

            if len(all_matched_terms) < term_count or not candidates:
                continue

            score = len(path_terms) * 100 + len(fm_matched_terms) * 60
            if has_same_line_all:
                score += 40
            score += min(content_hit_count, 10) * 2
            mtime = _safe_mtime(md_file) or 0.0
            matched_entries.append((score, mtime, rel, lines, candidates))

        matched_entries.sort(key=lambda item: (-item[0], -item[1], item[2]))

        per_file_cap = self.search_max_hits_per_file if is_dir else 0
        snippet_max = self.search_snippet_max_chars
        file_results: list[SearchFileResult] = []
        shown_hits = 0
        total_hits = 0
        total_files = len(matched_entries)

        for _, _, rel, lines, candidates in matched_entries:
            file_total = len(candidates)
            total_hits += file_total
            remaining = result_limit - shown_hits
            if remaining <= 0:
                continue

            allowance = min(remaining, per_file_cap) if per_file_cap > 0 else remaining
            selected_linenos = self._select_file_hit_lines(candidates, allowance)
            selected_set = set(selected_linenos)

            out_lines: list[SearchLine] = []
            if 0 in selected_set:
                out_lines.append(
                    SearchLine(path=rel, line=0, text=path_match_label, is_match=True)
                )

            content_match_lines = [ln for ln in selected_linenos if ln > 0]
            if content_match_lines:
                if context_lines > 0:
                    display_linenos: set[int] = set()
                    total_file_lines = len(lines)
                    for ln in content_match_lines:
                        lo = max(1, ln - context_lines)
                        hi = min(total_file_lines, ln + context_lines)
                        display_linenos.update(range(lo, hi + 1))
                    ordered_linenos = sorted(display_linenos)
                else:
                    ordered_linenos = content_match_lines

                for ln in ordered_linenos:
                    raw_line = lines[ln - 1]
                    is_match = ln in selected_set
                    snippet = (
                        _make_search_snippet(raw_line, patterns, snippet_max)
                        if is_match
                        else _truncate_snippet(raw_line, snippet_max)
                    )
                    out_lines.append(
                        SearchLine(path=rel, line=ln, text=snippet, is_match=is_match)
                    )

            shown_in_file = len(selected_linenos)
            shown_hits += shown_in_file
            file_results.append(
                SearchFileResult(
                    path=rel,
                    lines=out_lines,
                    total_hits=file_total,
                    shown_hits=shown_in_file,
                    omitted_hits=file_total - shown_in_file,
                )
            )

        return SearchResult(
            files=file_results,
            shown_hits=shown_hits,
            total_hits=total_hits,
            total_files=total_files,
        )

    def render_search_result(self, result: SearchResult, query: str) -> str:
        if result.shown_hits == 0:
            return self._msg("search_no_matches", query=query)
        out: list[str] = []
        for file_res in result.files:
            for item in file_res.lines:
                key = "search_hit" if item.is_match else "search_context"
                out.append(self._msg(key, path=item.path, line=item.line, text=item.text))
            if file_res.omitted_hits > 0:
                out.append(
                    self._msg("search_file_more", path=file_res.path, more=file_res.omitted_hits)
                )
        if result.total_hits > result.shown_hits:
            out.append("")
            out.append(
                self._msg(
                    "search_truncated",
                    shown=result.shown_hits,
                    total=result.total_hits,
                    files=result.total_files,
                )
            )
        return "\n".join(out)

    def search(
        self,
        query: str,
        path: str = "",
        regex: bool = False,
        max_results: int | None = None,
    ) -> list[SearchHit]:
        """Full-text search across Markdown files returning ranked SearchHit items."""
        result = self.search_detailed(
            query=query,
            path=path,
            regex=regex,
            max_results=max_results,
            context_lines=0,
        )
        hits: list[SearchHit] = []
        for file_res in result.files:
            for item in file_res.lines:
                if item.is_match:
                    hits.append(SearchHit(path=item.path, line=item.line, text=item.text))
        return hits

    def _validate_content_frontmatter(
        self,
        rel_posix: str,
        content: str,
        *,
        require: bool,
    ) -> FrontmatterData:
        try:
            return validate_frontmatter(
                content,
                require_frontmatter=require,
                errors=self.prompts.errors,
            )
        except FrontmatterError as exc:
            raise VaultError(
                self._err("invalid_frontmatter", path=rel_posix, error=exc)
            ) from exc

    def patch(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        """Surgically replace exact text inside an existing Markdown file."""
        if old_text == "":
            raise VaultError(self._err("patch_old_text_empty"))
        target, is_dir = self._resolve_readable_target(path)
        if is_dir:
            target = target / "INDEX.md"
            if not target.is_file():
                raise VaultError(self._err("patch_dir_missing_index", path=path))

        rel = self._to_rel_posix(target)
        raw = target.read_text(encoding="utf-8")
        eol = "\r\n" if "\r\n" in raw and "\n" in raw else "\n"
        norm_raw = raw.replace("\r\n", "\n")
        norm_old = old_text.replace("\r\n", "\n")
        norm_new = new_text.replace("\r\n", "\n")

        count = norm_raw.count(norm_old)
        if count == 0:
            base_err = self._err("patch_not_found", path=rel)
            banner = self._msg("backlinks_banner")
            if banner and banner in norm_old:
                hint = self._err("patch_backlinks_hint")
                if hint:
                    base_err = f"{base_err} {hint}"
            raise VaultError(base_err)
        if count > 1 and not replace_all:
            raise VaultError(self._err("patch_multiple_matches", count=count, path=rel))

        if replace_all:
            updated = norm_raw.replace(norm_old, norm_new)
            replaced = count
        else:
            updated = norm_raw.replace(norm_old, norm_new, 1)
            replaced = 1

        # Validate frontmatter syntax; prevent accidentally stripping existing frontmatter
        had_frontmatter = (
            norm_raw.lstrip("\ufeff").startswith("---\n")
            or norm_raw.lstrip("\ufeff") == "---"
        )
        has_frontmatter_prefix = updated.lstrip("\ufeff").startswith("---")
        if had_frontmatter and self.strict_frontmatter and rel != "INDEX.md":
            self._validate_content_frontmatter(rel, updated, require=True)
        elif has_frontmatter_prefix:
            self._validate_content_frontmatter(rel, updated, require=False)

        if eol == "\r\n":
            updated = updated.replace("\n", "\r\n")
        _atomic_write_text(target, updated)
        return self._msg("patch_done", path=rel, count=replaced)

    def write(self, path: str, content: str, overwrite: bool = False) -> str:
        """Create a new Markdown file, or explicitly overwrite an existing one."""
        norm = _normalize_rel_str(path)
        if not norm:
            raise VaultError(self._err("path_empty"))
        if not norm.endswith(".md"):
            norm = f"{norm}.md"

        target = self._resolve_inside(norm)
        existed = target.exists()
        if target.is_dir():
            raise VaultError(self._err("write_target_is_dir", path=norm))
        if existed and not overwrite:
            existing_text = target.read_text(encoding="utf-8")
            if existing_text.strip():
                raise VaultError(self._err("write_exists_non_empty", path=norm))
        if not existed and self.strict_naming:
            self._validate_camel_path(norm, is_file=True)

        norm_content = content.replace("\r\n", "\n")
        is_root_index = norm == "INDEX.md"
        require_fm = self.strict_frontmatter and not is_root_index
        if require_fm or norm_content.lstrip("\ufeff").startswith("---"):
            self._validate_content_frontmatter(norm, norm_content, require=require_fm)

        missing_indexes = self._collect_missing_parent_indexes(target)
        _atomic_write_text(target, norm_content)
        action_key = "write_overwrote" if existed else "write_created"
        msg = self._msg(action_key, path=self._to_rel_posix(target))
        if missing_indexes:
            reminder = self._msg("missing_indexes_reminder", paths=", ".join(missing_indexes))
            if reminder:
                msg = f"{msg} {reminder}"
        return msg

    @staticmethod
    def _format_rewritten_target(orig_link_target: str, citing_dir_rel: str, target_rel: str) -> str:
        """Format a rewritten wikilink target preserving the author's relative/vault style."""
        target_stem = target_rel[:-3] if target_rel.endswith(".md") else target_rel
        raw = orig_link_target.strip().replace("\\", "/")
        if raw.startswith(("./", "../")):
            rel = posixpath.relpath(target_stem, citing_dir_rel) if citing_dir_rel else target_stem
            if raw.startswith("./") and not rel.startswith(("./", "../")):
                rel = f"./{rel}"
            return rel
        if raw.startswith("/"):
            return f"/{target_stem}"
        if "/" not in raw:
            if posixpath.dirname(target_stem) == citing_dir_rel and not target_stem.endswith("/INDEX"):
                return posixpath.basename(target_stem)
            return target_stem
        return target_stem

    def _rewrite_vault_links(
        self,
        pre_lookup: tuple[set[str], dict[str, str], dict[str, str]],
        target_map: dict[str, str],
        moved_source_dirs: dict[str, str],
    ) -> list[tuple[str, int]]:
        """Rewrite [[wikilinks]] across the vault after moving or redirecting notes."""
        post_lookup = self._build_link_lookup()
        updated_links: list[tuple[str, int]] = []

        for md_file in self._iter_markdown_files(self.root):
            curr_rel = self._to_rel_posix(md_file)
            curr_dir_rel = self._to_rel_posix(md_file.parent)
            orig_dir_rel = moved_source_dirs.get(curr_rel, curr_dir_rel)
            try:
                raw = md_file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if "[[" not in raw:
                continue

            replacements = 0

            def replace_match(match: re.Match[str]) -> str:
                nonlocal replacements
                link_target, heading_suffix, alias_suffix = _split_wikilink(match.group(1))
                if not link_target.strip():
                    return match.group(0)

                old_resolved = self._resolve_wikilink_target(
                    source_dir_rel=orig_dir_rel,
                    raw_link_target=link_target,
                    all_files=pre_lookup[0],
                    unique_stems=pre_lookup[1],
                    unique_dirs=pre_lookup[2],
                )
                if old_resolved is None:
                    return match.group(0)

                desired_target: str | None = None
                if old_resolved in target_map:
                    desired_target = target_map[old_resolved]
                elif curr_rel in moved_source_dirs:
                    post_resolved = self._resolve_wikilink_target(
                        source_dir_rel=curr_dir_rel,
                        raw_link_target=link_target,
                        all_files=post_lookup[0],
                        unique_stems=post_lookup[1],
                        unique_dirs=post_lookup[2],
                    )
                    if post_resolved != old_resolved:
                        desired_target = old_resolved

                if desired_target is None:
                    return match.group(0)

                new_target = self._format_rewritten_target(link_target, curr_dir_rel, desired_target)
                new_full = f"[[{new_target}{heading_suffix}{alias_suffix}]]"
                if new_full == match.group(0):
                    return match.group(0)
                replacements += 1
                return new_full

            new_text = WIKILINK_RE.sub(replace_match, raw)
            if replacements > 0:
                try:
                    st = md_file.stat()
                    orig_times = (st.st_atime_ns, st.st_mtime_ns)
                except OSError:
                    orig_times = None
                _atomic_write_text(md_file, new_text)
                if orig_times is not None:
                    try:
                        os.utime(md_file, ns=orig_times)
                    except OSError:
                        pass
                updated_links.append((curr_rel, replacements))

        return updated_links

    def _collect_missing_parent_indexes(self, target_file: Path) -> list[str]:
        missing: list[str] = []
        curr = target_file.parent
        while curr != self.root and self.root in curr.parents:
            if not (curr / "INDEX.md").is_file() and target_file != (curr / "INDEX.md"):
                missing.append(self._to_rel_posix(curr / "INDEX.md"))
            curr = curr.parent
        missing.reverse()
        return missing

    def _cleanup_empty_dir(self, directory: Path) -> str | None:
        if directory == self.root or not directory.is_dir():
            return None
        try:
            if any(directory.iterdir()):
                return None
            rel = self._to_rel_posix(directory)
            directory.rmdir()
            return rel
        except OSError:
            return None

    def move(self, src: str, dst: str) -> MoveResult:
        """Move or rename a Markdown note or directory and automatically rewrite [[wikilinks]]."""
        src_path, is_dir = self._resolve_readable_target(src)
        if src_path == self.root:
            raise VaultError(self._err("move_root_forbidden"))
        src_rel = self._to_rel_posix(src_path)
        if not is_dir and src_rel == "INDEX.md":
            raise VaultError(self._err("move_root_index_forbidden"))

        dst_norm = _normalize_rel_str(dst)
        if not dst_norm:
            raise VaultError(self._err("move_dst_empty"))

        if is_dir:
            dst_path = self._resolve_inside(dst_norm)
            if dst_path == src_path:
                raise VaultError(self._err("move_same_path", path=src_rel))
            if src_path in dst_path.parents:
                raise VaultError(self._err("move_dir_into_self", src=src_rel, dst=dst_norm))
            if dst_path.exists():
                raise VaultError(self._err("move_dst_exists", dst=dst_norm))
            if self.strict_naming:
                self._validate_camel_path(dst_norm, is_file=False)

            pre_lookup = self._build_link_lookup()
            dst_rel = dst_norm
            target_map: dict[str, str] = {}
            moved_source_dirs: dict[str, str] = {}
            moved_files: list[tuple[str, str]] = []
            for md_file in self._iter_markdown_files(src_path):
                old_file_rel = self._to_rel_posix(md_file)
                suffix = old_file_rel[len(src_rel):]
                new_file_rel = f"{dst_rel}{suffix}"
                target_map[old_file_rel] = new_file_rel
                old_dir_rel = self._to_rel_posix(md_file.parent)
                new_dir_rel = posixpath.dirname(new_file_rel)
                if old_dir_rel != new_dir_rel:
                    moved_source_dirs[new_file_rel] = old_dir_rel
                moved_files.append((old_file_rel, new_file_rel))

            old_parent = src_path.parent
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_path), str(dst_path))
            removed_empty = self._cleanup_empty_dir(old_parent)
            updated_links = self._rewrite_vault_links(pre_lookup, target_map, moved_source_dirs)
            return MoveResult(
                old_path=src_rel,
                new_path=dst_rel,
                moved_files=moved_files,
                updated_links=updated_links,
                removed_empty_dir=removed_empty,
            )

        if src_path.suffix.lower() != ".md":
            raise VaultError(self._err("move_unsupported_type"))

        dst_candidate = self._resolve_inside(dst_norm)
        if dst_candidate.is_dir():
            raise VaultError(
                self._err("move_dst_is_dir", dst=dst_norm, filename=src_path.name)
            )
        if not dst_norm.endswith(".md"):
            dst_norm = f"{dst_norm}.md"
            dst_candidate = self._resolve_inside(dst_norm)
        if dst_candidate == src_path:
            raise VaultError(self._err("move_same_path", path=src_rel))
        if dst_candidate.exists():
            raise VaultError(self._err("move_dst_exists", dst=dst_norm))
        if self.strict_naming:
            self._validate_camel_path(dst_norm, is_file=True)

        # Prevent demoting 'foo/INDEX.md' -> 'foo.md' if 'foo/' still has other entries
        if src_path.name == "INDEX.md" and src_path.parent != self.root:
            if dst_candidate.parent == src_path.parent.parent and dst_candidate.stem == src_path.parent.name:
                siblings = [p.name for p in src_path.parent.iterdir() if p != src_path]
                if siblings:
                    raise VaultError(
                        self._err(
                            "move_demote_non_empty",
                            src=src_rel,
                            dst=dst_norm,
                            dir_path=self._to_rel_posix(src_path.parent),
                            entries=", ".join(sorted(siblings)[:10]),
                        )
                    )

        pre_lookup = self._build_link_lookup()
        old_dir_rel = self._to_rel_posix(src_path.parent)
        old_parent = src_path.parent
        dst_candidate.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_path), str(dst_candidate))
        new_rel = self._to_rel_posix(dst_candidate)
        new_dir_rel = self._to_rel_posix(dst_candidate.parent)

        removed_empty = self._cleanup_empty_dir(old_parent)
        moved_source_dirs = {new_rel: old_dir_rel} if old_dir_rel != new_dir_rel else {}
        updated_links = self._rewrite_vault_links(
            pre_lookup,
            target_map={src_rel: new_rel},
            moved_source_dirs=moved_source_dirs,
        )
        missing_indexes = self._collect_missing_parent_indexes(dst_candidate)
        return MoveResult(
            old_path=src_rel,
            new_path=new_rel,
            moved_files=[(src_rel, new_rel)],
            updated_links=updated_links,
            removed_empty_dir=removed_empty,
            missing_indexes=missing_indexes or None,
        )

    def _allocate_trash_path(self, src_rel: str) -> Path:
        trash_dir = self.root / ".trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        flat_name = src_rel.replace("/", "__")
        candidate = trash_dir / f"{stamp}__{flat_name}"
        suffix_num = 1
        while candidate.exists():
            candidate = trash_dir / f"{stamp}_{suffix_num}__{flat_name}"
            suffix_num += 1
        return candidate

    def delete(
        self,
        path: str,
        redirect_to: str | None = None,
        force: bool = False,
    ) -> DeleteResult:
        """Soft-delete a Markdown note into .trash/ (or remove an empty directory)."""
        target, is_dir = self._resolve_readable_target(path)
        if target == self.root:
            raise VaultError(self._err("delete_root_forbidden"))

        rel = self._to_rel_posix(target)
        if is_dir:
            entries = sorted(p.name for p in target.iterdir())
            if entries:
                preview = ", ".join(entries[:10])
                if len(entries) > 10:
                    suffix = self._err("delete_dir_more_suffix", more=len(entries) - 10)
                    if suffix:
                        preview = f"{preview} {suffix}"
                raise VaultError(
                    self._err("delete_dir_non_empty", path=rel, entries=preview)
                )
            if redirect_to:
                raise VaultError(self._err("delete_redirect_only_for_file"))
            target.rmdir()
            return DeleteResult(
                deleted_path=f"{rel}/",
                trash_path=None,
                redirected_to=None,
                updated_links=[],
            )

        if rel == "INDEX.md":
            raise VaultError(self._err("delete_root_index_forbidden"))
        if target.suffix.lower() != ".md":
            raise VaultError(self._err("delete_unsupported_type"))

        redirect_rel: str | None = None
        if redirect_to is not None and redirect_to.strip() != "":
            r_target, r_is_dir = self._resolve_readable_target(redirect_to)
            if r_is_dir:
                r_index = r_target / "INDEX.md"
                if not r_index.is_file():
                    raise VaultError(
                        self._err("delete_redirect_dir_missing_index", path=redirect_to)
                    )
                redirect_rel = self._to_rel_posix(r_index)
            else:
                redirect_rel = self._to_rel_posix(r_target)
            if redirect_rel == rel:
                raise VaultError(self._err("delete_redirect_same_file"))

        hits, total = self.find_backlinks(rel, max_results=10)
        if total > 0 and redirect_rel is None and not force:
            lines = [self._err("delete_blocked_by_backlinks_header", path=rel, total=total)]
            for hit in hits:
                lines.append(
                    self._msg("backlinks_item", path=hit.path, line=hit.line, text=hit.text)
                )
            if total > len(hits):
                lines.append(
                    self._err("delete_blocked_by_backlinks_more", more=total - len(hits))
                )
            lines.append(self._err("delete_blocked_by_backlinks_hint"))
            raise VaultError("\n".join(lines))

        pre_lookup = self._build_link_lookup() if redirect_rel is not None else None
        old_parent = target.parent
        trash_path = self._allocate_trash_path(rel)
        shutil.move(str(target), str(trash_path))
        trash_rel = self._to_rel_posix(trash_path)
        removed_empty = self._cleanup_empty_dir(old_parent)

        updated_links: list[tuple[str, int]] = []
        if redirect_rel is not None and pre_lookup is not None:
            updated_links = self._rewrite_vault_links(
                pre_lookup,
                target_map={rel: redirect_rel},
                moved_source_dirs={},
            )

        return DeleteResult(
            deleted_path=rel,
            trash_path=trash_rel,
            redirected_to=redirect_rel,
            updated_links=updated_links,
            removed_empty_dir=removed_empty,
        )
