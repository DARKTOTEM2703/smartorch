import json
import tempfile
import unittest
from pathlib import Path

from smartorch.agent import mcp_client


class MCPSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-mcp-"))

    def test_add_load_and_remove(self):
        entry = mcp_client.add_mcp_server(self.root, "files", "npx", ["-y", "server-filesystem", "."],
                                          {"TOKEN": "x"})
        self.assertEqual(entry["command"], "npx")
        servers = mcp_client.load_mcp_file(self.root)
        self.assertIn("files", servers)
        self.assertEqual(servers["files"]["args"], ["-y", "server-filesystem", "."])
        self.assertEqual(servers["files"]["env"], {"TOKEN": "x"})
        path = mcp_client.mcp_config_path(self.root)
        self.assertTrue(path.is_file())
        self.assertIn("mcpServers", json.loads(path.read_text(encoding="utf-8")))

        self.assertTrue(mcp_client.remove_mcp_server(self.root, "files"))
        self.assertNotIn("files", mcp_client.load_mcp_file(self.root))
        self.assertFalse(mcp_client.remove_mcp_server(self.root, "files"))

    def test_name_is_validated(self):
        with self.assertRaises(ValueError):
            mcp_client.add_mcp_server(self.root, "mal__nombre", "npx", [])
        with self.assertRaises(ValueError):
            mcp_client.add_mcp_server(self.root, "", "npx", [])
        with self.assertRaises(ValueError):
            mcp_client.add_mcp_server(self.root, "ok", "", [])

    def test_status_without_servers_is_empty(self):
        self.assertEqual(mcp_client.mcp_status(self.root), [])

    def test_existing_config_is_merged(self):
        (self.root / "smartorch_mcp.json").write_text(
            json.dumps({"mcpServers": {"otro": {"command": "node", "args": ["x.js"]}}}),
            encoding="utf-8")
        mcp_client.add_mcp_server(self.root, "nuevo", "npx", ["-y", "x"])
        servers = mcp_client.load_mcp_file(self.root)
        # se escribe en el archivo existente y conserva lo anterior
        self.assertEqual(mcp_client.mcp_config_path(self.root).name, "smartorch_mcp.json")
        self.assertIn("nuevo", servers)
        self.assertIn("otro", servers)


if __name__ == "__main__":
    unittest.main()
