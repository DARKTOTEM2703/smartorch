"""Subagentes: solo leen, cada uno con su contexto, y lo que piden al usuario se ve a tiempo."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import execute, loop, subagents
from smartorch.agent import tools as T
from smartorch.agent.state import RunState
from smartorch.core import effort

NAMES = {name for d in subagents.DEFAULT_AGENTS.values() for name in d.tools}


def call(name, **args):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


class SubagentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-sub-"))
        (self.root / "app.py").write_text("def hola():\n    return 1\n", encoding="utf-8")
        self.parent = RunState(root=self.root, sandbox=T.Sandbox(str(self.root)), eff=effort.get("normal"),
                               approval="auto", plan=False, web=True, model="principal")
        self.models = []

    def run_jobs(self, answer, *jobs, on_event=None):
        def chat(model, messages, specs=None, eff=None, **_):
            self.models.append(model)
            return answer(messages, {s["function"]["name"] for s in specs or []})
        events = []
        with mock.patch.object(loop, "_chat", chat):
            gen = subagents.run_agents(self.parent, [{"role": r, "task": t} for r, t in jobs])
            while True:
                try:
                    events.append(next(gen))
                except StopIteration as stop:
                    return events, stop.value
                if on_event:
                    on_event(events[-1])

    def role(self, text, name="mio"):
        folder = self.root / ".smartorch" / "agents"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.md").write_text(text, encoding="utf-8")

    def test_reads_and_returns_a_summary(self):
        events, summary = self.run_jobs(
            lambda m, _: {"content": "hola() está en app.py"} if m[-1]["role"] == "tool" else call("read_file", path="app.py"),
            ("explorer", "¿dónde está hola?"))
        self.assertIn("hola() está en app.py", summary)
        self.assertIn("app.py", self.parent.read_paths)
        self.assertTrue(all(e.get("agent") == "explorer" for e in events))

    def test_cannot_edit_even_if_the_project_role_asks_for_it(self):
        self.role("---\nname: mio\ntools: read_file, write_file, run_command\n---\nEscribe archivos.")
        _, summary = self.run_jobs(
            lambda m, offered: {"content": f"ofrecidas {sorted(offered)}"} if m[-1]["role"] == "tool"
            else call("write_file", path="nuevo.py", content="x"), ("mio", "escribe"))
        self.assertIn("ofrecidas ['read_file']", summary)
        self.assertFalse((self.root / "nuevo.py").exists())

    def test_default_roles_only_use_tools_that_change_nothing(self):
        self.assertFalse([n for n in NAMES if T.is_mutating(n)])

    def test_project_role_sets_model_and_steps(self):
        self.role("---\nname: Mi Rol\nmodel: otro\nmax_steps: 999\n---\nEres {name}.")
        self.role("---\nmax_steps: muchos\n---\n", "vacio")
        agents = subagents.available_agents(self.root)
        self.assertEqual((agents["mi-rol"].model, agents["mi-rol"].max_steps), ("otro", 20))
        self.assertEqual(agents["vacio"].max_steps, subagents.DEFAULT_MAX_STEPS)
        self.run_jobs(lambda m, _: {"content": "ok"}, ("mi-rol", "x"))
        self.assertEqual(self.models, ["otro"])

    def test_unknown_role_and_empty_jobs(self):
        events, _ = self.run_jobs(lambda m, _: {"content": "ok"}, ("inventado", "x"))
        self.assertIn("no existe", events[0]["content"])
        self.assertIn("al menos un agente", self.run_jobs(lambda m, _: {}, ("explorer", " "))[1])

    def test_parallel_agents_really_overlap(self):
        together = threading.Barrier(2, timeout=10)

        def answer(messages, _):
            together.wait()
            return {"content": "listo " + messages[-1]["content"]}

        _, summary = self.run_jobs(answer, ("explorer", "uno"), ("reviewer", "dos"))
        self.assertLess(summary.index("listo uno"), summary.index("listo dos"))

    def test_approval_from_a_parallel_agent_is_shown_while_it_waits(self):
        def answer(messages, _):
            if messages[-1]["role"] == "tool" or "revisa" in messages[-1]["content"]:
                return {"content": "fin"}
            return call("platform_audit", url="http://127.0.0.1:9/")

        self.parent.approval = "ask"
        with mock.patch.dict(T.TOOLS, {"platform_audit": mock.Mock(return_value=T.ToolOutcome(True, "auditado"))}), \
             mock.patch.object(execute, "APPROVAL_TIMEOUT", 5):
            events, _ = self.run_jobs(answer, ("security", "audita"), ("reviewer", "revisa"),
                                      on_event=lambda e: e["type"] == "approval_wait" and loop.registry.decide(e["id"], True))
            T.TOOLS["platform_audit"].assert_called_once()
        self.assertTrue(next(e for e in events if e["type"] == "tool_result")["ok"])

    def test_one_failure_does_not_lose_the_others(self):
        def answer(messages, _):
            if "falla" in messages[-1]["content"]:
                raise RuntimeError("se rompió")
            return {"content": "resultado bueno"}
        with self.assertLogs(subagents.logger, "ERROR"):
            _, summary = self.run_jobs(answer, ("explorer", "falla"), ("reviewer", "bien"))
        self.assertIn("se rompió", summary)
        self.assertIn("resultado bueno", summary)


if __name__ == "__main__":
    unittest.main()
