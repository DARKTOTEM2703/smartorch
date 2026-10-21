"""Tests para smartorch.core.effort — niveles de esfuerzo y effective_num_predict."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import unittest
from smartorch.core.effort import get, use, current, catalog, effective_num_predict, EFFORTS


class TestEffortGet(unittest.TestCase):
    def test_get_normal(self):
        e = get("normal")
        self.assertEqual(e.name, "normal")

    def test_get_alias_fast(self):
        e = get("fast")
        self.assertEqual(e.name, "rapido")

    def test_get_alias_max(self):
        e = get("max")
        self.assertEqual(e.name, "maximo")

    def test_get_unknown_falls_back_to_default(self):
        e = get("nonexistent_effort_xyz")
        self.assertEqual(e.name, "normal")

    def test_get_none_is_default(self):
        e = get(None)
        self.assertEqual(e.name, "normal")

    def test_all_efforts_have_required_fields(self):
        for name, eff in EFFORTS.items():
            self.assertTrue(eff.max_steps > 0, f"{name} max_steps debe ser >0")
            self.assertTrue(eff.num_ctx > 0, f"{name} num_ctx debe ser >0")
            self.assertTrue(eff.num_predict > 0, f"{name} num_predict debe ser >0")
            self.assertIsNotNone(eff.chat, f"{name} debe tener chat knobs")


class TestEffortUseAndCurrent(unittest.TestCase):
    def test_use_sets_current(self):
        use("rapido")
        self.assertEqual(current().name, "rapido")
        use("normal")  # restaurar

    def test_use_returns_effort(self):
        e = use("maximo")
        self.assertEqual(e.name, "maximo")
        use("normal")


class TestCatalog(unittest.TestCase):
    def test_catalog_has_three_entries(self):
        cat = catalog()
        self.assertEqual(len(cat), 3)

    def test_catalog_entries_have_fields(self):
        for entry in catalog():
            self.assertIn("id", entry)
            self.assertIn("label", entry)
            self.assertIn("description", entry)


class TestEffectiveNumPredict(unittest.TestCase):
    def test_short_prompt_returns_full_num_predict(self):
        e = EFFORTS["normal"]  # num_ctx=12288, num_predict=1024
        # prompt pequeño (< 75% de 12288*4 = 49152 chars)
        result = effective_num_predict(e, prompt_chars=1000)
        self.assertEqual(result, e.num_predict)

    def test_large_prompt_reduces_num_predict(self):
        e = EFFORTS["normal"]
        # prompt muy grande: casi llena el contexto
        huge_prompt = e.num_ctx * 4 * 0.95  # 95% del budget en chars
        result = effective_num_predict(e, prompt_chars=int(huge_prompt))
        self.assertLess(result, e.num_predict)
        self.assertGreaterEqual(result, 128)

    def test_result_never_below_128(self):
        e = EFFORTS["rapido"]
        # prompt absurdamente grande
        result = effective_num_predict(e, prompt_chars=9999999)
        self.assertGreaterEqual(result, 128)

    def test_prompt_at_75_pct_is_unchanged(self):
        e = EFFORTS["maximo"]  # num_ctx=14336, num_predict=1536
        ctx_chars = e.num_ctx * 4  # 57344
        prompt_at_75 = int(ctx_chars * 0.74)
        result = effective_num_predict(e, prompt_chars=prompt_at_75)
        self.assertEqual(result, e.num_predict)


if __name__ == "__main__":
    unittest.main()
