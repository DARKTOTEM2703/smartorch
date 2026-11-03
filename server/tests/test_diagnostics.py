import tempfile
import unittest
from pathlib import Path

from smartorch.agent import tools as T


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-diag-"))
        self.sb = T.Sandbox(str(self.root))

    def test_clean_file_has_no_errors(self):
        (self.root / "ok.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        out = T.diagnostics(self.sb, "ok.py")
        self.assertTrue(out.ok, out.output)
        self.assertIn("Sin errores", out.output)

    def test_broken_python_is_reported(self):
        (self.root / "roto.py").write_text("def f(:\n    return 1\n", encoding="utf-8")
        out = T.diagnostics(self.sb, "roto.py")
        self.assertFalse(out.ok)
        self.assertIn("roto.py", out.output)

    def test_folder_scan_finds_broken_files(self):
        (self.root / "bien.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / "mal.py").write_text("def f(:\n", encoding="utf-8")
        out = T.diagnostics(self.sb, ".")
        self.assertFalse(out.ok)
        self.assertIn("mal.py", out.output)
        self.assertNotIn("bien.py", out.output)


if __name__ == "__main__":
    unittest.main()
