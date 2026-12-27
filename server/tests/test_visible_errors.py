"""Los fallos se registran: un `except Exception` mudo escondió varios errores reales durante meses."""
import ast
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import smartorch
from smartorch import serve
from smartorch.core import cloud_settings

PACKAGE = Path(smartorch.__file__).parent


def _is_broad(node):
    kinds = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
    return any(k is None or getattr(k, "id", "") in ("Exception", "BaseException") for k in kinds)


def _tells_someone(node):
    for x in (n for stmt in node.body for n in ast.walk(stmt)):
        if isinstance(x, ast.Raise) or isinstance(x, ast.Name) and x.id == node.name:
            return True
        if isinstance(x, ast.Attribute) and getattr(x.value, "id", "") == "logger":
            return True
    return False


class NoSilentHandlers(unittest.TestCase):
    def test_broad_handlers_log_or_explain_why_not(self):
        silent = []
        for path in PACKAGE.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            lines = source.splitlines()
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ExceptHandler) and _is_broad(node) and not _tells_someone(node) \
                        and "#" not in lines[node.lineno - 1]:
                    silent.append(f"{path.relative_to(PACKAGE)}:{node.lineno}")
        self.assertEqual(silent, [], "registra el error con logger, o explica en la línea del except por qué se ignora")


class RepeatedErrors(unittest.TestCase):
    def test_same_warning_once_per_period_and_info_always(self):
        f = serve._NoRepeat(60)

        def passes(level, msg):
            return f.filter(logging.LogRecord("x", level, "", 0, msg, (), None))
        self.assertEqual([passes(logging.WARNING, "a"), passes(logging.WARNING, "a"), passes(logging.WARNING, "b")], [True, False, True])
        self.assertTrue(passes(logging.INFO, "i") and passes(logging.INFO, "i"))


class DamagedCloudConfig(unittest.TestCase):
    def test_keys_are_kept_in_a_copy_before_starting_over(self):
        path = Path(tempfile.mkdtemp()) / "cloud_config.json"
        damaged = '{"providers": {"groq": {"api_key": "valor-de-prueba"'
        path.write_text(damaged, encoding="utf-8")
        self.addCleanup(setattr, cloud_settings, "_cache", None)
        cloud_settings._cache = None
        with mock.patch.object(cloud_settings, "_path", lambda: path), self.assertLogs(cloud_settings.logger, "ERROR"):
            cloud_settings.save({"cloud_mode": "ollama"})
            self.assertEqual(cloud_settings.load()["cloud_mode"], "ollama")
        self.assertEqual(path.with_name("cloud_config.json.dañado").read_text(encoding="utf-8"), damaged)


if __name__ == "__main__":
    unittest.main()
