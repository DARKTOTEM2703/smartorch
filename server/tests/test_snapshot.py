"""
_rollback() deshace un intento fallido borrando lo que no estaba en el snapshot original.
Sin snapshot (snapshot_paths is None) no hay "antes" al que volver: tratarlo como snapshot
vacio borraria cualquier archivo real del proyecto que no se haya tocado nunca. Bug real
encontrado el 2026-11-03: la escalada a esfuerzo maximo llamaba a _rollback() sin haber
tomado nunca un snapshot (porque el edit_file que iba a disparar el snapshot fue rechazado
antes de ejecutarse), y eso borraba el proyecto completo del usuario.
"""
import tempfile
import unittest
from pathlib import Path

from smartorch.agent import tools as T
from smartorch.agent.snapshot import _rollback, _snapshot_file, _take_snapshot
from smartorch.agent.state import RunState
from smartorch.core import effort as effort_mod


class RollbackSafetyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-snap-"))
        (self.root / "app.py").write_text("def hola():\n    return 1\n", encoding="utf-8")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test_app.py").write_text("assert 1\n", encoding="utf-8")

    def _state(self) -> RunState:
        return RunState(root=self.root, sandbox=T.Sandbox(str(self.root)), eff=effort_mod.get("normal"),
                        approval="ask", plan=False, web=False, model="x")

    def test_rollback_without_a_snapshot_touches_nothing(self):
        st = self._state()
        self.assertIsNone(st.snapshot_paths)  # nunca se tomo snapshot: nada se habia editado aun
        touched = _rollback(st)
        self.assertEqual(touched, 0)
        self.assertTrue((self.root / "app.py").exists())
        self.assertTrue((self.root / "tests" / "test_app.py").exists())
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "def hola():\n    return 1\n")

    def test_rollback_with_a_snapshot_restores_edits_and_removes_new_files(self):
        st = self._state()
        _take_snapshot(st)
        _snapshot_file(st, self.root / "app.py")   # el agente copia el archivo antes de editarlo
        (self.root / "app.py").write_text("roto", encoding="utf-8")
        (self.root / "nuevo.py").write_text("basura", encoding="utf-8")
        st.created.add(self.root / "nuevo.py")  # lo creó el agente
        touched = _rollback(st)
        self.assertGreaterEqual(touched, 2)
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "def hola():\n    return 1\n")
        self.assertFalse((self.root / "nuevo.py").exists())

    def test_rollback_leaves_user_files_created_during_the_run(self):
        st = self._state()
        _take_snapshot(st)
        _snapshot_file(st, self.root / "app.py")
        (self.root / "app.py").write_text("roto", encoding="utf-8")
        (self.root / "notas_del_usuario.py").write_text("mia", encoding="utf-8")
        _rollback(st)
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "def hola():\n    return 1\n")
        self.assertTrue((self.root / "notas_del_usuario.py").exists())


if __name__ == "__main__":
    unittest.main()
