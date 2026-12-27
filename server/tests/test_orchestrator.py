"""Chat sin agente: compactación del historial, rutas del orquestador y caché, con el modelo simulado."""
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

from smartorch.core import cache, chain, compressor, context, effort, orchestrator, providers, workspaces

LONG_CODE = "escribe una función en python que ordene una lista de números enteros de mayor a menor"


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


class Truncation(unittest.TestCase):
    def fit(self, messages, limit=5000):
        """Con límite de tiempo: un recorte que no avanza dejaba el servidor colgado para siempre."""
        out = []
        th = threading.Thread(target=lambda: out.append(compressor._hard_truncate(messages, limit)), daemon=True)
        th.start()
        th.join(10)
        self.assertTrue(out, "el recorte no termina")
        self.assertLessEqual(compressor.total_chars(out[0]), limit)
        self.assertEqual([m["role"] for m in out[0]], [m["role"] for m in messages])
        return out[0]

    def test_huge_last_message(self):
        out = self.fit([user("hola"), assistant("ok"), user("INICIO" + "x" * 40_000 + "FINAL")])
        self.assertTrue(out[-1]["content"].startswith("INICIO"))
        self.assertTrue(out[-1]["content"].endswith("FINAL"))

    def test_one_or_two_huge_messages(self):
        self.fit([user("x" * 40_000)])
        self.fit([{"role": "system", "content": "s" * 300}, user("x" * 40_000)])

    def test_many_medium_messages(self):
        self.fit([user("x" * 1200) for _ in range(12)])

    def test_the_last_message_is_kept_when_the_rest_is_enough(self):
        out = self.fit([user("x" * 40_000), assistant("y" * 9000), user("pregunta " * 100)])
        self.assertEqual(out[-1]["content"], "pregunta " * 100)

    def test_short_history_is_untouched(self):
        msgs = [user("hola"), assistant("ok")]
        self.assertEqual(compressor._hard_truncate(msgs, 5000), msgs)


class Compression(unittest.TestCase):
    HISTORY = [{"role": "system", "content": "reglas"}] + [m for i in range(8) for m in (user(f"p{i} " + "x" * 900), assistant(f"r{i} " + "y" * 900))]

    def test_old_turns_are_summarized_and_recent_kept(self):
        with mock.patch("smartorch.core.ollama_client.chat_text", return_value="RESUMEN") as ask:
            out = compressor.compress_history(self.HISTORY, model="m", threshold=5000)
        self.assertEqual(out[0]["content"], "reglas")
        self.assertIn("RESUMEN", out[1]["content"])
        self.assertEqual(out[2:], self.HISTORY[-6:])
        self.assertNotIn("p7", ask.call_args.kwargs["messages"][1]["content"])

    def test_without_model_it_keeps_an_extract(self):
        with mock.patch("smartorch.core.ollama_client.chat_text", side_effect=ConnectionError("apagado")):
            out = compressor.compress_history(self.HISTORY, model="m", threshold=5000)
        self.assertIn("p0", out[1]["content"])

    def test_injected_code_is_not_summarized(self):
        history = [user("pregunta\n\n[CONTEXTO DEL PROYECTO]\nCODIGO" + "x" * 6000)] + self.HISTORY
        with mock.patch("smartorch.core.ollama_client.chat_text", return_value="R") as ask:
            compressor.compress_history(history, model="m", threshold=5000)
        self.assertNotIn("CODIGO", ask.call_args.kwargs["messages"][1]["content"])

    def test_below_the_threshold_nothing_changes(self):
        self.assertIs(compressor.compress_history(self.HISTORY, threshold=10**6), self.HISTORY)


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = lambda messages: "respuesta del modelo con texto suficiente"

        def ask(model, messages, temperature=0.3, max_tokens=0, **_):
            self.calls.append(messages)
            return {"content": self.reply(messages), "prompt_tokens": 1, "completion_tokens": 1}

        cache.clear()
        self.addCleanup(cache.clear)
        for p in (mock.patch.object(providers, "chat", ask), mock.patch.object(context, "build", return_value=""),
                  mock.patch.object(providers, "cloud_target", return_value=None),
                  mock.patch.object(cache, "_embed_query", return_value=np.ones(3))):
            p.start()
            self.addCleanup(p.stop)

    def run_with(self, text, level="normal"):
        token = effort._current.set(effort.get(level))
        self.addCleanup(effort._current.reset, token)
        return orchestrator.run([user(text)])

    def test_simple_question_is_one_call(self):
        result = self.run_with("hola qué tal estás")
        self.assertEqual((len(self.calls), result["error"]), (1, False))

    def test_same_question_comes_from_the_cache(self):
        self.run_with("hola qué tal estás")
        self.assertTrue(self.run_with("hola qué tal estás")["cache_hit"])
        self.assertEqual(len(self.calls), 1)

    def test_thinking_passes_its_reasoning_to_the_answer(self):
        self.reply = lambda m: "RAZONAMIENTO" if "SOLO el razonamiento" in m[-1]["content"] else "def ordenar(): ..."
        result = self.run_with(LONG_CODE)
        self.assertEqual(result["thinking"], "RAZONAMIENTO")
        self.assertIn("RAZONAMIENTO", self.calls[1][-2]["content"])

    def test_model_failure_is_an_error_and_is_not_cached(self):
        def fail(_):
            raise ConnectionError("Ollama no disponible")
        self.reply = fail
        self.assertTrue(self.run_with(LONG_CODE)["error"])
        self.reply = lambda m: "ya funciona de nuevo, aquí está"
        result = self.run_with(LONG_CODE)
        self.assertIn("ya funciona", result["content"])
        self.assertFalse(result["cache_hit"])

    def test_cloud_answers_in_one_call(self):
        with mock.patch.object(providers, "cloud_target", return_value=("x", "u", "k", "m")):
            self.run_with(LONG_CODE)
        self.assertEqual(len(self.calls), 1)

    def test_a_failed_step_is_admitted(self):
        def reply(messages):
            last = messages[-1]["content"]
            if last.startswith("Descompón"):
                return "1. leer\n2. escribir"
            if last.startswith("Paso 2"):
                raise ConnectionError("se cortó")
            return "hecho"
        self.reply = reply
        task = "revisa y lee la arquitectura completa, primero recorre las carpetas y después también crea un plan. " * 5
        with mock.patch.object(orchestrator.router, "route", return_value=("agent", "m")):
            content = self.run_with(task)["content"]
        self.assertIn("Paso 1", content)
        self.assertIn("Me detuve en el paso 2 de 2: se cortó", content)

    def test_context_is_searched_in_the_requested_project(self):
        seen = {}
        root = tempfile.mkdtemp()
        token = workspaces._request_root.set(root)
        self.addCleanup(workspaces._request_root.reset, token)
        context.build.side_effect = lambda *a, **k: seen.update(root=workspaces.current_root(), effort=effort.current().name) or ""
        self.run_with("hola qué tal estás", "rapido")
        self.assertEqual(seen, {"root": root, "effort": "rapido"})

    def test_low_confidence_answer_is_verified(self):
        self.reply = lambda m: "CORREGIDO:\nversión buena" if "Respuesta propuesta" in m[-1]["content"] else "creo que quizas tal vez " * 20
        self.assertEqual(self.run_with(LONG_CODE)["content"], "versión buena")


class Prompts(unittest.TestCase):
    def test_every_slash_command_includes_the_code(self):
        for name in chain.SLASH_PROMPTS:
            self.assertIn("x = {1: 2}", chain.get_slash_prompt("/" + name, "x = {1: 2}"), name)
        self.assertIsNone(chain.get_slash_prompt("/nada", ""))

    def test_expert_prompt_follows_the_stack(self):
        for text, expected in (("un componente en react", "DESARROLLO WEB"), ("una app en flutter", "DESARROLLO MOBILE"),
                               ("un mutex en rust", "SISTEMAS/BAJO NIVEL"), ("valida el jwt", "CODIGO DE SEGURIDAD")):
            self.assertIn(expected, chain.inject_cot([user(text)], "code")[0]["content"], text)

    def test_existing_system_message_is_kept(self):
        out = chain.inject_cot([{"role": "system", "content": "MIS REGLAS"}, user("un componente en react")], "code")
        self.assertEqual(len(out), 2)
        self.assertIn("MIS REGLAS", out[0]["content"])

    def test_confidence_drops_with_doubts(self):
        self.assertEqual(chain.confidence_score("El resultado es correcto."), 1.0)
        self.assertLess(chain.confidence_score("creo que quizas tal vez funcione"), 0.6)


class ProjectContext(unittest.TestCase):
    def test_chitchat_gets_nothing_and_questions_get_structure_and_code(self):
        self.assertEqual(context.build("hola"), "")
        with mock.patch.object(workspaces, "current_root", return_value="/proyecto"), \
             mock.patch.object(context, "_structure", return_value="ESTRUCTURA"), \
             mock.patch("smartorch.rag.retriever.search_formatted", return_value=""):
            text = context.build("¿qué hace la función total del proyecto?", fallback=lambda q: "FRAGMENTO")
        self.assertIn("ESTRUCTURA", text)
        self.assertIn("FRAGMENTO", text)

    def test_analysis_failure_does_not_break_the_chat(self):
        with mock.patch.object(context.analysis, "get_profile", side_effect=RuntimeError("roto")), self.assertLogs(context.logger):
            self.assertEqual(context._structure("/x"), "")


if __name__ == "__main__":
    unittest.main()
