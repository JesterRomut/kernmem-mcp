"""Unit tests for core.prompts TOML configuration loading."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from core.prompts import (
    DEFAULT_PROMPTS_PATH,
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
        self.assertEqual(set(cfg.tools.keys()), set(TOOL_NAMES))
        self.assertEqual(set(cfg.resources.keys()), set(RESOURCE_NAMES))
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
                "[tools]\n"
                "mem_delete = '''自定义删除说明'''\n",
                encoding="utf-8",
            )
            cfg = load_prompts(custom)
            self.assertEqual(cfg.instructions, "自定义规则第一行\n自定义规则第二行")
            self.assertFalse(cfg.append_root_view)
            self.assertEqual(cfg.tools["mem_delete"], "自定义删除说明")
            # Unspecified entries stay at default
            self.assertEqual(cfg.tools["mem_read"], default_cfg.tools["mem_read"])
            self.assertEqual(cfg.resources["root_index"], default_cfg.resources["root_index"])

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
            self.assertIn("tools.mem_read", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
