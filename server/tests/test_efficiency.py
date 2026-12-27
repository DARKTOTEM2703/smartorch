"""Uso eficiente de Ollama: un solo num_ctx, un modelo que cabe, pocas herramientas y caché sin fugas."""
import importlib.util
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import numpy as np

from smartorch import config
from smartorch.agent import chat as agent_chat
from smartorch.agent import prompts, tools
from smartorch.core import cache, critique, effort, hardware, ollama_client, workspaces

GB = 1024


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SingleRunnerTests(unittest.TestCase):
    """Ollama recarga el modelo si cambian las opciones de carga entre llamadas."""

    def test_every_local_call_uses_the_same_num_ctx(self):
        sent = []

        def fake(req, timeout=0):
            sent.append(json.loads(req.data))
            return _Resp(json.dumps({"message": {"content": "ok"}, "response": "ok", "done": True}).encode())

        msgs = [{"role": "user", "content": "x"}]
        with mock.patch("urllib.request.urlopen", fake), \
                mock.patch.object(agent_chat.providers, "cloud_target", return_value=None):
            ollama_client.chat("m", msgs)
            list(ollama_client.chat_stream("m", msgs))
            ollama_client.generate("m", "x")
            critique._ollama_chat("x")
            for level in effort.EFFORTS.values():
                agent_chat._chat("m", msgs, [], level)
                agent_chat._chat_json("m", msgs, {}, level)
        self.assertEqual(len(sent), 4 + 2 * len(effort.EFFORTS))
        self.assertEqual({b["options"].get("num_ctx") for b in sent}, {config.NUM_CTX})
        self.assertEqual({b.get("keep_alive") for b in sent}, {config.KEEP_ALIVE})

    def test_failures_become_actionable_connection_errors(self):
        cases = [(TimeoutError(), "OLLAMA_TIMEOUT"),
                 (urllib.error.HTTPError("u", 404, "nf", {}, None), "ollama pull m"),
                 (urllib.error.URLError("refused"), "no disponible")]
        for exc, expected in cases:
            with mock.patch("urllib.request.urlopen", side_effect=exc), \
                    mock.patch.object(agent_chat.providers, "cloud_target", return_value=None):
                for call in (lambda: ollama_client.chat("m", []),
                             lambda: agent_chat._chat("m", [], [], effort.get("normal"))):
                    with self.assertRaises(ConnectionError) as ctx:
                        call()
                    self.assertIn(expected, str(ctx.exception))


class ModelChoiceTests(unittest.TestCase):
    def test_model_fits_the_machine(self):
        self.assertEqual(hardware.recommended_model(7 * GB), "qwen2.5-coder:1.5b")
        self.assertEqual(hardware.recommended_model(12 * GB), "qwen2.5-coder:7b")
        self.assertEqual(hardware.recommended_model(32 * GB), "qwen2.5-coder:14b")
        self.assertEqual(hardware.recommended_model(64 * GB), "qwen2.5-coder:32b")
        self.assertEqual(hardware.recommended_model(64 * GB, cap="qwen2.5-coder:14b"), "qwen2.5-coder:14b")

    def test_installer_and_server_agree(self):
        path = Path(__file__).resolve().parents[2] / "install.py"
        spec = importlib.util.spec_from_file_location("so_install", path)
        mod = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"so_install": mod}):
            spec.loader.exec_module(mod)
        for gb in (0, 4, 7, 10, 14, 15, 32, 46, 64):
            self.assertEqual(mod._recommend_model(gb), hardware.recommended_model(gb * GB), f"{gb} GB")

    def test_installed_model_is_read_from_the_data_dir(self):
        with mock.patch("builtins.open", mock.mock_open(read_data='{"main": "qwen2.5-coder:7b"}')):
            self.assertEqual(config._installed_model(), "qwen2.5-coder:7b")
        for broken in ("", "[]", "{}"):
            with mock.patch("builtins.open", mock.mock_open(read_data=broken)):
                self.assertEqual(config._installed_model(), "")


class SlimToolsTests(unittest.TestCase):
    def offered(self, text, **kw):
        specs = tools.specs_for(edits=True, agents=True)
        kept, stashed = tools.slim_specs(specs, text, **kw)
        self.assertEqual(len(kept) + len(stashed), len(specs))  # nada se pierde
        return {s["function"]["name"] for s in kept}

    def test_simple_fix_gets_few_tools(self):
        names = self.offered("Arregla el bug en calc.py, los tests fallan")
        self.assertLessEqual(len(names), 12)
        self.assertLessEqual({"read_file", "edit_file", "edit_function", "run_tests"}, names)

    def test_request_brings_its_tool(self):
        for text, tool in (("Renombra calc a compute", "replace_in_files"), ("Agrega un método a la clase Cart", "add_to_class"),
                           ("Levanta el servidor", "process_status"), ("Audita la seguridad", "platform_audit"),
                           ("Revisa este log", "log_triage")):
            self.assertIn(tool, self.offered(text), text)

    def test_keep_wins(self):
        self.assertIn("todo_write", self.offered("arregla x", keep=("todo_write",)))

    def test_on_demand_names_exist(self):
        known = {s["function"]["name"] for s in tools.specs_for(agents=True, security=True)}
        self.assertLessEqual(set(tools._ON_DEMAND), known)

    def test_prompt_does_not_name_missing_tools(self):
        _, stashed = tools.slim_specs(tools.specs_for(edits=True, agents=True), "arregla el bug")
        text = prompts.without_tools(prompts.SYSTEM, stashed)
        for name in stashed:
            self.assertNotIn(name, text)
        for slot in ("{ask_rule}", "{overview}", "{memory}", "{needs_approval}", "{extra_auto}"):
            self.assertIn(slot, text)
        self.assertEqual(prompts.without_tools(prompts.SYSTEM, {}), prompts.SYSTEM)


class CacheScopeTests(unittest.TestCase):
    Q = [{"role": "user", "content": "Explica este proyecto"}]

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        p = mock.patch.object(cache, "_embed_query", return_value=np.array([1.0, 0.5]))
        p.start()
        self.addCleanup(p.stop)

    def test_hit_only_for_same_project_and_history(self):
        with mock.patch.object(workspaces, "current_root", return_value="/a"):
            cache.store(self.Q, {"content": "Respuesta sobre el proyecto A"})
            self.assertTrue(cache.lookup(self.Q)["cache_hit"])
            self.assertIsNone(cache.lookup([{"role": "user", "content": "otra charla"}] + self.Q))
        with mock.patch.object(workspaces, "current_root", return_value="/b"):
            self.assertIsNone(cache.lookup(self.Q))

    def test_expires(self):
        with mock.patch.object(workspaces, "current_root", return_value="/a"):
            cache.store(self.Q, {"content": "Respuesta sobre el proyecto A"})
            with mock.patch.object(cache, "_TTL", -1):
                self.assertIsNone(cache.lookup(self.Q))


if __name__ == "__main__":
    unittest.main()
