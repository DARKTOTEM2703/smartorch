"""Tests para el modulo de aprendizaje (learning.py) y critique.py."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestTaskType(unittest.TestCase):
    def setUp(self):
        from smartorch.core import learning as LN
        self.LN = LN

    def test_bugfix_detection(self):
        for t in ("arregla el bug de divide", "fix the crash in auth", "hay un error en login"):
            self.assertEqual(self.LN._task_type(t), "bugfix", t)

    def test_feature_detection(self):
        for t in ("agrega un endpoint de logout", "implementa el carrito", "create new user model"):
            self.assertEqual(self.LN._task_type(t), "feature", t)

    def test_refactor_detection(self):
        for t in ("refactoriza el modulo de pagos", "limpia el codigo de auth"):
            self.assertEqual(self.LN._task_type(t), "refactor", t)

    def test_test_detection(self):
        for t in ("agrega tests para divide", "necesito cobertura de tests"):
            self.assertEqual(self.LN._task_type(t), "test", t)

    def test_security_detection(self):
        for t in ("pentest este endpoint", "busca vulnerabilidades xss", "sql injection"):
            self.assertEqual(self.LN._task_type(t), "security", t)

    def test_general_fallback(self):
        self.assertEqual(self.LN._task_type("cuantos archivos hay"), "general")


class TestSimilarity(unittest.TestCase):
    def setUp(self):
        from smartorch.core import learning as LN
        self.LN = LN

    def test_identical_strings_score_1(self):
        self.assertAlmostEqual(self.LN._similarity("fix the divide bug", "fix the divide bug"), 1.0)

    def test_empty_strings_score_0(self):
        self.assertEqual(self.LN._similarity("", "fix bug"), 0.0)

    def test_partial_overlap(self):
        s = self.LN._similarity("fix divide bug", "fix the crash bug")
        self.assertGreater(s, 0.0)
        self.assertLess(s, 1.0)

    def test_no_overlap(self):
        s = self.LN._similarity("arregla el login", "implementa el carrito")
        self.assertLess(s, 0.3)


class TestLearningDB(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        # redirigir DATA_DIR al temporal
        from smartorch.core import datadir as dd
        self._orig = dd.DATA_DIR
        dd.DATA_DIR = self.tmpdir
        # recargar el modulo para que use el nuevo DATA_DIR
        import importlib
        from smartorch.core import learning as LN
        importlib.reload(LN)
        self.LN = LN

    def tearDown(self):
        from smartorch.core import datadir as dd
        dd.DATA_DIR = self._orig

    def test_record_and_stats(self):
        self.LN.record("fix divide", "edit divide.py", "success", True, ["divide.py"], "proj")
        s = self.LN.stats()
        self.assertEqual(s["total"], 1)
        self.assertEqual(s["success"], 1)
        self.assertIn("bugfix", s["by_type"])

    def test_record_failure_not_in_success(self):
        self.LN.record("fix login", "tried nothing", "failure", False, [], "proj")
        s = self.LN.stats()
        self.assertEqual(s["total"], 1)
        self.assertEqual(s["success"], 0)

    def test_get_similar_empty_when_no_data(self):
        result = self.LN.get_similar_examples("fix divide", project="proj")
        self.assertEqual(result, [])

    def test_get_similar_returns_match(self):
        self.LN.record("arregla el bug de divide", "edit divide.py corregido", "success", True, ["divide.py"], "proj")
        result = self.LN.get_similar_examples("arregla el error de divide", project="proj")
        self.assertGreater(len(result), 0)
        self.assertIn("divide", result[0]["task"])

    def test_no_match_below_threshold(self):
        self.LN.record("arregla el bug de divide", "edit", "success", True, ["x.py"], "proj")
        # tarea completamente diferente
        result = self.LN.get_similar_examples("implementa el carrito de compras", project="proj")
        self.assertEqual(result, [])

    def test_export_dataset(self):
        self.LN.record("fix divide", "solucion x", "success", True, ["divide.py"], "proj")
        out = os.path.join(self.tmpdir, "out.jsonl")
        n = self.LN.export_dataset(out)
        self.assertEqual(n, 1)
        with open(out, encoding="utf-8") as f:
            row = json.loads(f.readline())
        self.assertEqual(row["instruction"], "fix divide")
        self.assertEqual(row["output"], "solucion x")
        self.assertEqual(row["input"], "")

    def test_format_fewshot_empty(self):
        self.assertEqual(self.LN.format_fewshot([]), "")

    def test_format_fewshot_with_examples(self):
        ex = [{"task": "fix divide", "solution": "edite divide.py", "task_type": "bugfix", "files": ["divide.py"]}]
        text = self.LN.format_fewshot(ex)
        self.assertIn("divide", text)
        self.assertIn("bugfix", text)


class TestCritique(unittest.TestCase):
    def setUp(self):
        from smartorch.core import critique as CR
        self.CR = CR

    def test_parse_json_valid(self):
        raw = '{"issues": ["falta manejo de None"], "ok": false}'
        result = self.CR._parse_json(raw)
        self.assertIsNotNone(result)
        self.assertFalse(result["ok"])

    def test_parse_json_embedded(self):
        raw = 'texto antes {"issues": [], "ok": true} texto despues'
        result = self.CR._parse_json(raw)
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"])

    def test_parse_json_invalid_returns_none(self):
        self.assertIsNone(self.CR._parse_json("esto no es json"))

    def test_critique_ok_returns_none(self):
        with mock.patch.object(self.CR, "_ollama_chat", return_value='{"issues": [], "ok": true}'):
            result = self.CR.critique("fix divide", "edit divide.py: manejo de zero", "bugfix")
        self.assertIsNone(result)

    def test_critique_issues_returns_list(self):
        with mock.patch.object(self.CR, "_ollama_chat", return_value='{"issues": ["no cubre division por cero"], "ok": false}'):
            result = self.CR.critique("fix divide", "edit divide.py", "bugfix")
        self.assertIsNotNone(result)
        self.assertIn("cero", result[0])

    def test_critique_bad_json_returns_none(self):
        with mock.patch.object(self.CR, "_ollama_chat", return_value="no entiendo"):
            result = self.CR.critique("fix", "sol", "bugfix")
        self.assertIsNone(result)

    def test_pick_best_returns_1_or_2(self):
        with mock.patch.object(self.CR, "_ollama_chat", return_value='{"winner": 2, "reason": "mas completo"}'):
            winner = self.CR.pick_best("ZeroDivisionError", "sol1", "sol2")
        self.assertEqual(winner, 2)

    def test_pick_best_fallback_on_error(self):
        with mock.patch.object(self.CR, "_ollama_chat", return_value="fallo"):
            winner = self.CR.pick_best("error", "sol1", "sol2")
        self.assertEqual(winner, 1)

    def test_format_critique_includes_issues(self):
        text = self.CR.format_critique(["no cubre None", "indice fuera de rango"])
        self.assertIn("None", text)
        self.assertIn("indice", text)

    def test_rubric_exists_for_all_task_types(self):
        for t in ("bugfix", "feature", "refactor", "test", "general"):
            self.assertIn(t, self.CR._RUBRICS)


class TestErrorPatterns(unittest.TestCase):
    """Prueba las funciones de memoria de patrones de error."""

    def setUp(self):
        import importlib
        import smartorch.core.datadir as dd
        self._tmpdir = tempfile.mkdtemp()
        dd.DATA_DIR = self._tmpdir
        import smartorch.core.learning as LN
        importlib.reload(LN)
        self.LN = LN

    def test_record_and_retrieve_pattern(self):
        self.LN.record_error_pattern("ZeroDivisionError", "bugfix", "validar divisor antes de dividir")
        patterns = self.LN.get_error_patterns("bugfix", "ZeroDivisionError")
        self.assertIn("validar divisor antes de dividir", patterns)

    def test_duplicate_increments_count(self):
        self.LN.record_error_pattern("TypeError", "bugfix", "verificar que el valor no es None")
        self.LN.record_error_pattern("TypeError", "bugfix", "verificar que el valor no es None")
        # no error, solo debe funcionar sin excepcion
        patterns = self.LN.get_error_patterns("bugfix", "TypeError")
        self.assertEqual(len(patterns), 1)

    def test_empty_error_type_skipped(self):
        self.LN.record_error_pattern("", "bugfix", "estrategia")
        patterns = self.LN.get_error_patterns("bugfix")
        self.assertEqual(patterns, [])

    def test_get_without_error_type_returns_top(self):
        self.LN.record_error_pattern("KeyError", "feature", "usar .get() en vez de []")
        patterns = self.LN.get_error_patterns("feature")
        self.assertIn("usar .get() en vez de []", patterns)

    def test_no_patterns_returns_empty(self):
        patterns = self.LN.get_error_patterns("refactor", "NonExistentError")
        self.assertEqual(patterns, [])


if __name__ == "__main__":
    unittest.main()
