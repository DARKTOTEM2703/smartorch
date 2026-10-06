import ast
import tempfile
import unittest
from pathlib import Path

from smartorch.agent import testgen, tools
from smartorch.agent.tools import SandboxError

CALC = "def add(a, b):\n    return a + b\n\n\ndef power(a, b):\n    return a ** b\n"
UNITTEST_FILE = ("import unittest\n\nfrom calc import add\n\n\nclass CalcTests(unittest.TestCase):\n"
                 "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n\nif __name__ == '__main__':\n    unittest.main()\n")


class TestGenTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="so-testgen-"))
        (self.root / "calc.py").write_text(CALC, encoding="utf-8")
        self.sb = tools.Sandbox(str(self.root))

    def write_tests(self, text, name="test_calc.py"):
        (self.root / "tests").mkdir(exist_ok=True)
        (self.root / "tests" / "__init__.py").write_text("", encoding="utf-8")  # unittest discover lo necesita
        (self.root / "tests" / name).write_text(text, encoding="utf-8")

    def test_adds_a_method_to_the_testcase_with_import_and_indent(self):
        self.write_tests(UNITTEST_FILE)
        out = tools.add_test(self.sb, "calc.py", "power", ["power(2, 3) == 8", "power(5, 0) == 1"])
        self.assertTrue(out.ok)
        text = (self.root / "tests" / "test_calc.py").read_text(encoding="utf-8")
        ast.parse(text)
        self.assertIn("from calc import add, power", text)
        self.assertIn("    def test_power(self):\n        self.assertEqual(power(2, 3), 8)\n        self.assertEqual(power(5, 0), 1)", text)
        self.assertLess(text.index("def test_power"), text.index("if __name__"))

    def test_the_generated_test_really_runs(self):
        self.write_tests(UNITTEST_FILE)
        tools.add_test(self.sb, "calc.py", "power", ["power(2, 3) == 8"])
        import subprocess
        import sys
        r = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-v"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("test_power", r.stderr)

    def test_creates_the_test_file_when_there_is_none(self):
        tools.add_test(self.sb, "calc.py", "power", ["power(2, 3) == 8"])
        text = (self.root / "test_calc.py").read_text(encoding="utf-8")
        self.assertIn("from calc import power", text)
        self.assertIn("class CalcTests(unittest.TestCase):", text)
        ast.parse(text)

    def test_uses_tests_folder_when_it_exists_and_dotted_import_for_packages(self):
        (self.root / "shop").mkdir()
        (self.root / "shop" / "pricing.py").write_text("def total(x):\n    return x\n", encoding="utf-8")
        (self.root / "tests").mkdir()
        tools.add_test(self.sb, "shop/pricing.py", "total", ["total(3) == 3"])
        text = (self.root / "tests" / "test_pricing.py").read_text(encoding="utf-8")
        self.assertIn("from shop.pricing import total", text)

    def test_pytest_style_files_get_plain_asserts(self):
        self.write_tests("from calc import add\n\n\ndef test_add():\n    assert add(1, 1) == 2\n")
        tools.add_test(self.sb, "calc.py", "power", ["power(2, 2) == 4"])
        text = (self.root / "tests" / "test_calc.py").read_text(encoding="utf-8")
        self.assertIn("def test_power():\n    assert power(2, 2) == 4", text)
        self.assertIn("from calc import add, power", text)

    def test_repeating_gets_a_unique_name_and_does_not_duplicate_the_import(self):
        self.write_tests(UNITTEST_FILE)
        tools.add_test(self.sb, "calc.py", "power", ["power(2, 3) == 8"])
        tools.add_test(self.sb, "calc.py", "power", ["power(3, 2) == 9"])
        text = (self.root / "tests" / "test_calc.py").read_text(encoding="utf-8")
        self.assertIn("def test_power(self)", text)
        self.assertIn("def test_power_2(self)", text)
        self.assertEqual(text.count("import add, power"), 1)

    def test_non_equality_checks_become_asserttrue(self):
        self.write_tests(UNITTEST_FILE)
        tools.add_test(self.sb, "calc.py", "power", ["power(2, 3) > 7"])
        self.assertIn("self.assertTrue(power(2, 3) > 7)", (self.root / "tests" / "test_calc.py").read_text(encoding="utf-8"))

    def test_bad_requests_are_refused_with_guidance(self):
        cases = [
            (("calc.py", "no_existe", ["no_existe(1) == 1"]), "Agrégala primero"),
            (("nada.py", "power", ["power(1, 1) == 1"]), "no es un módulo Python existente"),
            (("calc.py", "power", []), "al menos una comprobación"),
            (("calc.py", "power", ["power(2, 3) =="]), "no es una expresión de Python válida"),
            (("calc.py", "power", ["add(1, 1) == 2"]), "no llama a power"),
        ]
        for args, fragment in cases:
            with self.assertRaises(SandboxError) as ctx:
                tools.add_test(self.sb, *args)
            self.assertIn(fragment, str(ctx.exception))
        self.assertFalse((self.root / "test_calc.py").exists())

    def test_it_is_a_mutating_tool_with_preview_and_is_offered_to_the_model(self):
        self.write_tests(UNITTEST_FILE)
        self.assertTrue(tools.is_mutating("add_test"))
        args = {"module": "calc.py", "function": "power", "assertions": ["power(2, 3) == 8"]}
        self.assertIn("+    def test_power(self):", tools.preview(self.sb, "add_test", args))
        self.assertEqual((self.root / "tests" / "test_calc.py").read_text(encoding="utf-8"), UNITTEST_FILE)  # la vista previa no escribe
        self.assertIn("add_test", [s["function"]["name"] for s in tools.specs_for()])
        self.assertNotIn("add_test", [s["function"]["name"] for s in tools.specs_for(plan=True)])

    def test_a_single_string_assertion_is_accepted(self):
        self.write_tests(UNITTEST_FILE)
        self.assertTrue(tools.add_test(self.sb, "calc.py", "power", "power(2, 3) == 8").ok)


if __name__ == "__main__":
    unittest.main()
