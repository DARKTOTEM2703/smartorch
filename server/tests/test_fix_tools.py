import ast
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import failure, tools
from smartorch.agent.tools import SandboxError
from smartorch.core import codegraph, datadir

SRC = '''"""Calc."""


def add(a, b):
    return a + b


class Cart:
    def total(self, items):
        # BUG
        return sum(items) * 2

    @staticmethod
    def label():
        return "cart"


def divide(a, b):
    # BUG: deberia dividir
    return a * b
'''


class EditFunctionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-editfn-"))
        (self.root / "calc.py").write_text(SRC, encoding="utf-8")
        self.sb = tools.Sandbox(str(self.root))

    def text(self):
        return (self.root / "calc.py").read_text(encoding="utf-8")

    def test_replaces_a_module_function_by_name_keeping_the_rest(self):
        out = tools.edit_function(self.sb, "calc.py", "divide", "def divide(a, b):\n    return a / b")
        self.assertTrue(out.ok)
        text = self.text()
        ast.parse(text)
        self.assertIn("def divide(a, b):\n    return a / b", text)
        self.assertNotIn("BUG: deberia", text)
        self.assertIn("def add(a, b):", text)
        self.assertIn("class Cart:", text)

    def test_replaces_a_method_with_the_right_indentation(self):
        tools.edit_function(self.sb, "calc.py", "Cart.total", "def total(self, items):\n    return sum(items)")
        text = self.text()
        ast.parse(text)
        self.assertIn("    def total(self, items):\n        return sum(items)\n", text)
        self.assertNotIn("* 2", text)
        self.assertIn("    @staticmethod", text)  # el resto de la clase queda intacto

    def test_short_method_name_works_when_it_is_unambiguous_and_keeps_decorators(self):
        tools.edit_function(self.sb, "calc.py", "label", '@staticmethod\ndef label():\n    return "nuevo"')
        text = self.text()
        ast.parse(text)
        self.assertEqual(text.count("@staticmethod"), 1)
        self.assertIn('return "nuevo"', text)

    def test_refusals_come_with_guidance(self):
        cases = [
            (("calc.py", "no_existe", "def no_existe():\n    pass"), "Funciones que sí hay"),
            (("calc.py", "divide", "def otra(a, b):\n    return 1"), "SOLO la función «divide»"),
            (("calc.py", "divide", "def divide(a, b):\n    return ("), "error de sintaxis"),
            (("calc.py", "divide", ""), "no puede estar vacío"),
            (("calc.py", "divide", "def divide(a, b):\n    return 1\n\ndef extra():\n    pass"), "SOLO la función"),
            (("nada.txt", "divide", "def divide(): pass"), "no es un archivo Python"),
        ]
        for args, fragment in cases:
            with self.assertRaises(SandboxError) as ctx:
                tools.edit_function(self.sb, *args)
            self.assertIn(fragment, str(ctx.exception))
        self.assertEqual(self.text(), SRC)  # ningun intento fallido toca el archivo

    def test_ambiguous_names_ask_for_the_full_name(self):
        (self.root / "dup.py").write_text("class A:\n    def run(self):\n        return 1\n\n\nclass B:\n    def run(self):\n        return 2\n", encoding="utf-8")
        with self.assertRaises(SandboxError) as ctx:
            tools.edit_function(self.sb, "dup.py", "run", "def run(self):\n    return 3")
        self.assertIn("A.run", str(ctx.exception))
        self.assertTrue(tools.edit_function(self.sb, "dup.py", "B.run", "def run(self):\n    return 3").ok)

    def test_is_mutating_previewed_and_offered_to_the_model(self):
        self.assertTrue(tools.is_mutating("edit_function"))
        args = {"path": "calc.py", "name": "divide", "new_code": "def divide(a, b):\n    return a / b"}
        self.assertIn("+    return a / b", tools.preview(self.sb, "edit_function", args))
        self.assertEqual(self.text(), SRC)
        self.assertIn("edit_function", [s["function"]["name"] for s in tools.specs_for()])
        self.assertNotIn("edit_function", [s["function"]["name"] for s in tools.specs_for(plan=True)])


class FailureFocusTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-focus-"))
        (self.root / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef divide(a, b):\n    return a * b\n", encoding="utf-8")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom calc import add, divide\n\n\nclass T(unittest.TestCase):\n    def test_divide(self):\n"
            "        self.assertEqual(divide(6, 3), 2)\n", encoding="utf-8")
        patcher = mock.patch.object(datadir, "DATA_DIR", tempfile.mkdtemp(prefix="so-focusdata-"))
        patcher.start()
        self.addCleanup(patcher.stop)
        codegraph.build(str(self.root))
        self.known = codegraph.names(str(self.root))

    def run_tests(self):
        import subprocess
        import sys
        return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover"], cwd=self.root, capture_output=True, text=True).stderr

    def test_an_assertion_failure_points_at_the_function_the_test_calls(self):
        out = self.run_tests()
        self.assertEqual(failure.implicated_symbols(out, self.root, self.known), ["divide"])

    def test_an_exception_inside_the_code_points_at_that_frame(self):
        trace = ('Traceback (most recent call last):\n  File "%s", line 6, in test_divide\n    self.assertEqual(divide(6, 0), 2)\n'
                 '  File "%s", line 6, in divide\n    return a / b\nZeroDivisionError: division by zero\n'
                 % (self.root / "tests" / "test_calc.py", self.root / "calc.py"))
        self.assertEqual(failure.implicated_symbols(trace, self.root, self.known)[0], "divide")

    def test_frames_outside_the_project_and_unknown_names_are_ignored(self):
        trace = 'Traceback:\n  File "C:/Python311/Lib/unittest/case.py", line 10, in assertEqual\n    raise\n'
        self.assertEqual(failure.implicated_symbols(trace, self.root, self.known), [])

    def test_trim_trace_keeps_the_useful_part(self):
        out = "." * 300 + "\nFAIL: test_divide (tests.test_calc.T)\nTraceback...\nAssertionError: 18 != 2\n"
        self.assertTrue(failure.trim_trace(out).startswith("FAIL: test_divide"))
        self.assertLessEqual(len(failure.trim_trace("FAIL: x\n" + "y" * 5000)), failure.MAX_TRACE_CHARS + 30)


if __name__ == "__main__":
    unittest.main()
