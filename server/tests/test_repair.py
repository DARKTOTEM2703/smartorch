"""El agente aprovecha lo que el modelo ya acertó: repara la forma de la llamada y le hace contestar."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import chat as agent_chat
from smartorch.agent import loop, parsing, repair
from smartorch.agent import tools as T
from smartorch.agent.state import RunState
from smartorch.core import datadir, effort


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-repair-"))
        self.write("calc.py", "def divide(a, b):\n    return a * b\n")
        self.write("pkg/util.py", "def slug(x):\n    return x.lower()\n")
        self.write("tests/test_calc.py", "from calc import divide\n\ndef test_divide():\n    assert divide(6, 3) == 2\n")

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def state(self, protect=True, request=""):
        return RunState(root=self.root, sandbox=T.Sandbox(str(self.root)), eff=effort.get("normal"), approval="auto",
                      plan=False, web=False, model="m", protect_tests=protect, request=request)

    def fix(self, tool, protect=True, **args):
        st = self.state(protect)
        return repair.repair_args(st, tool, args), args

    def test_function_is_found_where_it_lives(self):
        for wrong in ("tests/calc.py", "tests/test_calc.py", "src/calc.py"):
            note, args = self.fix("edit_function", path=wrong, name="divide", new_code="x")
            self.assertEqual(args["path"], "calc.py", wrong)
            self.assertIn(wrong, note)

    def test_add_test_pointed_at_the_test_file(self):
        self.write("Otro/Mod.py", "def Other():\n    return 1\n")
        for wrong in ("test_calc", "tests/test_calc.py", "tests.test_calc", "nope.py", ""):
            note, args = self.fix("add_test", module=wrong, function="divide", assertions=["divide(6, 3) == 2"])
            self.assertEqual(args["module"], "calc.py", wrong)
            self.assertIn("calc.py", note)
        for ok in ("calc.py", "Otro/Mod.py"):
            self.assertEqual(self.fix("add_test", module=ok, function="nueva", assertions=[])[1]["module"], ok)
        self.assertEqual(self.fix("add_test", module="test_calc", function="nueva", assertions=[])[1]["module"], "test_calc")

    def test_edit_is_sent_to_the_only_file_with_that_text(self):
        _, args = self.fix("edit_file", path="tests/test_calc.py", old_text="return a * b", new_text="return a / b")
        self.assertEqual(args["path"], "calc.py")

    def test_ambiguous_or_short_is_left_alone(self):
        self.write("other.py", "def divide(a, b):\n    return a * b\n")
        for tool, extra in (("edit_function", {"name": "divide"}), ("edit_file", {"old_text": "return a * b"})):
            note, args = self.fix(tool, path="nope.py", **extra)
            self.assertEqual((note, args["path"]), ("", "nope.py"))
        _, args = self.fix("edit_file", path="nope.py", old_text="lower", new_text="x")
        self.assertEqual(args["path"], "nope.py")

    def test_valid_paths_are_never_touched(self):
        self.assertEqual(self.fix("edit_function", path="calc.py", name="slug")[0], "")
        # si el usuario pidió tocar tests, su ruta vale
        self.assertEqual(self.fix("edit_file", protect=False, path="tests/test_calc.py", old_text="return a * b")[0], "")

    def test_read_by_name_and_new_files(self):
        self.assertEqual(self.fix("read_file", path="util.py")[1]["path"], "pkg/util.py")
        self.assertEqual(self.fix("append_file", path="calc2.py", content="x")[0], "")

    def test_escaping_the_workspace_is_not_followed(self):
        note, args = self.fix("read_file", path="../../etc/passwd")
        self.assertEqual((note, args["path"]), ("", "../../etc/passwd"))

    def test_editing_a_requested_new_function_creates_it(self):
        code = "def power(a, b):\n    return a ** b"
        ask = "Agrega a calc.py una función power(a, b)"

        def new(request, name="power", path="tests/test_calc.py", code=code):
            return repair.new_function_call(self.state(request=request), "edit_function",
                                            {"path": path, "name": name, "new_code": code})
        self.assertEqual(new(ask), {"path": "calc.py", "content": code + "\n"})
        self.assertEqual(new(ask, path="pkg/util.py")["path"], "pkg/util.py")
        self.assertIsNone(new("Agrega una función a calc.py"))                       # el usuario no la nombró
        self.assertIsNone(new("Agrega power"))                                       # no se sabe dónde
        self.assertIsNone(new(ask, code="def otra():\n    pass"))
        self.assertIsNone(new("Cambia divide en calc.py", name="divide", code="def divide(a, b):\n    return a / b"))

    def test_module_and_quoted_assertions(self):
        for given, real in (("calc", "calc.py"), ("pkg.util", "pkg/util.py"), ("util", "pkg/util.py"), ("calc.py", "calc.py")):
            _, args = self.fix("add_test", module=given, function="f", assertions=['"f(2) == 8"', "f(1) == 'a'", "'a' == f(1)"])
            self.assertEqual(args["module"], real)
            self.assertEqual(args["assertions"], ["f(2) == 8", "f(1) == 'a'", "'a' == f(1)"])

    def test_assertions_in_unittest_or_assert_form(self):
        from smartorch.agent.testgen import _assertion_lines
        given = ["self.assertEqual(f(2), 8)", "assert f(1) == 3", "self.assertTrue(f(4))", "self.assertFalse(f(0))", "f(5) == 6"]
        self.assertEqual(_assertion_lines("f", given, "unittest"),
                         ["self.assertEqual(f(2), 8)", "self.assertEqual(f(1), 3)", "self.assertTrue(f(4))",
                          "self.assertTrue(not f(0))", "self.assertEqual(f(5), 6)"])
        self.assertEqual(_assertion_lines("f", given[:1], "pytest"), ["assert f(2) == 8"])

    def test_prose_drops_written_calls(self):
        self.assertEqual(parsing._prose('```json\n{"name": "x", "arguments": {"a": 1}}\n```'), "")
        self.assertEqual(parsing._prose('{"name": "x", "arguments": {}}'), "")
        self.assertEqual(parsing._prose('Voy a leer.\n<tool_call>{"name": "x"}</tool_call>'), "Voy a leer.")
        self.assertEqual(parsing._prose("Usa ```python\nx = 1\n```"), "Usa ```python\nx = 1\n```")


class AnswerTests(unittest.TestCase):
    """Preguntas: si vuelve a buscar lo mismo, contesta con lo encontrado."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-answer-")
        Path(self.root, "pricing.py").write_text("def apply_discount(t):\n    return t / 2\n", encoding="utf-8")
        for p in (mock.patch.object(datadir, "DATA_DIR", tempfile.mkdtemp(prefix="so-answer-data-")),
                  mock.patch.object(agent_chat, "_chat_json", return_value=""),
                  mock.patch.object(loop.analysis, "get_profile", side_effect=RuntimeError("sin analisis"))):
            p.start()
            self.addCleanup(p.stop)

    def play(self, search, answer):
        self.calls = []

        def model(_m, messages, specs, *a, **k):
            self.calls.append((messages, specs))
            if not specs:
                return answer
            args = search(len(self.calls))
            return {"role": "assistant", "content": '```json\n{"name": "search_text", "arguments": {"pattern": "%s"}}\n```' % args}

        with mock.patch.object(loop, "_chat", model):
            events = list(loop.run([{"role": "user", "content": "¿Dónde se aplica el descuento?"}], self.root, effort="normal"))
        return [e for e in events if e["type"] == "final"], events

    def test_repeating_a_search_triggers_the_answer(self):
        finals, events = self.play(lambda n: "discount", {"content": "En pricing.py, apply_discount."})
        self.assertEqual([f["content"] for f in finals], ["En pricing.py, apply_discount."])
        self.assertEqual(len(self.calls), 3)  # buscar, repetir, contestar
        self.assertIn("pricing.py:1", self.calls[-1][0][-1]["content"])
        self.assertFalse([e for e in events if e["type"] == "text" and "arguments" in e["content"]])  # sin JSON al usuario

    def test_step_limit_still_answers(self):
        finals, _ = self.play(lambda n: f"discount|x{n}", {"content": "En pricing.py."})
        self.assertEqual(finals[-1]["content"], "En pricing.py.")

    def test_blank_reply_is_answered_from_the_findings(self):
        replies = iter(["discount", None])
        with mock.patch.object(loop, "_chat", lambda _m, msgs, specs, *a, **k: (
                {"content": "En pricing.py."} if not specs else
                {"content": ""} if next(replies) is None else
                {"content": '{"name": "search_text", "arguments": {"pattern": "discount"}}'})):
            events = list(loop.run([{"role": "user", "content": "¿Dónde se aplica el descuento?"}], self.root, effort="normal"))
        self.assertEqual([e["content"] for e in events if e["type"] == "final"], ["En pricing.py."])

    def test_no_answer_falls_back_to_the_honest_message(self):
        finals, _ = self.play(lambda n: f"discount|x{n}", {"content": ""})
        self.assertIn("Llegué al límite", finals[-1]["content"])

    def test_history_keeps_calls_as_calls(self):
        self.play(lambda n: f"discount|x{n}", {"content": "ok"})
        assistant = [m for m in self.calls[1][0] if m["role"] == "assistant"][0]
        self.assertEqual(assistant["content"], "")
        self.assertEqual(assistant["tool_calls"][0]["function"]["name"], "search_text")


if __name__ == "__main__":
    unittest.main()
