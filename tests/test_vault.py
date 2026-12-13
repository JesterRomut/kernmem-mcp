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

    def test_promote_preserves_frontmatter_and_updates_live_index_and_links(self) -> None:
        res = self.vault.promote("group")
        self.assertEqual(res.old_path, "group.md")
        self.assertEqual(res.new_path, "group/INDEX.md")
        self.assertFalse((self.root / "group.md").exists())
        self.assertTrue((self.root / "group" / "INDEX.md").is_file())

        # Parent root live index seamlessly updates from [[group]] to [[group/INDEX]] with same metadata
        root_out = self.vault.read("")
        self.assertIn("| [[group/INDEX]] | 糖氏三摆手, 123456 | QQ群聊汇总 |", root_out)
        self.assertNotIn("| [[group]] |", root_out)

        kern = (self.root / "user" / "kernschmelze.md").read_text(encoding="utf-8")
        self.assertIn("[[../group/INDEX]]", kern)
        self.assertIn("[[group/INDEX#糖氏三摆手|三摆手]]", kern)

    def test_backlinks_appended_on_read_and_after_promote(self) -> None:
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

        # After promoting group.md -> group/INDEX.md, reading directory 'group' still shows backlinks
        self.vault.promote("group")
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
        self.assertIn("user/exampleUser.md", group_out)


if __name__ == "__main__":
    unittest.main()
