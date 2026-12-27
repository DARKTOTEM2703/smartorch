"""Contexto del agente: preload, compactación, detección de intención."""
import logging
import os
import re
import unicodedata
from pathlib import Path
from typing import Optional

from smartorch.agent import tools as T
from smartorch.agent.state import RunState, MEMORY_FILES, MEMORY_CHARS
from smartorch.core import analysis, codegraph

logger = logging.getLogger(__name__)

PRELOAD_FILE_CHARS = 6000
PRELOAD_README_CHARS = 3000
MAX_PRELOAD_FILES = 3

_FILE_TOKEN = re.compile(r"[\w./\\-]+\.[A-Za-z0-9]{1,6}")
_ACTION = re.compile(
    r"\b(arregl|corrig|agreg|anad|crea|renombr|implement|refactor|cambi|elimin|borr|escrib|edit|actualiz|"
    r"instal|ejecut|migr|mueve|mover|reemplaz|fix|add|remove|rename|create|write|haz|modific|solucion|resuelv|"
    # verbos de ejecucion/verificacion: sin ellos el modelo no recibe run_command ni run_tests
    r"corre|corr|lanza|lanz|prueba|prueb|testea|teste|verific|checa|chec|revisa|revis|mira|mir|"
    r"diagnostic|compil|build|deploy|despliega|git|npm|pytest|terminal|consola|comando)\w*", re.IGNORECASE)
_FIX = re.compile(r"\b(bug|fall|error|arregl|corrig|fix|repar|solucion|resuelv)\w*")
_WRITE_TESTS = re.compile(r"\b(escrib|agreg|anad|crea|add|write|genera|haz)\w*\s+(\w+\s+){0,3}(test|prueba)")
_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)(test_[^/]*|[^/]*_test\.\w+|[^/]*\.(test|spec)\.\w+)$")
_SPLIT = re.compile(
    r"\s*(?:,\s*)?\b(?:y|e)\s+(?:tambien\s+|ademas\s+)?(?=(?:un|una|el|los|las|su|sus)\s+(?:\w+\s+){0,2}(?:test|tests|prueba|pruebas|docstring|documentacion)\b)"
    r"|\s*[.;]\s+(?:luego|despues|ademas|tambien)\b[,\s]*|\s*,?\s*(?:\b(?:y|e)\s+)?\b(?:luego|despues)\b[,\s]+", re.IGNORECASE)
_CHAT_ONLY = re.compile(
    r"^[\s!?.,¡¿]*"
    r"(hola|hi|hello|hey|buenas|buenos dias|buenos tardes|buenas noches|que tal|que onda|que pedo|"
    r"gracias|de nada|ok|okay|okey|bien|perfecto|genial|listo|entendido|claro|dale|sale|orale|"
    r"como estas|que hay|que mas|que paso|pues|si|no|vale|jaja|xd|:v|gg|np|"
    r"rollo|nada|todo bien|vamos|continua|sigue|adelante|excelente|chevere|chido)"
    r"[\s!?.,¡¿]*$",
    re.IGNORECASE)


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text or "") if unicodedata.category(c) != "Mn")


def _norm(path: str) -> str:
    return str(path).replace("\\", "/").lstrip("./").lower()


def _size(convo: list[dict]) -> int:
    return sum(len(m.get("content") or "") for m in convo)


def compact(convo: list[dict], budget: int) -> tuple[list[dict], bool]:
    """Mantiene el contexto dentro del presupuesto sin llamar al modelo."""
    if _size(convo) <= budget:
        return convo, False
    out = [dict(m) for m in convo]
    tool_idx = [i for i, m in enumerate(out) if m["role"] == "tool"]
    for i in tool_idx[:-3]:
        text = out[i]["content"]
        if len(text) > 260:
            out[i]["content"] = text[:240] + f"\n[… resultado antiguo recortado ({len(text)} caracteres)]"
    keep_tail = 8
    while _size(out) > budget and len(out) > keep_tail + 2:
        del out[2]
        if len(out) > 2 and out[2]["role"] == "tool":
            del out[2]
    if len(out) < len(convo):
        out.insert(2, {"role": "user", "content": "[Se omitieron pasos intermedios antiguos para ahorrar contexto. Tu lista de tareas y los archivos que ya leíste siguen siendo válidos.]"})
    return out, True


def _memory_text(root: Path) -> str:
    for name in MEMORY_FILES:
        f = root / name
        if f.is_file():
            try:
                return f"\nInstrucciones del proyecto ({name}):\n{f.read_text(encoding='utf-8', errors='replace')[:MEMORY_CHARS]}\n"
            except OSError:
                continue
    return ""


def _protects_tests(user_text: str) -> bool:
    t = _plain(user_text).lower()
    return bool(_FIX.search(t)) and not _WRITE_TESTS.search(t)


def split_request(user_text: str) -> list[str]:
    """Divide una petición de dos entregables en sub-tareas ordenadas. Máximo 3."""
    plain = _plain(user_text)
    cuts = [m for m in _SPLIT.finditer(plain)]
    if not cuts or len(user_text) > 600:
        return [user_text]
    pieces, last = [], 0
    for m in cuts[:2]:
        pieces.append(user_text[last:m.start()].strip(" ,.;"))
        last = m.end()
    pieces.append(user_text[last:].strip(" ,.;"))
    pieces = [p for p in pieces if len(p) > 3]
    if len(pieces) < 2:
        return [user_text]
    head = pieces[0]
    return [head] + [f"{p[0].upper()}{p[1:]} (continuación de: {head})" for p in pieces[1:]]


def is_action(user_text: str) -> bool:
    return bool(_ACTION.search(_plain(user_text)))


# Verbos de cambio que no están en _ACTION: solo cuentan si además se nombra un archivo.
# Así «pon el botón en app.py» recibe herramientas de edición sin convertir preguntas en acciones.
_ACTION_FALLBACK = re.compile(
    r"\b(pon|poner|quita|quit|sube|sub|baja|baj|mejora|mejor|optimiz|limpia|limpi|ordena|orden|"
    r"formatea|format|documenta|comenta|conecta|integra|separa|divide|genera|exporta|importa|"
    r"valida|protege|asegura|bautiza|traduce)\w*", re.IGNORECASE)


def wants_edits(user_text: str) -> bool:
    """is_action o una pista fuerte: archivo mencionado + verbo de cambio.

    Evita que una redacción fuera del regex deje al agente sin herramientas de edición;
    exigir un archivo mencionado mantiene fuera las preguntas generales.
    """
    if is_action(user_text):
        return True
    return bool(_FILE_TOKEN.search(user_text or "") and _ACTION_FALLBACK.search(_plain(user_text or "")))


def is_conversational(user_text: str) -> bool:
    t = _plain((user_text or "").strip())
    return len(t) < 40 and bool(_CHAT_ONLY.match(t))


def _project_files(st: RunState) -> dict:
    if "files" not in st.listing:
        st.listing["files"] = {}
        try:
            for p in analysis._walk(st.root):
                st.listing["files"][p.relative_to(st.root).as_posix()] = p.name.lower()
        except Exception as exc:
            logger.warning("[AGENT_CONTEXT] _project_files: %s: %s", type(exc).__name__, exc)
    return st.listing["files"]


def _mentioned_files(user_text: str, st: RunState) -> list[str]:
    files = _project_files(st)
    wanted: list[str] = []
    for token in _FILE_TOKEN.findall(user_text or ""):
        t = _norm(token)
        exact = [f for f in files if f.lower() == t]
        by_name = [f for f, n in files.items() if n == t.split("/")[-1]]
        match = exact or (by_name if len(by_name) == 1 else [])
        wanted += [m for m in match if m not in wanted]
    return wanted


def _read_for_preload(st: RunState, rel: str, limit: int) -> Optional[str]:
    try:
        path = st.sandbox.resolve(rel)
        st.sandbox.check_not_sensitive(path)
        text = path.read_text(encoding="utf-8", errors="replace")
    except (T.SandboxError, OSError):
        return None
    return text[:limit] + ("\n[… recortado]" if len(text) > limit else "")


def _test_counterparts(files: list[str], st: RunState) -> list[str]:
    by_lower = {rel.lower(): rel for rel in _project_files(st)}
    found: list[str] = []
    for rel in files:
        if _TEST_PATH.search(_norm(rel)):
            continue
        stem, _, ext = rel.rpartition("/")[2].rpartition(".")
        folder = rel.rpartition("/")[0]
        for cand in (f"tests/test_{stem}.{ext}", f"test/test_{stem}.{ext}", f"{folder}/tests/test_{stem}.{ext}",
                     f"{folder}/test_{stem}.{ext}", f"{folder}/{stem}_test.{ext}", f"{folder}/{stem}.test.{ext}",
                     f"{folder}/{stem}.spec.{ext}", f"tests/{stem}.test.{ext}", f"tests/{stem}.spec.{ext}"):
            hit = by_lower.get(cand.lstrip("/").lower())
            if hit and hit not in found:
                found.append(hit)
                break
    return found


def _preload(user_text: str, st: RunState) -> str:
    """Contexto que se entrega junto con la petición: los archivos nombrados y, en preguntas generales, el README."""
    blocks: list[str] = []
    # Con un modelo cloud de contexto grande se precargan más archivos y más completos.
    try:
        from smartorch.core import providers
        big = (providers.active_context_window() or 0) >= 200_000
    except Exception as exc:
        logger.warning("[AGENT_CONTEXT] _preload: %s: %s", type(exc).__name__, exc)
        big = False
    max_files = 6 if big else MAX_PRELOAD_FILES
    file_chars = 12000 if big else PRELOAD_FILE_CHARS
    readme_chars = 6000 if big else PRELOAD_README_CHARS
    mentioned = _mentioned_files(user_text, st)[:max_files]
    for rel in mentioned:
        text = _read_for_preload(st, rel, file_chars)
        if text is not None:
            blocks.append(f"[Archivo {rel}]\n```\n{text}\n```")
            st.read_paths.add(_norm(rel))
    tests = _test_counterparts(mentioned, st)[:2]
    for rel in tests:
        if rel not in mentioned:
            text = _read_for_preload(st, rel, file_chars // 2)
            if text is not None:
                blocks.append(f"[Tests de {rel}]\n```\n{text}\n```")
                st.read_paths.add(_norm(rel))
    if not mentioned and not is_action(user_text):
        # El README es prosa para quien pregunta por el proyecto; en una tarea de codigo
        # ese espacio de contexto rinde mas con estructura/simbolos, no con marketing.
        readme = next((f for f in _project_files(st) if f.lower() in ("readme.md", "readme.rst", "readme.txt")), None)
        text = _read_for_preload(st, readme, readme_chars) if readme else None
        if text is not None:
            blocks.append(f"[Archivo {readme}]\n```\n{text}\n```")
            st.read_paths.add(_norm(readme))
    try:
        overview = analysis.overview(analysis.get_profile(str(st.root)), 1400)
        blocks.append("[Mapa del proyecto: módulos con sus clases y funciones]\n" + overview)
    except Exception as exc:
        logger.warning("[AGENT_CONTEXT] _preload: %s: %s", type(exc).__name__, exc)
    if not blocks:
        return ""
    return "Contexto ya cargado (los archivos de abajo ya están cargados; no hace falta volver a abrirlos):\n\n" + "\n\n".join(blocks)


def _failure_context(st: RunState, specs: list[dict], tag=None):
    """Ejecuta tests antes de empezar para dar al modelo el fallo real."""
    if not (st.protect_tests and not st.plan and st.approval != "readonly" and st.eff.run_tests):
        return ""
    if "run_tests" not in {s["function"]["name"] for s in specs} or T.detect_test_command(st.root) is None:
        return ""
    yield {"type": "text", "content": "Ejecuto los tests para ver el fallo real antes de empezar…"}
    from smartorch.agent.execute import _execute  # lazy: avoids circular import
    result = yield from _execute(st, specs, "run_tests", {}, tag, 0)
    st.log.append(_describe_tool("run_tests", {}) + ("" if result["ok"] else " — falló"))
    if result["ok"]:
        return ""
    block = "[Los tests FALLAN. Salida real:]\n"
    from smartorch.agent import failure as F
    block += F.trim_trace(result["output"])
    try:
        root = str(st.root)
        codegraph.build(root)
        for name in F.implicated_symbols(result["output"], st.root, codegraph.names(root)):
            block += f"\n\n[Código implicado: {name}]\n" + codegraph.slice_for(root, name, 2200)
    except Exception as exc:
        logger.warning("[AGENT_CONTEXT] _failure_context: %s: %s", type(exc).__name__, exc)
    return block + "\n\nEl fallo está en el código fuente de arriba, no en los tests: corrígelo con edit_function."


def _describe_tool(name: str, args: dict) -> str:
    from smartorch.agent.parsing import _describe
    return _describe(name, args)


def _targeted_test_files(edited: set, root: Path) -> list[str]:
    stems = set()
    for rel in edited:
        p = Path(rel)
        if "test" not in p.stem.lower():
            stems.add(p.stem.lower())
    if not stems:
        return []
    candidates = []
    for pat in ("tests", "test"):
        test_dir = root / pat
        if test_dir.is_dir():
            for tf in test_dir.rglob("*.py"):
                name = tf.stem.lower()
                if any(s in name for s in stems):
                    candidates.append(str(tf.relative_to(root)))
    return candidates
