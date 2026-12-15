"""Unit tests for core.frontmatter and core.vault."""

from __future__ import annotations

from pathlib import Path
import os
import tempfile
import time
import unittest

from core.frontmatter import FrontmatterError, parse_frontmatter, validate_frontmatter
from core.prompts import load_prompts
from core.vault import MemoryVault, VaultError


class FrontmatterTest(unittest.TestCase):
    def test_parse_block_and_flow_lists(self) -> None:
        text = (
            "---\n"
            "aliases:\n"
            "  - 糖氏三摆手\n"
            "  - \"123456\"\n"
            "description: \"QQ群: 聊天吹水群\"\n"
            "---\n"
            "\n正文内容\n"
        )
        data, body = parse_frontmatter(text, strict=True)
        self.assertTrue(data.has_frontmatter)
        self.assertEqual(data.aliases, ["糖氏三摆手", "123456"])
        self.assertEqual(data.description, "QQ群: 聊天吹水群")
        self.assertEqual(body, "正文内容\n")

        flow_text = "---\naliases: [alpha, \"beta, two\", 'gamma']\ndescription: brief\n---\nhi"
        data2, body2 = parse_frontmatter(flow_text, strict=True)
        self.assertEqual(data2.aliases, ["alpha", "beta, two", "gamma"])
        self.assertEqual(data2.description, "brief")
        self.assertEqual(body2, "hi")

    def test_strict_validation_errors(self) -> None:
        with self.assertRaises(FrontmatterError):
            validate_frontmatter("no frontmatter here", require_frontmatter=True)

        with self.assertRaises(FrontmatterError):
            validate_frontmatter("---\ndescription: unclosed", require_frontmatter=True)

        with self.assertRaises(FrontmatterError):
            validate_frontmatter(
                "---\ndescription: QQ群: 未加引号的冒号\n---\n",
                require_frontmatter=True,
            )

    def test_lenient_parse_reports_warning_instead_of_crashing(self) -> None:
        data, _ = parse_frontmatter("---\naliases:\n  - ok\n", strict=False)
        self.assertIsNotNone(data.warning)


class MemoryVaultTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "INDEX.md").write_text(
            "# 记忆库规则\n\n根目录仅放规则，不手写子项表。\n",
            encoding="utf-8",
        )
        (self.root / "group.md").write_text(
            "---\n"
            "aliases:\n"
            "  - 糖氏三摆手\n"
            "  - \"123456\"\n"
            "description: QQ群聊汇总\n"
            "---\n\n"
            "## 糖氏三摆手\nQQ群: 123456\n",
            encoding="utf-8",
        )
        (self.root / "user").mkdir()
        (self.root / "user" / "INDEX.md").write_text(
            "---\n"
            "aliases: [用户, 群友]\n"
            "description: 我记得的用户\n"
            "---\n\n"
            "每位群友单独建一篇笔记。\n",
            encoding="utf-8",
        )
        (self.root / "user" / "kernschmelze.md").write_text(
            "---\n"
            "aliases:\n"
            "  - kernschmelze\n"
            "  - \"10001\"\n"
            "description: 测试用户\n"
            "---\n\n"
            "群聊见 [[../group]] 与 [[group#糖氏三摆手|三摆手]]\n",
            encoding="utf-8",
        )
        self.vault = MemoryVault(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_read_directory_generates_live_frontmatter_index(self) -> None:
        root_out = self.vault.read("")
        self.assertIn("# 目录：/", root_out)
        self.assertIn("根目录仅放规则", root_out)
        self.assertIn("| 路径 | 别名 | 描述 | 大小 | 更新 |", root_out)
        self.assertIn("| user/ | 用户, 群友 | 我记得的用户 | 1项 | 刚刚 |", root_out)
        self.assertIn("| group.md | 糖氏三摆手, 123456 | QQ群聊汇总 | 9行 | 刚刚 |", root_out)
        self.assertNotIn("user/INDEX", root_out)
        # No redundant raw Entries list
        self.assertNotIn("## Entries", root_out)

        user_out = self.vault.read("user")
        self.assertIn("# 目录：user", user_out)
        self.assertIn("别名：用户, 群友", user_out)
        self.assertIn("每位群友单独建一篇笔记。", user_out)
        self.assertIn("| kernschmelze.md | kernschmelze, 10001 | 测试用户 | 8行 | 刚刚 |", user_out)
        # Trailing slash works identically when reading a directory
        self.assertEqual(self.vault.read("user/"), user_out)

        # Explicit INDEX.md read returns raw frontmatter for patching
        raw_user_idx = self.vault.read("user/INDEX.md")
        self.assertIn("# 文件：user/INDEX.md（共 6 行，更新于", raw_user_idx)
        self.assertIn("---", raw_user_idx)

        # Truncation when max_entries is smaller than child count
        capped = self.vault.read("", max_entries=1)
        self.assertIn("仅展示前 1 条，共 2 条", capped)

    def test_read_line_pagination_and_limits(self) -> None:
        body_lines = [f"line {i}" for i in range(1, 251)]
        note_text = "---\naliases: [长文]\ndescription: 超过默认行上限\n---\n" + "\n".join(body_lines) + "\n"
        self.vault.write("longNote.md", note_text)
        # 4 frontmatter lines + 250 body lines = 254 total lines

        # Default read caps at 200 lines without line-number prefixes
        first_page = self.vault.read("longNote.md")
        self.assertIn("# 文件：longNote.md（共 254 行，更新于", first_page)
        self.assertIn("line 196", first_page)
        self.assertNotIn("line 197", first_page)
        self.assertNotIn("5: line 1", first_page)
        self.assertIn("当前显示第 1–200 行，共 254 行；传入 offset=201 继续阅读", first_page)

        # Continue from offset=201 to EOF
        second_page = self.vault.read("longNote.md", offset=201)
        self.assertIn("line 197", second_page)
        self.assertIn("line 250", second_page)
        self.assertNotIn("line 196", second_page)
        self.assertIn("当前显示第 201–254 行，共 254 行，已到文件末尾", second_page)

        # Custom window via offset + limit
        window = self.vault.read("longNote.md", offset=10, limit=5)
        self.assertIn("line 6", window)
        self.assertIn("line 10", window)
        self.assertNotIn("line 5", window)
        self.assertNotIn("line 11", window)
        self.assertIn("当前显示第 10–14 行，共 254 行；传入 offset=15 继续阅读", window)

        # Full short file omits pagination footer
        short_read = self.vault.read("group.md", include_backlinks=False)
        self.assertIn("# 文件：group.md（共 9 行，更新于", short_read)
        self.assertNotIn("当前显示第", short_read)

        # Custom vault max_read_lines
        small_vault = MemoryVault(self.root, max_read_lines=10)
        small_read = small_vault.read("longNote.md")
        self.assertIn("当前显示第 1–10 行，共 254 行；传入 offset=11 继续阅读", small_read)

        # Validation errors
        with self.assertRaises(VaultError):
            self.vault.read("longNote.md", offset=0)
        with self.assertRaises(VaultError):
            self.vault.read("longNote.md", limit=0)
        with self.assertRaises(VaultError):
            self.vault.read("longNote.md", offset=255)

        # Empty file handles offset=1 and rejects offset>1
        (self.root / "emptyNote.md").write_text("", encoding="utf-8")
        empty_out = self.vault.read("emptyNote.md")
        self.assertIn("（空文件）", empty_out)
        with self.assertRaises(VaultError):
            self.vault.read("emptyNote.md", offset=2)

    def test_index_relative_time_dir_latest_mtime_and_move_preserves_mtime(self) -> None:
        now = time.time()
        # Format buckets
        self.assertEqual(self.vault._format_mtime(now - 20, now=now), "刚刚")
        self.assertEqual(self.vault._format_mtime(now + 10, now=now), "刚刚")
        self.assertEqual(self.vault._format_mtime(now - 5 * 60, now=now), "5分钟前")
        self.assertEqual(self.vault._format_mtime(now - 3 * 3600, now=now), "3小时前")
        self.assertEqual(self.vault._format_mtime(now - 4 * 86400, now=now), "4天前")
        self.assertEqual(self.vault._format_mtime(now - 45 * 86400, now=now), "1月前")
        self.assertEqual(self.vault._format_mtime(now - 364 * 86400, now=now), "11月前")
        self.assertEqual(self.vault._format_mtime(now - 400 * 86400, now=now), "1年前")

        # Set older mtimes on group.md (3 days ago), user/INDEX.md (45 days ago), user/kernschmelze.md (2 hours ago)
        three_days_ago = now - 3 * 86400
        forty_five_days_ago = now - 45 * 86400
        two_hours_ago = now - 2 * 3600
        os.utime(self.root / "group.md", (three_days_ago, three_days_ago))
        os.utime(self.root / "user" / "INDEX.md", (forty_five_days_ago, forty_five_days_ago))
        os.utime(self.root / "user" / "kernschmelze.md", (two_hours_ago, two_hours_ago))

        # Directory mtime reflects newest descendant (kernschmelze.md -> 2小时前)
        root_rel = self.vault.read("")
        self.assertIn("| user/ | 用户, 群友 | 我记得的用户 | 1项 | 2小时前 |", root_rel)
        self.assertIn("| group.md | 糖氏三摆手, 123456 | QQ群聊汇总 | 9行 | 3天前 |", root_rel)

        # Static snapshot (relative_time=False) renders YYYY-MM-DD instead of relative time
        root_abs = self.vault.read("", relative_time=False)
        self.assertNotIn("小时前", root_abs)
        self.assertNotIn("天前", root_abs)
        self.assertRegex(root_abs, r"\| group\.md \| .* \| 9行 \| \d{4}-\d{2}-\d{2} \|")

        # Moving group.md rewrites wikilinks in user/kernschmelze.md WITHOUT bumping kernschmelze.md's mtime
        before_mtime = (self.root / "user" / "kernschmelze.md").stat().st_mtime
        self.vault.move("group.md", "group/INDEX.md")
        after_mtime = (self.root / "user" / "kernschmelze.md").stat().st_mtime
        self.assertAlmostEqual(before_mtime, after_mtime, places=2)

    def test_index_sorts_dirs_first_then_mtime_descending(self) -> None:
        now = time.time()
        # Two subdirectories: zDir is newer than aDir
        self.vault.write("aDir/INDEX.md", "---\ndescription: 旧目录\n---\n")
        self.vault.write("zDir/INDEX.md", "---\ndescription: 新目录\n---\n")
        # Two files: zNew.md is newer than aOld.md (and even newer than all dirs)
        self.vault.write("aOld.md", "---\ndescription: 旧文件\n---\n")
        self.vault.write("zNew.md", "---\ndescription: 新文件\n---\n")

        os.utime(self.root / "aDir" / "INDEX.md", (now - 10 * 86400, now - 10 * 86400))
        os.utime(self.root / "user" / "INDEX.md", (now - 5 * 86400, now - 5 * 86400))
        os.utime(self.root / "user" / "kernschmelze.md", (now - 5 * 86400, now - 5 * 86400))
        os.utime(self.root / "zDir" / "INDEX.md", (now - 2 * 86400, now - 2 * 86400))

        os.utime(self.root / "aOld.md", (now - 20 * 86400, now - 20 * 86400))
        os.utime(self.root / "group.md", (now - 3 * 86400, now - 3 * 86400))
        os.utime(self.root / "zNew.md", (now - 60, now - 60))

        root_out = self.vault.read("")
        pos_zdir = root_out.index("| zDir/ |")
        pos_user = root_out.index("| user/ |")
        pos_adir = root_out.index("| aDir/ |")
        pos_znew = root_out.index("| zNew.md |")
        pos_group = root_out.index("| group.md |")
        pos_aold = root_out.index("| aOld.md |")

        # Dirs pinned before files (even though zNew.md is newer than zDir/), each group sorted by mtime desc
        self.assertLess(pos_zdir, pos_user)
        self.assertLess(pos_user, pos_adir)
        self.assertLess(pos_adir, pos_znew)
        self.assertLess(pos_znew, pos_group)
        self.assertLess(pos_group, pos_aold)

    def test_path_escape_and_hidden_blocked(self) -> None:
        with self.assertRaises(VaultError):
            self.vault.read("../secret.md")
        with self.assertRaises(VaultError):
            self.vault.read(".obsidian/app.json")
        with self.assertRaises(VaultError):
            self.vault.write("../escape.md", "---\ndescription: x\n---\n")

    def test_search_matches_frontmatter_and_body(self) -> None:
        hits = self.vault.search("10001")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].path, "user/kernschmelze.md")

        hits_desc = self.vault.search("QQ群聊汇总")
        self.assertEqual(len(hits_desc), 1)
        self.assertEqual(hits_desc[0].path, "group.md")

        regex_hits = self.vault.search(r"1234\d\d", regex=True)
        self.assertTrue(any(h.path == "group.md" for h in regex_hits))

    def test_search_multi_term_ranking_per_file_cap_snippet_and_context(self) -> None:
        now = time.time()
        # Old note with many body matches (alphabetically first: aNoise.md)
        noise_lines = ["alpha beta" if i % 2 == 0 else f"alpha filler {i}" for i in range(12)]
        self.vault.write(
            "aNoise.md",
            "---\naliases: [杂项]\ndescription: 旧长文\n---\n\n" + "\n".join(noise_lines) + "\n",
        )
        old_ts = now - 30 * 86400
        os.utime(self.root / "aNoise.md", (old_ts, old_ts))

        # Newer note where alpha & beta appear on separate lines (file-level AND)
        self.vault.write(
            "zRecent.md",
            "---\naliases: [alpha]\ndescription: beta相关笔记\n---\n\n"
            "第一行上下文\n这里只提到了 alpha\n中间一行\n这里只提到了 beta\n末尾上下文\n",
        )
        new_ts = now - 60
        os.utime(self.root / "zRecent.md", (new_ts, new_ts))

        # Note with only alpha (should NOT match 'alpha beta' in non-regex AND mode)
        self.vault.write(
            "onlyAlpha.md",
            "---\naliases: [单个]\ndescription: 只有alpha\n---\n\nalpha only\n",
        )

        # Multi-keyword AND: both zRecent.md and aNoise.md match, onlyAlpha.md does not;
        # zRecent.md ranks ahead of aNoise.md because both terms hit frontmatter + newer mtime.
        res = self.vault.search_detailed("alpha beta")
        matched_paths = [f.path for f in res.files]
        self.assertEqual(matched_paths, ["zRecent.md", "aNoise.md"])
        # Default per-file cap is 5, so aNoise.md (12 matches) is capped to 5 with omitted count 7
        noise_res = res.files[1]
        self.assertEqual(noise_res.shown_hits, 5)
        self.assertEqual(noise_res.omitted_hits, 7)
        rendered = self.vault.render_search_result(res, "alpha beta")
        self.assertIn("aNoise.md 另有 7 处命中", rendered)
        self.assertIn("共 16 条命中，涉及 2 篇记忆", rendered)

        # Exact phrase with space requires regex=True (only aNoise.md has literal 'alpha beta')
        exact_res = self.vault.search_detailed("alpha beta", regex=True)
        self.assertEqual([f.path for f in exact_res.files], ["aNoise.md"])

        # Single-file path disables per-file cap so all 12 matches in aNoise.md can be shown
        single_file_res = self.vault.search_detailed("alpha", path="aNoise.md", max_results=20)
        self.assertEqual(single_file_res.shown_hits, 12)
        self.assertEqual(single_file_res.files[0].omitted_hits, 0)

        # Context lines (-C) includes surrounding lines formatted with '- '
        ctx_res = self.vault.search_detailed("这里只提到了 alpha", path="zRecent.md", regex=True, context_lines=1)
        ctx_text = self.vault.render_search_result(ctx_res, "这里只提到了 alpha")
        self.assertIn("zRecent.md:6- 第一行上下文", ctx_text)
        self.assertIn("zRecent.md:7: 这里只提到了 alpha", ctx_text)
        self.assertIn("zRecent.md:8- 中间一行", ctx_text)

        with self.assertRaises(VaultError):
            self.vault.search_detailed("alpha", context_lines=-1)

        # Snippet truncation centers around matched keyword in long line
        long_line = ("前" * 100) + "KEY_TARGET_999" + ("后" * 100)
        self.vault.write(
            "longLine.md",
            f"---\naliases: [长行]\ndescription: 测试截断\n---\n\n{long_line}\n",
        )
        snip_vault = MemoryVault(self.root, search_snippet_max_chars=50)
        snip_hits = snip_vault.search("KEY_TARGET_999", path="longLine.md")
        self.assertEqual(len(snip_hits), 1)
        self.assertLessEqual(len(snip_hits[0].text), 50)
        self.assertIn("KEY_TARGET_999", snip_hits[0].text)
        self.assertTrue(snip_hits[0].text.startswith("..."))
        self.assertTrue(snip_hits[0].text.endswith("..."))

        # Disabling snippet truncation (0) returns full line
        full_vault = MemoryVault(self.root, search_snippet_max_chars=0)
        full_hits = full_vault.search("KEY_TARGET_999", path="longLine.md")
        self.assertEqual(full_hits[0].text, long_line)

    def test_limits_loaded_from_prompts_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "custom_limits.toml"
            cfg_path.write_text(
                "[limits]\n"
                "max_read_lines = 4\n"
                "search_snippet_max_chars = 30\n"
                "search_max_hits_per_file = 2\n"
                "backlink_snippet_max_chars = 25\n",
                encoding="utf-8",
            )
            cfg = load_prompts(cfg_path)
            v = MemoryVault(self.root, prompts=cfg)
            self.assertEqual(v.max_read_lines, 4)
            self.assertEqual(v.search_snippet_max_chars, 30)
            self.assertEqual(v.search_max_hits_per_file, 2)
            self.assertEqual(v.backlink_snippet_max_chars, 25)
            # group.md has 9 lines -> capped at 4 lines from prompts.toml [limits]
            out = v.read("group.md", include_backlinks=False)
            self.assertIn("当前显示第 1–4 行，共 9 行", out)

    def test_patch_validates_frontmatter(self) -> None:
        msg = self.vault.patch("group.md", "QQ群: 123456", "QQ群: 123456\n梗: 测试梗")
        self.assertIn("已局部修改「group.md」", msg)
        self.assertIn("梗: 测试梗", (self.root / "group.md").read_text(encoding="utf-8"))

        # Reject breaking YAML frontmatter via patch
        with self.assertRaises(VaultError):
            self.vault.patch("group.md", "description: QQ群聊汇总", "description: bad: unquoted")

        # Reject stripping frontmatter completely from a non-root file
        with self.assertRaises(VaultError):
            self.vault.patch(
                "group.md",
                "---\naliases:\n  - 糖氏三摆手\n  - \"123456\"\ndescription: QQ群聊汇总\n---\n",
                "",
            )

        # Patching directory targets its INDEX.md
        self.vault.patch("user", "我记得的用户", "我记得的群友")
        self.assertIn("我记得的群友", self.vault.read(""))

    def test_write_frontmatter_naming_and_overwrite_guard(self) -> None:
        valid_note = "---\naliases:\n  - Alice\ndescription: 新群友\n---\n\n# Alice\n"

        with self.assertRaises(VaultError):
            self.vault.write("group.md", valid_note)

        with self.assertRaises(VaultError):
            self.vault.write("user/BadName.md", valid_note)

        # Strict frontmatter blocks notes missing frontmatter
        with self.assertRaises(VaultError):
            self.vault.write("user/aliceSmith.md", "# Missing frontmatter\n")

        msg = self.vault.write("user/aliceSmith.md", valid_note)
        self.assertIn("已新建「user/aliceSmith.md」", msg)
        # Live index immediately reflects the new file without touching user/INDEX.md
        self.assertIn("| aliceSmith.md | Alice | 新群友 |", self.vault.read("user"))

        # Empty placeholder file can be written without overwrite=True
        (self.root / "concept.md").write_text("", encoding="utf-8")
        msg_empty = self.vault.write("concept.md", "---\ndescription: 概念\n---\n")
        self.assertIn("concept.md", msg_empty)

        # Missing parent INDEX.md triggers reminder
        msg3 = self.vault.write("meme/subMeme.md", valid_note)
        self.assertIn("meme/INDEX.md", msg3)

    def test_move_promote_demote_rename_and_directory_move(self) -> None:
        # Promote via move: group.md -> group/INDEX.md
        res = self.vault.move("group.md", "group/INDEX.md")
        self.assertEqual(res.old_path, "group.md")
        self.assertEqual(res.new_path, "group/INDEX.md")
        self.assertFalse((self.root / "group.md").exists())
        self.assertTrue((self.root / "group" / "INDEX.md").is_file())

        root_out = self.vault.read("")
        self.assertIn("| group/ | 糖氏三摆手, 123456 | QQ群聊汇总 |", root_out)
        self.assertNotIn("| group.md |", root_out)

        kern = (self.root / "user" / "kernschmelze.md").read_text(encoding="utf-8")
        self.assertIn("[[../group/INDEX]]", kern)
        self.assertIn("[[group/INDEX#糖氏三摆手|三摆手]]", kern)

        # Add a child note inside group/ so demotion must be blocked
        self.vault.write(
            "group/subMeme.md",
            "---\naliases: [子梗]\ndescription: 群内子梗\n---\n\n相关群友：[[../user/kernschmelze]]\n",
        )
        with self.assertRaises(VaultError):
            self.vault.move("group/INDEX.md", "group.md")

        # Move group/subMeme.md -> concept/subMeme.md (cross-directory move rewrites outgoing relative link)
        res_sub = self.vault.move("group/subMeme.md", "concept/subMeme.md")
        self.assertEqual(res_sub.new_path, "concept/subMeme.md")
        self.assertIn("concept/INDEX.md", res_sub.missing_indexes or [])
        # Outgoing ../user/kernschmelze still resolves cleanly from concept/subMeme.md
        self.assertIn("concept/subMeme.md", self.vault.read("user/kernschmelze.md"))

        # Now group/ only contains INDEX.md, so demoting back to group.md succeeds and cleans up empty group/
        res_demote = self.vault.move("group/INDEX.md", "group.md")
        self.assertEqual(res_demote.removed_empty_dir, "group")
        self.assertFalse((self.root / "group").exists())
        self.assertTrue((self.root / "group.md").is_file())
        kern_after = (self.root / "user" / "kernschmelze.md").read_text(encoding="utf-8")
        self.assertIn("[[../group]]", kern_after)
        self.assertIn("[[group#糖氏三摆手|三摆手]]", kern_after)

        # Move an entire directory: user -> members
        res_dir = self.vault.move("user", "members")
        self.assertEqual(res_dir.old_path, "user")
        self.assertEqual(res_dir.new_path, "members")
        self.assertFalse((self.root / "user").exists())
        self.assertTrue((self.root / "members" / "kernschmelze.md").is_file())
        # concept/subMeme.md's link to kernschmelze is updated to members/kernschmelze
        sub_meme_text = (self.root / "concept" / "subMeme.md").read_text(encoding="utf-8")
        self.assertIn("../members/kernschmelze", sub_meme_text)

        # Guards: cannot move root INDEX.md, invalid camelCase, or move directory into itself
        with self.assertRaises(VaultError):
            self.vault.move("INDEX.md", "rootBackup.md")
        with self.assertRaises(VaultError):
            self.vault.move("group.md", "BadName.md")
        with self.assertRaises(VaultError):
            self.vault.move("members", "members/nested")

    def test_delete_soft_trash_invisible_and_backlink_guards(self) -> None:
        # Create two notes so we can test merge-with-redirect and force delete
        self.vault.write(
            "user/alice.md",
            "---\naliases: [Alice]\ndescription: 主账号\n---\n\n正文\n",
        )
        self.vault.write(
            "user/aliceAlt.md",
            "---\naliases: [马甲]\ndescription: 重复条目\n---\n\nUNIQUE_TRASH_MARKER_999\n",
        )
        self.vault.patch(
            "group.md",
            "QQ群: 123456",
            "QQ群: 123456\n常驻：[[user/aliceAlt|小号]]",
        )

        # Deleting without redirect_to or force is blocked because group.md links to aliceAlt
        with self.assertRaises(VaultError) as ctx:
            self.vault.delete("user/aliceAlt.md")
        self.assertIn("group.md", str(ctx.exception))
        self.assertTrue((self.root / "user" / "aliceAlt.md").is_file())

        # Merge workflow: delete with redirect_to rewrites links and moves file into .trash/
        del_res = self.vault.delete("user/aliceAlt.md", redirect_to="user/alice.md")
        self.assertEqual(del_res.deleted_path, "user/aliceAlt.md")
        self.assertEqual(del_res.redirected_to, "user/alice.md")
        self.assertIsNotNone(del_res.trash_path)
        self.assertTrue((self.root / del_res.trash_path).is_file())
        self.assertFalse((self.root / "user" / "aliceAlt.md").exists())

        # Link in group.md now points to user/alice with alias preserved
        group_text = (self.root / "group.md").read_text(encoding="utf-8")
        self.assertIn("[[user/alice|小号]]", group_text)
        self.assertNotIn("aliceAlt", group_text)

        # .trash/ MUST be completely invisible to read, tree, search, backlinks, and direct access
        self.assertNotIn(".trash", self.vault.read(""))
        self.assertNotIn(".trash", self.vault.list_tree(max_depth=5))
        self.assertEqual(self.vault.search("UNIQUE_TRASH_MARKER_999"), [])
        self.assertEqual(self.vault.search("aliceAlt"), [])
        with self.assertRaises(VaultError):
            self.vault.read(".trash")
        with self.assertRaises(VaultError):
            self.vault.read(del_res.trash_path)

        # Force delete works even when backlinks exist
        force_res = self.vault.delete("user/alice.md", force=True)
        self.assertFalse((self.root / "user" / "alice.md").exists())
        self.assertTrue((self.root / force_res.trash_path).is_file())

        # Cannot delete root INDEX.md or non-empty directory
        with self.assertRaises(VaultError):
            self.vault.delete("INDEX.md")
        with self.assertRaises(VaultError):
            self.vault.delete("user")

        # Deleting empty directory succeeds
        empty_dir = self.root / "emptyCat"
        empty_dir.mkdir()
        dir_res = self.vault.delete("emptyCat")
        self.assertEqual(dir_res.deleted_path, "emptyCat/")
        self.assertIsNone(dir_res.trash_path)
        self.assertFalse(empty_dir.exists())

    def test_backlinks_appended_on_read_and_after_move(self) -> None:
        banner = self.vault.prompts.messages["backlinks_banner"]

        # user/kernschmelze.md links to group.md twice on the same line -> deduplicated to 1 hit
        group_out = self.vault.read("group.md")
        self.assertIn(banner, group_out)
        self.assertIn("- user/kernschmelze.md:8 |", group_out)
        self.assertEqual(group_out.count("user/kernschmelze.md:8"), 1)

        # Opting out hides the backlinks block
        group_plain = self.vault.read("group.md", include_backlinks=False)
        self.assertNotIn(banner, group_plain)

        # Note with zero incoming links omits backlinks section completely
        kern_out = self.vault.read("user/kernschmelze.md")
        self.assertNotIn(banner, kern_out)

        # Self-links do not show up as backlinks
        self.vault.patch("user/kernschmelze.md", "三摆手]]", "三摆手]] [[kernschmelze#self]] [[#top]]")
        self.assertNotIn(banner, self.vault.read("user/kernschmelze.md"))

        # Relative [[INDEX]] inside user/ targets user/INDEX.md, NOT root INDEX.md
        self.vault.write(
            "user/alice.md",
            "---\naliases: [Alice]\ndescription: test\n---\n\n参见 [[INDEX]] 和 [[kernschmelze]]\n",
        )
        self.assertNotIn("user/alice.md", self.vault.read(""))
        user_dir_out = self.vault.read("user")
        self.assertIn(banner, user_dir_out)
        self.assertIn("- user/alice.md:6 |", user_dir_out)
        kern_out2 = self.vault.read("user/kernschmelze.md")
        self.assertIn("- user/alice.md:6 |", kern_out2)

        # After moving group.md -> group/INDEX.md, reading directory 'group' still shows backlinks
        self.vault.move("group.md", "group/INDEX.md")
        promoted_dir_out = self.vault.read("group")
        self.assertIn(banner, promoted_dir_out)
        self.assertIn("- user/kernschmelze.md:8 |", promoted_dir_out)

        # Passing backlinks banner into mem_patch produces a helpful error hint
        with self.assertRaises(VaultError) as ctx:
            self.vault.patch("group/INDEX.md", banner, "")
        self.assertIn("只读", str(ctx.exception))

        # Capping backlinks shows truncation footer
        capped_vault = MemoryVault(self.root, max_backlinks=1)
        capped_vault.write(
            "user/bob.md",
            "---\naliases: [Bob]\ndescription: test\n---\n\n也提到了 [[kernschmelze]]\n",
        )
        kern_capped = capped_vault.read("user/kernschmelze.md")
        self.assertIn("仅展示前 1 条，共 2 条反向链接", kern_capped)

    def test_bundled_template_is_valid(self) -> None:
        template_dir = Path(__file__).resolve().parents[1] / "template"
        template_vault = MemoryVault(template_dir)
        banner = template_vault.prompts.messages["backlinks_banner"]
        root_out = template_vault.read("")
        self.assertIn("| user/ |", root_out)
        self.assertIn("| group.md |", root_out)
        self.assertIn("| concept.md |", root_out)
        self.assertNotIn("frontmatter 警告", root_out)
        user_out = template_vault.read("user")
        self.assertIn("| exampleUser.md |", user_out)
        self.assertNotIn("frontmatter 警告", user_out)
        group_out = template_vault.read("group")
        self.assertIn(banner, group_out)
        self.assertIn("user/INDEX.md", group_out)
        example_out = template_vault.read("user/exampleUser")
        self.assertIn(banner, example_out)
        self.assertIn("group.md", example_out)

    def test_list_recent_filters_sorts_and_truncates(self) -> None:
        now = time.time()
        old_ts = now - 5 * 86400
        mid_ts = now - 2 * 3600
        new_ts = now - 60

        os.utime(self.root / "INDEX.md", (old_ts, old_ts))
        os.utime(self.root / "user" / "INDEX.md", (old_ts, old_ts))
        os.utime(self.root / "group.md", (mid_ts, mid_ts))
        os.utime(self.root / "user" / "kernschmelze.md", (new_ts, new_ts))

        # Default 3-day window excludes 5-day-old files and orders newest-first
        out = self.vault.list_recent()
        self.assertIn("# 最近更新（/，近 3 天）", out)
        self.assertIn("| user/kernschmelze.md |", out)
        self.assertIn("| group.md |", out)
        self.assertNotIn("| INDEX.md |", out)
        self.assertNotIn("| user/INDEX.md |", out)
        self.assertLess(out.index("user/kernschmelze.md"), out.index("group.md"))

        # days=0 returns all files regardless of age, respecting limit truncation
        out_all = self.vault.list_recent(days=0, limit=2)
        self.assertIn("# 最近更新（/，不限时间）", out_all)
        self.assertIn("仅展示最近 2 篇，共 4 篇", out_all)

        # Subdirectory scope works
        out_user = self.vault.list_recent(path="user", days=3)
        self.assertIn("# 最近更新（user，近 3 天）", out_user)
        self.assertIn("| user/kernschmelze.md |", out_user)
        self.assertNotIn("| group.md |", out_user)

        # Empty window when nothing updated recently
        os.utime(self.root / "group.md", (old_ts, old_ts))
        os.utime(self.root / "user" / "kernschmelze.md", (old_ts, old_ts))
        out_empty = self.vault.list_recent(days=3)
        self.assertIn("最近 3 天内没有更新过的记忆。", out_empty)

        # Invalid args raise VaultError
        with self.assertRaises(VaultError):
            self.vault.list_recent(days=-1)
        with self.assertRaises(VaultError):
            self.vault.list_recent(limit=0)


if __name__ == "__main__":
    unittest.main()
