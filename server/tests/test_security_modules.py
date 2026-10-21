"""Tests para smartorch.security: sast, secrets, deps, binary."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestSecretPatterns(unittest.TestCase):
    def setUp(self):
        from smartorch.security.secrets import SECRET_PATTERNS, scan_file, format_findings, scan_project
        self.patterns = dict(SECRET_PATTERNS)
        self.scan_file = scan_file
        self.format_findings = format_findings
        self.scan_project = scan_project

    def test_aws_access_key_detected(self):
        p = self.patterns["AWS Access Key"]
        self.assertIsNotNone(p.search("AKIAIOSFODNN7EXAMPLE"))

    def test_github_token_detected(self):
        p = self.patterns["GitHub Token"]
        self.assertIsNotNone(p.search("ghp_" + "A" * 36))

    def test_google_api_key_detected(self):
        p = self.patterns["Google API Key"]
        # Pattern: AIza + 35 chars = 39 total
        self.assertIsNotNone(p.search("AIza" + "A" * 35))

    def test_private_key_header_detected(self):
        p = self.patterns["Private Key Header"]
        self.assertIsNotNone(p.search("-----BEGIN RSA PRIVATE KEY-----"))

    def test_jwt_detected(self):
        p = self.patterns["JWT Token"]
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyMTIzIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        self.assertIsNotNone(p.search(jwt))

    def test_generic_password_detected(self):
        p = self.patterns["Generic Password"]
        self.assertIsNotNone(p.search('password = "supersecret123"'))

    def test_no_false_positive_short_password(self):
        p = self.patterns["Generic Password"]
        # password < 8 chars should not match
        self.assertIsNone(p.search('password = "short"'))

    def test_scan_file_finds_secret(self):
        with tempfile.NamedTemporaryFile(suffix=".py", mode="w", delete=False) as f:
            f.write('API_KEY = "AKIAIOSFODNN7EXAMPLE"\n')
            fname = f.name
        try:
            findings = self.scan_file(fname)
            self.assertGreater(len(findings), 0)
            self.assertEqual(findings[0]["type"], "AWS Access Key")
        finally:
            os.unlink(fname)

    def test_scan_file_clean_file(self):
        with tempfile.NamedTemporaryFile(suffix=".py", mode="w", delete=False) as f:
            f.write("def foo():\n    return 42\n")
            fname = f.name
        try:
            findings = self.scan_file(fname)
            self.assertEqual(findings, [])
        finally:
            os.unlink(fname)

    def test_format_findings_no_secrets(self):
        result = {"findings": [], "files_scanned": 10, "total": 0, "summary": {}}
        msg = self.format_findings(result)
        self.assertIn("Sin secretos", msg)

    def test_format_findings_with_secrets(self):
        result = {
            "findings": [{"file": "x.py", "line": 1, "type": "AWS Access Key", "snippet": "AKIA..."}],
            "files_scanned": 5,
            "total": 1,
            "summary": {"AWS Access Key": 1},
        }
        msg = self.format_findings(result)
        self.assertIn("AWS Access Key", msg)


class TestBinaryAnalysis(unittest.TestCase):
    def setUp(self):
        from smartorch.security.binary import (
            file_info, extract_strings, _shannon_entropy, _entropy_note, format_info
        )
        self.file_info = file_info
        self.extract_strings = extract_strings
        self.entropy = _shannon_entropy
        self.entropy_note = _entropy_note
        self.format_info = format_info

    def test_entropy_empty(self):
        self.assertEqual(self.entropy(b""), 0.0)

    def test_entropy_uniform(self):
        # todos iguales → entropía 0
        self.assertAlmostEqual(self.entropy(b"\x00" * 100), 0.0)

    def test_entropy_high(self):
        import os
        random_data = bytes(range(256)) * 4
        e = self.entropy(random_data)
        self.assertGreater(e, 7.0)

    def test_entropy_note_low(self):
        self.assertIn("baja", self.entropy_note(2.0))

    def test_entropy_note_very_high(self):
        self.assertIn("cifrado", self.entropy_note(7.8))

    def test_file_info_pe_magic(self):
        with tempfile.NamedTemporaryFile(suffix=".exe", delete=False) as f:
            f.write(b"MZ" + b"\x00" * 100)
            fname = f.name
        try:
            info = self.file_info(fname)
            self.assertEqual(info["file_type"], "PE (Windows executable)")
            self.assertIn("magic_hex", info)
        finally:
            os.unlink(fname)

    def test_file_info_nonexistent(self):
        info = self.file_info("/nonexistent/path/file.bin")
        self.assertIn("error", info)

    def test_extract_strings_ascii(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"\x00\x00" + b"hello world test" + b"\x00\x00")
            fname = f.name
        try:
            strings = self.extract_strings(fname, min_length=5)
            self.assertTrue(any("hello" in s for s in strings))
        finally:
            os.unlink(fname)

    def test_format_info_error(self):
        msg = self.format_info({"error": "No es un archivo: /foo"})
        self.assertIn("[Binary] Error", msg)

    def test_format_info_ok(self):
        info = {
            "path": "/tmp/x.exe", "file_type": "PE (Windows executable)",
            "size_human": "1.0 KB", "entropy": 5.2,
            "entropy_note": "alta", "magic_hex": "4d5a000000000000",
        }
        msg = self.format_info(info)
        self.assertIn("PE", msg)


class TestSastFormat(unittest.TestCase):
    """Tests de format_findings sin invocar subprocess."""

    def setUp(self):
        from smartorch.security.sast import format_findings
        self.format_findings = format_findings

    def test_no_findings(self):
        result = {"findings": [], "summary": {"high": 0, "medium": 0, "low": 0, "total": 0}, "error": None}
        msg = self.format_findings(result)
        self.assertIn("Sin hallazgos", msg)

    def test_with_findings(self):
        result = {
            "findings": [{"file": "a.py", "line": 10, "severity": "HIGH",
                          "confidence": "HIGH", "issue": "Use of eval", "cwe": "78", "test_id": "B307"}],
            "summary": {"high": 1, "medium": 0, "low": 0, "total": 1},
            "error": None,
        }
        msg = self.format_findings(result)
        self.assertIn("HIGH", msg)
        self.assertIn("CWE-78", msg)

    def test_error_message(self):
        result = {"findings": [], "summary": {}, "error": "bandit no instalado."}
        msg = self.format_findings(result)
        self.assertIn("[SAST] Error", msg)


class TestDepsFormat(unittest.TestCase):
    def setUp(self):
        from smartorch.security.deps import format_findings
        self.format_findings = format_findings

    def test_no_vulns(self):
        py = {"vulnerabilities": [], "summary": {}, "error": None}
        msg = self.format_findings(py)
        self.assertIn("Sin vulnerabilidades", msg)

    def test_error(self):
        py = {"vulnerabilities": [], "summary": {}, "error": "pip-audit no instalado."}
        msg = self.format_findings(py)
        self.assertIn("[Deps Python] Error", msg)

    def test_with_vuln(self):
        py = {
            "vulnerabilities": [{"package": "requests", "version": "2.28.0",
                                  "vuln_id": "GHSA-xyz", "description": "SSRF", "fix_version": "2.31.0"}],
            "summary": {"total": 1, "packages_affected": 1},
            "error": None,
        }
        msg = self.format_findings(py)
        self.assertIn("requests", msg)
        self.assertIn("2.31.0", msg)


class TestSecurityToolSpecs(unittest.TestCase):
    def setUp(self):
        from smartorch.agent.tools import specs_for, SECURITY_ANALYSIS_TOOLS
        self.specs_for = specs_for
        self.security_tools = SECURITY_ANALYSIS_TOOLS

    def test_security_tools_in_pentest_specs(self):
        specs = self.specs_for(pentest=True)
        names = {s["function"]["name"] for s in specs}
        for tool in self.security_tools:
            self.assertIn(tool, names, f"Security tool '{tool}' missing from pentest specs")

    def test_security_tools_not_in_default(self):
        specs = self.specs_for(pentest=False)
        names = {s["function"]["name"] for s in specs}
        for tool in self.security_tools:
            self.assertNotIn(tool, names, f"Security tool '{tool}' should not appear without pentest=True")


if __name__ == "__main__":
    unittest.main()
