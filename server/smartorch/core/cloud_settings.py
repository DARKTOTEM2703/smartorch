"""
Configuración de cloud providers — persiste en disco, sobrescribe las env vars.
Lee: env vars como valores por defecto → archivo JSON en DATA_DIR si existe.
"""
from __future__ import annotations
import json
import threading
from pathlib import Path

_lock = threading.Lock()


def _path() -> Path:
    try:
        from smartorch.core.datadir import get_data_dir
        return Path(get_data_dir()) / "cloud_config.json"
    except Exception:
        return Path.home() / ".smartorch_cloud_config.json"


def _defaults() -> dict:
    from smartorch.config import (
        DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL,
        OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL,
        CLOUD_PROVIDER,
        OFFLOAD_VRAM_PCT, OFFLOAD_CPU_PCT, OFFLOAD_RAM_PCT, OFFLOAD_LATENCY_MS,
    )
    return {
        "cloud_provider":    CLOUD_PROVIDER,
        "deepseek_api_key":  DEEPSEEK_API_KEY,
        "deepseek_base_url": DEEPSEEK_BASE_URL,
        "deepseek_model":    DEEPSEEK_MODEL,
        "openai_api_key":    OPENAI_API_KEY,
        "openai_base_url":   OPENAI_BASE_URL,
        "openai_model":      OPENAI_MODEL,
        "offload_vram_pct":  OFFLOAD_VRAM_PCT,
        "offload_cpu_pct":   OFFLOAD_CPU_PCT,
        "offload_ram_pct":   OFFLOAD_RAM_PCT,
        "offload_latency_ms": OFFLOAD_LATENCY_MS,
    }


def load() -> dict:
    defaults = _defaults()
    try:
        p = _path()
        if p.exists():
            with _lock:
                saved = json.loads(p.read_text(encoding="utf-8"))
            # env vars ganan sobre valores vacíos guardados; archivo gana sobre defaults vacíos
            merged = dict(defaults)
            for k, v in saved.items():
                if k in merged and v not in (None, ""):
                    merged[k] = v
            return merged
    except Exception:
        pass
    return defaults


def save(data: dict) -> None:
    p = _path()
    with _lock:
        current = {}
        if p.exists():
            try:
                current = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
        current.update({k: v for k, v in data.items() if v is not None})
        p.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")


def get(key: str, default=None):
    return load().get(key, default)
