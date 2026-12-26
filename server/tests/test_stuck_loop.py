"""El agente se detiene cuando el modelo se atasca, y reconoce cuando ya terminó."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import chat as agent_chat
from smartorch.agent import loop
from smartorch.agent.state import STUCK_STEPS, STUCK_STEPS_AFTER
from smartorch.core import datadir

BAD = ("edit_file", {"path": "calc.py", "old_text": "no existe", "new_text": "x"})
FIX = ("edit_file", {"path": "calc.py", "old_text": "return a * b", "new_text": "return a / b"})
READ = ("read_file", {"path": "calc.py"})
TEST = ("run_tests", {})


class StuckLoopTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-stuck-")
        Path(self.root, "calc.py").write_text("def divide(a, b):\n    return a * b\n", encoding="utf-8")
        Path(self.root, "test_calc.py").write_text(
            "import unittest\nfrom calc import divide\n\n\nclass T(unittest.TestCase):\n"
            "    def test_divide(self):\n        self.assertEqual(divide(6, 3), 2)\n", encoding="utf-8")
        for p in (mock.patch.object(datadir, "DATA_DIR", tempfile.mkdtemp(prefix="so-stuck-data-")),
                  mock.patch.object(agent_chat, "_chat_json", return_value=""),
                  mock.patch.object(loop.CR, "_ollama_chat", return_value=""),
                  mock.patch.object(loop.analysis, "get_profile", side_effect=RuntimeError("sin analisis"))):
            p.start()
            self.addCleanup(p.stop)

    def play(self, script, then, effort="normal"):
        """`script` guiona los primeros pasos; después el modelo repite `then` para siempre."""
        self.calls, self.seen = 0, []
        script = list(script)

        def model(_m, messages, *a, **k):
            self.calls += 1
            self.seen.append([dict(m) for m in messages])
            step = script.pop(0) if script else then
            if isinstance(step, str):
                return {"role": "assistant", "content": step}
            return {"role": "assistant", "content": "",
                    "tool_calls": [{"function": {"name": step[0], "arguments": dict(step[1])}}]}

        with mock.patch.object(loop, "_chat", model):
            events = list(loop.run([{"role": "user", "content": "Los tests fallan. Arregla el bug de calc.py"}],
                                   self.root, approval="auto", effort=effort))
        finals = [e for e in events if e["type"] == "final" and "agent" not in e]
        return finals, events

    def test_stops_early_and_says_so(self):
        finals, _ = self.play([], BAD)
        self.assertEqual(self.calls, STUCK_STEPS + STUCK_STEPS_AFTER)  # antes: 30, con el escalado
        self.assertEqual(len(finals), 1)
        self.assertIn("Me detuve", finals[0]["content"])
        self.assertIn("No modifiqué ningún archivo", finals[0]["content"])

    def test_recovery_hides_the_failures_and_shows_the_file(self):
        self.play([], BAD)
        recovered = self.seen[STUCK_STEPS]
        self.assertFalse([m for m in recovered if m["role"] == "tool"])
        self.assertIn("return a * b", recovered[-1]["content"])

    def test_tests_run_right_after_the_edit(self):
        self.play([FIX], "Listo")
        self.assertEqual(self.calls, 2)
        self.assertIn("ahora pasan", self.seen[1][-1]["content"])

    def test_model_can_recover(self):
        finals, _ = self.play([BAD] * STUCK_STEPS + [FIX], "Corregido")
        self.assertEqual(finals[-1]["content"], "Corregido")
        self.assertIn("a / b", Path(self.root, "calc.py").read_text(encoding="utf-8"))

    def test_finishes_when_the_fix_already_works(self):
        finals, events = self.play([FIX], BAD)
        self.assertEqual(self.calls, 1 + STUCK_STEPS)
        self.assertIn("ahora pasan", finals[-1]["content"])
        self.assertIn("calc.py", finals[-1]["content"])

    def test_escalation_does_not_undo_a_working_fix(self):
        busy = [("todo_write", {"todos": [{"text": f"paso {i}", "done": False}]}) for i in range(40)]
        finals, _ = self.play([FIX] + busy, "Listo")
        self.assertIn("a / b", Path(self.root, "calc.py").read_text(encoding="utf-8"))
        self.assertIn("los tests pasan", finals[-1]["content"])

    def test_repeating_a_successful_read_is_also_stuck(self):
        self.play([], READ)
        self.assertLess(self.calls, 12)

    def test_tests_can_run_again_after_an_edit(self):
        _, events = self.play([TEST, TEST, TEST, FIX, TEST], "Listo")
        runs = [e for e in events if e["type"] == "tool_result" and e["name"] == "run_tests"]
        self.assertTrue(runs[-1]["ok"])

    def test_maximo_stays_bounded(self):
        self.play([], BAD, effort="maximo")
        self.assertLessEqual(self.calls, 2 * (STUCK_STEPS + STUCK_STEPS_AFTER))


if __name__ == "__main__":
    unittest.main()
