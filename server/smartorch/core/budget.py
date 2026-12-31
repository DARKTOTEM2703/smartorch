"""Presupuesto de tokens por tarea y por día, y coste estimado.

- Por tarea: cada run del agente crea un `TaskBudget`; al superar el límite se
  detiene con un mensaje claro (evita que un bucle se coma la key).
- Por día: contador persistente en `<data_dir>/usage_budget.json`; si se agota,
  se dejan de hacer llamadas cloud.
- Coste: opcional, leyendo `<data_dir>/pricing.json`; si no existe, no se inventa.

Variables:
  SMARTORCH_MAX_TOKENS_PER_TASK   default 2_000_000  (0 = sin límite)
  SMARTORCH_MAX_TOKENS_PER_DAY    default 0          (0 = sin límite)
  SMARTORCH_BUDGET_WARN_PCT       default 80

pricing.json (precios por 1M de tokens; ajusta a tu tarifa real):
  {
    "deepseek-flash":  {"input": 0.28, "cached_input": 0.028, "output": 0.42},
    "deepseek-v4-pro": {"input": 0.55, "cached_input": 0.055, "output": 2.19}
  }
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)) or default)
    except ValueError:
        return default


MAX_TASK = _env_int("SMARTORCH_MAX_TOKENS_PER_TASK", 2_000_000)
MAX_DAY = _env_int("SMARTORCH_MAX_TOKENS_PER_DAY", 0)
WARN_PCT = max(1, min(100, _env_int("SMARTORCH_BUDGET_WARN_PCT", 80)))


class BudgetExceeded(RuntimeError):
    """Se agotó el presupuesto de tokens de la tarea o del día."""


def _data_dir() -> Path:
    from smartorch.core.datadir import get_data_dir
    return Path(get_data_dir())


def _usage_file() -> Path:
    return _data_dir() / "usage_budget.json"


def _pricing_file() -> Path:
    return _data_dir() / "pricing.json"


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _load() -> dict:
    try:
        data = json.loads(_usage_file().read_text(encoding="utf-8"))
    except FileNotFoundError:  # primer uso
        data = {}
    except Exception as exc:
        logger.warning("[BUDGET] _load: %s: %s", type(exc).__name__, exc)
        data = {}
    if data.get("date") != _today():
        data = {"date": _today(), "prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
    return data


def _save(data: dict) -> None:
    try:
        path = _usage_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        logger.warning("[BUDGET] _save: %s: %s", type(exc).__name__, exc)


def add_usage(prompt_tokens: int = 0, completion_tokens: int = 0) -> dict:
    """Suma tokens al contador diario (lo llama providers.record_call)."""
    with _LOCK:
        data = _load()
        data["prompt_tokens"] += max(0, int(prompt_tokens or 0))
        data["completion_tokens"] += max(0, int(completion_tokens or 0))
        data["calls"] += 1
        _save(data)
        return dict(data)


def today() -> dict:
    with _LOCK:
        return dict(_load())


def check_day(extra_tokens: int = 0) -> tuple[bool, str]:
    """True si aún se puede llamar al cloud hoy."""
    if MAX_DAY <= 0:
        return True, ""
    data = today()
    used = data["prompt_tokens"] + data["completion_tokens"] + max(0, int(extra_tokens or 0))
    if used >= MAX_DAY:
        return False, f"Presupuesto diario de tokens agotado ({used:,}/{MAX_DAY:,})."
    return True, ""


@dataclass
class TaskBudget:
    """Tokens acumulados por una ejecución del agente (compartido con subagentes)."""

    limit: int = MAX_TASK
    warn_pct: int = WARN_PCT
    spent: int = 0
    prompt: int = 0
    completion: int = 0
    warned: bool = False

    def add(self, prompt_tokens: int = 0, completion_tokens: int = 0) -> Optional[str]:
        prompt, completion = max(0, int(prompt_tokens or 0)), max(0, int(completion_tokens or 0))
        self.prompt += prompt
        self.completion += completion
        self.spent += prompt + completion
        if self.limit <= 0:
            return None
        if self.spent >= self.limit:
            raise BudgetExceeded(
                f"Límite de tokens de esta tarea agotado ({self.spent:,}/{self.limit:,}). "
                "Pídeme continuar con otra tarea o sube SMARTORCH_MAX_TOKENS_PER_TASK."
            )
        pct = self.spent / self.limit * 100
        if pct >= self.warn_pct and not self.warned:
            self.warned = True
            return (f"Aviso: {pct:.0f}% del presupuesto de tokens de esta tarea "
                    f"({self.spent:,}/{self.limit:,}).")
        return None

    def status(self) -> dict:
        pct = round(self.spent / self.limit * 100, 1) if self.limit > 0 else 0.0
        return {"spent": self.spent, "limit": self.limit, "pct": pct}


def pricing() -> dict:
    try:
        data = json.loads(_pricing_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("[BUDGET] pricing: %s: %s", type(exc).__name__, exc)
        return {}


def estimate_cost(model: str, prompt_tokens: int, cached_tokens: int, completion_tokens: int) -> Optional[float]:
    """Coste estimado en USD según pricing.json; None si no hay precio para ese modelo."""
    table = pricing()
    if not table:
        return None
    entry = table.get(model)
    if entry is None:
        base = model.split(":")[0]
        entry = table.get(base) or table.get(base.split("-")[0])
    if not isinstance(entry, dict):
        return None
    try:
        input_price = float(entry.get("input", 0.0))
        cached_price = float(entry.get("cached_input", input_price))
        output_price = float(entry.get("output", 0.0))
    except (TypeError, ValueError):
        return None
    cached = max(0, int(cached_tokens or 0))
    prompt = max(0, int(prompt_tokens or 0))
    completion = max(0, int(completion_tokens or 0))
    miss = max(0, prompt - cached)
    return (miss * input_price + cached * cached_price + completion * output_price) / 1_000_000
