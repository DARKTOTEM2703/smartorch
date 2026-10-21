"""Tests para smartorch.core.prompt_compression — compresión AST de prompts."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import unittest
from smartorch.core.prompt_compression import compress_code_for_context, compress_file_list


_PYTHON_CODE = '''
import os
import re
from pathlib import Path

def authenticate_user(username: str, password: str) -> bool:
    """Verifica credenciales contra la base de datos."""
    if not username or not password:
        return False
    return username == "admin"

def reset_password(email: str) -> str:
    """Genera un token de reset de contraseña."""
    import secrets
    token = secrets.token_hex(32)
    return token

class UserManager:
    """Gestor de usuarios del sistema."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.users: dict = {}

    def create_user(self, username: str, email: str) -> int:
        """Crea un usuario nuevo. Devuelve su id."""
        user_id = len(self.users) + 1
        self.users[user_id] = {"username": username, "email": email}
        return user_id

    def delete_user(self, user_id: int) -> bool:
        return self.users.pop(user_id, None) is not None
'''

# Código short enough to pass through unchanged
_SHORT_CODE = "def foo(): return 1"


class TestCompressCodeForContext(unittest.TestCase):
    def test_short_code_returned_as_is(self):
        result = compress_code_for_context(_SHORT_CODE, query="foo", max_chars=2000)
        self.assertEqual(result, _SHORT_CODE)

    def test_output_within_max_chars(self):
        result = compress_code_for_context(_PYTHON_CODE, query="autenticacion", max_chars=800)
        self.assertLessEqual(len(result), 800)

    def test_relevant_function_included_over_irrelevant(self):
        result = compress_code_for_context(_PYTHON_CODE, query="authenticate password", max_chars=1200)
        # La función relevante debe aparecer
        self.assertIn("authenticate_user", result)

    def test_syntax_error_returns_truncated_code(self):
        bad_code = "def broken(\n    # sin cierre\n" + "x" * 2000
        result = compress_code_for_context(bad_code, query="broken", max_chars=500)
        # No debe lanzar excepción; devuelve truncación
        self.assertIsInstance(result, str)
        self.assertLessEqual(len(result), 500)

    def test_empty_code_returns_empty(self):
        result = compress_code_for_context("", query="anything", max_chars=1000)
        # "" tiene len 0 <= max_chars → devuelve tal cual
        self.assertEqual(result, "")

    def test_imports_preserved(self):
        result = compress_code_for_context(_PYTHON_CODE, query="path", max_chars=2000)
        self.assertTrue("import" in result.lower())

    def test_class_included_for_relevant_query(self):
        result = compress_code_for_context(_PYTHON_CODE, query="UserManager crear usuario", max_chars=2500)
        self.assertIn("UserManager", result)


class TestCompressFileList(unittest.TestCase):
    def test_empty_dict_returns_empty(self):
        result = compress_file_list({}, query="anything")
        self.assertEqual(result, "")

    def test_multiple_files_within_budget(self):
        files = {
            "auth.py": _PYTHON_CODE,
            "utils.py": "def helper(): pass\n",
        }
        result = compress_file_list(files, query="auth", total_budget=3000)
        self.assertLessEqual(len(result), 3000)
        self.assertIn("auth.py", result)

    def test_includes_filename_headers(self):
        files = {"mymodule.py": "def foo(): pass"}
        result = compress_file_list(files, query="foo", total_budget=500)
        self.assertIn("mymodule.py", result)

    def test_total_budget_respected(self):
        files = {f"file{i}.py": _PYTHON_CODE for i in range(5)}
        result = compress_file_list(files, query="anything", total_budget=2000)
        self.assertLessEqual(len(result), 2000)


if __name__ == "__main__":
    unittest.main()
