"""Comunicación con el modelo Ollama."""
import json
import urllib.error
import urllib.request
from typing import Optional

from smartorch.config import OLLAMA_URL
from smartorch.core import effort as effort_mod
from smartorch.agent.state import RunState


def _chat(model: str, messages: list[dict], specs: list[dict], eff: "effort_mod.Effort") -> dict:
    payload = json.dumps({
        "model": model, "messages": messages, "tools": specs, "stream": False,
        "options": {"temperature": 0.2, "num_ctx": eff.num_ctx, "num_predict": eff.num_predict},
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode())["message"]
    except urllib.error.URLError as e:
        raise ConnectionError(f"Ollama no disponible en {OLLAMA_URL}. ¿Está corriendo?") from e


def _chat_json(model: str, messages: list[dict], schema: dict, eff: "effort_mod.Effort") -> str:
    """Respuesta restringida por un esquema JSON (Ollama la fuerza al decodificar)."""
    payload = json.dumps({
        "model": model, "messages": messages, "stream": False, "format": schema,
        "options": {"temperature": 0.1, "num_ctx": eff.num_ctx, "num_predict": eff.num_predict},
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode())["message"].get("content", "")
    except urllib.error.URLError as e:
        raise ConnectionError(f"Ollama no disponible en {OLLAMA_URL}. ¿Está corriendo?") from e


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
        data = json.loads(_chat_json(st.model, messages, schema, st.eff))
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
