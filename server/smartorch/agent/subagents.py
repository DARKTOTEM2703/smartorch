"""Subagentes especializados de SmartOrch.

Cada subagente corre con su propio contexto, solo lectura y su propio tope de pasos.
Los roles por defecto son `explorer`, `reviewer`, `tester` y `security`; se pueden añadir más
en `.smartorch/agents/*.md` o `.agents/agents/*.md` con un frontmatter simple:

    ---
    name: security
    description: Revisa riesgos de seguridad
    tools: read_file, search_text, symbol_context
    model: qwen2.5-coder:14b
    max_steps: 8
    ---
    Eres un revisor de seguridad... (prompt del sistema)

El agente principal los invoca con la herramienta `spawn_agents`, que puede lanzar
varios en paralelo. Un solo escritor por workspace sigue garantizado por el lock del
bucle principal: los subagentes nunca editan archivos.
"""
from __future__ import annotations

import contextvars
import logging
import queue
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

from smartorch.agent import tools as T
from smartorch.agent.state import RunState
from smartorch.core import analysis, effort as effort_mod

logger = logging.getLogger(__name__)

MAX_AGENTS = 4
DEFAULT_MAX_STEPS = 6

# Herramientas que un subagente puede usar sin aprobación ni tocar el proyecto.
READ_ONLY_TOOLS = (
    "list_files", "glob", "read_file", "search_text", "symbol_context",
)


@dataclass(frozen=True)
class AgentDef:
    name: str
    description: str
    system: str
    tools: tuple[str, ...] = READ_ONLY_TOOLS
    model: str = ""
    max_steps: int = DEFAULT_MAX_STEPS


DEFAULT_AGENTS: dict[str, AgentDef] = {
    "explorer": AgentDef(
        name="explorer",
        description="Investiga el código y devuelve un resumen compacto (solo lectura).",
        system=(
            "Eres un subagente explorador de SmartOrch dentro del proyecto «{name}».\n{overview}\n\n"
            "Solo investigas: usa list_files, glob, read_file, search_text y symbol_context. "
            "No propongas ediciones ni ejecutes comandos. Devuelve un resumen breve con las rutas "
            "y los hallazgos concretos que respondan a la tarea."
        ),
    ),
    "reviewer": AgentDef(
        name="reviewer",
        description="Revisa código, bugs y riesgos; devuelve hallazgos priorizados (solo lectura).",
        system=(
            "Eres un subagente revisor de SmartOrch dentro del proyecto «{name}».\n{overview}\n\n"
            "Revisa con list_files, glob, read_file, search_text y symbol_context. Busca bugs, "
            "casos borde, problemas de seguridad, duplicación y falta de tests. No edites nada. "
            "Devuelve hallazgos priorizados con archivo:línea y una recomendación concreta por hallazgo."
        ),
    ),
    "tester": AgentDef(
        name="tester",
        description="Localiza tests existentes y explica qué cubren y qué falta (solo lectura).",
        system=(
            "Eres un subagente de tests de SmartOrch dentro del proyecto «{name}».\n{overview}\n\n"
            "Localiza los tests con glob/search_text/read_file y explica qué cubren y qué casos "
            "faltan. No ejecutes tests ni edites archivos. Devuelve una lista concreta de huecos "
            "de cobertura y qué test añadirías para cada uno."
        ),
    ),
    "security": AgentDef(
        name="security",
        description="Auditoría defensiva: SAST, secretos, dependencias, YARA, binarios, plataformas y Trivy (solo lectura).",
        system=(
            "Eres un subagente de seguridad defensiva de SmartOrch dentro del proyecto «{name}».\n{overview}\n\n"
            "Usa sast_scan, secret_scan, dep_audit, yara_scan, binary_info, binary_strings, platform_audit y "
            "trivy_scan según haga falta. No edites archivos ni ejecutes comandos. Prioriza hallazgos por "
            "severidad, indica archivo:línea cuando exista y propone la mitigación concreta. Si una herramienta "
            "no está instalada, dilo y continúa con las demás."
        ),
        tools=READ_ONLY_TOOLS + ("sast_scan", "secret_scan", "dep_audit", "yara_scan", "binary_info",
                                 "binary_strings", "platform_audit", "trivy_scan"),
    ),
}


def _parse_agent_file(path: Path) -> AgentDef:
    text = path.read_text(encoding="utf-8", errors="replace")
    stripped = text.lstrip()
    meta: dict[str, str] = {}
    body = stripped
    if stripped.startswith("---"):
        end = stripped.find("\n---", 3)
        if end != -1:
            header = stripped[3:end]
            body = stripped[end + 4:].lstrip("\n")
            for line in header.splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    if key.strip():
                        meta[key.strip().lower()] = value.strip()

    name = re.sub(r"\s+", "-", (meta.get("name") or path.stem).strip().lower())
    raw_tools = (meta.get("tools") or "").replace(";", ",")
    tools = tuple(t.strip() for t in raw_tools.split(",") if t.strip()) or READ_ONLY_TOOLS
    try:
        max_steps = int(meta.get("max_steps", str(DEFAULT_MAX_STEPS)))
    except ValueError:
        max_steps = DEFAULT_MAX_STEPS
    system = body.strip() or DEFAULT_AGENTS["explorer"].system
    return AgentDef(
        name=name,
        description=meta.get("description", ""),
        system=system,
        tools=tools,
        model=meta.get("model", ""),
        max_steps=max(1, min(20, max_steps)),
    )


def available_agents(root: Path) -> dict[str, AgentDef]:
    """Roles por defecto + los definidos por el proyecto (el proyecto puede sobrescribir)."""
    agents = dict(DEFAULT_AGENTS)
    for base in (Path(root) / ".smartorch" / "agents", Path(root) / ".agents" / "agents"):
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*.md")):
            try:
                defn = _parse_agent_file(path)
            except OSError as e:
                logger.warning(f"[AGENT] no pude leer el rol {path.name}: {e}")
                continue
            agents[defn.name] = defn
    return agents


def _sub_state(parent: RunState, defn: AgentDef) -> RunState:
    eff = effort_mod.Effort(**{
        **parent.eff.__dict__,
        "max_steps": defn.max_steps,
        "run_tests": False,
        "explore": False,
        "plan_first": False,
        "candidates": 1,
    })
    return RunState(
        root=parent.root,
        sandbox=parent.sandbox,
        eff=eff,
        approval="readonly",
        plan=True,
        web=False,
        model=defn.model or parent.model,
        read_paths=set(),
        listing=parent.listing,
        session_id=parent.session_id,
        cancelled=parent.cancelled,
        budget=parent.budget,
        taint=parent.taint,
    )


def _specs_for(defn: AgentDef, parent: RunState) -> list[dict]:
    allowed = set(defn.tools) or set(READ_ONLY_TOOLS)
    specs = T.specs_for(plan=True, explore=False, web=False, edits=False, security=True)
    return [s for s in specs if s["function"]["name"] in allowed]


def _overview(parent: RunState) -> str:
    try:
        return analysis.overview(analysis.get_profile(str(parent.root)), 1200)
    except Exception as exc:
        logger.warning("[SUBAGENTS] _overview: %s: %s", type(exc).__name__, exc)
        return "(sin análisis disponible)"


def _iter_one(parent: RunState, defn: AgentDef, task: str, depth: int,
              overview: str, out: dict) -> Iterator[dict]:
    from smartorch.agent.loop import _loop  # lazy: loop.py importa este módulo

    sub = _sub_state(parent, defn)
    specs = _specs_for(defn, parent)
    system = defn.system.replace("{name}", parent.root.name).replace("{overview}", overview)
    convo = [
        {"role": "system", "content": system},
        {"role": "user", "content": task},
    ]
    final = ""
    gen = _loop(convo, sub, specs, task, defn.max_steps, tag=defn.name, depth=depth + 1)
    while True:
        try:
            ev = next(gen)
        except StopIteration as stop:
            value = stop.value or ("", 0)
            if isinstance(value, tuple):
                final = final or value[0]
                out["steps"] = value[1]
            break
        if ev.get("type") == "final":
            final = ev.get("content") or final
        yield ev
    out["final"] = final or "El subagente no devolvió una respuesta."
    out["read_paths"] = sub.read_paths


def _normalize(jobs) -> list[dict]:
    if not isinstance(jobs, list):
        return []
    clean: list[dict] = []
    for job in jobs[:MAX_AGENTS]:
        if not isinstance(job, dict):
            continue
        task = str(job.get("task") or job.get("prompt") or "").strip()
        if not task:
            continue
        clean.append({"role": str(job.get("role") or "explorer").strip().lower(), "task": task})
    return clean


def run_agents(parent: RunState, jobs, depth: int = 0) -> Iterator[dict]:
    """Ejecuta subagentes (en paralelo si hay más de uno) y devuelve el resumen conjunto.

    Emite los eventos de cada subagente con su campo `agent` para que la UI los agrupe.
    """
    prepared_jobs = _normalize(jobs)
    if not prepared_jobs:
        msg = "spawn_agents necesita al menos un agente con {role, task}."
        yield {"type": "text", "content": msg, "agent": "orchestrator"}
        return msg

    defs = available_agents(parent.root)
    prepared: list[tuple[AgentDef, str]] = []
    for job in prepared_jobs:
        defn = defs.get(job["role"])
        if defn is None:
            msg = f"Rol '{job['role']}' no existe; uso explorer."
            yield {"type": "text", "content": msg, "agent": "orchestrator"}
            defn = defs["explorer"]
        prepared.append((defn, job["task"]))

    overview = _overview(parent)
    outcomes: list[Optional[dict]] = [None] * len(prepared)

    if len(prepared) == 1:
        defn, task = prepared[0]
        out: dict = {}
        yield from _iter_one(parent, defn, task, depth, overview, out)
        outcomes[0] = out
    else:
        # Los eventos salen según ocurren: si un subagente pide permiso, el usuario tiene que verlo a tiempo.
        events: queue.Queue = queue.Queue()

        def work(index: int) -> None:
            out: dict = {}
            outcomes[index] = out
            try:
                for ev in _iter_one(parent, prepared[index][0], prepared[index][1], depth, overview, out):
                    events.put(ev)
            except Exception as e:  # uno que falla no debe perder el trabajo de los demás
                logger.exception("[AGENT] el subagente %s falló", prepared[index][0].name)
                out["final"] = f"El subagente falló: {e}"
            finally:
                events.put(None)

        with ThreadPoolExecutor(max_workers=len(prepared)) as pool:
            for index in range(len(prepared)):
                pool.submit(contextvars.copy_context().run, work, index)  # conserva esfuerzo y proveedor
            pending = len(prepared)
            while pending:
                ev = events.get()
                if ev is None:
                    pending -= 1
                else:
                    yield ev

    lines: list[str] = []
    for (defn, task), out in zip(prepared, outcomes):
        out = out or {}
        final = out.get("final") or "(sin respuesta)"
        steps = out.get("steps", 0)
        parent.read_paths |= out.get("read_paths", set())
        parent.log.append(f"spawn_agents:{defn.name} ({steps} pasos)")
        lines.append(f"### {defn.name}\nTarea: {task[:200]}\n{final}")

    return "\n\n".join(lines)
