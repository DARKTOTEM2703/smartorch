"""
Configuración de proveedores cloud — lista genérica, no campos fijos por proveedor.

Esquema guardado en disco:
  {
    "cloud_mode": "auto" | "ollama" | "<provider_id>",   # auto = cloud solo si local está saturado
    "active_provider": "<provider_id>" | "",             # cual de `providers` se usa cuando cloud_mode no es "ollama"
    "providers": {
      "<id>": {"label": str, "base_url": str, "api_key": str, "model": str, "free": bool}
    }
  }

El usuario agrega cualquier API compatible con OpenAI (/chat/completions) con su propia key,
igual que en OpenCode/OpenRouter: no hay que tocar código para sumar un proveedor nuevo.
"""
from __future__ import annotations
import json
import threading
from pathlib import Path

_lock = threading.Lock()
_cache: tuple[float, dict] | None = None

# Catálogo de proveedores conocidos — solo para que la UI ofrezca "agregar con un clic".
# El usuario puede agregar cualquier otro con su propia base_url.
# Los modelos free rotan seguido (sobre todo en OpenRouter, semanalmente), así que no se fija
# un id por defecto: la UI los lista en vivo contra `{base_url}/models` cuando hay key (ver
# providers.list_models). `free_filter` marca cómo reconocer los gratuitos en esa lista.
PROVIDER_CATALOG: list[dict] = [
    {"id": "openrouter", "label": "OpenRouter (modelos gratis)", "base_url": "https://openrouter.ai/api/v1",
     "model": "", "free": True, "free_filter": "suffix:free",
     "docs": "https://openrouter.ai/keys"},
    {"id": "groq", "label": "Groq (gratis, muy rápido)", "base_url": "https://api.groq.com/openai/v1",
     "model": "openai/gpt-oss-120b", "free": True, "free_filter": None,
     "docs": "https://console.groq.com/keys"},
    {"id": "cerebras", "label": "Cerebras (capa gratis, puede pedir tarjeta)", "base_url": "https://api.cerebras.ai/v1",
     "model": "gpt-oss-120b", "free": True, "free_filter": None,
     "docs": "https://cloud.cerebras.ai/"},
    {"id": "gemini", "label": "Google Gemini (gratis)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
     "model": "", "free": True, "free_filter": None,
     "docs": "https://aistudio.google.com/apikey"},
    {"id": "opencode-console", "label": "OpenCode Console — algunos modelos gratis (Big Pickle, GLM Flash…)",
     "base_url": "https://opencode.ai/inference/openai/v1",
     "model": "big-pickle", "free": True, "free_filter": None,
     "docs": "https://opencode.ai/console"},
    {"id": "opencode-go", "label": "OpenCode Go ($10/mes fijo — GLM, Kimi, DeepSeek…)",
     "base_url": "https://opencode.ai/inference/go/openai/v1",
     "model": "glm-5.3-flash", "free": False, "free_filter": None,
     "docs": "https://opencode.ai/console/go"},
    {"id": "deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
     "model": "deepseek-chat", "free": False, "free_filter": None,
     "models": ["deepseek-chat", "deepseek-reasoner"],
     "note": "deepseek-chat para el agente (tool calling); deepseek-reasoner para razonamiento (sin tools)",
     "docs": "https://platform.deepseek.com/api_keys"},
    {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1",
     "model": "gpt-4o-mini", "free": False, "free_filter": None,
     "docs": "https://platform.openai.com/api-keys"},
]
_CATALOG_BY_ID = {p["id"]: p for p in PROVIDER_CATALOG}


def catalog() -> list[dict]:
    return [dict(p) for p in PROVIDER_CATALOG]


def _path() -> Path:
    try:
        from smartorch.core.datadir import get_data_dir
        return Path(get_data_dir()) / "cloud_config.json"
    except Exception:
        return Path.home() / ".smartorch_cloud_config.json"


def _empty() -> dict:
    return {"cloud_mode": "auto", "active_provider": "", "providers": {}}


def _migrate_legacy(raw: dict) -> dict:
    """Formato viejo: deepseek_api_key/openai_api_key/opencode_go_* sueltos en la raíz. Se convierte una sola vez."""
    if "providers" in raw:
        return raw
    out = _empty()
    legacy = {
        "deepseek":    ("deepseek_api_key", "deepseek_base_url", "deepseek_model", "DeepSeek"),
        "openai":      ("openai_api_key", "openai_base_url", "openai_model", "OpenAI"),
        "opencode-go": ("opencode_go_api_key", "opencode_go_base_url", "opencode_go_model", "OpenCode Go"),
    }
    for pid, (key_f, url_f, model_f, label) in legacy.items():
        key = raw.get(key_f)
        if key:
            out["providers"][pid] = {
                "label": label, "api_key": key,
                "base_url": raw.get(url_f) or _CATALOG_BY_ID.get(pid, {}).get("base_url", ""),
                "model": raw.get(model_f) or _CATALOG_BY_ID.get(pid, {}).get("model", ""),
                "free": False,
            }
    old_mode = raw.get("cloud_provider", "auto")
    out["cloud_mode"] = old_mode if old_mode in ("auto", "ollama") else "auto"
    forced = {"deepseek": "deepseek", "openai": "openai", "opencode": "opencode-go"}.get(old_mode)
    if forced and forced in out["providers"]:
        out["cloud_mode"] = forced
    if out["providers"]:
        out["active_provider"] = forced or next(iter(out["providers"]))
    for k in ("offload_vram_pct", "offload_cpu_pct", "offload_ram_pct"):
        if k in raw:
            out[k] = raw[k]
    return out


def _env_defaults() -> dict:
    """Primera vez (sin archivo guardado): sembrar desde variables de entorno, si existen."""
    from smartorch.config import (
        DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL,
        OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL,
        OPENCODE_GO_API_KEY, OPENCODE_GO_BASE_URL, OPENCODE_GO_MODEL,
        CLOUD_PROVIDER, OFFLOAD_VRAM_PCT, OFFLOAD_CPU_PCT, OFFLOAD_RAM_PCT,
    )
    out = _empty()
    # CLOUD_PROVIDER acepta "auto" | "ollama" | "<provider_id>"; "opencode" es un alias legacy de "opencode-go"
    mode = {"opencode": "opencode-go"}.get(CLOUD_PROVIDER, CLOUD_PROVIDER)
    out["cloud_mode"] = mode
    out["offload_vram_pct"] = OFFLOAD_VRAM_PCT
    out["offload_cpu_pct"]  = OFFLOAD_CPU_PCT
    out["offload_ram_pct"]  = OFFLOAD_RAM_PCT
    seeds = [
        ("deepseek", DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, "DeepSeek"),
        ("openai", OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL, "OpenAI"),
        ("opencode-go", OPENCODE_GO_API_KEY, OPENCODE_GO_BASE_URL, OPENCODE_GO_MODEL, "OpenCode Go"),
    ]
    for pid, key, url, model, label in seeds:
        if key:
            out["providers"][pid] = {"label": label, "api_key": key, "base_url": url, "model": model, "free": False}
    if out["providers"] and not out["active_provider"]:
        # si el modo pedido existe en los seeds, respétalo; si no, elige el primero disponible
        out["active_provider"] = mode if mode in out["providers"] else next(iter(out["providers"]))
    if mode not in ("auto", "ollama") and mode not in out["providers"]:
        out["cloud_mode"] = "auto"  # pedido un proveedor inexistente: degrada a auto
    return out


def load() -> dict:
    global _cache
    p = _path()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        mtime = 0.0
    cached = _cache
    if cached and cached[0] == mtime:
        return json.loads(json.dumps(cached[1]))  # copia profunda barata

    if not mtime:
        merged = _env_defaults()
    else:
        try:
            with _lock:
                raw = json.loads(p.read_text(encoding="utf-8"))
            merged = _migrate_legacy(raw)
        except Exception:
            merged = _empty()
    merged.setdefault("offload_vram_pct", 101)
    merged.setdefault("offload_cpu_pct", 90)
    merged.setdefault("offload_ram_pct", 90)
    _cache = (mtime, merged)
    return json.loads(json.dumps(merged))


def save(patch: dict) -> dict:
    """
    Aplica un parche al config actual y lo persiste.
    patch puede traer: cloud_mode, active_provider, offload_*_pct, y
    providers: {id: {...campos...} | None}  (None = borrar ese proveedor)
    """
    global _cache
    current = load()
    for k in ("cloud_mode", "active_provider", "offload_vram_pct", "offload_cpu_pct", "offload_ram_pct"):
        if k in patch and patch[k] is not None:
            current[k] = patch[k]
    for pid, data in (patch.get("providers") or {}).items():
        if data is None:
            current["providers"].pop(pid, None)
            if current.get("active_provider") == pid:
                current["active_provider"] = next(iter(current["providers"]), "")
        else:
            existing = current["providers"].get(pid, {})
            merged_entry = {**existing, **{k: v for k, v in data.items() if v not in (None, "")}}
            merged_entry.setdefault("label", pid)
            merged_entry.setdefault("free", False)
            current["providers"][pid] = merged_entry
    mode = current.get("cloud_mode", "auto")
    if mode not in ("auto", "ollama") and mode not in current.get("providers", {}):
        current["cloud_mode"] = "auto"  # el proveedor forzado ya no existe: degrada a híbrido
    p = _path()
    with _lock:
        p.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    _cache = None
    return current


def get(key: str, default=None):
    return load().get(key, default)
