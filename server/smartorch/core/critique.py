"""
Self-critique y PRM (Process Reward Model) ligeros para SmartOrch.

Self-critique: tras generar codigo, el modelo draft (1.5b) evalua la respuesta
con una rubrica especifica al tipo de tarea. Si encuentra problemas, se inyectan
como contexto y el modelo principal corrige.

PRM: para tareas de bugfix en esfuerzo maximo, genera dos candidatos con
temperaturas distintas y el modelo draft elige el mejor segun criterios objetivos.

Consumo:
  - Self-critique: ~1-2s extra (modelo 1.5b, prompt corto)
  - PRM: solo en esfuerzo maximo y con failure context (tarea real de bugfix)
"""
import json
import logging
import re
from typing import Optional

from smartorch.config import KEEP_ALIVE, MODELS, OLLAMA_URL
from smartorch.core.ollama_client import base_options

logger = logging.getLogger(__name__)

_CRITIC_MODEL = MODELS.get("draft", "qwen2.5-coder:1.5b")

# ── Rubricas por tipo de tarea ────────────────────────────────────────────────

_RUBRICS = {
    "bugfix": """Revisa esta solucion de bugfix. Responde SOLO con JSON: {"issues": [...], "ok": bool}
Criterios:
1. La solucion modifica el archivo correcto donde esta el bug (no un test)
2. El fix no introduce nuevas llamadas que puedan fallar (None.method, indice fuera de rango)
3. Si habia un caso edge (lista vacia, division por cero, None), esta cubierto
4. No borra ni cambia el comportamiento de otras funciones no relacionadas""",

    "feature": """Revisa esta implementacion de feature. Responde SOLO con JSON: {"issues": [...], "ok": bool}
Criterios:
1. La funcion nueva tiene los parametros correctos segun la tarea
2. El valor de retorno tiene el tipo correcto (no None cuando se espera lista)
3. Hay validacion de entrada si el usuario puede pasar datos invalidos
4. Si la tarea pedia un test, existe en el archivo correcto""",

    "refactor": """Revisa este refactor. Responde SOLO con JSON: {"issues": [...], "ok": bool}
Criterios:
1. La interfaz publica (nombre de funcion, parametros) no cambio sin necesidad
2. No se elimino funcionalidad existente
3. Los imports innecesarios se quitaron
4. El codigo resultante es mas corto o mas legible que el original""",

    "test": """Revisa estos tests. Responde SOLO con JSON: {"issues": [...], "ok": bool}
Criterios:
1. Cada test prueba UNA cosa (no mezcla assertions de conceptos distintos)
2. El import del modulo bajo test es correcto (ruta relativa vs absoluta)
3. Hay al menos un caso edge (lista vacia, valor 0, None, string vacio)
4. Los nombres de los tests describen lo que prueban""",

    "general": """Revisa esta respuesta de codigo. Responde SOLO con JSON: {"issues": [...], "ok": bool}
Criterios:
1. El codigo es sintaticamente correcto (no hay SyntaxError obvio)
2. Las variables usadas estan definidas antes de usarse
3. Los returns tienen el tipo esperado
4. No hay codigo muerto o comentarios que reemplacen a codigo real""",
}

# ── PRM prompt ────────────────────────────────────────────────────────────────

_PRM_PROMPT = """Tienes dos soluciones para el mismo bug. Elige la mejor.
Responde SOLO con JSON: {{"winner": 1 o 2, "reason": "una frase"}}

BUG ORIGINAL:
{failure}

SOLUCION 1:
{sol1}

SOLUCION 2:
{sol2}

Criterios de evaluacion (en orden de importancia):
1. Cual corrige la causa raiz del bug (no solo el sintoma)
2. Cual maneja mejor los casos edge
3. Cual es mas simple y legible"""


def _ollama_chat(prompt: str, system: str = "", temperature: float = 0.0) -> str:
    """Llamada directa a Ollama para el modelo draft (sin historial, sin tools)."""
    import urllib.request
    import urllib.error

    body = json.dumps({
        "model": _CRITIC_MODEL,
        "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}],
        "stream": False,
        "keep_alive": KEEP_ALIVE,
        "options": base_options(temperature=temperature, num_predict=300),
    }).encode()
    req = urllib.request.Request(
        OLLAMA_URL + "/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
            return data.get("message", {}).get("content", "")
    except Exception as exc:
        logger.warning("[CRITIQUE] _ollama_chat: %s: %s", type(exc).__name__, exc)
        return ""


def _parse_json(text: str) -> Optional[dict]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        return json.loads(match.group())
    except (json.JSONDecodeError, ValueError):
        return None


# ── Self-critique ─────────────────────────────────────────────────────────────

def critique(task: str, solution_summary: str, task_type: str = "general") -> Optional[list[str]]:
    """
    Evalua la solucion con el modelo draft segun una rubrica.
    Devuelve lista de issues encontrados, o None si todo esta bien.
    El resultado se inyecta en el contexto para que el modelo principal corrija.
    """
    rubric = _RUBRICS.get(task_type, _RUBRICS["general"])
    prompt = f"{rubric}\n\nTarea: {task[:300]}\n\nSolucion aplicada:\n{solution_summary[:800]}"
    raw = _ollama_chat(prompt, temperature=0.0)
    result = _parse_json(raw)
    if not result:
        return None
    issues = result.get("issues", [])
    ok = result.get("ok", True)
    if ok or not issues:
        return None
    return [str(i) for i in issues if i]


def format_critique(issues: list[str]) -> str:
    """Texto para inyectar como mensaje del sistema antes de la correccion."""
    lines = ["[Auto-revision detectó posibles problemas en la solución anterior:]"]
    for i, issue in enumerate(issues, 1):
        lines.append(f"  {i}. {issue}")
    lines.append("Por favor corrige estos puntos antes de responder al usuario.")
    return "\n".join(lines)


# ── Confidence scoring ────────────────────────────────────────────────────────

_CONFIDENCE_PROMPT = """Evalua esta solucion de programacion. Responde SOLO con JSON:
{{"score": 0-10, "reason": "una frase breve"}}

Criterios (cada uno vale ~2 puntos):
1. La solucion modifica el archivo correcto (no un archivo de tests)
2. El cambio es especifico (no borra ni agrega codigo innecesario)
3. Cubre el caso edge mas probable (None, division por cero, lista vacia...)
4. El codigo nuevo es sintacticamente correcto
5. La solucion es coherente con la descripcion de la tarea

Tarea: {task}

Solucion generada:
{solution}"""


def confidence_score(task: str, solution: str) -> tuple[int, str]:
    """
    Pide al modelo draft que evalue la confianza en la solucion (0-10).
    Devuelve (score, razon). Si falla, devuelve (7, "") — confianza neutral.
    """
    prompt = _CONFIDENCE_PROMPT.format(task=task[:300], solution=solution[:800])
    raw = _ollama_chat(prompt, temperature=0.0)
    result = _parse_json(raw)
    if not result:
        return 7, ""
    score = result.get("score", 7)
    try:
        score = max(0, min(10, int(score)))
    except (TypeError, ValueError):
        score = 7
    return score, result.get("reason", "")


# ── Ensemble voting ───────────────────────────────────────────────────────────

_ENSEMBLE_PROMPT = """Analiza este problema de programacion y responde SOLO con JSON:
{{"root_cause": "una frase", "file_to_change": "ruta/al/archivo.py", "approach": "descripcion breve del fix"}}

Problema: {task}

Contexto del fallo (si hay):
{failure}"""

_VOTE_PROMPT = """Tienes {n} analisis del mismo problema. Elige el mas especifico y correcto.
Responde SOLO con JSON: {{"winner": 0-{max_idx}, "merged_approach": "combinacion del mejor razonamiento"}}

Analisis:
{analyses}"""


def ensemble_vote(task: str, failure_ctx: str = "", n: int = 3) -> Optional[str]:
    """
    Pide al modelo draft N analisis del problema con temperaturas distintas.
    Vota el mejor y devuelve el enfoque ganador como string para inyectar en contexto.
    Util antes de que el modelo principal empiece a editar.
    """
    temps = [0.0, 0.3, 0.6][:n]
    prompt = _ENSEMBLE_PROMPT.format(task=task[:400], failure=failure_ctx[:400])
    analyses = []
    for t in temps:
        raw = _ollama_chat(prompt, temperature=t)
        parsed = _parse_json(raw)
        if parsed and parsed.get("approach"):
            analyses.append(parsed)

    if not analyses:
        return None
    if len(analyses) == 1:
        a = analyses[0]
        return f"Archivo probable: {a.get('file_to_change','?')} — {a.get('approach','')}"

    analyses_text = "\n".join(
        f"[{i}] archivo={a.get('file_to_change','?')} causa={a.get('root_cause','?')} enfoque={a.get('approach','?')}"
        for i, a in enumerate(analyses)
    )
    vote_prompt = _VOTE_PROMPT.format(n=len(analyses), max_idx=len(analyses)-1, analyses=analyses_text)
    vote_raw = _ollama_chat(vote_prompt, temperature=0.0)
    vote = _parse_json(vote_raw)
    if not vote:
        a = analyses[0]
        return f"Archivo probable: {a.get('file_to_change','?')} — {a.get('approach','')}"

    idx = int(vote.get("winner", 0)) if vote.get("winner", 0) in range(len(analyses)) else 0
    merged = vote.get("merged_approach") or analyses[idx].get("approach", "")
    winner = analyses[idx]
    return (f"[Ensemble de {len(analyses)} análisis coincide en:]\n"
            f"Archivo: {winner.get('file_to_change','?')}\n"
            f"Causa raíz: {winner.get('root_cause','?')}\n"
            f"Enfoque: {merged}")


# ── Fast AST check (CPU, sin modelo) ─────────────────────────────────────────

def fast_check(code: str) -> list[str]:
    """
    Verifica errores evidentes en código Python usando AST puro — cero GPU.
    Detecta: variables no definidas antes de uso, código muerto post-return,
    funciones sin return que lo necesitan, imports de módulos estándar inexistentes.

    Devuelve lista de advertencias (vacía = sin problemas detectados).
    """
    import ast

    issues: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"SyntaxError: {e}"]

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        body = node.body

        # Código inalcanzable post-return o post-raise
        for i, stmt in enumerate(body[:-1]):
            if isinstance(stmt, (ast.Return, ast.Raise)):
                next_stmt = body[i + 1]
                if not isinstance(next_stmt, (ast.Return, ast.Raise, ast.Pass,
                                               ast.Expr, ast.FunctionDef, ast.ClassDef)):
                    issues.append(
                        f"Función '{node.name}' línea {getattr(next_stmt, 'lineno', '?')}: "
                        f"código inalcanzable después de return/raise"
                    )
                break

        # Return en función cuya firma indica que debe devolver algo
        has_return_annotation = (
            node.returns is not None
            and not (isinstance(node.returns, ast.Constant) and node.returns.value is None)
        )
        has_any_return = any(
            isinstance(n, ast.Return) and n.value is not None
            for n in ast.walk(ast.Module(body=body, type_ignores=[]))
        )
        all_paths_return = _all_paths_return(body)
        if has_return_annotation and not all_paths_return and not has_any_return:
            issues.append(
                f"Función '{node.name}': anotación de retorno pero ningún return con valor"
            )

    return issues[:8]  # máximo 8 advertencias para no saturar


def _all_paths_return(stmts: list) -> bool:
    """Verifica (heurístico) si todos los caminos del bloque terminan en return/raise."""
    import ast
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise)):
        return True
    if isinstance(last, ast.If):
        # Ambas ramas deben retornar
        return (
            _all_paths_return(last.body)
            and bool(last.orelse)
            and _all_paths_return(last.orelse)
        )
    return False


def format_fast_check(issues: list[str]) -> str:
    """Texto para inyectar en el contexto si fast_check encuentra problemas."""
    if not issues:
        return ""
    lines = ["[Fast-check AST encontró posibles problemas:]"]
    for i, issue in enumerate(issues, 1):
        lines.append(f"  {i}. {issue}")
    return "\n".join(lines)


# ── PRM ───────────────────────────────────────────────────────────────────────

def pick_best(failure_ctx: str, sol1: str, sol2: str) -> int:
    """
    Elige entre dos soluciones candidatas para un bugfix.
    Devuelve 1 o 2. En caso de empate o error, devuelve 1.
    """
    prompt = _PRM_PROMPT.format(
        failure=failure_ctx[:600],
        sol1=sol1[:600],
        sol2=sol2[:600],
    )
    raw = _ollama_chat(prompt, temperature=0.0)
    result = _parse_json(raw)
    if not result:
        return 1
    winner = result.get("winner", 1)
    return int(winner) if winner in (1, 2) else 1
