"""
Registro persistente de llamadas al LLM: proveedor, duración, tokens, errores.
Sirve tanto para detectar regresiones de rendimiento como para mostrar el historial en la UI.
"""
from __future__ import annotations
import json
import logging
import time
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_MAX_BYTES = 256 * 1024   # al pasar de aqui se conservan solo las ultimas _KEEP entradas
_KEEP = 500


def _log_path() -> Path:
    try:
        from smartorch.core.datadir import get_data_dir
        return Path(get_data_dir()) / "failures.jsonl"
    except Exception as exc:
        logger.warning("[FAILURES] _log_path: %s: %s", type(exc).__name__, exc)
        return Path.home() / ".smartorch_failures.jsonl"


def record(
    provider: str,
    model: str,
    duration_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cached_tokens: int = 0,
    error: str | None = None,
):
    entry = {
        "ts":                round(time.time()),
        "provider":          provider,
        "model":             model,
        "duration_ms":       int(duration_ms),
        "prompt_tokens":     int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "cached_tokens":     int(cached_tokens),
        "error":             error,
        "ok":                error is None,
    }
    with _lock:
        try:
            path = _log_path()
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if path.stat().st_size > _MAX_BYTES:
                lines = path.read_text(encoding="utf-8").splitlines()[-_KEEP:]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as exc:
            logger.warning("[FAILURES] record: %s: %s", type(exc).__name__, exc)


def get_recent(n: int = 50) -> list[dict]:
    try:
        path = _log_path()
        if not path.exists():
            return []
        with _lock:
            lines = path.read_text(encoding="utf-8").strip().splitlines()
        entries = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return entries[-n:]
    except Exception as exc:
        logger.warning("[FAILURES] get_recent: %s: %s", type(exc).__name__, exc)
        return []


def get_stats() -> dict:
    entries = get_recent(500)
    if not entries:
        return {"total": 0, "errors": 0, "cached_tokens": 0, "prompt_tokens": 0, "by_provider": {}}

    by_provider: dict[str, dict] = {}
    for e in entries:
        p = e.get("provider", "unknown")
        if p not in by_provider:
            by_provider[p] = {
                "total": 0, "errors": 0,
                "total_ms": 0, "tokens_out": 0,
                "tokens_in": 0, "cached_tokens": 0,
            }
        s = by_provider[p]
        s["total"]     += 1
        s["errors"]    += 0 if e.get("ok") else 1
        s["total_ms"]  += e.get("duration_ms", 0)
        s["tokens_out"] += e.get("completion_tokens", 0)
        s["tokens_in"] += e.get("prompt_tokens", 0)
        s["cached_tokens"] += e.get("cached_tokens", 0)

    for s in by_provider.values():
        ok = s["total"] - s["errors"]
        s["success_rate"] = round(ok / s["total"] * 100, 1) if s["total"] else 0.0
        s["avg_ms"]       = round(s["total_ms"] / s["total"]) if s["total"] else 0
        s["cache_hit_pct"] = round(s["cached_tokens"] / s["tokens_in"] * 100, 1) if s["tokens_in"] else 0.0

    return {
        "total":       len(entries),
        "errors":      sum(1 for e in entries if not e.get("ok")),
        "cached_tokens": sum(e.get("cached_tokens", 0) for e in entries),
        "prompt_tokens": sum(e.get("prompt_tokens", 0) for e in entries),
        "by_provider": by_provider,
    }


def clear():
    """Borra el historial de fallos (útil desde CLI o tests)."""
    with _lock:
        try:
            _log_path().unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("[FAILURES] clear: %s: %s", type(exc).__name__, exc)
