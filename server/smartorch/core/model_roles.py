"""Roles de modelo por proveedor: Flash para lo cotidiano, Pro para lo exigente.

DeepSeek V4 (misma ventana de 1M tokens):
  - `deepseek-flash` — V4.1 Flash (1017), 284B totales / 13B activos. Rápido y barato; en
    código simple y tareas de agente sencillas queda muy cerca de Pro (MMLU-Pro 86.2 vs 87.5,
    LiveCodeBench 91.6 vs 93.5).
  - `deepseek-v4-pro` — 1.6T totales / 49B activos. Mejor en conocimiento factual
    (SimpleQA-Verified 57.9 vs 34.1), razonamiento complejo y agentes de varios pasos
    (Terminal Bench 2.0: 67.9 vs 56.9).

Estrategia de SmartOrch: el **esfuerzo** de la petición decide el rol.

    rapido / normal  → modelo "fast" del proveedor (Flash)
    maximo           → modelo "deep" del proveedor (Pro)

Así el modo Máximo (plan + TDD + reintentos + agente largo) usa el modelo que aguanta el
bucle, y el resto no paga 2–5× por tarea. El catálogo o `cloud_config.json` pueden
sobrescribir los roles con `model_roles: {fast, deep}`; un proveedor sin roles conserva su
`model` configurado tal cual (esto incluye a Ollama: aquí solo se decide el modelo cloud).
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

# Valores por defecto por id de proveedor. Mantener separado del catálogo permite que el
# enrutamiento funcione aunque el usuario tenga una config vieja sin `model_roles`.
DEFAULT_MODEL_ROLES: dict[str, dict[str, str]] = {
    # ids reales de la API de DeepSeek (verificados contra GET /v1/models)
    "deepseek": {"fast": "deepseek-flash", "deep": "deepseek-v4-pro"},
}

_DEEP_EFFORTS = {"maximo", "máximo", "max", "high"}

# Fase del run: "deep" (arquitecto/crítico) o "fast" (editor). Lo fija el bucle y lo aplica
# `_chat` alrededor de cada llamada cloud, sin filtrarse al siguiente turno.
_role: ContextVar[Optional[str]] = ContextVar("smartorch_model_role", default=None)


def set_role(role: Optional[str]):
    return _role.set(role)


def reset_role(token) -> None:
    _role.reset(token)


def current_role() -> Optional[str]:
    return _role.get()


def roles_for(provider_id: str, entry: dict | None = None) -> dict[str, str]:
    """Roles (fast/deep) del proveedor: primero la config del usuario, luego el default."""
    entry = entry or {}
    roles = entry.get("model_roles")
    if isinstance(roles, dict) and roles:
        return {str(k): str(v) for k, v in roles.items() if v}
    return dict(DEFAULT_MODEL_ROLES.get(provider_id, {}))


def choose_model(provider_id: str, entry: dict | None = None, effort: str = "normal") -> str:
    """Modelo a usar según el esfuerzo.

    - Sin roles configurados: el `model` del proveedor tal cual.
    - Con roles: en `maximo` sube al "deep" (Pro) **solo si** el modelo fijado es el "fast"
      (el default) o está vacío. Si el usuario eligió otro modelo a mano, se respeta: no se
      le cambia por debajo.
    """
    entry = entry or {}
    roles = roles_for(provider_id, entry)
    current = str(entry.get("model", "") or "").strip()
    if not roles:
        return current
    override = current_role()
    if override in ("fast", "deep"):
        return roles.get(override) or current or roles.get("fast") or roles.get("deep") or ""
    fast, deep = roles.get("fast", ""), roles.get("deep", "")
    if (effort or "normal").strip().lower() in _DEEP_EFFORTS and deep and (not current or current == fast):
        return deep
    return current or fast or deep
