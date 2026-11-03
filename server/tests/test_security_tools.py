import json
import tempfile
import unittest
from pathlib import Path

from smartorch.agent import tools as T


class SecurityToolTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-sec-"))
        self.sb = T.Sandbox(str(self.root))

    def test_ioc_extract_from_text(self):
        sha = "a" * 64
        text = (f"IP 1.2.3.4, dominio evil.example.com, url http://evil.example.com/x, "
                f"hash {sha}, CVE-2024-1234, tecnica T1059.001")
        out = T.ioc_extract(self.sb, text=text)
        self.assertTrue(out.ok, out.output)
        for needle in ("1.2.3.4", "evil.example.com", "http://evil.example.com/x", sha,
                       "CVE-2024-1234", "T1059.001"):
            self.assertIn(needle, out.output)

    def test_ioc_extract_from_file(self):
        (self.root / "notas.txt").write_text("contacto: bad@evil.com\n", encoding="utf-8")
        out = T.ioc_extract(self.sb, path="notas.txt")
        self.assertTrue(out.ok)
        self.assertIn("bad@evil.com", out.output)

    def test_log_triage_summarises_severities_and_ips(self):
        (self.root / "app.log").write_text(
            "2026-01-01 ERROR failed login from 1.2.3.4\n"
            "2026-01-01 INFO ok\n"
            "2026-01-01 CRITICAL denied 5.6.7.8\n"
            "2026-01-01 failed again from 1.2.3.4\n",
            encoding="utf-8")
        out = T.log_triage(self.sb, "app.log", pattern="failed")
        self.assertTrue(out.ok, out.output)
        self.assertIn("ERROR=1", out.output)
        self.assertIn("CRITICAL=1", out.output)
        self.assertIn("1.2.3.4", out.output)
        self.assertIn("failed", out.output)

    def test_security_report_markdown(self):
        out = T.security_report(self.sb, "Auditoria web", scope="app.example.com", findings=[
            {"title": "XSS reflejado", "severity": "high", "asset": "/buscar",
             "evidence": "?q=<script>", "impact": "robo de sesion", "remediation": "escapar salida",
             "mitre": "T1059.007", "cwe": "CWE-79", "cvss": "6.1"},
            {"title": "Cabecera HSTS ausente", "severity": "low", "remediation": "anadir Strict-Transport-Security"},
        ])
        self.assertTrue(out.ok, out.output)
        self.assertTrue(out.file.startswith("security-reports/"))
        content = (self.root / out.file).read_text(encoding="utf-8")
        self.assertIn("# Auditoria web", content)
        self.assertIn("high: 1", content)
        self.assertIn("XSS reflejado", content)
        self.assertIn("escapar salida", content)

    def test_security_report_json(self):
        out = T.security_report(self.sb, "Informe", findings=[
            {"title": "Secreto expuesto", "severity": "critical", "evidence": "AWS_KEY=..."},
        ], format="json", path="reportes/seguridad.json")
        self.assertTrue(out.ok, out.output)
        data = json.loads((self.root / out.file).read_text(encoding="utf-8"))
        self.assertEqual(data["summary"]["critical"], 1)
        self.assertEqual(data["findings"][0]["title"], "Secreto expuesto")

    def test_security_report_cannot_escape_the_workspace(self):
        out = T.security_report(self.sb, "x", path="../fuera.md")
        self.assertFalse(out.ok)
        self.assertIn("fuera del workspace", out.output)


if __name__ == "__main__":
    unittest.main()
