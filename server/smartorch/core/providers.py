"""
Cliente LLM multi-proveedor — reemplaza ollama_client con auto-routing inteligente.

Proveedores: lista abierta en core/cloud_settings.py (providers: {id: {base_url, api_key, model}}),
el usuario agrega cualquier API compatible con OpenAI con su propia key — no hay que tocar
código para sumar un proveedor nuevo (igual que OpenCode/OpenRouter).

Lógica de selección (core/cloud_settings.cloud_mode):
  1. "ollama"        → Ollama local siempre
  2. "<provider_id>" → siempre ese proveedor (ignora la carga)
  3. "auto" (default) → Ollama normal; el `active_provider` configurado cuando la carga supera el umbral

OpenCode Go (opencode.ai) exige a los coding agents un User-Agent propio y un header
`x-opencode-session` estable por conversación; ambos se añaden automáticamente cuando
el base_url apunta a opencode.ai.

Si el proveedor cloud falla a mitad de una respuesta no hay fallback (duplicaría texto ya
entregado). Si falla antes de empezar, se prueba el siguiente proveedor configurado
(`_configured_targets`) y, si no queda ninguno, se cae a Ollama local.
"""
from __future__ import annotations
import json
import os
import random
import re
import time
import logging
import uuid
import urllib.request
import urllib.error
from typing import Generator, Union

from smartorch.config import MAX_TOKENS_OUT
from smartorch.core import ollama_client as ollama
from smartorch.core.model_roles import choose_model

logger = logging.getLogger(__name__)


# ── Identidad del cliente y sesiones (OpenCode exige UA propio + x-opencode-session) ──

_DEFAULT_SESSION_ID = "ses_" + uuid.uuid4().hex[:24]


def _client_version() -> str:
    try:
        from importlib.metadata import version
        return version("smartorch")
    except Exception as exc:
        logger.warning("[PROVIDERS] _client_version: %s: %s", type(exc).__name__, exc)
        from smartorch import __version__
        return __version__


def _is_opencode(base_url: str) -> bool:
    return "opencode.ai" in (base_url or "").lower()


def _opencode_session(session_id: str | None) -> str:
    """ID estable con prefijo `ses_` para una conversación; si no hay, uno por proceso."""
    if not session_id:
        return _DEFAULT_SESSION_ID
    sid = re.sub(r"[^A-Za-z0-9_\-]", "", str(session_id).strip())
    if not sid:
        return _DEFAULT_SESSION_ID
    return sid if sid.startswith("ses_") else "ses_" + sid[:48]


def _base_headers(api_key: str, base_url: str, session_id: str | None = None, accept_sse: bool = False) -> dict:
    h = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": f"smartorch/{_client_version()}",
    }
    if accept_sse:
        h["Accept"] = "text/event-stream"
    if _is_opencode(base_url):
        h["x-opencode-session"] = _opencode_session(session_id)
    return h


# ── Selección de proveedor ────────────────────────────────────────────────────
# Esquema (core/cloud_settings.py): {cloud_mode, active_provider, providers: {id: {base_url, api_key, model}}}.
# cloud_mode="ollama" → siempre local. "<id>" → siempre ese proveedor. "auto" → local normal,
# ese mismo proveedor cuando la máquina está saturada (load_monitor.is_overloaded()).

def _active_entry(cfg: dict | None = None) -> tuple[str, dict] | None:
    """(id, entry) del proveedor activo configurado, o None si no hay ninguno utilizable."""
    if cfg is None:
        from smartorch.core import cloud_settings
        cfg = cloud_settings.load()
    mode = cfg.get("cloud_mode", "auto")
    if mode == "ollama":
        return None
    pid = mode if mode not in ("auto",) else cfg.get("active_provider", "")
    entry = cfg.get("providers", {}).get(pid)
    if not entry or not entry.get("api_key") or not entry.get("base_url"):
        return None
    return pid, entry


def _cloud_config(cfg: dict | None = None, effort: str | None = None) -> tuple[str, str, str, str] | None:
    """(id, base_url, api_key, model) del proveedor activo, o None."""
    found = _active_entry(cfg)
    if not found:
        return None
    pid, entry = found
    return pid, entry["base_url"], entry["api_key"], choose_model(pid, entry, effort or _effort_name())


def _effort_name() -> str:
    """Esfuerzo de la petición en curso (rapido/normal/maximo); decide Flash o Pro."""
    try:
        from smartorch.core import effort as effort_mod
        return effort_mod.current().name
    except Exception as exc:
        logger.warning("[PROVIDERS] _effort_name: %s: %s", type(exc).__name__, exc)
        return "normal"


def _configured_targets(cfg: dict | None = None, effort: str | None = None) -> list[tuple[str, str, str, str]]:
    """Proveedores utilizables en orden de intento: el activo primero y luego el resto.

    Sirve para que una key caída, agotada o limitada no deje al agente sin nube: se prueba
    el siguiente proveedor configurado antes de caer a Ollama. Un proveedor sin key, sin
    base_url o sin modelo elegido se omite (no está listo para usarse).
    """
    from smartorch.core import cloud_settings
    if cfg is None:
        cfg = cloud_settings.load()
    if cfg.get("cloud_mode") == "ollama":
        return []
    providers = cfg.get("providers") or {}
    mode = cfg.get("cloud_mode", "auto")
    first = mode if mode not in ("auto", "ollama") else cfg.get("active_provider", "")
    order = [first] if first else []
    order += [pid for pid in providers if pid not in order]
    out: list[tuple[str, str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    effort = effort or _effort_name()
    for pid in order:
        entry = providers.get(pid) or {}
        base_url = (entry.get("base_url") or "").strip()
        api_key = (entry.get("api_key") or "").strip()
        model = (choose_model(pid, entry, effort) or "").strip()
        if not (base_url and api_key and model):
            continue
        key = (base_url.rstrip("/").lower(), model)
        if key in seen:
            continue
        seen.add(key)
        out.append((pid, base_url, api_key, model))
    return out


def _use_cloud() -> bool:
    """True cuando hay que mandar la petición a cloud."""
    from smartorch.core import cloud_settings
    cfg = cloud_settings.load()
    if not _active_entry(cfg):
        return False
    if cfg.get("cloud_mode") != "auto":
        return True  # proveedor forzado explícitamente (no "auto", no "ollama")
    try:
        from smartorch.core import load_monitor
        return load_monitor.is_overloaded()
    except Exception as exc:
        logger.warning("[PROVIDERS] _use_cloud: %s: %s", type(exc).__name__, exc)
        return False


def current_provider() -> str:
    """Id del proveedor que se usaría ahora mismo ("ollama" si no hay cloud activo)."""
    if _use_cloud():
        found = _active_entry()
        if found:
            return found[0]
    return "ollama"


def active_roles() -> dict:
    """Roles fast/deep del proveedor activo ({} si no tiene roles configurados)."""
    found = _active_entry()
    if not found:
        return {}
    pid, entry = found
    from smartorch.core.model_roles import roles_for
    return roles_for(pid, entry)


# ── Ventana de contexto del proveedor activo ──────────────────────────────────
# Los modelos locales usan `effort.num_ctx` (8k/12k/14k); un modelo cloud suele
# tener 64k–128k. Sin esto, el agente compactaba a ~32k chars aunque DeepSeek
# pudiera con mucho más, y el % de contexto se medía contra 8k tokens.
# Override por proveedor: cloud_config.json → providers.<id>.context_window
# Override global: CLOUD_CONTEXT_TOKENS
CLOUD_CONTEXT_WINDOWS: dict[str, int] = {
    "opencode-go":      131072,
    "opencode-console": 131072,
    "openai":           128000,
    "groq":             131072,
    "deepseek":      1_000_000,   # V4.1 Flash y V4 Pro: 1M de contexto (máx. salida 384K)
    "openrouter":        65536,
}
CLOUD_CONTEXT_FALLBACK = int(os.environ.get("CLOUD_CONTEXT_TOKENS", "65536"))
CLOUD_CONTEXT_CAP = CLOUD_CONTEXT_FALLBACK  # alias explícito para /smartorch/usage


def active_context_window(force: bool = False) -> int | None:
    """Tokens de contexto del proveedor cloud activo, o None si esta petición va a Ollama."""
    if not force and not _use_cloud():
        return None
    found = _active_entry()
    if not found:
        return None
    pid, entry = found
    try:
        override = int(entry.get("context_window") or 0)
    except (TypeError, ValueError):
        override = 0
    if override > 0:
        return override  # override explícito en cloud_config.json: se respeta tal cual
    window = CLOUD_CONTEXT_WINDOWS.get(pid, CLOUD_CONTEXT_FALLBACK)
    # Tope de coste: aunque DeepSeek aguante 1M, no mandamos más de CLOUD_CONTEXT_TOKENS por defecto.
    return min(window, CLOUD_CONTEXT_FALLBACK) if CLOUD_CONTEXT_FALLBACK > 0 else window


# ── Llamadas HTTP a APIs OpenAI-compatibles ───────────────────────────────────

def list_models(base_url: str, api_key: str) -> list[str]:
    """GET {base_url}/models — ids de los modelos que ofrece esta API. Los catálogos gratuitos
    (sobre todo OpenRouter) rotan seguido, así que esto se usa para descubrir en vivo en vez de
    fijar un id en el código."""
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/models",
        headers=_base_headers(api_key, base_url),
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise ConnectionError(f"No se pudo listar modelos ({e.code}): {e.read().decode(errors='replace')[:200]}")
    except urllib.error.URLError as e:
        raise ConnectionError(f"No se pudo listar modelos: {e.reason}")
    items = data.get("data") or data.get("models") or []
    return [m.get("id") or m.get("name", "") for m in items if isinstance(m, dict) and (m.get("id") or m.get("name"))]


_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
_RETRY_MAX = int(os.environ.get("CLOUD_RETRIES", "3"))


def _retry_delay(attempt: int, retry_after: str | None = None) -> float:
    """Backoff exponencial con jitter; respeta Retry-After (segundos) si viene."""
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            pass
    return min(8.0, 0.8 * (2 ** attempt)) + random.uniform(0, 0.4)


def _post_json(base_url: str, api_key: str, body: dict, timeout: int = 120, session_id: str | None = None) -> dict:
    from smartorch.core import budget as _budget
    ok, reason = _budget.check_day()
    if not ok:
        raise _budget.BudgetExceeded(reason)
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(body).encode(),
        headers=_base_headers(api_key, base_url, session_id),
        method="POST",
    )
    last: Exception | None = None
    for attempt in range(_RETRY_MAX + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            if e.code not in _RETRY_STATUS or attempt >= _RETRY_MAX:
                raise ConnectionError(f"API cloud error {e.code}: {detail}") from e
            delay = _retry_delay(attempt, e.headers.get("Retry-After") if e.headers else None)
            logger.warning(f"[PROVIDER] HTTP {e.code} — reintento {attempt + 1}/{_RETRY_MAX} en {delay:.1f}s")
            time.sleep(delay)
            last = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt >= _RETRY_MAX:
                raise ConnectionError(f"API cloud no disponible: {e}") from e
            delay = _retry_delay(attempt)
            logger.warning(f"[PROVIDER] red/timeout ({e}) — reintento {attempt + 1}/{_RETRY_MAX} en {delay:.1f}s")
            time.sleep(delay)
            last = e
    raise ConnectionError(f"API cloud no disponible: {last}")


def _api_chat(base_url: str, api_key: str, model: str, messages: list, temperature: float, max_tokens: int,
              session_id: str | None = None) -> dict:
    t0 = time.time()
    data = _post_json(base_url, api_key, {"model": model, "messages": messages, "stream": False,
                                          "max_tokens": max_tokens, "temperature": temperature},
                      session_id=session_id)
    usage = data.get("usage", {}) or {}
    details = usage.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
    msg = data["choices"][0].get("message") or {}
    result = {
        "content":           msg.get("content") or "",
        "prompt_tokens":     usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "cached_tokens":     int(cached),
        "tokens_per_sec":    0.0,
        "total_duration_ms": round((time.time() - t0) * 1000),
    }
    reasoning = msg.get("reasoning_content") or msg.get("reasoning")
    if reasoning:
        result["thinking"] = reasoning
    return result


def _api_stream(
    base_url: str,
    api_key: str,
    model: str,
    messages: list,
    temperature: float,
    max_tokens: int,
    session_id: str | None = None,
) -> Generator[Union[str, dict], None, None]:
    from smartorch.core import budget as _budget
    ok, reason = _budget.check_day()
    if not ok:
        raise _budget.BudgetExceeded(reason)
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
        headers=_base_headers(api_key, base_url, session_id, accept_sse=True),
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
                    delta = obj["choices"][0].get("delta", {}) or {}
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    if reasoning:
                        # DeepSeek R1 y modelos "thinking": la UI lo muestra plegado.
                        yield {"type": "thinking", "text": reasoning}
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

def record_call(provider: str, model: str, result: dict | None = None, error: str | None = None):
    try:
        from smartorch.core import failures
        failures.record(
            provider=provider,
            model=model,
            duration_ms=result.get("total_duration_ms", 0) if result else 0,
            prompt_tokens=result.get("prompt_tokens", 0) if result else 0,
            completion_tokens=result.get("completion_tokens", 0) if result else 0,
            cached_tokens=result.get("cached_tokens", 0) if result else 0,
            error=error,
        )
    except Exception as exc:
        logger.warning("[PROVIDERS] record_call: %s: %s", type(exc).__name__, exc)
    try:
        from smartorch.core import budget
        budget.add_usage(
            result.get("prompt_tokens", 0) if result else 0,
            result.get("completion_tokens", 0) if result else 0,
        )
    except Exception as exc:
        logger.warning("[PROVIDERS] record_call: %s: %s", type(exc).__name__, exc)


def _note_latency(ms: float):
    try:
        from smartorch.core import load_monitor
        load_monitor.record_response(ms)
    except Exception as exc:
        logger.warning("[PROVIDERS] _note_latency: %s: %s", type(exc).__name__, exc)


def chat(
    model: str,
    messages: list,
    temperature: float = 0.3,
    max_tokens: int = MAX_TOKENS_OUT,
    session_id: str | None = None,
) -> dict:
    if _use_cloud():
        for provider, base_url, api_key, cloud_model in _configured_targets():
            logger.info(f"[PROVIDER] → {provider} ({cloud_model})")
            try:
                result = _api_chat(base_url, api_key, cloud_model, messages, temperature, max_tokens,
                                   session_id=session_id)
                record_call(provider, cloud_model, result)
                _note_latency(result["total_duration_ms"])
                return result
            except Exception as e:
                logger.warning(f"[PROVIDER] {provider} ({cloud_model}) falló ({e}) — siguiente proveedor")
                record_call(provider, cloud_model, error=str(e))
        logger.warning("[PROVIDER] ningún proveedor cloud respondió — fallback a Ollama")

    t0 = time.time()
    try:
        result = ollama.chat(model=model, messages=messages, temperature=temperature, max_tokens=max_tokens)
    except Exception as e:
        record_call("ollama", model, error=str(e))
        raise
    record_call("ollama", model, result)
    _note_latency((time.time() - t0) * 1000)
    return result


def chat_text(
    model: str,
    messages: list,
    temperature: float = 0.3,
    max_tokens: int = MAX_TOKENS_OUT,
) -> str:
    return chat(model, messages, temperature, max_tokens)["content"]


def _stream_local(model: str, messages: list, temperature: float, max_tokens: int):
    t0 = time.time()
    stats: dict = {}
    try:
        for chunk in ollama.chat_stream(model=model, messages=messages, temperature=temperature, max_tokens=max_tokens):
            if isinstance(chunk, dict):
                stats = chunk
            yield chunk
    except Exception as e:
        record_call("ollama", model, error=str(e))
        raise
    elapsed_ms = round((time.time() - t0) * 1000)
    record_call("ollama", model, {"total_duration_ms": elapsed_ms, **stats})
    _note_latency(elapsed_ms)


def chat_stream(
    model: str,
    messages: list,
    temperature: float = 0.3,
    max_tokens: int = MAX_TOKENS_OUT,
    session_id: str | None = None,
) -> Generator[Union[str, dict], None, None]:
    if _use_cloud():
        for provider, base_url, api_key, cloud_model in _configured_targets():
            logger.info(f"[PROVIDER] stream → {provider} ({cloud_model})")
            t0 = time.time()
            started = False
            stats: dict = {}
            try:
                for chunk in _api_stream(base_url, api_key, cloud_model, messages, temperature, max_tokens,
                                         session_id=session_id):
                    if isinstance(chunk, dict):
                        stats = chunk
                    else:
                        started = True
                    yield chunk
                elapsed_ms = round((time.time() - t0) * 1000)
                record_call(provider, cloud_model, {"total_duration_ms": elapsed_ms, **stats})
                _note_latency(elapsed_ms)
                return
            except Exception as e:
                record_call(provider, cloud_model, error=str(e))
                if started:
                    raise  # ya se entregó texto: cambiar de proveedor a mitad duplicaría la respuesta
                logger.warning(f"[PROVIDER] stream {provider} falló ({e}) — siguiente proveedor")
        logger.warning("[PROVIDER] ningún proveedor cloud respondió — fallback a Ollama")

    yield from _stream_local(model, messages, temperature, max_tokens)


# ── Agente: herramientas en formato OpenAI ────────────────────────────────────
# El bucle del agente habla el formato de Ollama (argumentos como dict, mensajes `tool` sin id).
# Aqui se traduce en el borde con la nube; el bucle no cambia.

def cloud_on_fail() -> bool:
    """SMARTORCH_CLOUD_ON_FAIL=1: en modo híbrido, usar la nube si el agente local agota intentos con tests en rojo."""
    if os.environ.get("SMARTORCH_CLOUD_ON_FAIL", "0").strip().lower() not in ("1", "true", "yes", "si", "sí"):
        return False
    from smartorch.core import cloud_settings
    cfg = cloud_settings.load()
    if cfg.get("cloud_mode", "auto") != "auto":
        return False  # "ollama": nada sale del equipo; proveedor fijo: ya se usó la nube
    target = _cloud_config(cfg)
    return bool(target and target[3])


def cloud_target(effort: str | None = None, force: bool = False) -> tuple[str, str, str, str] | None:
    """(proveedor, base_url, api_key, modelo) si esta peticion debe ir a la nube; None = local.

    `force` se salta la comprobación de carga, nunca el modo local."""
    if not force and not _use_cloud():
        return None
    return _cloud_config(effort=effort)  # type: ignore[return-value]


def _to_openai_messages(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    pending: list[str] = []
    n = len(messages)
    for i, m in enumerate(messages):
        role, content = m.get("role"), m.get("content") or ""
        if role == "assistant":
            calls = m.get("tool_calls") or []
            answered = 0
            while i + 1 + answered < n and messages[i + 1 + answered].get("role") == "tool":
                answered += 1
            calls = calls[:answered]
            reasoning = m.get("reasoning_content") or ""
            extra = {"reasoning_content": reasoning} if reasoning else {}
            if calls:
                pending = [f"call_{i}_{j}" for j in range(len(calls))]
                tcs = []
                for cid, c in zip(pending, calls):
                    fn = c.get("function", {})
                    args = fn.get("arguments", {})
                    tcs.append({"id": cid, "type": "function", "function": {
                        "name": fn.get("name", ""),
                        "arguments": args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)}})
                out.append({"role": "assistant", "content": content, "tool_calls": tcs, **extra})
            elif content:
                out.append({"role": "assistant", "content": content, **extra})
        elif role == "tool":
            if pending:
                out.append({"role": "tool", "tool_call_id": pending.pop(0), "content": content})
            else:
                out.append({"role": "user", "content": f"[Resultado de {m.get('tool_name', 'herramienta')}]\n{content}"})
        elif role in ("system", "user"):
            out.append({"role": role, "content": content})
    return out


def _from_openai_message(msg: dict) -> dict:
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except ValueError:
                args = {}
        calls.append({"function": {"name": fn.get("name", ""), "arguments": args if isinstance(args, dict) else {}}})
    out = {"role": "assistant", "content": msg.get("content") or ""}
    if calls:
        out["tool_calls"] = calls
    # DeepSeek V4 (thinking + tools) pide devolver el razonamiento en los turnos siguientes.
    reasoning = msg.get("reasoning_content") or msg.get("reasoning")
    if reasoning:
        out["reasoning_content"] = reasoning
    return out


def _is_deepseek(provider: str, base_url: str) -> bool:
    return provider == "deepseek" or "deepseek" in (base_url or "").lower()


def _agent_call(target: tuple[str, str, str, str], body: dict,
                session_id: str | None = None, effort: str | None = None) -> tuple[dict, str, str]:
    """Un turno del agente en la nube con fallback entre proveedores configurados.

    Prueba primero el proveedor pedido y, si falla antes de responder, los demás que tengan
    key + base_url + modelo. Devuelve (data, proveedor_real, modelo_real) para que el bucle
    del agente registre con quién se respondió de verdad.
    """
    targets = _configured_targets(effort=effort)
    if target not in targets:
        targets.insert(0, target)
    last_err: Exception | None = None
    for provider, base_url, api_key, model in targets:
        t0 = time.time()
        try:
            data = _post_json(base_url, api_key, {"model": model, "stream": False, **body}, timeout=300,
                              session_id=session_id)
        except Exception as e:
            record_call(provider, model, error=str(e))
            last_err = e
            logger.warning(f"[PROVIDER] agente {provider} ({model}) falló ({e}) — siguiente proveedor")
            continue
        usage = data.get("usage", {}) or {}
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
        record_call(provider, model, {"total_duration_ms": round((time.time() - t0) * 1000),
                                      "prompt_tokens": usage.get("prompt_tokens", 0),
                                      "completion_tokens": usage.get("completion_tokens", 0),
                                      "cached_tokens": int(cached)})
        return data, provider, model
    if last_err:
        raise last_err
    raise ConnectionError("No hay proveedor cloud configurado")


def cloud_agent_chat(target: tuple[str, str, str, str], messages: list[dict], specs: list[dict], max_tokens: int,
                     session_id: str | None = None, effort: str | None = None) -> dict:
    """Un turno del agente en la nube. Devuelve el mensaje en el formato interno (Ollama)."""
    body: dict = {"messages": _to_openai_messages(messages), "temperature": 0.2, "max_tokens": max(max_tokens, 8192)}
    if specs:
        body["tools"] = specs
    if _is_deepseek(target[0], target[1]):
        # V4 piensa por defecto (effort "high"). El esfuerzo de la tarea decide cuánto:
        # máximo → "max"; rápido → sin thinking (latencia); normal → "high".
        eff = (effort or _effort_name()).strip().lower()
        if eff in ("maximo", "máximo", "max", "high"):
            body["reasoning_effort"] = "max"
        elif eff == "rapido":
            body["thinking"] = {"type": "disabled"}
        else:
            body["reasoning_effort"] = "high"
    data, provider, model = _agent_call(target, body, session_id=session_id, effort=effort)
    msg = _from_openai_message(data["choices"][0]["message"])
    msg["_provider"], msg["_model"] = provider, model
    usage = data.get("usage") or {}
    msg["_usage"] = {
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "cached_tokens": ((usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                          or usage.get("prompt_cache_hit_tokens") or 0),
    }
    return msg


def cloud_agent_json(target: tuple[str, str, str, str], messages: list[dict], max_tokens: int,
                     session_id: str | None = None, effort: str | None = None) -> str:
    """Respuesta en JSON (sin esquema estricto: la nube solo garantiza JSON valido, el prompt fija la forma)."""
    body = {"messages": _to_openai_messages(messages), "temperature": 0.1, "max_tokens": max(max_tokens, 1024),
            "response_format": {"type": "json_object"}}
    data, _, _ = _agent_call(target, body, session_id=session_id, effort=effort)
    return data["choices"][0]["message"].get("content") or ""
