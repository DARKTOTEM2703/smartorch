"""Tests para context_store, prompt_compression, hardware, metrics, verify_edit_sanity."""
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestPromptCompression(unittest.TestCase):
    def setUp(self):
        from smartorch.core.prompt_compression import compress_code_for_context, compress_file_list
        self.compress = compress_code_for_context
        self.compress_list = compress_file_list

    def test_short_code_unchanged(self):
        code = "def foo():\n    return 1\n"
        result = self.compress(code, "foo", max_chars=2000)
        self.assertIn("def foo", result)

    def test_large_code_truncated(self):
        # código con muchas funciones irrelevantes
        lines = []
        for i in range(50):
            lines.append(f"def func_{i}():\n    pass\n")
        code = "\n".join(lines)
        result = self.compress(code, "func_0", max_chars=500)
        self.assertLessEqual(len(result), 550)  # algo de margen para el corte

    def test_relevant_function_preserved(self):
        code = """
def irrelevant_zzz():
    pass

def target_function():
    \"\"\"Esta es la función objetivo.\"\"\"
    return 42
"""
        result = self.compress(code, "target_function", max_chars=300)
        self.assertIn("target_function", result)

    def test_syntax_error_fallback(self):
        code = "def broken(:\n    pass"
        result = self.compress(code, "broken", max_chars=100)
        # fallback: truncar crudo
        self.assertLessEqual(len(result), 105)

    def test_compress_file_list(self):
        files = {
            "a.py": "def foo(): pass",
            "b.py": "def bar(): pass",
        }
        result = self.compress_list(files, "foo", total_budget=500)
        self.assertIn("a.py", result)


class TestHardware(unittest.TestCase):
    def setUp(self):
        from smartorch.core.hardware import detect, optimal_gpu_layers, summary, HardwareProfile
        self.detect = detect
        self.optimal_gpu_layers = optimal_gpu_layers
        self.summary = summary
        self.HardwareProfile = HardwareProfile

    def test_detect_returns_profile(self):
        profile = self.detect()
        self.assertIsInstance(profile.vram_mb, int)
        self.assertIsInstance(profile.ram_mb, int)
        self.assertGreaterEqual(profile.ram_mb, 0)

    def test_no_gpu_returns_zero_layers(self):
        profile = self.HardwareProfile(vram_mb=0, ram_mb=8192, gpu_name="", has_cuda=False, has_rocm=False)
        layers = self.optimal_gpu_layers("qwen2.5-coder:14b", profile)
        self.assertEqual(layers, 0)

    def test_enough_vram_returns_minus_one(self):
        # 14b: 48 layers * 140MB = 6720MB + 1024 reserve = 7744MB needed
        profile = self.HardwareProfile(vram_mb=12288, ram_mb=32768, gpu_name="RTX 4090",
                                       has_cuda=True, has_rocm=False)
        layers = self.optimal_gpu_layers("qwen2.5-coder:14b", profile)
        self.assertEqual(layers, -1)

    def test_partial_vram_returns_partial_layers(self):
        # 8GB VRAM - 1024 reserve = 7168MB / 140MB per layer = 51 > 48 → -1 actually
        # test with 4GB: 4096 - 1024 = 3072 / 140 = 21 layers
        profile = self.HardwareProfile(vram_mb=4096, ram_mb=16384, gpu_name="RTX 2070",
                                       has_cuda=True, has_rocm=False)
        layers = self.optimal_gpu_layers("qwen2.5-coder:14b", profile)
        self.assertGreater(layers, 0)
        self.assertLess(layers, 48)

    def test_summary_string(self):
        profile = self.HardwareProfile(vram_mb=8192, ram_mb=16384, gpu_name="RTX 2070",
                                       has_cuda=True, has_rocm=False)
        s = self.summary(profile)
        self.assertIn("RTX 2070", s)
        self.assertIn("CUDA", s)


class TestSessionMetrics(unittest.TestCase):
    def setUp(self):
        from smartorch.core.metrics import SessionMetrics
        self.metrics = SessionMetrics()

    def test_activate_technique(self):
        self.metrics.activate("ensemble")
        self.metrics.activate("ensemble")
        self.assertEqual(self.metrics.technique_activations["ensemble"], 2)

    def test_confidence_average(self):
        self.metrics.add_confidence(8)
        self.metrics.add_confidence(6)
        self.assertEqual(self.metrics.avg_confidence(), 7.0)

    def test_no_confidence_returns_none(self):
        self.assertIsNone(self.metrics.avg_confidence())

    def test_to_dict_keys(self):
        d = self.metrics.to_dict()
        for key in ("tokens_in", "tokens_out", "elapsed_seconds", "technique_activations"):
            self.assertIn(key, d)

    def test_elapsed_positive(self):
        self.assertGreaterEqual(self.metrics.elapsed_seconds(), 0)


class TestVerifyEditSanity(unittest.TestCase):
    def setUp(self):
        from smartorch.agent.quality import verify_edit_sanity
        self.verify = verify_edit_sanity

    def test_no_changes_no_warnings(self):
        code = "def foo():\n    return 1\n"
        warnings = self.verify(code, code)
        self.assertEqual(warnings, [])

    def test_detect_dropped_function(self):
        original = "def foo():\n    return 1\ndef bar():\n    return 2\n"
        edited = "def foo():\n    return 1\n"
        warnings = self.verify(original, edited)
        self.assertTrue(any("bar" in w for w in warnings))

    def test_detect_signature_change(self):
        original = "def foo(a, b):\n    return a + b\n"
        edited = "def foo(x):\n    return x\n"
        warnings = self.verify(original, edited)
        self.assertTrue(any("foo" in w for w in warnings))

    def test_syntax_error_returns_warning(self):
        original = "def foo():\n    pass\n"
        edited = "def foo(:\n    pass"
        warnings = self.verify(original, edited)
        self.assertTrue(any("SyntaxError" in w for w in warnings))

    def test_clean_edit_no_warnings(self):
        original = "def foo():\n    return 1\n"
        edited = "def foo():\n    return 2\n"
        warnings = self.verify(original, edited)
        self.assertEqual(warnings, [])


class TestContextStore(unittest.TestCase):
    def setUp(self):
        from smartorch.core.context_store import ContextStore
        import uuid
        self._sid = f"test_{uuid.uuid4().hex}"
        self.store = ContextStore(self._sid)

    def tearDown(self):
        self.store.close()
        # cleanup db file
        from smartorch.core.context_store import DATA_DIR
        db_path = DATA_DIR / f"{self._sid}.db"
        if db_path.exists():
            db_path.unlink()

    def test_append_and_active(self):
        self.store.append("user", "Hola mundo")
        self.store.append("assistant", "Hola!")
        msgs = self.store.active_messages()
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")

    def test_evict_marks_as_evicted(self):
        sid = self.store.append("user", "mensaje viejo")
        self.store.evict([sid])
        msgs = self.store.active_messages()
        self.assertEqual(len(msgs), 0)

    def test_total_chars(self):
        self.store.append("user", "abc")
        self.store.append("assistant", "xy")
        self.assertEqual(self.store.total_chars(), 5)

    def test_compact_evicts_old(self):
        # Agregar más de KEEP_LAST_TURNS (4) mensajes para que haya evictables
        for i in range(6):
            self.store.append("user", f"mensaje_largo_{i}_" + "x" * 50)
            self.store.append("assistant", f"respuesta_{i}_" + "y" * 50)
        total_before = self.store.total_chars()
        evicted = self.store.compact_to_budget(50)
        self.assertTrue(evicted)
        self.assertLess(self.store.total_chars(), total_before)

    def test_never_evict_system(self):
        self.store.append("system", "system prompt largo " * 10)
        self.store.append("user", "x")
        evicted = self.store.compact_to_budget(5)
        # system no se evicta; puede que no se evicte nada o solo user
        msgs = self.store.active_messages()
        system_msgs = [m for m in msgs if m["role"] == "system"]
        self.assertEqual(len(system_msgs), 1)


if __name__ == "__main__":
    unittest.main()
