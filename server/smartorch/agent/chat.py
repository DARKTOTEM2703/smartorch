"""Comunicación con el modelo Ollama."""
import json
import logging
import time
import urllib.request
from typing import Optional

from smartorch.config import KEEP_ALIVE, OLLAMA_TIMEOUT, OLLAMA_URL
from smartorch.core import effort as effort_mod, model_roles, ollama_client, providers
from smartorch.agent.state import RunState


logger = logging.getLogger(__name__)


def _chat(model: str, messages: list[dict], specs: list[dict], eff: "effort_mod.Effort",
          session_id: Optional[str] = None, role: Optional[str] = None, force_cloud: bool = False) -> dict:
    """Un turno del modelo. El mensaje trae `_provider`/`_model` para que el bucle avise si salio de la maquina."""
    token = model_roles.set_role(role) if role else None
    try:
        target = providers.cloud_target(effort=eff.name, force=force_cloud)
        if target:
            try:
                return providers.cloud_agent_chat(target, messages, specs, eff.num_predict, session_id=session_id,
                                                  effort=eff.name)
            except ConnectionError as e:
                if force_cloud:
                    raise  # el modelo local ya agotó sus intentos: repetirlos no aporta
                logger.warning(f"[AGENT] {target[0]} fallo ({e}); sigo en local")
    finally:
        if token is not None:
            model_roles.reset_role(token)
    t0 = time.time()
    payload = json.dumps({
        "model": model, "messages": messages, "tools": specs, "stream": False, "keep_alive": KEEP_ALIVE,
        "options": ollama_client.base_options(temperature=0.2, num_predict=eff.num_predict),
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
    except OSError as e:  # URLError, TimeoutError y conexión cortada
        providers.record_call("ollama", model, error=str(e))
        raise ollama_client.connection_error(e, model) from e
    providers.record_call("ollama", model, {"total_duration_ms": round((time.time() - t0) * 1000),
                                            "prompt_tokens": data.get("prompt_eval_count", 0),
                                            "completion_tokens": data.get("eval_count", 0)})
    return {**data["message"], "_provider": "ollama", "_model": model,
            "_usage": {"prompt_tokens": data.get("prompt_eval_count", 0),
                       "completion_tokens": data.get("eval_count", 0),
                       "cached_tokens": 0}}


def _chat_json(model: str, messages: list[dict], schema: dict, eff: "effort_mod.Effort",
               session_id: Optional[str] = None, role: Optional[str] = None, force_cloud: bool = False) -> str:
    """Respuesta restringida por un esquema JSON (Ollama la fuerza al decodificar; la nube solo garantiza JSON valido)."""
    token = model_roles.set_role(role) if role else None
    try:
        target = providers.cloud_target(effort=eff.name, force=force_cloud)
        if target:
            try:
                return providers.cloud_agent_json(target, messages, eff.num_predict, session_id=session_id,
                                                  effort=eff.name)
            except ConnectionError as e:
                if force_cloud:
                    raise  # el modelo local ya agotó sus intentos: repetirlos no aporta
                logger.warning(f"[AGENT] {target[0]} fallo ({e}); sigo en local")
    finally:
        if token is not None:
            model_roles.reset_role(token)
    payload = json.dumps({
        "model": model, "messages": messages, "stream": False, "format": schema, "keep_alive": KEEP_ALIVE,
        "options": ollama_client.base_options(temperature=0.1, num_predict=eff.num_predict),
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
            return json.loads(resp.read().decode())["message"].get("content", "")
    except OSError as e:  # URLError, TimeoutError y conexión cortada
        raise ollama_client.connection_error(e, model) from e


def cloud_kw(st: RunState) -> dict:
    return {"force_cloud": True} if st.force_cloud else {}


def _forced_calls(st: RunState, convo: list[dict], specs: list[dict], narration: str,
                  completion_of: Optional[str] = None) -> list[dict]:
    """
    El modelo narra lo que haría en vez de llamar a una herramienta. Se le pide la llamada como JSON
    restringido: así decide el QUÉ, pero ya no puede responder con prosa.
    """
    by_name = {s["function"]["name"]: s["function"] for s in specs}
    doing = [n for n in ("add_test", "edit_function", "add_to_class", "append_file", "edit_file", "write_file", "replace_in_files") if n in by_name]
    if not doing:
        return []
    schema = {"type": "object", "required": ["tool", "arguments"],
              "properties": {"tool": {"type": "string", "enum": doing}, "arguments": {"type": "object"}}}
    guide = "; ".join(f"{n}({', '.join(by_name[n]['parameters']['properties'])})" for n in doing)
    tools_help = (" Herramientas: " + guide +
                  ". append_file agrega código nuevo al final de un archivo; edit_file cambia texto que ya existe.")
    if completion_of is None:
        ask = ("Ejecuta ahora lo que describiste. Responde SOLO con la llamada a la herramienta en JSON: "
               '{"tool": <nombre>, "arguments": {...}}.' + tools_help)
        messages = [m for m in convo if m.get("role") != "system" or m is convo[0]]
        messages += [{"role": "assistant", "content": narration or "Voy a hacer el cambio."}, {"role": "user", "content": ask}]
    else:
        schema = {"type": "object", "required": ["complete"],
                  "properties": {"complete": {"type": "boolean"}, "missing": {"type": "string"},
                                 "tool": {"type": "string", "enum": doing}, "arguments": {"type": "object"}}}
        done = "; ".join(st.log[-8:]) or "(ninguna)"
        ask = (f"Revisión final. Petición original: «{completion_of[:400]}». Acciones realizadas: {done}. "
               "¿Quedó hecho TODO lo que se pidió? Si falta algo concreto (por ejemplo el test), responde "
               '{"complete": false, "missing": <qué falta>, "tool": <herramienta>, "arguments": {...}} con la llamada que lo hace; '
               'si ya está todo, {"complete": true}.' + tools_help)
        messages = [m for m in convo if m.get("role") != "system" or m is convo[0]]
        messages += [{"role": "assistant", "content": narration or "Terminé."}, {"role": "user", "content": ask}]
    try:
        data = json.loads(_chat_json(st.model, messages, schema, st.eff, session_id=st.session_id, role=st.role,
                                     **cloud_kw(st)))
    except (ValueError, ConnectionError):
        return []
    if completion_of is not None and data.get("complete", True):
        return []
    name, args = data.get("tool"), data.get("arguments")
    if name not in doing or not isinstance(args, dict):
        return []
    if name == "edit_file" and not str(args.get("old_text", "")).strip() and args.get("new_text"):
        name, args = "append_file", {"path": args.get("path", ""), "content": args["new_text"]}
    required = by_name[name]["parameters"].get("required", [])
    if any(not args.get(k) for k in required):
        return []
    return [{"name": name, "args": args}]
