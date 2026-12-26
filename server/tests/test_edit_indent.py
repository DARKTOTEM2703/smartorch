"""edit_file conserva la sangría cuando el modelo copia la línea sin ella."""
import tempfile
import unittest
from pathlib import Path

from smartorch.agent import tools as T

CODE = "def divide(a, b):\n    # nota\n    return a * b\n"


class EditIndentTests(unittest.TestCase):
    def edit(self, new, old="return a * b", name="calc.py", code=CODE):
        root = tempfile.mkdtemp(prefix="so-indent-")
        path = Path(root, name)
        path.write_text(code, encoding="utf-8")
        T.edit_file(T.Sandbox(root), name, old, new)
        return path.read_text(encoding="utf-8")

    def test_lines_without_indent_are_indented(self):
        self.assertEqual(self.edit("if b == 0:\n    raise ValueError('cero')\nreturn a / b"),
                         "def divide(a, b):\n    # nota\n    if b == 0:\n        raise ValueError('cero')\n    return a / b\n")

    def test_already_correct_indent_is_kept(self):
        self.assertIn("    r = a / b\n    return r\n", self.edit("r = a / b\n    return r"))

    def test_new_top_level_function_stays_top_level(self):
        self.assertIn("\ndef power(a, b):\n    return a ** b\n",
                      self.edit("return a / b\n\n\ndef power(a, b):\n    return a ** b"))

    def test_broken_code_and_other_languages_are_left_as_given(self):
        self.assertIn("    if (:\nreturn 1", self.edit("if (:\nreturn 1"))
        self.assertIn("    uno\ndos", self.edit("uno\ndos", old="x", name="a.md", code="    x\n"))

    def test_multi_replace_too(self):
        root = tempfile.mkdtemp(prefix="so-indent-")
        Path(root, "calc.py").write_text(CODE, encoding="utf-8")
        T.multi_replace(T.Sandbox(root), "calc.py", [{"old_text": "return a * b", "new_text": "if not b:\n    return None\nreturn a / b"}])
        self.assertIn("    if not b:\n        return None\n    return a / b\n", Path(root, "calc.py").read_text(encoding="utf-8"))
