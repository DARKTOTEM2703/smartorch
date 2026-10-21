"""Tests para smartorch.core.hardware — auto-detección y recomendación de capas."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import unittest
from unittest import mock
from smartorch.core.hardware import (
    HardwareProfile, detect, optimal_gpu_layers, summary,
    _LAYER_SIZE_MB, _VRAM_RESERVE_MB,
)


def _profile(vram_mb=8192, ram_mb=32768, gpu_name="RTX 2070",
             has_cuda=True, has_rocm=False):
    return HardwareProfile(
        vram_mb=vram_mb,
        ram_mb=ram_mb,
        gpu_name=gpu_name,
        has_cuda=has_cuda,
        has_rocm=has_rocm,
    )


class TestOptimalGpuLayers(unittest.TestCase):
    def test_no_gpu_returns_0(self):
        hw = _profile(vram_mb=0, has_cuda=False)
        result = optimal_gpu_layers("qwen2.5-coder:14b", hw)
        self.assertEqual(result, 0)

    def test_plenty_of_vram_returns_minus1(self):
        hw = _profile(vram_mb=24000)
        result = optimal_gpu_layers("qwen2.5-coder:14b", hw)
        self.assertEqual(result, -1)

    def test_partial_vram_gives_partial_layers(self):
        hw = _profile(vram_mb=5000)
        result = optimal_gpu_layers("qwen2.5-coder:14b", hw)
        self.assertGreater(result, 0)
        self.assertLess(result, 48)

    def test_small_model_fits_in_small_vram(self):
        hw = _profile(vram_mb=3000)
        result = optimal_gpu_layers("qwen2.5-coder:1.5b", hw)
        self.assertEqual(result, -1)

    def test_32b_needs_more_than_8gb(self):
        hw = _profile(vram_mb=8192)
        result = optimal_gpu_layers("qwen2.5-coder:32b", hw)
        self.assertLess(result, 65)

    def test_uses_profile_from_detect_when_none(self):
        with mock.patch("smartorch.core.hardware.detect", return_value=_profile(vram_mb=16000)):
            result = optimal_gpu_layers("qwen2.5-coder:14b", None)
        self.assertEqual(result, -1)

    def test_result_never_negative_except_minus1(self):
        hw = _profile(vram_mb=100)  # casi nada de VRAM
        result = optimal_gpu_layers("qwen2.5-coder:14b", hw)
        self.assertGreaterEqual(result, 0)


class TestDetect(unittest.TestCase):
    def test_returns_hardware_profile(self):
        # detect() puede devolver cualquier cosa según el hardware; solo verificamos el tipo
        with (mock.patch("smartorch.core.hardware._vram_nvidia", return_value=(0, "")),
              mock.patch("smartorch.core.hardware._vram_rocm", return_value=(0, "")),
              mock.patch("smartorch.core.hardware._ram_total_mb", return_value=16384)):
            result = detect()
        self.assertIsInstance(result, HardwareProfile)
        self.assertEqual(result.vram_mb, 0)
        self.assertFalse(result.has_cuda)

    def test_cuda_when_nvidia_detected(self):
        with (mock.patch("smartorch.core.hardware._vram_nvidia", return_value=(6000, "RTX 2070")),
              mock.patch("smartorch.core.hardware._ram_total_mb", return_value=32768)):
            result = detect()
        self.assertEqual(result.vram_mb, 6000)
        self.assertTrue(result.has_cuda)
        self.assertEqual(result.gpu_name, "RTX 2070")


class TestSummary(unittest.TestCase):
    def test_returns_string(self):
        hw = _profile()
        result = summary(hw)
        self.assertIsInstance(result, str)
        self.assertGreater(len(result), 0)

    def test_contains_gpu_info(self):
        hw = _profile(gpu_name="RTX 2070", vram_mb=8192)
        result = summary(hw)
        self.assertIn("RTX 2070", result)

    def test_no_gpu_message(self):
        hw = _profile(vram_mb=0, has_cuda=False, gpu_name="")
        result = summary(hw)
        self.assertIn("Sin GPU", result)


if __name__ == "__main__":
    unittest.main()
