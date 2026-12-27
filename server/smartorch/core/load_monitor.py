"""
Monitor de carga local, barato por diseño.

- CPU/RAM con psutil (sin subprocesos).
- VRAM con nvidia-smi solo mientras alguien mira el panel (o si el umbral de VRAM está activo).
- La decision de "saturado" usa CPU promedio de ~30 s y RAM del sistema, con histeresis
  para no oscilar entre local y nube. La VRAM no cuenta por defecto: el propio modelo la llena.
"""
from __future__ import annotations
import subprocess
import threading
import time
import logging
from collections import deque

logger = logging.getLogger(__name__)

_INTERVAL   = 5     # s entre muestras de CPU/RAM
_VRAM_EVERY = 15    # s entre llamadas a nvidia-smi
_WATCH_TTL  = 60    # s que se sigue midiendo VRAM tras la ultima consulta del panel
_HYSTERESIS = 10    # puntos porcentuales para salir del estado "saturado"

_stats: dict = {
    "cpu_pct": 0.0, "ram_pct": 0.0,
    "vram_used_pct": 0.0, "vram_used_mb": 0, "vram_total_mb": 0,
    "avg_response_ms": 0.0, "overloaded": False, "last_updated": 0.0,
}
_cpu_win: deque = deque(maxlen=6)
_resp: deque = deque(maxlen=20)
_lock = threading.Lock()
_started = False
_watch_until = 0.0
_last_vram = 0.0
_overloaded = False


def _thresholds() -> tuple[float, float, float]:
    """(cpu, ram, vram) en %, leidos de la configuracion guardada desde la UI."""
    try:
        from smartorch.core import cloud_settings
        c = cloud_settings.load()
        return float(c["offload_cpu_pct"]), float(c["offload_ram_pct"]), float(c["offload_vram_pct"])
    except Exception as exc:
        logger.debug("[LOAD_MONITOR] _thresholds: %s: %s", type(exc).__name__, exc)
        return 90.0, 90.0, 101.0


def _poll_vram() -> tuple[float, int, int]:
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            used, total = (int(x.strip()) for x in r.stdout.strip().splitlines()[0].split(","))
            return (round(used / total * 100, 1) if total else 0.0), used, total
    except Exception as exc:
        logger.debug("[LOAD_MONITOR] _poll_vram: %s: %s", type(exc).__name__, exc)
    return 0.0, 0, 0


def _sample():
    global _last_vram
    cpu = ram = 0.0
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory().percent
    except ImportError:
        pass
    now = time.time()
    want_vram = now < _watch_until or _thresholds()[2] <= 100
    vram = None
    if want_vram and now - _last_vram >= _VRAM_EVERY:
        vram = _poll_vram()
        _last_vram = now
    with _lock:
        _cpu_win.append(cpu)
        _stats["cpu_pct"], _stats["ram_pct"], _stats["last_updated"] = cpu, ram, now
        if vram:
            _stats["vram_used_pct"], _stats["vram_used_mb"], _stats["vram_total_mb"] = vram


def _loop():
    try:
        import psutil
        psutil.cpu_percent(interval=None)  # la primera lectura siempre es 0
    except ImportError:
        pass
    while True:
        try:
            _sample()
        except Exception as e:
            logger.debug(f"[LOADMON] {e}")
        time.sleep(_INTERVAL)


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="load-monitor").start()
    logger.info("[LOADMON] Monitor de carga iniciado")


def touch():
    """El panel esta abierto: medir tambien la VRAM durante un rato."""
    global _watch_until
    _watch_until = time.time() + _WATCH_TTL


def record_response(ms: float):
    with _lock:
        _resp.append(ms)
        _stats["avg_response_ms"] = sum(_resp) / len(_resp)


def get_stats() -> dict:
    with _lock:
        out = dict(_stats)
        out["overloaded"] = _overloaded
        return out


def is_overloaded() -> bool:
    """CPU promedio o RAM sobre el umbral; al estar saturado exige bajar `_HYSTERESIS` puntos para salir."""
    global _overloaded
    cpu_t, ram_t, vram_t = _thresholds()
    margin = _HYSTERESIS if _overloaded else 0
    with _lock:
        cpu = sum(_cpu_win) / len(_cpu_win) if _cpu_win else 0.0
        _overloaded = bool(
            cpu >= cpu_t - margin
            or _stats["ram_pct"] >= ram_t - margin
            or _stats["vram_used_pct"] >= vram_t - margin
        )
        return _overloaded
