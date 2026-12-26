import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smartorch.core import permissions


class PermissionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-perm-"))
        permissions._cache.clear()

    def _write(self, data: dict):
        d = self.root / ".smartorch"
        d.mkdir(parents=True, exist_ok=True)
        (d / "permissions.json").write_text(json.dumps(data), encoding="utf-8")

    def test_defaults(self):
        d = permissions.decisions(self.root)
        self.assertEqual(d["read"], "allow")
        self.assertEqual(d["edit"], "ask")
        self.assertEqual(d["bash"], "ask")
        self.assertEqual(d["web"], "ask")

    def test_groups(self):
        self.assertEqual(permissions.group_of("read_file"), "read")
        self.assertEqual(permissions.group_of("apply_patch"), "edit")
        self.assertEqual(permissions.group_of("run_command"), "bash")
        self.assertEqual(permissions.group_of("web_fetch"), "web")
        self.assertEqual(permissions.group_of("mcp__srv__tool"), "mcp")
        self.assertEqual(permissions.group_of("diagnostics"), "read")

    def test_project_file_can_restrict_but_not_escalate(self):
        permissions._cache.clear()
        self._write({"edit": "deny", "bash": "allow"})
        self.assertEqual(permissions.decide(self.root, "apply_patch"), "deny")
        self.assertEqual(permissions.decide(self.root, "run_tests"), "ask",
                         "repo allow debe ser ignorado; bash se queda en su default ask")

    def test_invalid_values_fall_back_to_defaults(self):
        self._write({"edit": "banana"})
        self.assertEqual(permissions.decide(self.root, "edit_file"), "ask")

    def test_env_is_used_when_there_is_no_file(self):
        with mock.patch.dict(os.environ, {"SMARTORCH_PERMISSIONS": '{"web": "deny"}'}):
            self.assertEqual(permissions.decide(self.root, "web_search"), "deny")

    def test_env_restriction_wins_over_repo_allow(self):
        permissions._cache.clear()
        self._write({"web": "allow"})
        with mock.patch.dict(os.environ, {"SMARTORCH_PERMISSIONS": '{"web": "deny"}'}):
            permissions._cache.clear()
            self.assertEqual(permissions.decide(self.root, "web_search"), "deny",
                             "env deny debe ganar: el repo no puede subir permisos")


if __name__ == "__main__":
    unittest.main()
