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
import logging
import os
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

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
    {"id": "deepseek", "label": "DeepSeek (V4.1 Flash / V4 Pro)", "base_url": "https://api.deepseek.com/v1",
     "model": "deepseek-flash", "free": False, "free_filter": None,
     "models": ["deepseek-flash", "deepseek-v4-pro"],
     "model_roles": {"fast": "deepseek-flash", "deep": "deepseek-v4-pro"},
     "note": "Flash (rápido y barato) por defecto; Pro con esfuerzo máximo para agentes largos y razonamiento complejo",
     "docs": "https://platform.deepseek.com/api_keys"},
    {"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1",
     "model": "gpt-4o-mini", "free": False, "free_filter": None,
     "docs": "https://platform.openai.com/api-keys"},
]
_CATALOG_BY_ID = {p["id"]: p for p in PROVIDER_CATALOG}


def catalog() -> list[dict]:
    return [dict(p) for p in PROVIDER_CATALOG]


def _path() -> Path:
    """`cloud_config.json` vive en la carpeta de datos (como el resto). Por compatibilidad,
    si aún no existe y hay un config viejo suelto en el home, se sigue usando ese — pero solo
    cuando la carpeta de datos es la de por defecto (así los tests con DATA_DIR temporal no
    leen la config real del usuario)."""
    try:
        from smartorch.core import datadir
        base = Path(datadir.get_data_dir())
        legacy = Path.home() / ".smartorch_cloud_config.json"
        current = base / "cloud_config.json"
        if (not current.exists() and legacy.exists()
                and base.resolve() == Path(datadir.BOOTSTRAP_DIR).resolve()):
            return legacy
        return current
    except Exception as exc:
        logger.warning("[CLOUD_SETTINGS] _path: %s: %s", type(exc).__name__, exc)
        return Path.home() / ".smartorch_cloud_config.json"


def _empty() -> dict:
    return {"cloud_mode": "ollama", "active_provider": "", "providers": {}}


# Ids de modelo retirados por DeepSeek. La API actual solo expone "deepseek-flash"
# (V4.1 Flash 1017) y "deepseek-v4-pro"; "deepseek-v4-flash" nunca existió.
_MODEL_ALIASES: dict[str, str] = {
    "deepseek-chat": "deepseek-flash",
    "deepseek-reasoner": "deepseek-flash",
    "deepseek-v4-flash": "deepseek-flash",
}


def _normalize_models(cfg: dict) -> dict:
    """Arregla configs viejas: ids retirados y roles fast/deep de DeepSeek."""
    for pid, entry in (cfg.get("providers") or {}).items():
        if not isinstance(entry, dict):
            continue
        model = (entry.get("model") or "").strip()
        if model in _MODEL_ALIASES:
            entry["model"] = _MODEL_ALIASES[model]
        if pid == "deepseek" and not entry.get("model_roles"):
            entry["model_roles"] = {"fast": "deepseek-flash", "deep": "deepseek-v4-pro"}
    return cfg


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
        out["cloud_mode"] = "ollama"  # pedido un proveedor sin key: no se elige otro por la persona
    return out


def same_origin(a: str, b: str) -> bool:
    """Mismo esquema, host y puerto: una key guardada solo vale para el servidor al que se le dio."""
    if a.strip() == b.strip():
        return bool(a.strip())
    try:
        x, y = urlsplit(a.strip()), urlsplit(b.strip())
        ports = {"http": 80, "https": 443}
        return (bool(x.hostname) and (x.scheme, x.hostname, x.port or ports.get(x.scheme))
                == (y.scheme, y.hostname, y.port or ports.get(y.scheme)))
    except ValueError:
        return False


def _write_private(path: Path, text: str) -> None:
    """Escritura atómica legible solo por el dueño (mkstemp crea el archivo con 0600)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def load() -> dict:
    global _cache
    p = _path()
    try:
        info = p.stat()
        mtime = info.st_mtime
        if os.name == "posix" and info.st_mode & 0o077:
            p.chmod(0o600)  # archivo creado por una versión anterior
    except OSError:
        mtime = 0.0
    cached = _cache
    if cached and cached[0] == mtime:
        return json.loads(json.dumps(cached[1]))  # copia profunda barata

    if not mtime:
        merged = _normalize_models(_env_defaults())
    else:
        try:
            with _lock:
                raw = json.loads(p.read_text(encoding="utf-8"))
            merged = _normalize_models(_migrate_legacy(raw))
        except Exception as exc:
            # El próximo guardado la sobrescribe: se conserva una copia para no perder las API keys.
            backup = p.with_name(p.name + ".dañado")
            try:
                _write_private(backup, p.read_text(encoding="utf-8", errors="surrogateescape"))
            except OSError as e:
                logger.warning(f"[CLOUD] no pude respaldar la configuración dañada: {e}")
            logger.error(f"[CLOUD] {p} está dañado ({exc}); empiezo con una configuración vacía. Copia en {backup.name}")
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
            new_url = data.get("base_url")
            if (existing.get("api_key") and new_url and not data.get("api_key")
                    and not same_origin(new_url, existing.get("base_url", ""))):
                raise ValueError("Al cambiar el servidor de un proveedor hay que volver a escribir su API key.")
            merged_entry = {**existing, **{k: v for k, v in data.items() if v not in (None, "")}}
            merged_entry.setdefault("label", pid)
            merged_entry.setdefault("free", False)
            current["providers"][pid] = merged_entry
    mode = current.get("cloud_mode", "auto")
    if mode not in ("auto", "ollama") and mode not in current.get("providers", {}):
        current["cloud_mode"] = "ollama"  # el proveedor forzado ya no existe: no se envía código a otro sin pedirlo
    p = _path()
    with _lock:
        _write_private(p, json.dumps(current, indent=2, ensure_ascii=False))
    _cache = None
    return current


def get(key: str, default=None):
    return load().get(key, default)
