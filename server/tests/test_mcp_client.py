import json
import os
import tempfile
import unittest
from pathlib import Path

from smartorch.agent.mcp_client import MCPServerSession, load_mcp_configs


class MCPClientTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="so-mcp-test-")

    def test_load_mcp_configs(self):
        config_path = Path(self.temp_dir) / "smartorch_mcp.json"
        config_path.write_text(json.dumps({
            "mcpServers": {
                "test-server": {
                    "command": "python",
                    "args": ["-m", "test_server"]
                }
            }
        }), encoding="utf-8")

        configs = load_mcp_configs(self.temp_dir)
        self.assertIn("test-server", configs)
        self.assertEqual(configs["test-server"]["command"], "python")
