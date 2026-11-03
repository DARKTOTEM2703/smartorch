"""
Cliente LLM multi-proveedor — reemplaza ollama_client con auto-routing inteligente.

Lógica de selección:
  1. Si CLOUD_PROVIDER=ollama o no hay API key → Ollama local siempre
  2. Si CLOUD_PROVIDER=deepseek/openai → siempre cloud (ignora carga)
  3. Si CLOUD_PROVIDER=auto (default) → Ollama normal; cloud cuando la carga supera el umbral

Fallback: si el proveedor elegido falla, intenta el otro.
"""
from __future__ import annotations
import json
import time
import logging
import urllib.request
import urllib.error
from typing import Generator, Union

from smartorch.config import MAX_TOKENS_OUT
from smartorch.core import ollama_client as ollama

logger = logging.getLogger(__name__)


# ── Selección de proveedor ────────────────────────────────────────────────────

def _cloud_config() -> tuple[str, str, str] | None:
    """(base_url, api_key, model) del proveedor cloud activo, o None. Lee config en caliente."""
    from smartorch.core import cloud_settings
    cfg = cloud_settings.load()
    prov = cfg.get("cloud_provider", "auto")
    if prov in ("deepseek", "auto") and cfg.get("deepseek_api_key"):
        return cfg["deepseek_base_url"], cfg["deepseek_api_key"], cfg["deepseek_model"]
    if prov in ("openai", "auto") and cfg.get("openai_api_key"):
        return cfg["openai_base_url"], cfg["openai_api_key"], cfg["openai_model"]
    return None


def _use_cloud() -> bool:
    """True cuando hay que mandar la petición a cloud."""
    cfg_tuple = _cloud_config()
    if not cfg_tuple:
        return False
    from smartorch.core import cloud_settings
    prov = cloud_settings.get("cloud_provider", "auto")
    if prov in ("deepseek", "openai"):
        return True  # siempre cloud si se forzó
    # auto: solo cuando está saturado
    try:
        from smartorch.core import load_monitor
        return load_monitor.is_overloaded()
    except Exception:
        return False


def current_provider() -> str:
    """Nombre del proveedor que se usaría ahora."""
    if _use_cloud():
        cfg = _cloud_config()
        if cfg and "deepseek" in cfg[0]:
            return "deepseek"
        return "openai"
    return "ollama"


# ── Llamadas HTTP a APIs OpenAI-compatibles ───────────────────────────────────

def _api_chat(
    base_url: str,
    api_key: str,
    model: str,
    messages: list,
    temperature: float,
    max_tokens: int,
) -> dict:
    payload = json.dumps({
        "model":       model,
        "messages":    messages,
        "stream":      False,
        "max_tokens":  max_tokens,
        "temperature": temperature,
    }).encode()
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=payload,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode())
        elapsed_ms = round((time.time() - t0) * 1000)
        usage = data.get("usage", {})
        return {
            "content":           data["choices"][0]["message"]["content"],
            "prompt_tokens":     usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "tokens_per_sec":    0.0,
            "total_duration_ms": elapsed_ms,
        }
    except urllib.error.HTTPError as e:
        raise ConnectionError(f"API cloud error {e.code}: {e.read().decode()[:200]}")
    except urllib.error.URLError as e:
        raise ConnectionError(f"API cloud no disponible: {e.reason}")


def _api_stream(
    base_url: str,
    api_key: str,
    model: str,
    messages: list,
    temperature: float,
    max_tokens: int,
) -> Generator[Union[str, dict], None, None]:
    payload = json.dumps({
        "model":       model,
        "messages":    messages,
        "stream":      True,
        "max_tokens":  max_tokens,
        "temperature": temperature,
    }).encode()
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=payload,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept":        "text/event-stream",
        },
        method="POST",
    )
    compl_tokens = 0
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data: "):
                    continue
                payload_str = line[6:]
                if payload_str == "[DONE]":
                    break
                try:
                    obj = json.loads(payload_str)
                    delta = obj["choices"][0].get("delta", {})
                    text  = delta.get("content", "")
                    if text:
                        compl_tokens += 1
                        yield text
                    # algunos proveedores incluyen usage en el último chunk
                    if obj["choices"][0].get("finish_reason"):
                        usage = obj.get("usage", {})
                        compl_tokens = usage.get("completion_tokens", compl_tokens)
                except (json.JSONDecodeError, KeyError, IndexError):
                    pass
    except urllib.error.URLError as e:
        raise ConnectionError(f"Stream cloud no disponible: {e.reason}")
    yield {
        "type":              "token_stats",
        "prompt_tokens":     0,
        "completion_tokens": compl_tokens,
        "tokens_per_sec":    0.0,
    }


# ── API pública (misma interfaz que ollama_client) ────────────────────────────

def _record(provider: str, model: str, result: dict | None = None, error: str | None = None):
    try:
        from smartorch.core import failures
        failures.record(
            provider=provider,
            model=model,
            duration_ms=result.get("total_duration_ms", 0) if result else 0,
            prompt_tokens=result.get("prompt_tokens", 0) if result else 0,
            completion_tokens=result.get("completion_tokens", 0) if result else 0,
            error=error,
        )
    except Exception:
        pass


def chat(
    model: str,
    messages: list,
    temperature: float = 0.3,
    max_tokens: int = MAX_TOKENS_OUT,
) -> dict:
    t0 = time.time()
    if _use_cloud():
        cfg = _cloud_config()
        base_url, api_key, cloud_model = cfg  # type: ignore[misc]
        provider = "deepseek" if "deepseek" in base_url else "openai"
        logger.info(f"[PROVIDER] → {provider} ({cloud_model}): carga local alta")
        try:
            result = _api_chat(base_url, api_key, cloud_model, messages, temperature, max_tokens)
            _record(provider, cloud_model, result)
            try:
                from smartorch.core import load_monitor
                load_monitor.record_response(result["total_duration_ms"])
            except Exception:
                pass
            return result
        except Exception as e:
            logger.warning(f"[PROVIDER] {provider} falló ({e}) — fallback a Ollama")
            _record(provider, cloud_model, error=str(e))

    # Ollama (local)
    result = ollama.chat(model=model, messages=messages, temperature=temperature, max_tokens=max_tokens)
    elapsed_ms = round((time.time() - t0) * 1000)
    _record("ollama", model, result)
    try:
        from smartorch.core import load_monitor
        load_monitor.record_response(elapsed_ms)
    except Exception:
        pass
    return result


def chat_text(
    model: str,
    messages: list,
    temperature: float = 0.3,
    max_tokens: int = MAX_TOKENS_OUT,
) -> str:
    return chat(model, messages, temperature, max_tokens)["content"]


def chat_stream(
    model: str,
    messages: list,
    temperature: float = 0.3,
    max_tokens: int = MAX_TOKENS_OUT,
) -> Generator[Union[str, dict], None, None]:
    if _use_cloud():
        cfg = _cloud_config()
        base_url, api_key, cloud_model = cfg  # type: ignore[misc]
        provider = "deepseek" if "deepseek" in base_url else "openai"
        logger.info(f"[PROVIDER] stream → {provider} ({cloud_model}): carga local alta")
        try:
            t0 = time.time()
            tokens = 0
            for chunk in _api_stream(base_url, api_key, cloud_model, messages, temperature, max_tokens):
                if isinstance(chunk, str):
                    tokens += 1
                yield chunk
            elapsed_ms = round((time.time() - t0) * 1000)
            _record(provider, cloud_model, {"total_duration_ms": elapsed_ms, "prompt_tokens": 0, "completion_tokens": tokens})
            try:
                from smartorch.core import load_monitor
                load_monitor.record_response(elapsed_ms)
            except Exception:
                pass
            return
        except Exception as e:
            logger.warning(f"[PROVIDER] stream {provider} falló ({e}) — fallback a Ollama")
            _record(provider if cfg else "openai", cloud_model if cfg else model, error=str(e))

    # Ollama local
    t0 = time.time()
    for chunk in ollama.chat_stream(model=model, messages=messages, temperature=temperature, max_tokens=max_tokens):
        yield chunk
    elapsed_ms = round((time.time() - t0) * 1000)
    _record("ollama", model, {"total_duration_ms": elapsed_ms, "prompt_tokens": 0, "completion_tokens": 0})
    try:
        from smartorch.core import load_monitor
        load_monitor.record_response(elapsed_ms)
    except Exception:
        pass
