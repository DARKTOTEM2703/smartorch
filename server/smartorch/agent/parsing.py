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


def _clean_args(name: str, args: dict, specs: list[dict]) -> dict:
    allowed = next((set(s["function"]["parameters"]["properties"]) for s in specs if s["function"]["name"] == name), set())
    return {k: v for k, v in args.items() if k in allowed}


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
