import sys
import tempfile
import unittest
from pathlib import Path

from smartorch.agent import processes as P
from smartorch.agent import tools as T


class BackgroundProcessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-proc-"))
        self.sb = T.Sandbox(str(self.root))
        self._cleanup()

    def tearDown(self):
        self._cleanup()

    def _cleanup(self):
        for info in P.running_for(Path(self.root)):
            P.stop(info)

    def _start(self, code: str) -> str:
        out = T.run_command(self.sb, f'"{sys.executable}" -c "{code}"', background=True)
        self.assertTrue(out.ok, out.output)
        infos = P.running_for(Path(self.root))
        self.assertTrue(infos, out.output)
        return infos[-1].id

    def test_start_status_wait_and_output(self):
        pid = self._start("import time; print('hola', flush=True); time.sleep(1.5); print('fin', flush=True)")
        st = T.process_status(self.sb, pid)
        self.assertTrue(st.ok, st.output)
        self.assertIn("hola", st.output)
        self.assertIn(pid, st.output)

        done = T.process_status(self.sb, pid, wait_seconds=5)
        self.assertIn("terminado", done.output)
        self.assertIn("fin", done.output)

    def test_stop_terminates_the_process(self):
        pid = self._start("import time; time.sleep(30)")
        stopped = T.process_stop(self.sb, pid)
        self.assertTrue(stopped.ok, stopped.output)
        self.assertIn("detenido", stopped.output)
        self.assertFalse(P.get(Path(self.root), pid).running())

    def test_unknown_id_is_reported(self):
        out = T.process_status(self.sb, "proc_nope")
        self.assertFalse(out.ok)
        self.assertIn("No hay ningun proceso", out.output)

    def test_processes_are_scoped_to_the_workspace(self):
        pid = self._start("import time; time.sleep(30)")
        other = T.Sandbox(tempfile.mkdtemp(prefix="so-proc-other-"))
        self.assertFalse(T.process_status(other, pid).ok)
        self.assertFalse(T.process_stop(other, pid).ok)

    def test_list_without_id(self):
        out = T.process_status(self.sb)
        self.assertTrue(out.ok)
        self.assertIn("No hay procesos", out.output)


if __name__ == "__main__":
    unittest.main()
