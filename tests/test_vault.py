"""Unit tests for core.frontmatter and core.vault."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from core.frontmatter import FrontmatterError, parse_frontmatter, validate_frontmatter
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
        self.assertIn("# Directory: /", root_out)
        self.assertIn("根目录仅放规则", root_out)
        self.assertIn("| [[user/INDEX]] | 用户, 群友 | 我记得的用户 |", root_out)
        self.assertIn("| [[group]] | 糖氏三摆手, 123456 | QQ群聊汇总 |", root_out)
        # No redundant raw Entries list
        self.assertNotIn("## Entries", root_out)

        user_out = self.vault.read("user")
        self.assertIn("# Directory: user", user_out)
        self.assertIn("Aliases: 用户, 群友", user_out)
        self.assertIn("每位群友单独建一篇笔记。", user_out)
        self.assertIn("| [[kernschmelze]] | kernschmelze, 10001 | 测试用户 |", user_out)

        # Explicit INDEX.md read returns raw frontmatter for patching
        raw_user_idx = self.vault.read("user/INDEX.md")
        self.assertIn("# File: user/INDEX.md", raw_user_idx)
        self.assertIn("---", raw_user_idx)

        # Truncation when max_entries is smaller than child count
        capped = self.vault.read("", max_entries=1)
        self.assertIn("Showing 1 of 2 entries", capped)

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

    def test_patch_validates_frontmatter(self) -> None:
        msg = self.vault.patch("group.md", "QQ群: 123456", "QQ群: 123456\n梗: 测试梗")
        self.assertIn("Patched 'group.md'", msg)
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
        self.assertIn("Created 'user/aliceSmith.md'", msg)
        # Live index immediately reflects the new file without touching user/INDEX.md
        self.assertIn("| [[aliceSmith]] | Alice | 新群友 |", self.vault.read("user"))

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
        self.assertIn("| [[group/INDEX]] | 糖氏三摆手, 123456 | QQ群聊汇总 |", root_out)
        self.assertNotIn("| [[group]] |", root_out)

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
        # user/kernschmelze.md links to group.md twice on the same line -> deduplicated to 1 hit
        group_out = self.vault.read("group.md")
        self.assertIn("[Auto-generated Backlinks", group_out)
        self.assertIn("- user/kernschmelze.md:8 |", group_out)
        self.assertEqual(group_out.count("user/kernschmelze.md:8"), 1)

        # Opting out hides the backlinks block
        group_plain = self.vault.read("group.md", include_backlinks=False)
        self.assertNotIn("[Auto-generated Backlinks", group_plain)

        # Note with zero incoming links omits backlinks section completely
        kern_out = self.vault.read("user/kernschmelze.md")
        self.assertNotIn("[Auto-generated Backlinks", kern_out)

        # Self-links do not show up as backlinks
        self.vault.patch("user/kernschmelze.md", "三摆手]]", "三摆手]] [[kernschmelze#self]] [[#top]]")
        self.assertNotIn("[Auto-generated Backlinks", self.vault.read("user/kernschmelze.md"))

        # Relative [[INDEX]] inside user/ targets user/INDEX.md, NOT root INDEX.md
        self.vault.write(
            "user/alice.md",
            "---\naliases: [Alice]\ndescription: test\n---\n\n参见 [[INDEX]] 和 [[kernschmelze]]\n",
        )
        self.assertNotIn("user/alice.md", self.vault.read(""))
        user_dir_out = self.vault.read("user")
        self.assertIn("[Auto-generated Backlinks", user_dir_out)
        self.assertIn("- user/alice.md:6 |", user_dir_out)
        kern_out2 = self.vault.read("user/kernschmelze.md")
        self.assertIn("- user/alice.md:6 |", kern_out2)

        # After moving group.md -> group/INDEX.md, reading directory 'group' still shows backlinks
        self.vault.move("group.md", "group/INDEX.md")
        promoted_dir_out = self.vault.read("group")
        self.assertIn("[Auto-generated Backlinks", promoted_dir_out)
        self.assertIn("- user/kernschmelze.md:8 |", promoted_dir_out)

        # Passing backlinks banner into mem_patch produces a helpful error hint
        with self.assertRaises(VaultError) as ctx:
            self.vault.patch("group/INDEX.md", "[Auto-generated Backlinks", "")
        self.assertIn("read-only", str(ctx.exception))

        # Capping backlinks shows truncation footer
        capped_vault = MemoryVault(self.root, max_backlinks=1)
        capped_vault.write(
            "user/bob.md",
            "---\naliases: [Bob]\ndescription: test\n---\n\n也提到了 [[kernschmelze]]\n",
        )
        kern_capped = capped_vault.read("user/kernschmelze.md")
        self.assertIn("Showing 1 of 2 backlinks", kern_capped)

    def test_bundled_template_is_valid(self) -> None:
        template_dir = Path(__file__).resolve().parents[1] / "template"
        template_vault = MemoryVault(template_dir)
        root_out = template_vault.read("")
        self.assertIn("[[user/INDEX]]", root_out)
        self.assertIn("[[group]]", root_out)
        self.assertIn("[[concept]]", root_out)
        self.assertNotIn("frontmatter warning", root_out)
        user_out = template_vault.read("user")
        self.assertIn("[[exampleUser]]", user_out)
        self.assertNotIn("frontmatter warning", user_out)
        group_out = template_vault.read("group")
        self.assertIn("[Auto-generated Backlinks", group_out)
        self.assertIn("user/INDEX.md", group_out)
        example_out = template_vault.read("user/exampleUser")
        self.assertIn("[Auto-generated Backlinks", example_out)
        self.assertIn("group.md", example_out)


if __name__ == "__main__":
    unittest.main()
