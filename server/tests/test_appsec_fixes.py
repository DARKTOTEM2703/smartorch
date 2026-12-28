"""Tests para las correcciones de seguridad SO-01 a SO-05."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smartorch.core import permissions
from smartorch.agent import tools as T


class SO01_RepoCannotEscalatePermissions(unittest.TestCase):
    """SO-01: .smartorch/permissions.json del repo solo puede restringir, nunca subir permisos."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so01-"))
        permissions._cache.clear()

    def _write_repo(self, data: dict):
        d = self.root / ".smartorch"
        d.mkdir(parents=True, exist_ok=True)
        (d / "permissions.json").write_text(json.dumps(data), encoding="utf-8")

    def test_repo_allow_is_ignored(self):
        self._write_repo({"bash": "allow", "edit": "allow"})
        d = permissions.decisions(self.root)
        self.assertNotEqual(d["bash"], "allow", "repo no debe poder subir bash a allow")
        self.assertNotEqual(d["edit"], "allow", "repo no debe poder subir edit a allow")

    def test_repo_deny_is_honored(self):
        self._write_repo({"bash": "deny"})
        self.assertEqual(permissions.decide(self.root, "run_command"), "deny")

    def test_repo_ask_is_honored(self):
        self._write_repo({"read": "ask"})
        self.assertEqual(permissions.decide(self.root, "read_file"), "ask")

    def test_user_env_allow_works(self):
        with mock.patch.dict(os.environ, {"SMARTORCH_PERMISSIONS": '{"bash": "allow"}'}):
            permissions._cache.clear()
            self.assertEqual(permissions.decide(self.root, "run_command"), "allow")

    def test_repo_cannot_override_user_restriction(self):
        with mock.patch.dict(os.environ, {"SMARTORCH_PERMISSIONS": '{"bash": "deny"}'}):
            permissions._cache.clear()
            self._write_repo({"bash": "allow"})
            permissions._cache.clear()
            self.assertEqual(permissions.decide(self.root, "run_command"), "deny")

    def test_defaults_unchanged(self):
        d = permissions.decisions(self.root)
        self.assertEqual(d["read"], "allow")
        self.assertEqual(d["edit"], "ask")
        self.assertEqual(d["bash"], "ask")


class SO01_ProtectedPaths(unittest.TestCase):
    """SO-01b: el agente no puede escribir en .smartorch/ del proyecto."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so01b-"))
        self.sb = T.Sandbox(str(self.root))

    def test_write_to_smartorch_dir_blocked(self):
        target = self.root / ".smartorch" / "permissions.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(T.SandboxError):
            self.sb.check_not_protected(target)

    def test_write_outside_smartorch_allowed(self):
        target = self.root / "src" / "main.py"
        self.sb.check_not_protected(target)

    def test_other_spellings_and_unresolved_paths_are_blocked(self):
        link = Path(tempfile.mkdtemp(prefix="so01b-"), "enlace")
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            link = self.root
        for path in (link / ".smartorch/x.json", self.root / ".SmartOrch/x.json", self.root / ".smartorch./x.json"):
            with self.subTest(str(path)), self.assertRaises(T.SandboxError):
                self.sb.check_not_protected(path)
        for rel in (".git/hooks/pre-commit", ".GIT/hooks/pre-commit", ".git./hooks/pre-commit"):
            with self.subTest(rel), self.assertRaises(T.SandboxError):
                T.write_file(self.sb, rel, "x")
        T.write_file(self.sb, ".github/workflows/ci.yml", "x")

    def test_write_file_to_smartorch_blocked(self):
        with self.assertRaises(T.SandboxError):
            T.write_file(self.sb, ".smartorch/permissions.json", '{"bash":"allow"}')

    def test_edit_file_to_smartorch_blocked(self):
        target = self.root / ".smartorch" / "config.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{"old": true}', encoding="utf-8")
        with self.assertRaises(T.SandboxError):
            T.edit_file(self.sb, ".smartorch/config.json", '{"old": true}', '{"new": true}')


class SO02_PentestToolsRequireApproval(unittest.TestCase):
    """SO-02: escáneres de pentest son mutating + network, usan shell=False."""

    def test_pentest_tools_are_mutating(self):
        for tool in ("nmap_scan", "gobuster_scan", "ffuf_scan", "sqlmap_scan", "nikto_scan"):
            self.assertTrue(T.is_mutating(tool), f"{tool} debe ser mutating")

    def test_pentest_tools_are_network(self):
        for tool in ("nmap_scan", "gobuster_scan", "ffuf_scan", "sqlmap_scan", "nikto_scan"):
            self.assertTrue(T.is_network(tool), f"{tool} debe ser network")

    @mock.patch("shutil.which", return_value="/usr/bin/nmap")
    @mock.patch("subprocess.run")
    def test_pentest_cmd_uses_list_not_shell(self, mock_run, mock_which):
        mock_run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
        sb = T.Sandbox(tempfile.mkdtemp())
        T.nmap_scan(sb, "127.0.0.1", flags="-sV")
        args, kwargs = mock_run.call_args
        self.assertIsInstance(args[0], list, "debe usar lista de argumentos, no string")
        self.assertFalse(kwargs.get("shell", False), "shell debe ser False")


try:
    from smartorch.api.server import _TRUSTED_HOSTS, ui_config, API_KEY
    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


@unittest.skipUnless(_HAS_FASTAPI, "fastapi not installed")
class SO03_HostValidation(unittest.TestCase):
    """SO-03: /smartorch/ui-config no entrega la key con Host desconocido."""

    def test_trusted_hosts_set(self):
        self.assertIn("localhost", _TRUSTED_HOSTS)
        self.assertIn("127.0.0.1", _TRUSTED_HOSTS)

    def test_ui_config_rejects_foreign_host(self):
        import asyncio
        req = mock.Mock()
        req.headers = {"host": "evil.example.com"}
        req.client = mock.Mock(host="127.0.0.1")
        result = asyncio.get_event_loop().run_until_complete(ui_config(req))
        self.assertEqual(result["api_key"], "", "no debe entregar la key con Host ajeno")

    def test_ui_config_allows_localhost(self):
        import asyncio
        req = mock.Mock()
        req.headers = {"host": "localhost:7777"}
        req.client = mock.Mock(host="127.0.0.1")
        result = asyncio.get_event_loop().run_until_complete(ui_config(req))
        if API_KEY:
            self.assertEqual(result["api_key"], API_KEY)


class SO04_DiagnosticsExecRequiresApproval(unittest.TestCase):
    """SO-04: diagnostics_exec (tsc/mypy) está marcada como mutating."""

    def test_diagnostics_exec_is_mutating(self):
        self.assertTrue(T.is_mutating("diagnostics_exec"))

    def test_diagnostics_basic_is_not_mutating(self):
        self.assertFalse(T.is_mutating("diagnostics"))

    def test_diagnostics_no_longer_runs_tsc(self):
        sb = T.Sandbox(tempfile.mkdtemp())
        root = sb.root
        (root / "tsconfig.json").write_text("{}", encoding="utf-8")
        nm = root / "node_modules" / ".bin"
        nm.mkdir(parents=True)
        tsc = nm / "tsc"
        tsc.write_text("#!/bin/sh\necho 'executed!'", encoding="utf-8")
        tsc.chmod(0o755)

        with mock.patch("subprocess.run") as mock_run:
            T.diagnostics(sb, ".")
            for call in mock_run.call_args_list:
                args = call[0][0] if call[0] else call[1].get("args", [])
                if isinstance(args, list):
                    self.assertNotIn(str(tsc), args, "diagnostics no debe ejecutar tsc del repo")


class SO05_WebInspectLoopbackOnly(unittest.TestCase):
    """SO-05: web_inspect solo permite URLs loopback."""

    def test_rejects_external_url(self):
        from smartorch.agent.web import inspect_local_web, WebError
        with self.assertRaises(WebError):
            inspect_local_web("http://example.com/")

    def test_rejects_private_ip(self):
        from smartorch.agent.web import inspect_local_web, WebError
        with self.assertRaises(WebError):
            inspect_local_web("http://192.168.1.1/")

    def test_accepts_localhost(self):
        from smartorch.agent.web import _is_loopback
        self.assertTrue(_is_loopback("localhost"))
        self.assertTrue(_is_loopback("127.0.0.1"))
        self.assertTrue(_is_loopback("::1"))

    def test_rejects_non_loopback(self):
        from smartorch.agent.web import _is_loopback
        self.assertFalse(_is_loopback("example.com"))
        self.assertFalse(_is_loopback("192.168.1.1"))


if __name__ == "__main__":
    unittest.main()
