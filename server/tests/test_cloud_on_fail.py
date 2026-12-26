"""Escalado a la nube solo cuando el agente local agota sus intentos con tests en rojo."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import chat as agent_chat
from smartorch.agent import loop
from smartorch.core import cloud_settings, datadir, effort as effort_mod, load_monitor, providers

CFG = {"cloud_mode": "auto", "active_provider": "groq",
       "providers": {"groq": {"base_url": "https://example.com/v1", "api_key": "k", "model": "grande"}}}
BAD = ("edit_file", {"path": "calc.py", "old_text": "no existe", "new_text": "x"})
WRONG = ("edit_file", {"path": "calc.py", "old_text": "return a * b", "new_text": "return a - b"})
FIX = ("edit_file", {"path": "calc.py", "old_text": "return a * b", "new_text": "return a / b"})


def reply(step, provider):
    msg = {"role": "assistant", "content": step if isinstance(step, str) else "", "_provider": provider}
    if not isinstance(step, str):
        msg["tool_calls"] = [{"function": {"name": step[0], "arguments": dict(step[1])}}]
    return msg


class CloudOnFailTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-cof-")
        Path(self.root, "calc.py").write_text("def divide(a, b):\n    return a * b\n", encoding="utf-8")
        Path(self.root, "test_calc.py").write_text(
            "import unittest\nfrom calc import divide\n\n\nclass T(unittest.TestCase):\n"
            "    def test_divide(self):\n        self.assertEqual(divide(6, 3), 2)\n", encoding="utf-8")
        for p in (mock.patch.object(datadir, "DATA_DIR", tempfile.mkdtemp(prefix="so-cof-data-")),
                  mock.patch.object(agent_chat, "_chat_json", return_value=""),
                  mock.patch.object(loop.CR, "_ollama_chat", return_value=""),
                  mock.patch.object(load_monitor, "is_overloaded", return_value=False),
                  mock.patch.object(loop.analysis, "get_profile", side_effect=RuntimeError("sin analisis"))):
            p.start()
            self.addCleanup(p.stop)

    def play(self, local, cloud, flag="1", cfg=CFG, approval="auto"):
        self.local_calls, self.cloud_seen, cloud = 0, [], list(cloud)
        local = list(local)

        def model(_m, messages, *a, force_cloud=False, **k):
            if not force_cloud:
                self.local_calls += 1
                return reply(local.pop(0) if len(local) > 1 else local[0], "ollama")
            self.cloud_seen.append([dict(m) for m in messages])
            step = cloud.pop(0)
            if isinstance(step, Exception):
                raise step
            return reply(step, "groq")

        with mock.patch.dict(os.environ, {"SMARTORCH_CLOUD_ON_FAIL": flag}), \
             mock.patch.object(cloud_settings, "load", return_value=cfg), mock.patch.object(loop, "_chat", model):
            return list(loop.run([{"role": "user", "content": "Los tests fallan. Arregla el bug de calc.py"}],
                                 self.root, approval=approval, effort="normal"))

    def code(self):
        return Path(self.root, "calc.py").read_text(encoding="utf-8")

    def test_off_by_default(self):
        with mock.patch.dict(os.environ), mock.patch.object(cloud_settings, "load", return_value=CFG):
            os.environ.pop("SMARTORCH_CLOUD_ON_FAIL", None)
            self.assertFalse(providers.cloud_on_fail())
        self.play([BAD], [], flag="0")
        self.assertEqual(self.cloud_seen, [])

    def test_stuck_local_model_escalates_and_fixes(self):
        events = self.play([BAD], [FIX, "Corregido en la nube"])
        self.assertIn("a / b", self.code())
        self.assertEqual(events[-1]["provider"], "groq")
        self.assertTrue([e for e in events if e["type"] == "provider" and e["remote"]])  # se avisa de que sale código

    def test_wrong_local_edit_is_undone_first(self):
        self.play([WRONG, "Listo"], [FIX, "Corregido"])
        self.assertTrue(self.cloud_seen)
        self.assertIn("a / b", self.code())

    def test_not_used_when_local_succeeds(self):
        self.play([FIX, "Listo"], [])
        self.assertEqual(self.cloud_seen, [])

    def test_local_mode_and_missing_provider_never_escalate(self):
        for cfg in ({**CFG, "cloud_mode": "ollama"}, {**CFG, "providers": {}}):
            self.play([BAD], [], cfg=cfg)
            self.assertEqual(self.cloud_seen, [])

    def test_readonly_never_escalates(self):
        self.play([BAD], [], approval="readonly")
        self.assertEqual(self.cloud_seen, [])

    def test_cloud_failure_leaves_the_project_untouched(self):
        events = self.play([WRONG, "Listo"], [ConnectionError("503")])
        self.assertIn("a * b", self.code())
        self.assertIn("nube no pudo", [e for e in events if e["type"] == "final"][-1]["content"])

    def test_forced_cloud_does_not_fall_back_to_local(self):
        with mock.patch.object(cloud_settings, "load", return_value=CFG), \
             mock.patch.object(providers, "cloud_agent_chat", side_effect=ConnectionError("503")), \
             mock.patch.object(agent_chat.urllib.request, "urlopen", side_effect=AssertionError("fue a Ollama")):
            with self.assertRaises(ConnectionError):
                agent_chat._chat("m", [], [], effort_mod.get("normal"), force_cloud=True)
