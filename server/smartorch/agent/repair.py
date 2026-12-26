"""Repara errores de FORMA en las llamadas del modelo: rutas inexactas, módulos sin .py, comillas de más.

Un modelo chico suele acertar el cambio y fallar la ruta. Solo se corrige si hay UN candidato posible;
con dos o más se deja el error para que el modelo decida. La aprobación del usuario se pide después,
así que siempre ve la ruta real.
"""
import ast
import re
from pathlib import PurePosixPath
from typing import Optional

from smartorch.agent import tools as T
from smartorch.agent.agent_context import _TEST_PATH, _mentioned_files, _norm, _project_files
from smartorch.agent.state import RunState

_PATH_TOOLS = ("read_file", "edit_file", "multi_replace", "edit_function", "append_file", "add_to_class")
MIN_UNIQUE_TEXT = 8     # un fragmento más corto que esto no identifica un archivo
MAX_SCAN_FILES = 2000


def _is_test(rel: str) -> bool:
    return bool(_TEST_PATH.search(_norm(rel)))


def _only(items: list[str]) -> Optional[str]:
    return items[0] if len(items) == 1 else None


def _sources(st: RunState, suffix: str = ""):
    for rel in list(_project_files(st))[:MAX_SCAN_FILES]:
        if _is_test(rel) or not rel.endswith(suffix):
            continue
        try:
            path = st.sandbox.resolve(rel)
            st.sandbox.check_not_sensitive(path)
            if path.stat().st_size <= T.MAX_READ_BYTES:
                yield rel, path.read_text(encoding="utf-8", errors="replace")
        except (T.SandboxError, OSError):
            continue


def _defined_in(st: RunState, func: str) -> Optional[str]:
    """El único .py del proyecto (sin contar tests) que define esa función."""
    if not re.fullmatch(r"\w+", func):
        return None
    rx = re.compile(rf"^\s*(?:async\s+)?def\s+{func}\b", re.MULTILINE)
    return _only([rel for rel, text in _sources(st, ".py") if rx.search(text)])


def _find_file(st: RunState, name: str, args: dict) -> Optional[str]:
    """Archivo al que se refería la llamada, si solo puede ser uno."""
    if name == "edit_function":
        return _defined_in(st, str(args.get("name") or "").split(".")[-1])
    if name == "edit_file":
        old = str(args.get("old_text") or "").strip()
        if len(old) >= MIN_UNIQUE_TEXT:
            return _only([rel for rel, text in _sources(st) if old in text])
        return None
    if name == "append_file":  # crear un archivo nuevo es legítimo: no se redirige
        return None
    base = PurePosixPath(_norm(args["path"])).name
    return _only([rel for rel, low in _project_files(st).items() if low == base])


def _module_path(st: RunState, module: str) -> Optional[str]:
    """«calc» o «pkg.mod» → ruta del .py, si existe y es única."""
    files = _project_files(st)
    raw = str(module or "").strip().replace("\\", "/")
    if raw in files or not raw:
        return None
    stem = raw[:-3] if raw.endswith(".py") else raw
    as_path = stem.replace(".", "/").strip("/") + ".py"
    if as_path in files:
        return as_path
    base = as_path.rsplit("/", 1)[-1]
    return _only([rel for rel in files if rel.rsplit("/", 1)[-1] == base and not _is_test(rel)])


def _unquote(text):
    """'"power(2, 3) == 8"' → 'power(2, 3) == 8'. Entre comillas sería un texto: un test que siempre pasa."""
    if isinstance(text, str) and len(text) > 2 and text.strip()[:1] in "\"'":
        try:
            inner = ast.literal_eval(text.strip())
        except (ValueError, SyntaxError):
            return text
        if isinstance(inner, str) and inner.strip():
            return inner
    return text


def new_function_call(st: RunState, name: str, args: dict) -> Optional[dict]:
    """«Editar» una función que aún no existe pero que el usuario pidió crear: es un append_file.

    Exige que el usuario la haya nombrado; si no, el nombre puede ser un invento o una errata.
    """
    func, code = str(args.get("name") or ""), str(args.get("new_code") or "")
    if name != "edit_function" or not re.fullmatch(r"[A-Za-z_]\w*", func) or not re.search(rf"\b{func}\b", st.request):
        return None
    try:
        body = ast.parse(code.strip()).body
    except SyntaxError:
        return None
    if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func for n in body):
        return None
    rx = re.compile(rf"^\s*(?:async\s+)?def\s+{func}\b", re.MULTILINE)
    if any(rx.search(text) for _, text in _sources(st, ".py")):
        return None  # ya existe: que la edite donde está
    files = _project_files(st)
    given = str(args.get("path") or "")
    if given in files and given.endswith(".py") and not _is_test(given):
        target = given
    else:
        target = _only([f for f in _mentioned_files(st.request, st) if f.endswith(".py") and not _is_test(f)])
    return {"path": target, "content": code.strip() + "\n"} if target else None


def repair_args(st: RunState, name: str, args: dict) -> str:
    """Corrige `args` en el sitio. Devuelve una nota para el modelo ('' si no tocó nada)."""
    if name == "add_test":
        if isinstance(args.get("assertions"), list):
            args["assertions"] = [_unquote(a) for a in args["assertions"]]
        given = str(args.get("module") or "").replace("\\", "/")
        found = _module_path(st, given)
        if found and _is_test(found):
            found = None
        if not found and (given not in _project_files(st) or _is_test(given)):
            # Dio el archivo de tests, o uno que no existe: el módulo es el que define la función.
            found = _defined_in(st, str(args.get("function") or ""))
        if found:
            old, args["module"] = args["module"], found
            return f"(Módulo corregido: {old} → {found})"
        return ""
    if name not in _PATH_TOOLS or not args.get("path"):
        return ""
    given = str(args["path"])
    try:
        exists = st.sandbox.resolve(given).is_file()
    except (T.SandboxError, OSError, ValueError):
        exists = False
    wrong_test = name != "read_file" and st.protect_tests and _is_test(given)
    if exists and not wrong_test:
        return ""
    found = _find_file(st, name, args)
    if not found or _norm(found) == _norm(given):
        return ""
    args["path"] = found
    if name == "edit_file":  # el texto a cambiar ya se comprobó en ese archivo: no hace falta releerlo
        st.read_paths.add(_norm(found))
    return f"(Ruta corregida: {given} → {found})"
