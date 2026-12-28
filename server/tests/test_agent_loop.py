import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import loop, parsing
from smartorch.agent import chat as agent_chat
from smartorch.agent import execute as agent_execute
from smartorch.core import datadir


class FakeModel:
    """Sustituye a Ollama: responde con un guion y recuerda lo que recibio."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.received = []

    def __call__(self, model, messages, specs=None, eff=None, **_ignored):
        # El scratchpad pass llama a _chat (el mismo mock) antes del loop principal; si lo
        # dejamos consumir self.replies se desfasan todos los pasos que el test guionó.
        if messages and messages[0].get("role") == "system" and \
                messages[0].get("content", "").startswith("Eres un ingeniero de software experto"):
            return {"role": "assistant", "content": ""}
        # La fase TDD automatica corre su propio _loop() completo (no una llamada suelta) cuando
        # detecta un comando de tests real; sin esto se comeria las respuestas guionadas del test.
        if messages and "FASE TDD" in (messages[-1].get("content") or ""):
            return {"role": "assistant", "content": "(TDD omitido en el test)"}
        self.received.append([dict(m) for m in messages])
        if not self.replies:
            return {"role": "assistant", "content": "fin"}
        return self.replies.pop(0)


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def final(text="Listo"):
    return {"role": "assistant", "content": text}


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-agentloop-")
        Path(self.root, "app.py").write_text("def hola():\n    return 'hola'\n", encoding="utf-8")
        audit_dir = tempfile.mkdtemp(prefix="so-audit-")
        for p in (mock.patch.object(datadir, "DATA_DIR", audit_dir),
                  # execute.py importo APPROVAL_TIMEOUT de state.py como nombre propio;
                  # parchear loop.APPROVAL_TIMEOUT no lo alcanza.
                  mock.patch.object(agent_execute, "APPROVAL_TIMEOUT", 5),
                  # _forced_calls vive en chat.py y resuelve _chat_json en su propio modulo:
                  # parchear loop._chat_json no lo intercepta, hay que parchear chat._chat_json.
                  mock.patch.object(agent_chat, "_chat_json", return_value=""),
                  mock.patch.object(loop.analysis, "get_profile", side_effect=RuntimeError("sin analisis")),
                  # la fase TDD automatica usa _loop() de verdad (no un _chat suelto) y consumiria
                  # las respuestas guionadas del test si detecta un comando de tests real.
                  mock.patch.object(loop.T, "detect_test_command", return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        self.audit_dir = audit_dir

    def play(self, replies, mode="ask", answers=(), max_steps=None, timeout=None, user="modifica esto"):
        """Corre el agente en un hilo y responde las aprobaciones pendientes con `answers`."""
        fake = FakeModel(replies)
        events: list[dict] = []
        answered: set[str] = set()
        queue = list(answers)

        def worker():
            for ev in loop.run([{"role": "user", "content": user}], self.root, approval=mode, max_steps=max_steps):
                events.append(ev)

        patches = [mock.patch.object(loop, "_chat", fake)]
        if timeout is not None:
            patches.append(mock.patch.object(agent_execute, "APPROVAL_TIMEOUT", timeout))
        for p in patches:
            p.start()
        try:
            th = threading.Thread(target=worker, daemon=True)
            th.start()
            deadline = time.time() + 40
            while th.is_alive() and time.time() < deadline:
                for ev in list(events):
                    if ev["type"] == "approval_wait" and ev["id"] not in answered and queue:
                        loop.registry.decide(ev["id"], queue.pop(0))
                        answered.add(ev["id"])
                time.sleep(0.02)
            th.join(timeout=5)
            self.assertFalse(th.is_alive(), "el agente se quedo colgado")
        finally:
            for p in patches:
                p.stop()
        return events, fake

    @staticmethod
    def types(events):
        return [e["type"] for e in events]

    def read_app(self):
        return Path(self.root, "app.py").read_text(encoding="utf-8")

    def test_casual_message_gets_no_project_context(self):
        # Un saludo no debe recibir el mapa del proyecto: el modelo respondería sobre el
        # proyecto en vez de sobre el saludo (pasaba con «hola» y mensajes sueltos).
        events, fake = self.play([final("¡Hola! ¿En qué te ayudo?")], user="hola")
        system = fake.received[0][0]
        self.assertEqual(system["role"], "system")
        self.assertNotIn("Estructura del proyecto", system["content"])
        self.assertNotIn("sin análisis disponible", system["content"])
        self.assertNotIn("Mapa del proyecto", "\n".join(
            m.get("content", "") for m in fake.received[0]))
        self.assertNotIn("tool_call", self.types(events))
        self.assertIn("final", self.types(events))

    def test_real_task_still_gets_project_context(self):
        events, fake = self.play([call("read_file", path="app.py"), final("hecho")], user="arregla el bug")
        system = fake.received[0][0]
        self.assertIn("Estructura del proyecto", system["content"])

    def test_reading_is_automatic_and_feeds_the_model(self):
        events, fake = self.play([call("read_file", path="app.py"), final("hace hola")])
        tc = next(e for e in events if e["type"] == "tool_call")
        self.assertEqual((tc["name"], tc["needs_approval"]), ("read_file", False))
        res = next(e for e in events if e["type"] == "tool_result")
        self.assertTrue(res["ok"])
        self.assertIn("1: def hola():", res["output"])
        self.assertNotIn("approval_wait", self.types(events))
        self.assertEqual(events[-2]["type"], "final")
        tool_msg = [m for m in fake.received[1] if m["role"] == "tool"][0]
        self.assertIn("def hola()", tool_msg["content"])

    def test_edit_waits_for_approval_then_applies_and_is_audited(self):
        events, _ = self.play([call("read_file", path="app.py"), call("edit_file", path="app.py", old_text="return 'hola'", new_text="return 'adios'"), final()],
                              answers=[True])
        tc = next(e for e in events if e["type"] == "tool_call" and e["name"] == "edit_file")
        self.assertTrue(tc["needs_approval"])
        self.assertIn("-    return 'hola'", tc["preview"])
        self.assertIn("approval_wait", self.types(events))
        self.assertIn("adios", self.read_app())
        with open(os.path.join(self.audit_dir, "agent-audit.log"), encoding="utf-8") as f:
            self.assertIn("edit_file", f.read())

    def test_rejected_edit_changes_nothing_and_model_is_told(self):
        events, fake = self.play([call("read_file", path="app.py"), call("edit_file", path="app.py", old_text="'hola'", new_text="'x'"), final()], answers=[False])
        self.assertIn("hola", self.read_app())
        self.assertNotIn("'x'", self.read_app())
        res = [e for e in events if e["type"] == "tool_result"][-1]
        self.assertFalse(res["ok"])
        self.assertIn("rechaz", res["output"])
        self.assertIn("rechaz", [m for m in fake.received[2] if m["role"] == "tool"][-1]["content"])

    def test_unanswered_approval_times_out_and_cancels(self):
        events, _ = self.play([call("write_file", path="nuevo.txt", content="x"), final()], timeout=0.3)
        self.assertFalse(Path(self.root, "nuevo.txt").exists())
        res = next(e for e in events if e["type"] == "tool_result")
        self.assertIn("Sin respuesta", res["output"])

    def test_readonly_mode_denies_every_mutation(self):
        events, _ = self.play([call("write_file", path="a.txt", content="x"),
                               call("run_command", command="echo hola"), final()], mode="readonly")
        self.assertFalse(Path(self.root, "a.txt").exists())
        self.assertNotIn("approval_wait", self.types(events))
        outputs = [e["output"] for e in events if e["type"] == "tool_result"]
        self.assertTrue(outputs and all("solo lectura" in o for o in outputs))

    def test_auto_edits_applies_edits_but_still_asks_for_commands(self):
        events, _ = self.play([call("read_file", path="app.py"), call("edit_file", path="app.py", old_text="'hola'", new_text="'auto'"),
                               call("run_command", command="echo hola"), final()],
                              mode="auto_edits", answers=[False])
        self.assertIn("auto", self.read_app())
        self.assertEqual(self.types(events).count("approval_wait"), 1)
        waits = [e for e in events if e["type"] == "tool_call" and e["needs_approval"]]
        self.assertEqual([w["name"] for w in waits], ["run_command"])

    def test_auto_mode_runs_commands_and_edits_without_asking(self):
        # "auto" es autopiloto real: ediciones y comandos van sin approval_wait
        events, _ = self.play([call("read_file", path="app.py"),
                               call("edit_file", path="app.py", old_text="'hola'", new_text="'auto'"),
                               call("run_command", command="echo hola"), final()],
                              mode="auto")
        self.assertIn("auto", self.read_app())
        self.assertNotIn("approval_wait", self.types(events))
        self.assertTrue(all(not e["needs_approval"] for e in events if e["type"] == "tool_call"))

    def test_blocked_command_never_asks_nor_runs(self):
        events, _ = self.play([call("run_command", command="rm -rf /"), final()], answers=[True])
        self.assertNotIn("approval_wait", self.types(events))
        res = next(e for e in events if e["type"] == "tool_result")
        self.assertFalse(res["ok"])
        self.assertIn("bloqueado", res["output"])

    def test_unknown_tool_is_reported_and_loop_continues(self):
        events, _ = self.play([call("formatear_disco"), final("sigo vivo")], user="explica esto")
        res = next(e for e in events if e["type"] == "tool_result")
        self.assertFalse(res["ok"])
        self.assertEqual(events[-2]["content"], "sigo vivo")

    def test_path_escape_attempt_is_an_error_not_a_crash(self):
        events, _ = self.play([call("read_file", path="../../etc/passwd"), final()])
        res = next(e for e in events if e["type"] == "tool_result")
        self.assertFalse(res["ok"])
        self.assertIn("fuera del workspace", res["output"])

    def test_step_limit_stops_runaway_loops(self):
        events, _ = self.play([call("list_files") for _ in range(10)], max_steps=3)
        final_event = next(e for e in events if e["type"] == "final")
        self.assertIn("límite", final_event["content"])
        self.assertEqual(events[-1]["steps"], 3)

    def test_text_format_tool_call_is_understood(self):
        reply = {"role": "assistant", "content": 'Voy a mirar. <tool_call>{"name": "list_files", "arguments": {}}</tool_call>'}
        events, _ = self.play([reply, final()])
        self.assertEqual(next(e for e in events if e["type"] == "tool_call")["name"], "list_files")
        self.assertIn("app.py", next(e for e in events if e["type"] == "tool_result")["output"])

    def test_invalid_workspaces_are_rejected_before_calling_the_model(self):
        for bad in (str(Path.home()), Path(self.root).anchor, os.path.join(self.root, "no-existe"), ""):
            with mock.patch.object(loop, "_chat", side_effect=AssertionError("no debia llamar al modelo")):
                events = list(loop.run([{"role": "user", "content": "x"}], bad))
            self.assertEqual([e["type"] for e in events], ["error"], bad)

    def test_named_file_is_preloaded_so_the_model_does_not_have_to_ask_for_it(self):
        events, fake = self.play([final("hace hola")], user="explica app.py")
        first_user = fake.received[0][-1]["content"]
        self.assertIn("ya están cargados", first_user)
        self.assertIn("def hola()", first_user)
        self.assertEqual(len(fake.received), 1)  # respondio directo: sin llamadas extra ni regaños
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["hace hola"])

    def test_readme_is_preloaded_for_general_questions_but_not_for_code_tasks(self):
        Path(self.root, "README.md").write_text("# Proyecto\nHace cosas utiles.\n", encoding="utf-8")
        _, fake = self.play([final("ok")], user="explica este proyecto")
        self.assertIn("Hace cosas utiles", fake.received[0][-1]["content"])
        _, fake = self.play([final("ok")], user="arregla el bug de este proyecto")
        self.assertNotIn("Hace cosas utiles", fake.received[0][-1]["content"])

    def test_secret_files_are_never_preloaded(self):
        Path(self.root, ".env").write_text("TOKEN=supersecreto\n", encoding="utf-8")
        _, fake = self.play([final("ok")], user="explica .env")
        self.assertNotIn("supersecreto", fake.received[0][-1]["content"])

    def test_action_task_without_edits_gets_two_nudges_then_an_honest_warning(self):
        events, fake = self.play([final("listo, ya lo hice"), final("de verdad"), final("sigo sin editar")],
                                 user="agrega una función de despedida")
        nudge = fake.received[1][-1]
        self.assertEqual(nudge["role"], "user")
        self.assertIn("ejecútalo con una herramienta", nudge["content"])
        self.assertIn("append_file", nudge["content"])
        final_text = [e["content"] for e in events if e["type"] == "final"][0]
        self.assertTrue(final_text.startswith("⚠ No modifiqué ningún archivo."))
        self.assertEqual(len(fake.received), 3)  # dos empujones y se acepta la respuesta, con la advertencia

    def test_action_task_that_edits_is_not_nudged_or_warned(self):
        events, fake = self.play([call("read_file", path="app.py"), call("edit_file", path="app.py", old_text="'hola'", new_text="'adios'"), final("hecho")],
                                 answers=[True], user="cambia el saludo a adios")
        self.assertEqual(len(fake.received), 3)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["hecho"])

    def test_readonly_and_plan_never_push_the_model_to_edit(self):
        events, fake = self.play([final("no puedo editar")], mode="readonly", user="agrega una función")
        self.assertEqual(len(fake.received), 1)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["no puedo editar"])

    def test_already_read_file_does_not_trigger_anything_extra(self):
        events, fake = self.play([call("read_file", path="app.py"), final("listo")], user="explica app.py")
        self.assertEqual(len(fake.received), 2)

    def test_tests_that_did_not_run_are_never_reported_as_passing(self):
        # aquí no hay comando de tests: run_tests contesta «TESTS NO EJECUTADOS»
        for n, (said, warned) in enumerate((("Listo. Los tests se ejecutaron con éxito.", True), ("Agregué la función.", False))):
            with self.subTest(said):
                turns = [call("append_file", path="app.py", content=f"def adios{n}():\n    return 'adios'\n"), call("run_tests")]
                events, _ = self.play([*turns, *[final(said)] * 4], user=f"agrega adios{n}() a app.py y ejecuta los tests", mode="auto")
                self.assertIn("TESTS NO EJECUTADOS", [e["output"] for e in events if e["type"] == "tool_result"][-1])
                answer = [e["content"] for e in events if e["type"] == "final"][-1]
                self.assertEqual(answer.startswith("⚠ Los tests no se ejecutaron"), warned, answer)

    def test_an_edit_that_never_happened_is_not_reported_as_done(self):
        for said, warned in (("Multiplicaba. He corregido la función:\n```python\nreturn 'x'\n```", True), ("I've fixed the function.", True),
                             ("Devuelve 'hola'. Si quieres, la corrijo.", False), ("Ana ha corregido esa función en marzo.", False)):
            with self.subTest(said):
                events, _ = self.play([final(said)] * 4, user="¿Qué hace la función hola de app.py?", mode="auto")
                answer = [e["content"] for e in events if e["type"] == "final"][-1]
                self.assertEqual(answer.startswith("⚠ No modifiqué ningún archivo"), warned, answer)

    def test_a_question_does_not_end_on_an_announced_step(self):
        events, fake = self.play([call("search_text", pattern="saludo"), final("Vamos a buscar el término en inglés, como \"greeting\"."),
                                  call("search_text", pattern="hola"), final("Está en app.py.")], user="¿Dónde se define el saludo?")
        self.assertIn("no llamaste a ninguna herramienta", fake.received[2][-1]["content"])
        self.assertEqual([e["args"]["pattern"] for e in events if e["type"] == "tool_call"], ["saludo", "hola"])
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["Está en app.py."])

    def test_a_model_that_only_announces_answers_with_what_it_found(self):
        stall = final("Voy a revisar los demás archivos.")
        events, fake = self.play([call("search_text", pattern="hola"), stall, stall, stall, final("La función hola está en app.py.")],
                                 user="¿Dónde se define el saludo?")
        self.assertIn("def hola()", fake.received[-1][-1]["content"])  # contesta solo con los hallazgos
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["La función hola está en app.py."])

    def test_an_announced_step_is_never_presented_as_the_answer(self):
        stall = final("Voy a revisar los archivos.")
        events, fake = self.play([stall] * 10, user="¿Dónde se define el saludo?")
        self.assertEqual(len(fake.received), 3)  # dos empujones; sin hallazgos no hay nada más que pedir
        finals = [e["content"] for e in events if e["type"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertTrue(finals[0].startswith("⚠ Me quedé a medias"))

    def test_an_announced_edit_after_another_edit_is_carried_out(self):
        edit = call("edit_file", path="app.py", old_text="'hola'", new_text="'adios'")
        more = call("append_file", path="app.py", content="\n\ndef chao():\n    return 'chao'\n")
        events, _ = self.play([edit, final("Cambié el saludo. Ahora voy a agregar la función chao."), more, final("hecho")],
                              answers=[True, True], user="cambia el saludo a adios en app.py y agrega chao")
        self.assertIn("def chao()", self.read_app())
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["hecho"])

    def test_it_searches_before_saying_something_does_not_exist(self):
        events, fake = self.play([final("No se menciona ningún saludo en el proyecto. ¿Podrías dar más detalles?"),
                                  call("search_text", pattern="hola"), final("Está en app.py.")], user="¿Dónde se define el saludo?")
        self.assertIn("sin haber buscado", fake.received[1][-1]["content"])
        self.assertNotIn("No se menciona", "".join(e["content"] for e in events if e["type"] == "text"))  # no se muestra la suposición
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["Está en app.py."])

    def test_after_searching_it_may_say_something_does_not_exist(self):
        events, fake = self.play([call("search_text", pattern="smtp"), final("No hay ninguna configuración de SMTP.")],
                                 user="¿Dónde se configura SMTP?")
        self.assertEqual(len(fake.received), 2)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["No hay ninguna configuración de SMTP."])

    def test_a_guess_without_searching_is_marked_as_such(self):
        events, fake = self.play([final("No tengo información sobre eso.")] * 9, user="¿Dónde se define el saludo?")
        self.assertEqual(len(fake.received), 2)
        self.assertTrue(next(e for e in events if e["type"] == "final")["content"].startswith("⚠ Contesté sin buscar"))

    def test_a_real_clarification_reaches_the_user_without_a_warning(self):
        ask = "¿Podrías proporcionar más detalles? ¿Qué mensaje te sale?"
        events, _ = self.play([final(ask)] * 5, user="tengo un problema raro")
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], [ask])

    def test_a_copied_tool_result_is_not_an_answer(self):
        echo = final("<tool_response>\napp.py:1: def hola():\n</tool_response>")
        events, fake = self.play([call("search_text", pattern="hola"), echo, final("Está en app.py.")], user="¿Dónde se define el saludo?")
        self.assertIn("def hola()", fake.received[-1][-1]["content"])
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["Está en app.py."])
        self.assertEqual(loop._without_echo("<tool_response>x</tool_response>\nVale 90."), "Vale 90.")

    def test_a_named_file_was_already_read_so_no_search_is_needed(self):
        events, fake = self.play([final("No hay ninguna clase en app.py.")], user="¿app.py define alguna clase?")
        self.assertEqual(len(fake.received), 1)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["No hay ninguna clase en app.py."])

    def test_a_question_never_gets_edit_tools_nor_a_push_to_edit(self):
        edit = call("edit_file", path="app.py", old_text="'hola'", new_text="'x'")
        events, fake = self.play([edit, final("Lo crea hola(), en app.py.")], mode="auto", user="¿Qué función crea el saludo?")
        self.assertIn("return 'hola'", self.read_app())  # ni siquiera en modo auto
        self.assertIn("hizo una pregunta", next(e for e in events if e["type"] == "tool_result")["output"])
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["Lo crea hola(), en app.py."])
        self.assertEqual(len(fake.received), 2)

    def test_a_question_may_still_run_things_with_approval(self):
        events, _ = self.play([call("run_command", command="echo listo"), final("Imprime listo.")], answers=[True],
                              user="¿Qué hace el comando build?")
        self.assertTrue(next(e for e in events if e["type"] == "tool_call")["needs_approval"])
        self.assertIn("listo", next(e for e in events if e["type"] == "tool_result")["output"])

    def test_an_attached_file_does_not_turn_a_question_into_an_edit(self):
        attached = "Archivo `x.py` (python):\n```python\ndef crea():\n    pass\n```\n\n¿Qué hace esto?"
        events, fake = self.play([final("No hace nada.")], user=attached)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["No hace nada."])
        self.assertEqual(len(fake.received), 1)

    def test_what_counts_as_giving_up(self):
        for text in ("No se menciona ninguna carpeta de respaldos.", "No se ha definido ninguna variable.", "No tengo información sobre eso.",
                     "Depende. No puedo proporcionar ese dato sin abrir el archivo.", "Hace falta más contexto.\n\n¿Podrías abrir `avisos.py`?",
                     "¿Podrías proporcionar más información? ¿Hay algún archivo que maneje esto?", "There is no session length defined.", "I couldn’t find it.", "The value is not explicitly defined.", "No parece existir.",
                     "Necesito la definición. Por favor, proporciona el contenido del archivo."):
            self.assertTrue(loop.gives_up(text), text)
        for text in ("", "Listo", "Está en app.py, línea 3.", "La función normalize_phone está en pacientes.py. Quita lo que no es dígito.",
                     "Un decorador envuelve una función. Sirve para añadir algo. No hay que confundirlo con una clase.",
                     "It returns None when the list is empty.", "¿Quieres que revise algo más?"):
            self.assertFalse(loop.gives_up(text), text)

    def test_a_plan_may_list_what_it_will_do(self):
        fake = FakeModel([final("1. Abrir app.py\n2. Voy a revisar quién llama a hola.")])
        with mock.patch.object(loop, "_chat", fake):
            events = list(loop.run([{"role": "user", "content": "¿cómo cambiarías el saludo?"}], self.root, plan=True))
        self.assertEqual(len(fake.received), 1)
        self.assertTrue(next(e for e in events if e["type"] == "final")["content"].startswith("1."))

    def test_what_counts_as_an_announced_step(self):
        for text in ("Voy a revisar el archivo.", "No hay resultados. Vamos a usar `glob` para encontrar los módulos.", "Buscaré en los tests.",
                     "Déjame abrir **app.py**…", "Necesito ver el contenido de app.py.", "Let me check the config.", "I’ll search for \"timeout\".",
                     "Voy a usar search_text:\n```json\n{\"pattern\": \n```", "Voy a leerlo. Un momento, por favor.", "Voy a revisar los tests. ¿Te parece bien?",
                     "Vamos a buscar «session». También podemos usar `glob` para ver los archivos.", "Voy a abrir app.py. Esto nos permitirá ver el saludo.",
                     "Vamos a buscar el saludo. También podemos listar la carpeta.\n\n¿Puedes ejecutar esto por mí?\n\n1. Buscar «hola».\n2. Listar los archivos."):
            self.assertTrue(loop.announces_step(text), text)
        for text in ("", "Listo", "Está en app.py, línea 3.", "Voy a revisar app.py. La función hola devuelve 'hola'.",
                     "¿Quieres que revise los tests?", "Está en app.py. ¿Quieres que lo revise?", "Si quieres, voy a revisar los tests.", "Pásame el error y lo revisamos.",
                     "Let me know if you need anything else.", "I'll review it if you share the file.", "Puedes buscar con grep.",
                     "Vamos a analizar el código: la función suma dos números.", "Voy a crear un ejemplo:\n```python\nx = 1\n```",
                     "Vamos a leer un archivo con Python:\n```python\nopen('a')\n```", "El servidor va a buscar en la caché.",
                     "Ahora voy a agregar el test.", "Voy a leer app.py. Podemos ver que hola devuelve 'hola'.",
                     "Está en app.py. También podemos usar grep."):
            self.assertFalse(loop.announces_step(text), text)
        self.assertTrue(loop.announces_step("Ahora voy a agregar el test.", edits=True))

    def test_fixing_a_bug_never_edits_the_tests(self):
        Path(self.root, "tests").mkdir()
        Path(self.root, "tests", "test_app.py").write_text("assert 1\n", encoding="utf-8")
        events, _ = self.play([call("edit_file", path="tests/test_app.py", old_text="assert 1", new_text="assert 2"), final()],
                              answers=[True], user="los tests fallan, arréglalo")
        self.assertIn("assert 1", Path(self.root, "tests", "test_app.py").read_text(encoding="utf-8"))
        self.assertIn("especificación", [e for e in events if e["type"] == "tool_result" and e["name"] == "edit_file"][0]["output"])
        # no se le ofrece al usuario aprobar la edicion de un test (la unica aprobacion posible es la de ejecutar los tests)
        asked = [e["name"] for e in events if e["type"] == "tool_call" and e["needs_approval"]]
        self.assertNotIn("edit_file", asked)

    def test_writing_tests_is_allowed_when_asked(self):
        self.assertFalse(loop._protects_tests("agrega un test para hola"))
        self.assertTrue(loop._protects_tests("hay un bug, corrígelo"))

    def test_append_file_adds_code_without_old_text(self):
        events, _ = self.play([call("read_file", path="app.py"), call("append_file", path="app.py", content="def adios():\n    return 'adios'"),
                               final()], answers=[True], user="agrega una función adios")
        text = self.read_app()
        self.assertTrue(text.startswith("def hola():") and text.rstrip().endswith("return 'adios'"))
        self.assertIn("Sintaxis válida", [e for e in events if e["type"] == "tool_result"][-1]["output"])

    def test_narrating_model_is_forced_into_a_structured_tool_call(self):
        reply = '{"tool": "edit_file", "arguments": {"path": "app.py", "old_text": "", "new_text": "def adios():\\n    return 1"}}'
        with mock.patch.object(agent_chat, "_chat_json", return_value=reply) as forced:
            events, fake = self.play([final("voy a agregarla"), final("claro, ya casi"), final("listo")],
                                     answers=[True], user="agrega una función adios a app.py")
        self.assertEqual(forced.call_count, 2)  # la llamada forzada y despues el juez de completitud (que aqui no ve que falte nada)
        call_ev = next(e for e in events if e["type"] == "tool_call")
        self.assertEqual(call_ev["name"], "append_file")  # edit_file sin old_text se convierte en agregar
        self.assertIn("def adios()", self.read_app())
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["listo"])
        # la llamada forzada queda en la conversacion como una herramienta mas
        self.assertTrue(any(m.get("tool_calls") for m in fake.received[-1] if m["role"] == "assistant"))

    def test_forced_call_with_invalid_json_or_missing_args_falls_back_to_the_honest_warning(self):
        for bad in ("esto no es json", '{"tool": "borrar_todo", "arguments": {}}',
                    '{"tool": "append_file", "arguments": {"path": "app.py"}}'):
            with mock.patch.object(agent_chat, "_chat_json", return_value=bad):
                events, _ = self.play([final("a"), final("b"), final("c")], user="agrega una función adios a app.py")
            self.assertTrue([e["content"] for e in events if e["type"] == "final"][0].startswith("⚠ No modifiqué ningún archivo."), bad)
            self.assertNotIn("adios", self.read_app())

    def test_tool_call_written_as_python_text_is_understood_and_never_evaluated(self):
        bs = chr(92)
        text = ('Voy a agregarla:' + chr(10) + 'append_file(path="app.py", content="def adios():' + bs + 'n    return (1)' + bs + 'n")')
        events, _ = self.play([final(text), final("listo")], answers=[True], user="agrega adios a app.py")
        self.assertEqual(next(e for e in events if e["type"] == "tool_call")["name"], "append_file")
        self.assertIn("def adios():", self.read_app())
        evil = 'read_file(path=__import__("os").system("echo pwned"))'
        self.assertEqual(parsing._calls_from_python_syntax(evil), [])
        self.assertEqual(parsing._calls_from_python_syntax('formatear_disco(path="/")'), [])

    def test_tool_call_written_as_json_text_is_understood_even_inside_a_code_block(self):
        text = 'Usa esto:\n```json\n{"name": "append_file", "arguments": {"path": "app.py", "content": "def adios():\\n    return 1\\n"}}\n```'
        events, _ = self.play([final(text), final("listo")], answers=[True], user="agrega adios a app.py")
        self.assertEqual(next(e for e in events if e["type"] == "tool_call")["name"], "append_file")
        self.assertIn("def adios():", self.read_app())
        self.assertEqual(parsing._calls_from_json_text('{"name": "borrar_todo", "arguments": {}}'), [])
        self.assertEqual(parsing._calls_from_json_text('{"a": 1} texto {roto'), [])

    def test_a_flood_of_tool_calls_in_one_message_is_capped(self):
        flood = {"role": "assistant", "content": "",
                 "tool_calls": [{"function": {"name": "list_files", "arguments": {}}} for _ in range(30)]}
        events, fake = self.play([flood, final("ok")])
        self.assertEqual(len([e for e in events if e["type"] == "tool_call"]), loop.MAX_CALLS_PER_STEP)
        sent_back = [m for m in fake.received[1] if m.get("role") == "assistant" and m.get("tool_calls")][0]
        self.assertEqual(len(sent_back["tool_calls"]), loop.MAX_CALLS_PER_STEP)

    def test_completion_judge_applies_the_missing_half_of_a_two_part_request(self):
        verdict = ('{"complete": false, "missing": "el test", "tool": "append_file", '
                   '"arguments": {"path": "app.py", "content": "def test_hola():\\n    assert hola() == \'hola\'"}}')
        with mock.patch.object(agent_chat, "_chat_json", return_value=verdict) as judge:
            events, _ = self.play([call("append_file", path="app.py", content="def adios():\n    return 1"),
                                   final("agregué adios"), final("y también el test")],
                                  answers=[True, True], user="agrega adios a app.py junto con su test")
        self.assertEqual(judge.call_count, 1)  # el juez se consulta una sola vez por tarea
        self.assertIn("def adios()", self.read_app())
        self.assertIn("def test_hola()", self.read_app())
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["y también el test"])

    def test_completion_judge_stays_quiet_when_everything_is_done_or_nothing_was_edited(self):
        with mock.patch.object(agent_chat, "_chat_json", return_value='{"complete": true}') as judge:
            events, _ = self.play([call("append_file", path="app.py", content="def adios():\n    return 1"), final("listo")],
                                  answers=[True], user="agrega adios a app.py")
        self.assertEqual(judge.call_count, 1)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["listo"])
        with mock.patch.object(agent_chat, "_chat_json", side_effect=AssertionError("no debia consultar")):
            self.play([final("hace hola")], user="explica app.py")  # no es una tarea de modificar

    def test_forcing_is_not_used_for_questions_plan_or_readonly(self):
        with mock.patch.object(agent_chat, "_chat_json", side_effect=AssertionError("no debia forzar")):
            self.play([final("hace hola")], user="explica app.py")
            self.play([final("a"), final("b"), final("c")], mode="readonly", user="agrega una función")

    def test_two_part_requests_are_split_and_never_over_split(self):
        parts = loop.split_request("Agrega a calc.py una función power(a, b), y un test para ella.")
        self.assertEqual(len(parts), 2)
        self.assertIn("test", parts[1].lower())
        self.assertIn("power", parts[1])  # la segunda parte conserva el contexto
        self.assertEqual(len(loop.split_request("Arregla el bug y luego corre los tests")), 2)
        for single in ("Renombra calc_total a compute_total en todo el proyecto, incluidos los tests, sin romper nada.",
                       "Corrige el color y el tamaño del botón", "Explícame qué hace esto"):
            self.assertEqual(loop.split_request(single), [single])

    def test_each_part_of_a_split_request_is_worked_on_in_turn(self):
        events, fake = self.play([call("append_file", path="app.py", content="def adios():\n    return 1"), final("primera parte"),
                                  call("append_file", path="app.py", content="def test_adios():\n    assert adios() == 1"), final("segunda parte")],
                                 answers=[True, True], user="agrega la función adios a app.py, y un test para ella")
        self.assertIn("def adios()", self.read_app())
        self.assertIn("def test_adios()", self.read_app())
        self.assertTrue(any("Paso 2 de 2" in e.get("content", "") for e in events if e["type"] == "text"))
        second_prompt = [m for m in fake.received[2] if m["role"] == "user"][-1]["content"]
        self.assertIn("Ahora haz esto", second_prompt)
        self.assertEqual([e["content"] for e in events if e["type"] == "final"][-1], "segunda parte")

    def test_model_error_in_the_first_part_does_not_continue_with_the_next_parts(self):
        with mock.patch.object(loop, "_chat", side_effect=ConnectionError("Ollama no disponible")) as chat:
            events = list(loop.run([{"role": "user", "content": "agrega la función adios a app.py, y un test para ella"}], self.root))
        self.assertEqual(chat.call_count, 1)
        self.assertEqual([e["type"] for e in events].count("error"), 1)
        self.assertFalse(any("Paso 2" in e.get("content", "") for e in events if e["type"] == "text"))
        self.assertEqual(events[-1]["type"], "done")

    def test_tool_log_summarises_actions(self):
        events, _ = self.play([call("read_file", path="app.py"), final()])
        self.assertEqual(events[-1]["type"], "done")
        self.assertIn("read_file(app.py)", events[-1]["tool_log"][0])

    def test_project_skills_are_injected_into_the_system_prompt(self):
        skill_dir = Path(self.root, ".smartorch", "skills", "revisar")
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: revisar\ndescription: Revisa seguridad del codigo\n---\n"
            "Pasos: busca secretos y valida entradas.\n", encoding="utf-8")
        _, fake = self.play([final("ok")], user="revisa la seguridad con la skill revisar")
        system = fake.received[0][0]["content"]
        self.assertIn("SKILL: revisar", system)
        self.assertIn("busca secretos", system)

    def test_architect_plans_with_deep_model_then_edits_with_fast(self):
        roles_seen = []

        def fake(model, messages, specs=None, eff=None, role=None, **_):
            roles_seen.append(role)
            if role == "deep":
                return {"role": "assistant", "content": "1. Edita app.py cambiando el retorno."}
            return {"role": "assistant", "content": "listo"}

        with mock.patch.object(loop, "_strong_cloud", return_value=True), \
             mock.patch.object(loop.providers, "active_roles", return_value={"fast": "flash", "deep": "pro"}), \
             mock.patch.object(loop, "_chat", fake):
            events = list(loop.run([{"role": "user", "content": "arregla el bug"}], self.root, effort="maximo"))

        self.assertIn("deep", roles_seen)
        self.assertIn("fast", roles_seen)
        self.assertTrue(any("Arquitecto" in e.get("content", "") for e in events))
        self.assertTrue(any("Editor (Flash)" in e.get("content", "") for e in events))

    def test_cancel_stops_the_run_before_the_next_tool(self):
        started = threading.Event()
        release = threading.Event()

        def fake(model, messages, specs=None, eff=None, **_):
            started.set()
            release.wait(5)  # simula un modelo lento: cancelamos mientras piensa
            return call("read_file", path="app.py")

        events: list[dict] = []

        def worker():
            for ev in loop.run([{"role": "user", "content": "arregla el bug"}], self.root,
                               session_id="ses_cancel_test"):
                events.append(ev)

        with mock.patch.object(loop, "_chat", fake):
            th = threading.Thread(target=worker, daemon=True)
            th.start()
            self.assertTrue(started.wait(5))
            self.assertTrue(loop.cancel("ses_cancel_test"))
            release.set()
            th.join(5)

        self.assertFalse(th.is_alive())
        finals = [e["content"] for e in events if e["type"] == "final"]
        self.assertTrue(finals and "Cancelado" in finals[-1])
        self.assertNotIn("tool_call", self.types(events))


if __name__ == "__main__":
    unittest.main()
