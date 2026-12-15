"""Integration tests for the MCP Python SDK v2 server (both modern and legacy clients)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

try:
    from mcp import Client
    from core.prompts import load_prompts
    from core.server import create_server
    HAS_MCP = True
except ImportError:
    HAS_MCP = False


def _create_fixture_vault(root: Path) -> None:
    (root / "INDEX.md").write_text(
        "---\naliases: root\ndescription: test vault\n---\n\n# Rules\n",
        encoding="utf-8",
    )
    (root / "group.md").write_text(
        "---\naliases: [群聊]\ndescription: groups\n---\n\n群友：[[user/alice]]\n",
        encoding="utf-8",
    )
    (root / "concept.md").write_text(
        "---\naliases: [概念]\ndescription: concepts\n---\n\n说明\n",
        encoding="utf-8",
    )
    (root / "user").mkdir()
    (root / "user" / "INDEX.md").write_text(
        "---\naliases: [用户]\ndescription: users\n---\n\n参考 [[../group]]\n",
        encoding="utf-8",
    )
    (root / "user" / "alice.md").write_text(
        "---\naliases: [Alice]\ndescription: main user\n---\n\n正文\n",
        encoding="utf-8",
    )


@unittest.skipUnless(HAS_MCP, "mcp v2 SDK not installed in this Python environment")
class MCPServerIntegrationTest(unittest.TestCase):
    def test_in_memory_modern_and_legacy_clients(self) -> None:
        async def run_check(mode: str) -> None:
            with tempfile.TemporaryDirectory() as tmp:
                vault_dir = Path(tmp) / "vault"
                vault_dir.mkdir()
                _create_fixture_vault(vault_dir)
                server = create_server(root=vault_dir)

                async with Client(server, mode=mode) as client:
                    self.assertIn("mem_read", client.instructions or "")
                    # Static startup root view uses YYYY-MM-DD instead of relative time
                    self.assertRegex(client.instructions or "", r"\|\s*\d{4}-\d{2}-\d{2}\s*\|")
                    self.assertNotIn("刚刚", client.instructions or "")
                    tools_res = await client.list_tools()
                    tool_names = {t.name for t in tools_res.tools}
                    self.assertEqual(
                        tool_names,
                        {
                            "mem_read",
                            "mem_search",
                            "mem_patch",
                            "mem_write",
                            "mem_move",
                            "mem_delete",
                            "mem_tree",
                            "mem_recent",
                        },
                    )

                    read_res = await client.call_tool("mem_read", {"path": ""})
                    self.assertFalse(read_res.is_error)
                    text = "".join(getattr(block, "text", "") for block in read_res.content)
                    self.assertIn("# 目录：/", text)
                    self.assertIn("| user/ |", text)
                    self.assertNotIn("user/INDEX", text)
                    self.assertIn("| 路径 | 别名 | 描述 | 大小 | 更新 |", text)
                    self.assertIn("| 1项 | 刚刚 |", text)

                    # Test offset/limit over MCP tool call
                    paged_res = await client.call_tool(
                        "mem_read",
                        {"path": "group.md", "offset": 2, "limit": 3, "include_backlinks": False},
                    )
                    self.assertFalse(paged_res.is_error)
                    paged_text = "".join(getattr(b, "text", "") for b in paged_res.content)
                    self.assertIn("当前显示第 2–4 行", paged_text)

                    banner = load_prompts().messages["backlinks_banner"]
                    group_res = await client.call_tool("mem_read", {"path": "group"})
                    self.assertFalse(group_res.is_error)
                    group_text = "".join(getattr(block, "text", "") for block in group_res.content)
                    self.assertIn(banner, group_text)
                    self.assertIn("user/INDEX.md", group_text)

                    group_no_bl = await client.call_tool(
                        "mem_read",
                        {"path": "group", "include_backlinks": False},
                    )
                    group_no_bl_text = "".join(
                        getattr(block, "text", "") for block in group_no_bl.content
                    )
                    self.assertNotIn(banner, group_no_bl_text)

                    # mem_move: promote group.md -> group/INDEX.md
                    move_res = await client.call_tool(
                        "mem_move",
                        {"src": "group.md", "dst": "group/INDEX.md"},
                    )
                    move_text = "".join(getattr(block, "text", "") for block in move_res.content)
                    self.assertIn("已移动「group.md」->「group/INDEX.md」", move_text)
                    self.assertIn("user/INDEX.md", move_text)

                    # mem_delete: merge/redirect alice -> concept
                    del_res = await client.call_tool(
                        "mem_delete",
                        {"path": "user/alice.md", "redirect_to": "concept.md"},
                    )
                    del_text = "".join(getattr(block, "text", "") for block in del_res.content)
                    self.assertIn("已删除「user/alice.md」", del_text)
                    self.assertIn(".trash/", del_text)
                    self.assertIn("group/INDEX.md", del_text)

                    # Ensure .trash does not appear in mem_tree or mem_search
                    tree_res = await client.call_tool("mem_tree", {"max_depth": 4})
                    tree_text = "".join(getattr(block, "text", "") for block in tree_res.content)
                    self.assertNotIn(".trash", tree_text)

                    search_res = await client.call_tool("mem_search", {"query": "main user"})
                    search_text = "".join(getattr(block, "text", "") for block in search_res.content)
                    self.assertIn("未找到包含", search_text)

                    # mem_recent defaults to 3 days and lists recently updated notes
                    recent_res = await client.call_tool("mem_recent", {})
                    self.assertFalse(recent_res.is_error)
                    recent_text = "".join(getattr(b, "text", "") for b in recent_res.content)
                    self.assertIn("# 最近更新（/，近 3 天）", recent_text)
                    self.assertIn("| group/INDEX.md |", recent_text)

                    # Multi-keyword AND + context_lines over MCP tool call
                    multi_res = await client.call_tool(
                        "mem_search",
                        {"query": "群聊 concept", "context_lines": 1},
                    )
                    self.assertFalse(multi_res.is_error)
                    multi_text = "".join(getattr(b, "text", "") for b in multi_res.content)
                    self.assertIn("group/INDEX.md", multi_text)
                    self.assertIn("group/INDEX.md:", multi_text)

                    resources_res = await client.list_resources()
                    uris = {str(r.uri) for r in resources_res.resources}
                    self.assertIn("memory://index", uris)

        asyncio.run(run_check("auto"))
        asyncio.run(run_check("legacy"))

    def test_custom_prompts_toml_overrides_mcp_metadata(self) -> None:
        async def run_check() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                vault_dir = Path(tmp) / "vault"
                vault_dir.mkdir()
                _create_fixture_vault(vault_dir)

                custom_toml = Path(tmp) / "custom_prompts.toml"
                custom_toml.write_text(
                    "[server]\n"
                    "append_root_view = false\n"
                    "instructions = '''Custom Server Instructions'''\n\n"
                    "[limits]\n"
                    "max_read_lines = 3\n"
                    "search_snippet_max_chars = 20\n\n"
                    "[resources]\n"
                    "root_index = '''Custom Root Resource Desc'''\n\n"
                    "[tools]\n"
                    "mem_patch = '''Custom Patch Description'''\n\n"
                    "[messages]\n"
                    "backlinks_banner = '[自定义只读反链]'\n"
                    "move_done = '已移动：{old_path} => {new_path}'\n"
                    "search_no_matches = '啥也没搜到：{query}'\n\n"
                    "[errors]\n"
                    "path_not_found = '没找到文件：{path}'\n"
                    "patch_backlinks_hint = '提示：反链区不可修改。'\n",
                    encoding="utf-8",
                )

                server = create_server(root=vault_dir, prompts_path=custom_toml)
                async with Client(server, mode="auto") as client:
                    self.assertEqual(client.instructions, "Custom Server Instructions")
                    tools_res = await client.list_tools()
                    by_name = {t.name: t.description for t in tools_res.tools}
                    self.assertEqual(by_name["mem_patch"], "Custom Patch Description")
                    # Unmodified tool still gets its default description
                    self.assertEqual(by_name["mem_read"], load_prompts().tools["mem_read"])

                    resources_res = await client.list_resources()
                    root_res = next(
                        r for r in resources_res.resources if str(r.uri) == "memory://index"
                    )
                    self.assertEqual(root_res.description, "Custom Root Resource Desc")

                    # Custom [messages] & [errors] apply to runtime tool outputs
                    group_res = await client.call_tool("mem_read", {"path": "group"})
                    group_text = "".join(getattr(b, "text", "") for b in group_res.content)
                    self.assertIn("[自定义只读反链]", group_text)
                    self.assertIn("当前显示第 1–3 行", group_text)

                    # Custom backlinks banner still triggers patch_backlinks_hint
                    patch_res = await client.call_tool(
                        "mem_patch",
                        {"path": "group.md", "old_text": "[自定义只读反链]", "new_text": ""},
                    )
                    patch_text = "".join(getattr(b, "text", "") for b in patch_res.content)
                    self.assertIn("提示：反链区不可修改。", patch_text)

                    missing_res = await client.call_tool("mem_read", {"path": "nope.md"})
                    missing_text = "".join(getattr(b, "text", "") for b in missing_res.content)
                    self.assertIn("没找到文件：nope.md", missing_text)

                    search_res = await client.call_tool("mem_search", {"query": "zzz_not_there"})
                    search_text = "".join(getattr(b, "text", "") for b in search_res.content)
                    self.assertEqual(search_text, "啥也没搜到：zzz_not_there")

                    move_res = await client.call_tool(
                        "mem_move", {"src": "concept.md", "dst": "idea.md"}
                    )
                    move_text = "".join(getattr(b, "text", "") for b in move_res.content)
                    self.assertIn("已移动：concept.md => idea.md", move_text)

        asyncio.run(run_check())


if __name__ == "__main__":
    unittest.main()
