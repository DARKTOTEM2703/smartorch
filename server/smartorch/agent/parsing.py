"""Extracción y parseo de llamadas a herramientas del mensaje del modelo."""
import ast
import json
import re
from typing import Optional

from smartorch.agent import tools as T
from smartorch.agent.state import MAX_CALLS_PER_STEP

_CALL_START = re.compile(r"^[ \t>*`-]*([a-z_]+)\(", re.MULTILINE)


def _extract_calls(message: dict) -> list[dict]:
    """Llamadas a herramientas del mensaje; acepta también el formato <tool_call> en texto."""
    calls: list[dict] = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function", {})
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if fn.get("name"):
            calls.append({"name": fn["name"], "args": args if isinstance(args, dict) else {}})
    if not calls:
        for m in re.finditer(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", message.get("content") or "", re.DOTALL):
            try:
                data = json.loads(m.group(1))
                calls.append({"name": data.get("name"), "args": data.get("arguments") or {}})
            except ValueError:
                continue
    if not calls:
        calls = _calls_from_json_text(message.get("content") or "")
    if not calls:
        calls = _calls_from_patch_text(message.get("content") or "")
    if not calls:
        calls = _calls_from_search_replace(message.get("content") or "")
    if not calls:
        calls = _calls_from_python_syntax(message.get("content") or "")
    return calls


_CALL_TEXT = re.compile(r"<tool_call>.*?</tool_call>|```(?:json|tool_call)?\s*\{.*?\}\s*```", re.DOTALL)


_TOOL_ECHO = re.compile(r"<tool_response>.*?(?:</tool_response>|\Z)", re.DOTALL)


def _without_echo(content: str) -> str:
    """Un modelo chico a veces copia el resultado de la herramienta en vez de contestar: eso no es una respuesta."""
    return _TOOL_ECHO.sub("", content or "").strip()


def _prose(content: str) -> str:
    """Texto del mensaje sin las llamadas escritas como JSON (no son para el usuario ni para el historial)."""
    text = _CALL_TEXT.sub("", content or "").strip()
    try:
        return "" if isinstance(json.loads(text), dict) else text
    except ValueError:
        return text


def _calls_from_json_text(content: str) -> list[dict]:
    """{"name": ..., "arguments": {...}} escrito como texto. Solo herramientas conocidas."""
    calls: list[dict] = []
    decoder = json.JSONDecoder()
    i = 0
    while i < len(content) and len(calls) < MAX_CALLS_PER_STEP:
        start = content.find("{", i)
        if start < 0:
            break
        try:
            data, end = decoder.raw_decode(content, start)
        except ValueError:
            i = start + 1
            continue
        i = end
        if not isinstance(data, dict):
            continue
        name = data.get("name") or data.get("tool")
        args = data.get("arguments", data.get("parameters"))
        if isinstance(name, str) and (name in T.TOOLS or name in T.EXTRA_SPECS) and isinstance(args, dict):
            calls.append({"name": name, "args": args})
    return calls


_PATCH_BLOCK = re.compile(r"\*\*\* Begin Patch.*?\*\*\* End Patch", re.DOTALL)
_SR_BLOCK = re.compile(
    r"<<<<<<< SEARCH\r?\n(.*?)\r?\n=======\r?\n(.*?)\r?\n>>>>>>> REPLACE", re.DOTALL)
_SR_PATH = re.compile(r"^[ \t]*(?:```[\w.+-]+\s*)?([\w./\\-]+\.[A-Za-z0-9]{1,8})\s*$", re.MULTILINE)


def _calls_from_patch_text(content: str) -> list[dict]:
    """El modelo escribió un patch completo en el texto en vez de llamar a apply_patch."""
    m = _PATCH_BLOCK.search(content or "")
    if not m:
        return []
    return [{"name": "apply_patch", "args": {"patch": m.group(0)}}]


def _calls_from_search_replace(content: str) -> list[dict]:
    """Bloques SEARCH/REPLACE de Aider escritos como texto: se traducen a edit_file."""
    calls: list[dict] = []
    text = content or ""
    for m in _SR_BLOCK.finditer(text):
        path = None
        for line in reversed(text[:m.start()].splitlines()[-8:]):
            s = line.strip().strip("`").strip()
            if not s or s.startswith("```") or s.startswith("<<<<<<<") or s == "=======":
                continue
            pm = _SR_PATH.match(" " + s)
            if pm:
                path = pm.group(1)
                break
        if not path:
            continue
        calls.append({"name": "edit_file", "args": {"path": path,
                                                    "old_text": m.group(1),
                                                    "new_text": m.group(2)}})
        if len(calls) >= MAX_CALLS_PER_STEP:
            break
    return calls


def _balanced_call(text: str, start: int) -> Optional[str]:
    """Texto de la llamada `nombre(...)` que empieza en `start`, respetando comillas y paréntesis anidados."""
    depth, quote, i = 0, "", start
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif text.startswith(quote, i):
                i += len(quote) - 1
                quote = ""
        elif c in "\"'":
            quote = c * 3 if text.startswith(c * 3, i) else c
            i += len(quote) - 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    return None


def _calls_from_python_syntax(content: str) -> list[dict]:
    """Un modelo chico a veces escribe la llamada como texto: append_file(path="a.py", content="...")."""
    calls: list[dict] = []
    for m in _CALL_START.finditer(content):
        name = m.group(1)
        if name not in T.TOOLS and name not in T.EXTRA_SPECS:
            continue
        snippet = _balanced_call(content, m.start(1))
        if not snippet:
            continue
        try:
            node = ast.parse(snippet, mode="eval").body
            if not isinstance(node, ast.Call) or node.args:
                continue
            args = {k.arg: ast.literal_eval(k.value) for k in node.keywords if k.arg}
        except (SyntaxError, ValueError):
            continue
        calls.append({"name": name, "args": args})
    return calls[:MAX_CALLS_PER_STEP]


def _spec_of(name: str, specs: list[dict]) -> dict:
    return next((s["function"]["parameters"] for s in specs if s["function"]["name"] == name), {"properties": {}})


_BOOLS = {"true": True, "false": False, "1": True, "0": False, "si": True, "sí": True, "no": False}


def _coerce(value, schema: dict):
    """Convierte lo que no deja dudas («"10"» a 10, «"false"» a False, una lista escrita como texto JSON)."""
    kind = schema.get("type")
    if kind == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if kind == "integer":
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
            return int(value)
    if kind == "boolean":
        if isinstance(value, str):
            return _BOOLS.get(value.strip().lower(), value)
        if value in (0, 1):
            return bool(value)
    if kind in ("array", "object") and isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        return _coerce(parsed, schema) if isinstance(parsed, (list, dict)) else value
    if kind == "array" and isinstance(value, dict):
        value = [value]
    if kind == "array" and isinstance(value, list) and "items" in schema:
        return [_coerce(v, schema["items"]) for v in value]
    if kind == "object" and isinstance(value, dict):
        props = schema.get("properties", {})
        return {k: _coerce(v, props[k]) if k in props else v for k, v in value.items()}
    return value


def _clean_args(name: str, args: dict, specs: list[dict]) -> dict:
    """Solo parámetros que existen y con valor; los tipos se convierten cuando es inequívoco."""
    props = _spec_of(name, specs).get("properties", {})
    return {k: _coerce(v, props[k]) for k, v in args.items()
            if k in props and (v is not None or not isinstance(props[k].get("type"), str))}  # MCP admite tipos con null


_KINDS = {"string": (str, "texto"), "integer": (int, "un número entero"), "boolean": (bool, "true o false"),
          "array": (list, "una lista"), "object": (dict, "un objeto")}


def _type_error(value, schema: dict, where: str) -> str:
    expected, label = _KINDS.get(schema.get("type"), (object, ""))
    if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
        return f"«{where}» debe ser {label}"
    if expected is list:
        checks = ((v, schema.get("items", {}), f"{where}[{i}]") for i, v in enumerate(value))
    elif expected is dict:
        checks = ((value[k], sub, f"{where}.{k}") for k, sub in schema.get("properties", {}).items() if k in value)
    else:
        return ""
    return next((e for e in (_type_error(*c) for c in checks) if e), "")


def args_error(name: str, args: dict, specs: list[dict]) -> str:
    """Qué está mal en los argumentos, para decírselo al modelo; '' si se puede ejecutar."""
    params = _spec_of(name, specs)
    missing = [k for k in params.get("required", []) if k not in args]
    if missing:
        return "falta " + ", ".join(missing)
    return next((e for e in (_type_error(args[k], sub, k) for k, sub in params["properties"].items() if k in args) if e), "")


def _describe(name: str, args: dict) -> str:
    icons = {
        "list_files": "📂", "glob": "📂", "read_file": "📖", "search_text": "🔎",
        "symbol_context": "🧩", "write_file": "📝", "edit_file": "✏️", "multi_replace": "✂️",
        "append_file": "➕", "add_to_class": "🧱", "add_test": "🧪", "edit_function": "🔧",
        "replace_in_files": "🔁", "run_command": "⚙️", "run_tests": "🧪", "todo_write": "🗒️",
        "ask_user": "❓", "explore": "🧭", "web_search": "🌐", "web_fetch": "🌐",
    }
    main = (args.get("path") or args.get("old") or args.get("pattern") or args.get("command")
            or args.get("query") or args.get("url") or args.get("question") or "")
    return f"{icons.get(name, '🔧')} {name}({str(main)[:80]})"
