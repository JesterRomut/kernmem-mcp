"""Unit tests for core.prompts TOML configuration loading and placeholder validation."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from core.prompts import (
    DEFAULT_PROMPTS_PATH,
    ERROR_PLACEHOLDERS,
    LIMIT_KEYS,
    MESSAGE_PLACEHOLDERS,
    PromptConfigError,
    RESOURCE_NAMES,
    TOOL_NAMES,
    load_prompts,
)


class PromptConfigTest(unittest.TestCase):
    def test_default_prompts_toml_loads_all_entries(self) -> None:
        self.assertTrue(DEFAULT_PROMPTS_PATH.is_file())
        cfg = load_prompts()
        self.assertTrue(cfg.instructions)
        self.assertTrue(cfg.append_root_view)
        self.assertEqual(cfg.root_view_max_chars, 3000)
        self.assertEqual(set(cfg.limits.keys()), set(LIMIT_KEYS.keys()))
        self.assertEqual(cfg.limits["max_read_lines"], 200)
        self.assertEqual(cfg.limits["search_snippet_max_chars"], 160)
        self.assertEqual(cfg.limits["search_max_hits_per_file"], 5)
        self.assertEqual(cfg.limits["recent_default_days"], 3)
        self.assertEqual(cfg.limits["recent_max_results"], 20)
        self.assertEqual(set(cfg.tools.keys()), set(TOOL_NAMES))
        self.assertEqual(set(cfg.resources.keys()), set(RESOURCE_NAMES))
        self.assertEqual(set(cfg.messages.keys()), set(MESSAGE_PLACEHOLDERS.keys()))
        self.assertEqual(set(cfg.errors.keys()), set(ERROR_PLACEHOLDERS.keys()))
        for name in TOOL_NAMES:
            self.assertTrue(cfg.tools[name], f"Empty description for {name}")

    def test_partial_override_preserves_unspecified_defaults(self) -> None:
        default_cfg = load_prompts()
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom_prompts.toml"
            custom.write_text(
                "[server]\n"
                "append_root_view = false\n"
                "instructions = '''\n"
                "自定义规则第一行\n"
                "自定义规则第二行\n"
                "'''\n\n"
                "[limits]\n"
                "max_read_lines = 120\n"
                "search_snippet_max_chars = 80\n\n"
                "[tools]\n"
                "mem_delete = '''自定义删除说明'''\n\n"
                "[messages]\n"
                "backlinks_banner = '[自动反链 — 只读]'\n"
                "removed_empty_dir = '已清理空目录：{path}/'\n\n"
                "[errors]\n"
                "path_not_found = '找不到记忆：{path}'\n",
                encoding="utf-8",
            )
            cfg = load_prompts(custom)
            self.assertEqual(cfg.instructions, "自定义规则第一行\n自定义规则第二行")
            self.assertFalse(cfg.append_root_view)
            self.assertEqual(cfg.limits["max_read_lines"], 120)
            self.assertEqual(cfg.limits["search_snippet_max_chars"], 80)
            self.assertEqual(cfg.limits["max_backlinks"], default_cfg.limits["max_backlinks"])
            self.assertEqual(cfg.tools["mem_delete"], "自定义删除说明")
            self.assertEqual(cfg.messages["backlinks_banner"], "[自动反链 — 只读]")
            self.assertEqual(
                cfg.render_message("removed_empty_dir", path="group"),
                "已清理空目录：group/",
            )
            self.assertEqual(
                cfg.render_error("path_not_found", path="foo.md"),
                "找不到记忆：foo.md",
            )
            # Unspecified entries stay at default
            self.assertEqual(cfg.tools["mem_read"], default_cfg.tools["mem_read"])
            self.assertEqual(cfg.resources["root_index"], default_cfg.resources["root_index"])
            self.assertEqual(cfg.messages["move_done"], default_cfg.messages["move_done"])
            self.assertEqual(cfg.errors["path_empty"], default_cfg.errors["path_empty"])

    def test_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.toml"
            with self.assertRaises(PromptConfigError):
                load_prompts(missing)

            bad_toml = Path(tmp) / "bad.toml"
            bad_toml.write_text("[tools\nmem_read = 'oops'", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_toml)

            unknown_tool = Path(tmp) / "unknown_tool.toml"
            unknown_tool.write_text("[tools]\nmem_raed = 'typo'\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(unknown_tool)

            bad_type = Path(tmp) / "bad_type.toml"
            bad_type.write_text("[server]\nroot_view_max_chars = true\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_type)

            bad_section = Path(tmp) / "bad_section.toml"
            bad_section.write_text("[extra]\nfoo = 'bar'\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_section)

            bad_limit_key = Path(tmp) / "bad_limit_key.toml"
            bad_limit_key.write_text("[limits]\nunknown_limit = 10\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_limit_key)

            bad_limit_val = Path(tmp) / "bad_limit_val.toml"
            bad_limit_val.write_text("[limits]\nmax_read_lines = 0\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_limit_val)

            bad_limit_neg = Path(tmp) / "bad_limit_neg.toml"
            bad_limit_neg.write_text("[limits]\nsearch_snippet_max_chars = -1\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_limit_neg)

            bad_limit_bool = Path(tmp) / "bad_limit_bool.toml"
            bad_limit_bool.write_text("[limits]\nmax_read_lines = true\n", encoding="utf-8")
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_limit_bool)

            # Unknown placeholder typo in [messages] or [errors] caught at startup
            bad_placeholder = Path(tmp) / "bad_placeholder.toml"
            bad_placeholder.write_text(
                "[messages]\nmove_done = 'Moved {old_ptha} -> {new_path}'\n",
                encoding="utf-8",
            )
            with self.assertRaises(PromptConfigError) as ctx_ph:
                load_prompts(bad_placeholder)
            self.assertIn("old_ptha", str(ctx_ph.exception))

            # Unescaped single brace in [errors] caught at startup
            bad_brace = Path(tmp) / "bad_brace.toml"
            bad_brace.write_text(
                "[errors]\npath_empty = 'Bad { brace'\n",
                encoding="utf-8",
            )
            with self.assertRaises(PromptConfigError):
                load_prompts(bad_brace)

            with self.assertRaises(PromptConfigError):
                load_prompts(default_path=missing)

            incomplete_default = Path(tmp) / "incomplete.toml"
            incomplete_default.write_text(
                "[server]\ninstructions = 'hi'\nappend_root_view = false\n"
                "root_view_max_chars = 0\nroot_view_heading = ''\n",
                encoding="utf-8",
            )
            with self.assertRaises(PromptConfigError) as ctx:
                load_prompts(default_path=incomplete_default)
            self.assertIn("limits.max_read_lines", str(ctx.exception))
            self.assertIn("tools.mem_read", str(ctx.exception))
            self.assertIn("messages.backlinks_banner", str(ctx.exception))
            self.assertIn("errors.path_not_found", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
