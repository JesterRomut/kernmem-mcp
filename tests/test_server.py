"""Integration tests for the MCP Python SDK v2 server (both modern and legacy clients)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import unittest

try:
    from mcp import Client
    from core.server import create_server
    HAS_MCP = True
except ImportError:
    HAS_MCP = False


@unittest.skipUnless(HAS_MCP, "mcp v2 SDK not installed in this Python environment")
class MCPServerIntegrationTest(unittest.TestCase):
    def test_in_memory_modern_and_legacy_clients(self) -> None:
        template_dir = Path(__file__).resolve().parents[1] / "template"
        server = create_server(root=template_dir)

        async def run_check(mode: str) -> None:
            async with Client(server, mode=mode) as client:
                self.assertIn("mem_read", client.instructions or "")
                tools_res = await client.list_tools()
                tool_names = {t.name for t in tools_res.tools}
                self.assertEqual(
                    tool_names,
                    {"mem_read", "mem_search", "mem_patch", "mem_write", "mem_promote", "mem_tree"},
                )

                read_res = await client.call_tool("mem_read", {"path": ""})
                self.assertFalse(read_res.is_error)
                text = "".join(getattr(block, "text", "") for block in read_res.content)
                self.assertIn("# Directory: /", text)
                self.assertIn("[[user/INDEX]]", text)

                group_res = await client.call_tool("mem_read", {"path": "group"})
                self.assertFalse(group_res.is_error)
                group_text = "".join(getattr(block, "text", "") for block in group_res.content)
                self.assertIn("[Auto-generated Backlinks", group_text)
                self.assertIn("user/exampleUser.md", group_text)

                group_no_bl = await client.call_tool(
                    "mem_read",
                    {"path": "group", "include_backlinks": False},
                )
                group_no_bl_text = "".join(getattr(block, "text", "") for block in group_no_bl.content)
                self.assertNotIn("[Auto-generated Backlinks", group_no_bl_text)

                resources_res = await client.list_resources()
                uris = {str(r.uri) for r in resources_res.resources}
                self.assertIn("memory://index", uris)

        asyncio.run(run_check("auto"))
        asyncio.run(run_check("legacy"))


if __name__ == "__main__":
    unittest.main()
