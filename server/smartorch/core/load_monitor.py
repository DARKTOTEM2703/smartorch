"""
Monitor de carga local — detecta cuándo el hardware está saturado.
Corre en un hilo de background, muestrea cada 5 s.
"""
from __future__ import annotations
import subprocess
import threading
import time
import logging

logger = logging.getLogger(__name__)

_stats: dict = {
    "cpu_pct": 0.0,
    "ram_pct": 0.0,
    "vram_used_pct": 0.0,
    "vram_used_mb": 0,
    "vram_total_mb": 0,
    "avg_response_ms": 0.0,
    "last_updated": 0.0,
}
_response_times: list[float] = []
_lock = threading.Lock()
_started = False


def _poll_cpu_ram() -> tuple[float, float]:
    try:
        import psutil
        return psutil.cpu_percent(interval=0.3), psutil.virtual_memory().percent
    except ImportError:
        pass
    return 0.0, 0.0


def _poll_vram() -> tuple[float, int, int]:
    """Devuelve (usado_pct, usado_mb, total_mb). 0 si no hay GPU."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            parts = r.stdout.strip().split(",")
            if len(parts) == 2:
                used  = int(parts[0].strip())
                total = int(parts[1].strip())
                pct   = round(used / total * 100, 1) if total > 0 else 0.0
                return pct, used, total
    except Exception:
        pass
    return 0.0, 0, 0


def _poll_loop():
    while True:
        try:
            cpu, ram = _poll_cpu_ram()
            vram_pct, vram_used, vram_total = _poll_vram()
            with _lock:
                _stats["cpu_pct"]       = cpu
                _stats["ram_pct"]       = ram
                _stats["vram_used_pct"] = vram_pct
                _stats["vram_used_mb"]  = vram_used
                _stats["vram_total_mb"] = vram_total
                _stats["last_updated"]  = time.time()
                if _response_times:
                    _stats["avg_response_ms"] = sum(_response_times) / len(_response_times)
        except Exception as e:
            logger.debug(f"[LOADMON] poll error: {e}")
        time.sleep(5)


def start():
    global _started
    if _started:
        return
    _started = True
    t = threading.Thread(target=_poll_loop, daemon=True, name="load-monitor")
    t.start()
    logger.info("[LOADMON] Monitor de carga iniciado")


def record_response(ms: float):
    """Registra el tiempo de respuesta de una llamada al LLM."""
    with _lock:
        _response_times.append(ms)
        if len(_response_times) > 20:
            _response_times.pop(0)


def get_stats() -> dict:
    with _lock:
        return dict(_stats)


def is_overloaded() -> bool:
    """True si algún recurso supera el umbral configurado."""
    from smartorch.config import OFFLOAD_VRAM_PCT, OFFLOAD_CPU_PCT, OFFLOAD_RAM_PCT, OFFLOAD_LATENCY_MS
    with _lock:
        if _stats["vram_used_pct"] >= OFFLOAD_VRAM_PCT:
            return True
        if _stats["cpu_pct"] >= OFFLOAD_CPU_PCT:
            return True
        if _stats["ram_pct"] >= OFFLOAD_RAM_PCT:
            return True
        if _stats["avg_response_ms"] >= OFFLOAD_LATENCY_MS:
            return True
    return False
