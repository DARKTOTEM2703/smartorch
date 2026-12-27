"""Auto-detección de VRAM/RAM y cálculo de num_gpu_layers óptimo para Ollama."""
from __future__ import annotations

import logging
import os
import subprocess
import shutil
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class HardwareProfile:
    vram_mb: int           # VRAM disponible (0 si no hay GPU)
    ram_mb: int            # RAM del sistema
    gpu_name: str          # Nombre de la GPU o ""
    has_cuda: bool
    has_rocm: bool


# Tamaño aproximado por capa en MB según familia de modelo (estimación conservadora)
_LAYER_SIZE_MB: dict[str, float] = {
    "1.5b": 18,
    "3b":   35,
    "7b":   70,
    "8b":   80,
    "14b":  140,
    "32b":  300,
    "72b":  650,
}

# Reserva de VRAM para KV-cache y overhead de Ollama (en MB)
_VRAM_RESERVE_MB = 1024


def _vram_nvidia() -> tuple[int, str]:
    """Devuelve (vram_libre_mb, nombre_gpu) via nvidia-smi."""
    if not shutil.which("nvidia-smi"):
        return 0, ""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free,name", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode != 0:
            return 0, ""
        lines = [l.strip() for l in r.stdout.strip().splitlines() if l.strip()]
        if not lines:
            return 0, ""
        parts = lines[0].split(",", 1)
        free_mb = int(parts[0].strip())
        name = parts[1].strip() if len(parts) > 1 else ""
        return free_mb, name
    except Exception as exc:
        logger.debug("[HARDWARE] _vram_nvidia: %s: %s", type(exc).__name__, exc)
        return 0, ""


def _vram_rocm() -> tuple[int, str]:
    """Devuelve (vram_libre_mb, nombre_gpu) via rocm-smi."""
    if not shutil.which("rocm-smi"):
        return 0, ""
    try:
        r = subprocess.run(
            ["rocm-smi", "--showmeminfo", "vram", "--csv"],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode != 0:
            return 0, ""
        # buscar la primera línea con datos
        for line in r.stdout.splitlines():
            parts = line.split(",")
            if len(parts) >= 3 and parts[-1].strip().isdigit():
                free_mb = int(parts[-1].strip()) // 1024 // 1024
                return free_mb, "AMD GPU"
        return 0, ""
    except Exception as exc:
        logger.debug("[HARDWARE] _vram_rocm: %s: %s", type(exc).__name__, exc)
        return 0, ""


def _windows_memory_mb() -> tuple[int, int]:
    """(instalada, libre) en Windows; (0, 0) en otro sistema. Sin `wmic`, que Windows 11 ya no trae."""
    try:
        import ctypes

        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                  "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                  "ullAvailExtendedVirtual")]
        mem = _Mem()
        mem.dwLength = ctypes.sizeof(mem)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            return int(mem.ullTotalPhys // (1024 * 1024)), int(mem.ullAvailPhys // (1024 * 1024))
    except Exception as exc:
        logger.debug("[HARDWARE] memoria de Windows: %s: %s", type(exc).__name__, exc)
    return 0, 0


def _ram_total_mb() -> int:
    """RAM libre del sistema en MB (cross-platform)."""
    try:
        import psutil
        return psutil.virtual_memory().available // (1024 * 1024)
    except ImportError:
        pass
    # fallback Linux
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return _windows_memory_mb()[1] or 4096  # desconocida: asumir 4GB


def ram_total_mb() -> int:
    """RAM instalada (no la libre). 0 si no se puede saber. No lanza procesos: se usa al importar config."""
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // (1024 * 1024)
    except (AttributeError, ValueError, OSError):
        pass
    return _windows_memory_mb()[0]


# (RAM mínima en GB, modelo). Deja sitio para el sistema, el editor y la caché KV.
MODEL_TIERS = ((46, "qwen2.5-coder:32b"), (15, "qwen2.5-coder:14b"), (10, "qwen2.5-coder:7b"), (0, "qwen2.5-coder:1.5b"))


def recommended_model(ram_mb: int, cap: str = "") -> str:
    """Mayor modelo que cabe con holgura. `cap` limita el máximo. RAM desconocida: el 7B."""
    if ram_mb <= 0:
        return "qwen2.5-coder:7b"
    names = [name for _, name in MODEL_TIERS]
    first = names.index(cap) if cap in names else 0
    return next(name for i, (gb, name) in enumerate(MODEL_TIERS) if i >= first and ram_mb >= gb * 1024)


def recommended_num_ctx(ram_mb: int) -> int:
    """Contexto único para todas las llamadas locales."""
    return 8192 if 0 < ram_mb < 12 * 1024 else 12288


def detect() -> HardwareProfile:
    """Detecta hardware disponible y devuelve un perfil."""
    vram_mb, gpu_name = _vram_nvidia()
    has_cuda = vram_mb > 0
    has_rocm = False

    if not has_cuda:
        vram_mb, gpu_name = _vram_rocm()
        has_rocm = vram_mb > 0

    ram_mb = _ram_total_mb()
    return HardwareProfile(
        vram_mb=vram_mb,
        ram_mb=ram_mb,
        gpu_name=gpu_name,
        has_cuda=has_cuda,
        has_rocm=has_rocm,
    )


def optimal_gpu_layers(model_tag: str, profile: Optional[HardwareProfile] = None) -> int:
    """
    Calcula el num_gpu_layers óptimo para el modelo dado el perfil de hardware.

    Lógica:
    - Si no hay VRAM: 0 (CPU mmap, Ollama maneja el resto)
    - Si hay VRAM: cuántas capas caben dejando VRAM_RESERVE_MB libres
    - -1 = todas (Ollama default cuando no se especifica)

    El número de capas por modelo (aproximado):
    - 1.5b → 28, 7b → 32, 8b → 33, 14b → 48, 32b → 65, 72b → 80
    """
    _TOTAL_LAYERS: dict[str, int] = {
        "1.5b": 28, "3b": 36, "7b": 32, "8b": 33,
        "14b": 48, "32b": 65, "72b": 80,
    }

    if profile is None:
        profile = detect()

    if profile.vram_mb == 0:
        return 0  # solo CPU

    # determinar familia del modelo
    tag_lower = model_tag.lower()
    layer_size = 140.0  # default 14b
    total_layers = 48
    for key in _LAYER_SIZE_MB:
        if key in tag_lower:
            layer_size = _LAYER_SIZE_MB[key]
            total_layers = _TOTAL_LAYERS.get(key, 48)
            break

    usable_vram = max(0, profile.vram_mb - _VRAM_RESERVE_MB)
    max_layers = int(usable_vram / layer_size)

    if max_layers >= total_layers:
        return -1  # todo en GPU
    return max(0, max_layers)


def summary(profile: Optional[HardwareProfile] = None) -> str:
    """Resumen legible del hardware para logs."""
    if profile is None:
        profile = detect()
    gpu_str = f"{profile.gpu_name} ({profile.vram_mb} MB VRAM libre)" if profile.vram_mb > 0 else "Sin GPU detectada"
    accel = "CUDA" if profile.has_cuda else ("ROCm" if profile.has_rocm else "CPU mmap")
    return f"GPU: {gpu_str} | Aceleración: {accel} | RAM disponible: {profile.ram_mb} MB"
