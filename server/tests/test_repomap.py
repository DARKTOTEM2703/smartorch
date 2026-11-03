import tempfile
import unittest
from pathlib import Path

from smartorch.core import codegraph


class RepoMapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-map-"))
        (self.root / "core.py").write_text(
            "def hot(x):\n    return x * 2\n\n\nclass Engine:\n    def run(self):\n        return hot(1)\n",
            encoding="utf-8")
        (self.root / "a.py").write_text(
            "from core import hot\n\n\ndef a():\n    return hot(2)\n", encoding="utf-8")
        (self.root / "b.py").write_text(
            "from core import hot\n\n\ndef b():\n    return hot(3)\n", encoding="utf-8")

    def test_map_includes_hot_symbols(self):
        text = codegraph.repo_map(str(self.root), "", 4000)
        self.assertIn("core.py", text)
        self.assertIn("hot", text)
        self.assertIn("class Engine", text)

    def test_budget_is_respected(self):
        text = codegraph.repo_map(str(self.root), "", 120)
        self.assertLessEqual(len(text), 160)

    def test_query_boosts_mentioned_files(self):
        text = codegraph.repo_map(str(self.root), "revisa b.py", 4000)
        self.assertIn("b.py", text)

    def test_empty_project_returns_empty(self):
        empty = Path(tempfile.mkdtemp(prefix="so-map-empty-"))
        self.assertEqual(codegraph.repo_map(str(empty), "", 4000), "")


if __name__ == "__main__":
    unittest.main()
