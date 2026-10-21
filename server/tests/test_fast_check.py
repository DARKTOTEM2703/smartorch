"""Tests para critique.fast_check — verificación AST sin LLM."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import unittest
from smartorch.core.critique import fast_check, format_fast_check


class TestFastCheck(unittest.TestCase):
    def test_clean_code_no_issues(self):
        code = '''
def add(a: int, b: int) -> int:
    return a + b

def greet(name: str) -> str:
    return f"Hola {name}"
'''
        issues = fast_check(code)
        self.assertEqual(issues, [])

    def test_detects_syntax_error(self):
        code = "def broken(\n    # sin cierre"
        issues = fast_check(code)
        self.assertTrue(len(issues) > 0)
        self.assertTrue(any("SyntaxError" in i for i in issues))

    def test_detects_dead_code_after_return(self):
        code = '''
def process(x: int) -> int:
    return x * 2
    y = x + 1
    return y
'''
        issues = fast_check(code)
        self.assertTrue(len(issues) > 0)
        self.assertTrue(any("inalcanzable" in i.lower() for i in issues))

    def test_empty_code_no_issues(self):
        issues = fast_check("")
        self.assertEqual(issues, [])

    def test_class_with_methods_no_false_positives(self):
        code = '''
class Calculator:
    def add(self, a, b):
        return a + b

    def subtract(self, a, b):
        return a - b

    def multiply(self, a, b):
        return a * b
'''
        issues = fast_check(code)
        self.assertEqual(issues, [])

    def test_returns_at_most_8_issues(self):
        # Código con muchos problemas potenciales
        code = "\n".join([
            f"def f{i}() -> int:\n    return 1\n    x = 2"
            for i in range(20)
        ])
        issues = fast_check(code)
        self.assertLessEqual(len(issues), 8)

    def test_nested_functions_no_crash(self):
        code = '''
def outer():
    def inner(x):
        return x + 1
    return inner(5)
'''
        issues = fast_check(code)
        # No debe lanzar excepción
        self.assertIsInstance(issues, list)


class TestFormatFastCheck(unittest.TestCase):
    def test_empty_issues_returns_empty_string(self):
        result = format_fast_check([])
        self.assertEqual(result, "")

    def test_formats_issues_with_header(self):
        issues = ["Función 'foo' línea 3: código inalcanzable"]
        result = format_fast_check(issues)
        self.assertIn("Fast-check", result)
        self.assertIn("inalcanzable", result)

    def test_numbering(self):
        issues = ["issue uno", "issue dos"]
        result = format_fast_check(issues)
        self.assertIn("1.", result)
        self.assertIn("2.", result)


if __name__ == "__main__":
    unittest.main()
