import tempfile
import unittest
from pathlib import Path

from smartorch.agent import parsing
from smartorch.agent import tools as T


class ApplyPatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-patch-"))
        (self.root / "app.py").write_text("def hola():\n    return 1\n", encoding="utf-8")
        self.sb = T.Sandbox(str(self.root))

    def patch(self, body: str) -> T.ToolOutcome:
        return T.apply_patch(self.sb, "*** Begin Patch\n" + body + "*** End Patch\n")

    def test_add_file(self):
        out = self.patch("*** Add File: sub/nuevo.py\n+def adios():\n+    return 2\n")
        self.assertTrue(out.ok, out.output)
        self.assertEqual((self.root / "sub" / "nuevo.py").read_text(encoding="utf-8"),
                         "def adios():\n    return 2\n")
        self.assertIn("sub/nuevo.py", out.files)

    def test_update_with_context(self):
        out = self.patch("*** Update File: app.py\n@@\n def hola():\n-    return 1\n+    return 2\n")
        self.assertTrue(out.ok, out.output)
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"),
                         "def hola():\n    return 2\n")

    def test_multiple_files_and_hunks(self):
        (self.root / "otro.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
        out = self.patch(
            "*** Update File: app.py\n@@\n def hola():\n-    return 1\n+    return 5\n"
            "*** Update File: otro.py\n@@\n-A = 1\n+A = 10\n@@\n-B = 2\n+B = 20\n"
        )
        self.assertTrue(out.ok, out.output)
        self.assertIn("return 5", (self.root / "app.py").read_text(encoding="utf-8"))
        self.assertEqual((self.root / "otro.py").read_text(encoding="utf-8"), "A = 10\nB = 20\n")

    def test_delete_file(self):
        out = self.patch("*** Delete File: app.py\n")
        self.assertTrue(out.ok, out.output)
        self.assertFalse((self.root / "app.py").exists())

    def test_pure_insertion_with_context(self):
        (self.root / "x.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
        out = self.patch("*** Update File: x.py\n@@\n A = 1\n+C = 3\n")
        self.assertTrue(out.ok, out.output)
        self.assertEqual((self.root / "x.py").read_text(encoding="utf-8"), "A = 1\nC = 3\nB = 2\n")

    def test_patch_is_atomic_when_a_later_file_fails(self):
        (self.root / "otro.py").write_text("A = 1\n", encoding="utf-8")
        out = self.patch(
            "*** Update File: app.py\n@@\n-    return 1\n+    return 8\n"
            "*** Update File: otro.py\n@@\n-    return 99\n+    return 9\n"
        )
        self.assertFalse(out.ok)
        self.assertIn("return 1", (self.root / "app.py").read_text(encoding="utf-8"))
        self.assertIn("A = 1", (self.root / "otro.py").read_text(encoding="utf-8"))

    def test_context_mismatch_fails_without_writing(self):
        out = self.patch("*** Update File: app.py\n@@\n-    return 99\n+    return 3\n")
        self.assertFalse(out.ok)
        self.assertIn("no encontre el contexto", out.output)
        self.assertIn("return 1", (self.root / "app.py").read_text(encoding="utf-8"))

    def test_cannot_escape_the_workspace(self):
        out = self.patch("*** Add File: ../fuera.py\n+x\n")
        self.assertFalse(out.ok)
        self.assertIn("fuera del workspace", out.output)

    def test_sensitive_files_are_refused(self):
        out = self.patch("*** Add File: .env\n+SECRET=1\n")
        self.assertFalse(out.ok)
        self.assertIn("secretos", out.output)

    def test_preview_shows_the_diff_without_writing(self):
        preview = T.preview_apply_patch(self.sb, "*** Begin Patch\n*** Update File: app.py\n@@\n-    return 1\n+    return 7\n*** End Patch")
        self.assertIn("-    return 1", preview)
        self.assertIn("+    return 7", preview)
        self.assertIn("return 1", (self.root / "app.py").read_text(encoding="utf-8"))

    def test_patch_paths_lists_files(self):
        paths = T.patch_paths("*** Begin Patch\n*** Add File: a.py\n+x\n*** Delete File: b.py\n*** End Patch")
        self.assertEqual(paths, ["a.py", "b.py"])


class PatchParsingTests(unittest.TestCase):
    def test_patch_written_as_text_is_detected(self):
        content = "Voy a aplicar esto:\n*** Begin Patch\n*** Add File: x.py\n+print(1)\n*** End Patch\nListo."
        calls = parsing._calls_from_patch_text(content)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "apply_patch")
        self.assertIn("*** Add File: x.py", calls[0]["args"]["patch"])

    def test_search_replace_blocks_are_detected(self):
        content = ("app.py\n```python\n<<<<<<< SEARCH\n    return 1\n=======\n    return 2\n>>>>>>> REPLACE\n```")
        calls = parsing._calls_from_search_replace(content)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "edit_file")
        self.assertEqual(calls[0]["args"]["path"], "app.py")
        self.assertEqual(calls[0]["args"]["old_text"], "    return 1")
        self.assertEqual(calls[0]["args"]["new_text"], "    return 2")

    def test_search_replace_without_path_is_ignored(self):
        content = "<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE"
        self.assertEqual(parsing._calls_from_search_replace(content), [])


if __name__ == "__main__":
    unittest.main()
