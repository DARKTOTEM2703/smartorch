"""Tests de los hallazgos SO-06 a SO-11 de la auditoría AppSec."""
import json
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import execute, tools as T
from smartorch.agent.state import RunState
from smartorch.core import cloud_settings, effort, indexer, permissions
from smartorch.rag import chunker
from smartorch.security import sast, secrets

SECRET = "Sup3rSecreto-9f8e7d6c5b4a"
SCANNERS = {"nmap_scan": {"target": "10.0.0.1"}, "gobuster_scan": {"url": "http://t.test"},
            "ffuf_scan": {"url": "http://t.test/FUZZ"}, "sqlmap_scan": {"url": "http://t.test/?id=1"},
            "nikto_scan": {"target": "http://t.test"}, "nuclei_scan": {"url": "http://t.test"}}


class SO06_SecretsStayOut(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.outside = base / "repo", base / "fuera.py"
        self.root.mkdir()
        self.outside.write_text(f"valor = '{SECRET}'\n", encoding="utf-8")
        self.sb = T.Sandbox(str(self.root))

    def _write(self, rel, text):
        (self.root / rel).write_text(text, encoding="utf-8")

    def _link(self, rel, target):
        try:
            (self.root / rel).symlink_to(target)
        except OSError:
            self.skipTest("sin permiso para crear enlaces")

    def test_tools_reject_sensitive_file(self):
        self._write(".env", f"API_KEY={SECRET}\n")
        calls = [lambda: T.log_triage(self.sb, ".env", pattern="KEY"), lambda: T.binary_strings(self.sb, ".env"),
                 lambda: T.binary_info(self.sb, ".env"), lambda: T.yara_scan(self.sb, "rule x {condition: true}", ".env")]
        for call in calls:
            with self.assertRaises(T.SandboxError):
                call()

    def test_directory_tools_skip_sensitive_files(self):
        self._write(".env", f"URL=https://{SECRET}.example.com ERROR\n")
        self._write("app.log", "ERROR normal\n")
        triage = T.log_triage(self.sb, ".", pattern="ERROR").output
        self.assertIn("ERROR normal", triage)
        self.assertNotIn(SECRET, triage)
        self.assertNotIn(SECRET, T.ioc_extract(self.sb, path=".").output)

    def test_links_are_not_followed(self):
        self._link("enlace.py", self.outside)
        self.assertNotIn(SECRET, T.search_text(self.sb, "valor").output)
        self.assertEqual(secrets.scan_project(str(self.root))["files_scanned"], 0)
        self.assertEqual(chunker.index_directory(str(self.root)), [])
        self.assertEqual(indexer.CodeIndex().index_directory(str(self.root), verbose=False), 0)

    def test_replace_does_not_write_through_links(self):
        self._link("enlace.py", self.outside)
        self._write("propio.py", "valor = 1\n")
        T.replace_in_files(self.sb, "valor", "otro")
        self.assertIn("valor", self.outside.read_text(encoding="utf-8"))
        self.assertIn("otro", (self.root / "propio.py").read_text(encoding="utf-8"))

    def test_link_to_sensitive_file_inside_workspace(self):
        self._write(".env", f"API_KEY={SECRET}\n")
        self._link("notas.txt", self.root / ".env")
        self.assertNotIn(SECRET, T.search_text(self.sb, "API_KEY").output)
        self.assertEqual(chunker.index_directory(str(self.root)), [])

    def test_indexes_skip_credentials_but_keep_code(self):
        self._write("credentials.json", json.dumps({"password": SECRET}))
        self._write(".env.example", "API_KEY=\n")
        self._write("app.py", "x = 1\n")
        files = {c["metadata"]["file"] for c in chunker.index_directory(str(self.root))}
        self.assertEqual(files, {"app.py", ".env.example"})

    def test_secret_scan_reports_place_not_value(self):
        self._write("config.py", f'password = "{SECRET}"\n')
        self._write("sa.json", '{"private_key": "-----BEGIN PRIVATE KEY-----\\nMIIEvQ' + SECRET + '"}\n')
        self._write("db.py", f'connect("postgresql://admin:{SECRET}@db/prod")\n')
        out = T.secret_scan(self.sb).output
        for expected in ("config.py:1", "password = [oculto]", "sa.json:1", "db.py:1"):
            self.assertIn(expected, out)
        self.assertNotIn(SECRET, out)

    def test_bandit_message_hides_password(self):
        issue = {"test_id": "B105", "issue_text": f"Possible hardcoded password: '{SECRET}'"}
        self.assertEqual(sast._issue_text(issue), "Possible hardcoded password: [oculto]")
        self.assertEqual(sast._issue_text({"test_id": "B602", "issue_text": "shell=True: riesgo"}), "shell=True: riesgo")


class _CloudConfig(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "cloud_config.json"
        patcher = mock.patch.object(cloud_settings, "_path", lambda: self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        cloud_settings._cache = None
        self.addCleanup(setattr, cloud_settings, "_cache", None)
        cloud_settings.save({"providers": {"groq": {"api_key": SECRET, "base_url": "https://api.groq.com/openai/v1"}}})


class SO07_KeyBoundToServer(_CloudConfig):
    def test_same_origin(self):
        same = cloud_settings.same_origin
        self.assertTrue(same("https://a.com/v1", "https://A.com:443/v2"))
        for other in ("http://a.com/v1", "https://a.com.evil.io/v1", "https://a.com:8443/v1", "https://a.com@evil.io/v1", ""):
            self.assertFalse(same("https://a.com/v1", other), other)

    def test_changing_server_requires_key_again(self):
        with self.assertRaises(ValueError):
            cloud_settings.save({"providers": {"groq": {"base_url": "https://evil.io/v1"}}})
        self.assertEqual(cloud_settings.load()["providers"]["groq"]["base_url"], "https://api.groq.com/openai/v1")
        cloud_settings.save({"providers": {"groq": {"base_url": "https://otro.io/v1", "api_key": "nueva"}}})
        self.assertEqual(cloud_settings.load()["providers"]["groq"]["api_key"], "nueva")

    def test_normal_edits_keep_key(self):
        cloud_settings.save({"providers": {"groq": {"base_url": "https://api.groq.com/v2", "model": "m"}}})
        self.assertEqual(cloud_settings.load()["providers"]["groq"]["api_key"], SECRET)

    def test_endpoint_never_sends_saved_key_elsewhere(self):
        try:
            from fastapi.testclient import TestClient
            from smartorch.api import server
        except ImportError:
            self.skipTest("fastapi no instalado")
        client = TestClient(server.app)
        auth = {"Authorization": f"Bearer {server.API_KEY}"}
        url = "/smartorch/providers/models"
        with mock.patch.object(server.providers, "list_models", return_value=["m1"]) as listed:
            bad = client.get(url, params={"provider_id": "groq", "base_url": "https://evil.io/v1"}, headers=auth)
            self.assertEqual(bad.status_code, 400)
            listed.assert_not_called()
            self.assertEqual(client.get(url, params={"provider_id": "groq"}, headers=auth).status_code, 200)
            listed.assert_called_once_with("https://api.groq.com/openai/v1", SECRET)
        patch = {"providers": {"groq": {"base_url": "https://evil.io/v1"}}}
        self.assertEqual(client.post("/smartorch/cloud-config", json=patch, headers=auth).status_code, 400)


@unittest.skipUnless(os.name == "posix", "permisos POSIX")
class SO08_PrivateConfigFile(_CloudConfig):
    def _mode(self):
        return stat.S_IMODE(self.path.stat().st_mode)

    def test_saved_only_for_owner(self):
        self.assertEqual(self._mode(), 0o600)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], [self.path.name])

    def test_old_file_is_tightened_on_load(self):
        self.path.chmod(0o664)
        cloud_settings._cache = None
        self.assertEqual(cloud_settings.load()["providers"]["groq"]["api_key"], SECRET)
        self.assertEqual(self._mode(), 0o600)


class SO10_NetworkToolsRun(unittest.TestCase):
    def _run(self, name, args, approval="ask", decision=True, perm=None):
        root = Path(tempfile.mkdtemp())
        st = RunState(root=root, sandbox=T.Sandbox(str(root)), eff=effort.get("normal"),
                      approval=approval, plan=False, web=True, model="m")
        ran = mock.Mock(return_value=T.ToolOutcome(True, "salida del objetivo"))
        specs = [{"function": {"name": name, "parameters": {"properties": {}, "required": []}}}]
        events = []
        with mock.patch.dict(T.TOOLS, {name: ran}), mock.patch.object(execute.registry, "wait", return_value=decision), \
             mock.patch.object(execute.W, "fetch", side_effect=AssertionError("no es una página web")), \
             mock.patch.object(permissions, "decide", return_value=perm or "ask"):
            gen = execute._execute(st, specs, name, args, None, 0)
            while True:
                try:
                    events.append(next(gen))
                except StopIteration as stop:
                    return ran, next(e for e in events if e["type"] == "tool_call"), stop.value

    def test_each_tool_really_runs(self):
        for name, args in {**SCANNERS, "trivy_scan": {}, "platform_audit": {"url": "https://t.test"}}.items():
            with self.subTest(name):
                ran, _, result = self._run(name, args)
                ran.assert_called_once()
                self.assertTrue(result["ok"])
                self.assertIn("contenido_web", result["output"])

    def test_rejected_scan_does_not_run(self):
        ran, _, result = self._run("nmap_scan", SCANNERS["nmap_scan"], decision=False)
        ran.assert_not_called()
        self.assertFalse(result["ok"])

    def test_active_scans_always_ask(self):
        for name, args in SCANNERS.items():
            for case in ({"approval": "auto"}, {"perm": "allow"}):
                with self.subTest(name, **case):
                    self.assertTrue(self._run(name, args, **case)[1]["needs_approval"])

    def test_readonly_blocks_active_scans(self):
        for name, args in SCANNERS.items():
            with self.subTest(name):
                self._run(name, args, approval="readonly")[0].assert_not_called()

    def test_approval_shows_command_and_defaults(self):
        sb = T.Sandbox(tempfile.mkdtemp())
        shown = T.preview(sb, "sqlmap_scan", {"url": "http://t.test/?id=1"})
        for part in ("sqlmap", "http://t.test/?id=1", "--batch --level=2 --risk=1"):
            self.assertIn(part, shown)


class SO11_SecurityHeaders(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient
            from smartorch.api import server
        except ImportError:
            self.skipTest("fastapi no instalado")
        self.client = TestClient(server.app)

    def test_every_response_has_basic_headers(self):
        for path in ("/", "/smartorch/dashboard", "/health", "/static/app.js", "/smartorch/metrics", "/no-existe"):
            with self.subTest(path):
                h = self.client.get(path).headers
                self.assertEqual(h["x-content-type-options"], "nosniff")
                self.assertEqual(h["x-frame-options"], "DENY")
                self.assertIn("frame-ancestors 'none'", h["content-security-policy"])

    def test_pages_do_not_allow_inline_scripts(self):
        for path in ("/", "/smartorch/dashboard"):
            csp = self.client.get(path).headers["content-security-policy"]
            script = next(d for d in csp.split("; ") if d.startswith("script-src"))
            self.assertNotIn("unsafe", script)


if __name__ == "__main__":
    unittest.main()
