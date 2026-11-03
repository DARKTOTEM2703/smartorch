import tempfile
import unittest
from pathlib import Path

from smartorch.agent import checkpoints
from smartorch.agent import tools as T
from smartorch.agent.snapshot import _snapshot_file, _take_snapshot
from smartorch.agent.state import RunState
from smartorch.core import effort

ORIGINAL = "def hola():\n    return 1\n"


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-cp-"))
        (self.root / "app.py").write_text(ORIGINAL, encoding="utf-8")
        self.sb = T.Sandbox(str(self.root))
        self.st = RunState(root=self.root, sandbox=self.sb, eff=effort.get("normal"),
                           approval="ask", plan=False, web=False, model="x")
        _take_snapshot(self.st)
        _snapshot_file(self.st, self.root / "app.py")
        (self.root / "app.py").write_text("roto", encoding="utf-8")
        self.created = self.root / "nuevo.py"
        self.created.write_text("basura", encoding="utf-8")
        self.st.created.add(self.created)
        self.st.edited.add("app.py")
        self.cid = checkpoints.save(self.root, self.st)

    def test_save_creates_a_listable_checkpoint(self):
        self.assertTrue(self.cid)
        items = checkpoints.list_all(self.root)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], self.cid)
        self.assertIn("app.py", [f["rel"] for f in items[0]["files"]])
        self.assertIn("nuevo.py", items[0]["created"])

    def test_undo_restores_originals_and_removes_created(self):
        (self.root / "app.py").write_text("otra cosa", encoding="utf-8")
        user_file = self.root / "del_usuario.py"
        user_file.write_text("mia", encoding="utf-8")
        res = checkpoints.undo(self.root)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), ORIGINAL)
        self.assertFalse(self.created.exists())
        self.assertTrue(user_file.exists())  # no era del agente: se respeta

    def test_undo_twice_fails(self):
        self.assertTrue(checkpoints.undo(self.root)["ok"])
        second = checkpoints.undo(self.root)
        self.assertFalse(second["ok"])
        self.assertIn("ya se deshizo", second["error"])

    def test_undo_specific_checkpoint(self):
        second = checkpoints.save(self.root, self.st)
        self.assertTrue(second)
        res = checkpoints.undo(self.root, second)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["id"], second)
        # el primero sigue disponible
        self.assertFalse(next(m for m in checkpoints.list_all(self.root) if m["id"] == self.cid).get("undone", False))

    def test_no_checkpoints_returns_clear_error(self):
        other = Path(tempfile.mkdtemp(prefix="so-cp-vacio-"))
        res = checkpoints.undo(other)
        self.assertFalse(res["ok"])
        self.assertIn("no hay checkpoints", res["error"])


if __name__ == "__main__":
    unittest.main()
