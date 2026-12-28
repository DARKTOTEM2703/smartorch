"""Flujo completo con el servidor real: pedir un cambio, aprobarlo, ver los tests en verde y deshacerlo."""
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from fake_ollama import API_KEY, SERVER_DIR, FakeOllama, RealServer, call, say

BUG = "def dividir(a, b):\n    return a * b\n"
FIXED = "def dividir(a, b):\n    return a / b\n"
FIX = call("edit_file", path="calc.py", old_text="    return a * b", new_text="    return a / b")
TASK = "arregla el bug de dividir en calc.py"


def by_type(events, kind):
    return [e for e in events if e["type"] == kind]


class FlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ollama = FakeOllama()
        cls.addClassCleanup(cls.ollama.close)
        cls.server = RealServer(cls.ollama.url)
        cls.addClassCleanup(cls.server.close)

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-flow-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "calc.py").write_text(BUG, encoding="utf-8")

    def code(self):
        return (self.root / "calc.py").read_text(encoding="utf-8")

    def add_tests(self):
        (self.root / "test_calc.py").write_text(
            "from calc import dividir\n\n\ndef test_dividir():\n    assert dividir(6, 2) == 3\n", encoding="utf-8")

    def test_server_uses_the_configured_ollama(self):
        status, body = self.server.request("GET", "/smartorch/ollama")
        self.assertEqual((status, body["url"], body["running"]), (200, self.ollama.url, True))
        self.assertEqual(body["model"], "modelo-falso:7b", "la extensión lo compara con el modelo elegido")

    def test_every_agent_route_needs_the_key(self):
        for path in ("run", "approve", "answer", "cancel"):
            with self.subTest(path):
                status, _ = self.server.request("POST", f"/smartorch/agent/{path}", {}, key="otra")
                self.assertIn(status, (401, 403))

    def test_approve_fix_run_tests_and_undo(self):
        self.add_tests()
        self.ollama.script(FIX, say("Corregido."))
        seen_before_approval = []

        def on_event(ev):
            if ev["type"] == "approval_wait":
                seen_before_approval.append(self.code())
            self.server.decide(True)(ev)

        events = self.server.agent(TASK, self.root, on_event)

        self.assertEqual(seen_before_approval[0], BUG, "no se escribe nada antes de aprobar")
        self.assertEqual(self.code(), FIXED)
        edit = next(e for e in by_type(events, "tool_call") if e["name"] == "edit_file")
        self.assertTrue(edit["needs_approval"])
        self.assertIn("+    return a / b", edit["preview"])
        tests = [e for e in by_type(events, "tool_result") if e["name"] == "run_tests"]
        self.assertTrue(tests and tests[-1]["ok"], tests)
        done = by_type(events, "done")[0]
        self.assertTrue(done["checkpoint"])

        status, undone = self.server.request("POST", "/smartorch/checkpoints/undo",
                                             {"workspace": str(self.root), "id": done["checkpoint"]})
        self.assertEqual(status, 200, undone)
        self.assertEqual(self.code(), BUG)

    def test_rejected_change_writes_nothing(self):
        self.ollama.script(FIX, say("No lo apliqué."))
        events = self.server.agent(TASK, self.root, self.server.decide(False))
        self.assertEqual(self.code(), BUG)
        self.assertIn("No modifiqué ningún archivo", by_type(events, "final")[-1]["content"])

    def test_readonly_and_plan_never_write(self):
        for options in ({"approval": "readonly"}, {"mode": "plan"}):
            with self.subTest(**options):
                self.ollama.script(FIX, say("Plan."))
                events = self.server.agent(TASK, self.root, self.server.decide(True), **options)
                self.assertEqual(self.code(), BUG)
                self.assertFalse(by_type(events, "approval_wait"))

    def test_cancel_while_waiting_for_approval(self):
        self.ollama.script(FIX, say("fin"))

        def on_event(ev):
            if ev["type"] == "approval_wait":
                self.server.request("POST", "/smartorch/agent/cancel", {"conversation_id": "conv-cancelar"})

        started = time.time()
        events = self.server.agent(TASK, self.root, on_event, conversation_id="conv-cancelar")
        self.assertLess(time.time() - started, 30)
        self.assertEqual(self.code(), BUG)
        self.assertIn("Cancelado", by_type(events, "final")[-1]["content"])

    def test_question_reaches_the_user_and_answer_reaches_the_model(self):
        self.ollama.script(call("ask_user", question="¿Qué versión?", options=["3.11", "3.12"]), say("Plan listo."))

        def on_event(ev):
            if ev["type"] == "ask":
                self.server.request("POST", "/smartorch/agent/answer", {"call_id": ev["id"], "answer": "3.12"})

        self.server.agent("planea la migración", self.root, on_event, mode="plan")
        self.assertIn("3.12", self.ollama.received[-1]["messages"][-1]["content"])

    def test_two_tasks_in_the_same_project_are_refused(self):
        self.ollama.script(FIX, say("fin"))
        second = []

        def on_event(ev):
            if ev["type"] == "approval_wait" and not second:
                second.extend(self.server.agent("arregla otra cosa", self.root))
            self.server.decide(True)(ev)

        self.server.agent(TASK, self.root, on_event)
        self.assertEqual([e["type"] for e in second], ["error"])
        self.assertIn("Ya hay una tarea", second[0]["message"])

    def test_multi_replace_counts_as_an_edit(self):
        self.add_tests()
        self.ollama.script(
            call("multi_replace", path="calc.py", replacements=[{"old_text": "return a * b", "new_text": "return a / b"}]),
            say("Corregido."))
        events = self.server.agent(TASK + " con varios cambios", self.root, self.server.decide(True))
        self.assertEqual(self.code(), FIXED)
        self.assertNotIn("No modifiqué", by_type(events, "final")[-1]["content"])
        self.assertTrue([e for e in by_type(events, "tool_result") if e["name"] == "run_tests"], "debe verificar con tests")
        self.assertTrue(by_type(events, "done")[0]["checkpoint"], "debe poder deshacerse")

    def test_turn_is_saved_in_history(self):
        self.ollama.script(FIX, say("Corregido."))
        self.server.agent(TASK, self.root, self.server.decide(True), conversation_id="conv-historial")
        _, conv = self.server.request("GET", "/smartorch/conversations/conv-historial")
        self.assertIn("Corregido.", conv["messages"][-1]["content"])

    def test_cli_asks_and_applies(self):
        for answer, expected in (("n\n", BUG), ("s\n" * 5, FIXED)):
            with self.subTest(answer[0]):
                self.ollama.script(FIX, say("Listo."))
                r = subprocess.run([sys.executable, "-m", "smartorch.cli", "agent", TASK, "--cwd", str(self.root)],
                                   cwd=SERVER_DIR, env=self.server.env, input=answer, capture_output=True, text=True,
                                   encoding="utf-8", timeout=90)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("+    return a / b", r.stdout)
                self.assertEqual(self.code(), expected, r.stdout)

    def test_log_does_not_contain_the_key(self):
        self.assertNotIn(API_KEY, self.server.log())


class OllamaDownTests(unittest.TestCase):
    def test_model_failure_is_reported_and_nothing_changes(self):
        ollama = FakeOllama()
        server = RealServer(ollama.url)
        self.addCleanup(server.close)
        ollama.close()
        root = Path(tempfile.mkdtemp(prefix="so-flow-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "calc.py").write_text(BUG, encoding="utf-8")
        events = server.agent(TASK, root)
        self.assertIn("Ollama no disponible", by_type(events, "error")[0]["message"])
        self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), BUG)


if __name__ == "__main__":
    unittest.main()
