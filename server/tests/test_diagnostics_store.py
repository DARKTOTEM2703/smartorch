import tempfile
import unittest
from pathlib import Path

from smartorch.core import diagnostics_store


class DiagnosticsStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-lsp-"))
        diagnostics_store.clear(self.root)

    def tearDown(self):
        diagnostics_store.clear(self.root)

    def test_save_and_format_errors(self):
        n = diagnostics_store.save(self.root, [
            {"file": "app.py", "severity": "error", "message": "undefined name 'x'", "line": 3, "character": 5, "source": "pyright"},
            {"file": "app.py", "severity": "warning", "message": "unused import", "line": 1, "character": 1},
        ])
        self.assertEqual(n, 2)
        text = diagnostics_store.format_for(self.root, ".")
        self.assertIn("1 error(es)", text)
        self.assertIn("ERROR app.py:3:5 undefined name 'x' [pyright]", text)
        self.assertIn("WARN  app.py:1:1 unused import", text)

    def test_filter_by_file_and_folder(self):
        diagnostics_store.save(self.root, [
            {"file": "src/a.ts", "severity": "error", "message": "e1", "line": 1, "character": 1},
            {"file": "src/b.ts", "severity": "error", "message": "e2", "line": 1, "character": 1},
            {"file": "otro.ts", "severity": "error", "message": "e3", "line": 1, "character": 1},
        ])
        self.assertIn("e1", diagnostics_store.format_for(self.root, "src/a.ts"))
        self.assertNotIn("e2", diagnostics_store.format_for(self.root, "src/a.ts"))
        folder = diagnostics_store.format_for(self.root, "src")
        self.assertIn("e1", folder)
        self.assertIn("e2", folder)
        self.assertNotIn("e3", folder)

    def test_no_data_returns_none(self):
        self.assertIsNone(diagnostics_store.format_for(self.root))

    def test_old_diagnostics_are_ignored(self):
        diagnostics_store.save(self.root, [{"file": "a.py", "severity": "error", "message": "x", "line": 1, "character": 1}])
        self.assertIsNone(diagnostics_store.format_for(self.root, ".", max_age=-1))

    def test_warnings_only_is_ok(self):
        diagnostics_store.save(self.root, [{"file": "a.py", "severity": "warning", "message": "w", "line": 1, "character": 1}])
        text = diagnostics_store.format_for(self.root, ".")
        self.assertNotIn("ERROR ", text)
        self.assertIn("WARN", text)


if __name__ == "__main__":
    unittest.main()
