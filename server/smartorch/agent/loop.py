"""
Bucle del agente SmartOrch.

El modelo local (Ollama, con soporte nativo de herramientas) decide qué herramientas usar.
Ejes independientes:
  - modo:      agente (puede actuar) o plan (solo investiga y entrega un plan)
  - aprobacion: ask | auto_edits | readonly  (qué puede hacer sin preguntar)
  - esfuerzo:  rapido | normal | maximo      (pasos, verificación, reintentos, explorador)
  - web:       apagada por defecto; cada consulta/URL se aprueba

Técnicas para que un modelo chico rinda: leer antes de responder, verificar (sintaxis y tests) y
reintentar con el error real, explorar con un subagente de contexto limpio, lista de tareas como
memoria de trabajo, compactación del contexto y memoria del proyecto (SMARTORCH.md).

Eventos que emite run() (diccionarios JSON):
  start, step, text, todo, tool_call, approval_wait, ask, tool_result, compact, final, error, done
Los eventos del explorador llevan "agent": "explorer".
"""
import json
import contextvars
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Iterator, Optional

from smartorch.agent import tools as T
from smartorch.agent import web as W
from smartorch.agent.state import (
    RunState, registry, MODES, MAX_CALLS_PER_STEP, MAX_NUDGES, MAX_REPEATS,
    FORCE_AFTER, APPROVAL_TIMEOUT, EXPLORE_MIN_FILES, STUCK_STEPS, STUCK_STEPS_AFTER,
)
from smartorch.agent.prompts import (
    SYSTEM, CASUAL_SYSTEM, PLAN_RULES, PLAN_FIRST_RULES, ACTION_RULES,
    TASK_STRUCTURE, WEB_RULES, EXPLORER_SYSTEM, ANNOUNCE_NUDGE, SEARCH_NUDGE, without_tools,
)
from smartorch.agent.chat import _chat, _chat_json, _forced_calls, cloud_kw
from smartorch.agent.parsing import _extract_calls, _clean_args, _describe, _prose, _without_echo, MAX_CALLS_PER_STEP
from smartorch.agent.agent_context import (
    compact, _memory_text, _preload, _failure_context, _targeted_test_files,
    ATTACH_PREFIX, is_action, is_conversational, split_request, wants_edits, _protects_tests, _size, _norm,
    _plain, _mentioned_files, announces_step, claims_edit, denies, gives_up, lists_steps, mentions_tests,
)
from smartorch.agent.repair import new_function_call, repair_args
from smartorch.agent.execute import _execute, _act_nudge, _preflight_symbol, mcp_tools
from smartorch.agent.snapshot import _take_snapshot, _rollback, _wants_retry, _retry_hint
from smartorch.core import providers
from smartorch.core import budget as budget_mod
from smartorch.config import AGENT_MAX_STEPS
from smartorch.agent.quality import _auto_verify, _learn
from smartorch.config import MODELS
from smartorch.core import analysis, codegraph, datadir, effort as effort_mod, experience, gating, projectmap
from smartorch.core import critique as CR
from smartorch.core import learning as LN
from smartorch.rag import security as SEC_RAG

logger = logging.getLogger(__name__)


def check_workspace(path: Optional[str]) -> Path:
    """El agente solo trabaja en la carpeta de un proyecto, nunca en toda la máquina."""
    if not path or not os.path.isdir(os.path.expanduser(path)):
        raise ValueError("Indica un workspace válido (carpeta del proyecto)")
    resolved = Path(os.path.expanduser(path)).resolve()
    home = Path.home().resolve()
    if resolved == Path(resolved.anchor) or resolved == home or resolved in home.parents:
        raise ValueError("El workspace es demasiado amplio; abre la carpeta de un proyecto")
    return resolved


def _audit(workspace: Path, name: str, args: dict, ok: bool) -> None:
    try:
        os.makedirs(datadir.DATA_DIR, exist_ok=True)
        short = {k: (v[:200] if isinstance(v, str) else v) for k, v in args.items()}
        entry = {"ts": time.time(), "workspace": str(workspace), "tool": name, "args": short, "ok": ok}
        with open(os.path.join(datadir.DATA_DIR, "agent-audit.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _safe(fn, *args):
    """La memoria nunca debe tumbar una tarea: si falla, se sigue sin ella."""
    try:
        return fn(*args)
    except Exception as exc:
        logger.warning("[LOOP] %s: %s: %s", getattr(fn, "__name__", fn), type(exc).__name__, exc)
        return None


_active_runs = 0
_active_lock = threading.Lock()


def _set_active(delta: int) -> None:
    global _active_runs
    with _active_lock:
        _active_runs = max(0, _active_runs + delta)


def busy() -> bool:
    """Hay un agente trabajando: las tareas de fondo esperan para no competir por la GPU."""
    return _active_runs > 0


_busy_roots: set[str] = set()
_busy_roots_lock = threading.Lock()


def _root_key(root: Path) -> str:
    # En Windows el filesystem no distingue mayúsculas; en Linux/macOS sí.
    return str(root).lower() if os.name == "nt" else str(root)


def _claim_root(root: Path) -> bool:
    """Reserva el proyecto para una sola tarea: dos agentes a la vez pisarían edits y rollbacks."""
    key = _root_key(root)
    with _busy_roots_lock:
        if key in _busy_roots:
            return False
        _busy_roots.add(key)
        return True


def _release_root(root: Path) -> None:
    with _busy_roots_lock:
        _busy_roots.discard(_root_key(root))


_runs: dict[str, "RunState"] = {}
_runs_lock = threading.Lock()


def _run_key(root: Path, session_id: Optional[str]) -> str:
    return session_id or _root_key(root)


def cancel(session_id: str) -> bool:
    """Pide detener la tarea de esa conversación (botón Detener del chat)."""
    if not session_id:
        return False
    with _runs_lock:
        st = _runs.get(session_id)
    if not st:
        return False
    st.cancelled.set()
    return True


def _tag(event: dict, tag: Optional[str]) -> dict:
    if tag:
        event["agent"] = tag
    return event


def _explorer(st: RunState, question: str):
    """Subagente de solo lectura con contexto propio: devuelve únicamente un resumen."""
    yield {"type": "text", "content": f"Explorador: {question[:120]}", "agent": "explorer"}
    try:
        overview = analysis.overview(analysis.get_profile(str(st.root)), 1200)
    except Exception as exc:
        logger.warning("[LOOP] _explorer: %s: %s", type(exc).__name__, exc)
        overview = "(sin análisis disponible)"
    sub = RunState(root=st.root, sandbox=st.sandbox, eff=effort_mod.get("rapido"), approval="readonly", plan=True,
                   web=False, model=st.model, read_paths=set(), listing=st.listing, session_id=st.session_id,
                   cancelled=st.cancelled, budget=st.budget, taint=st.taint)
    sub.eff = effort_mod.Effort(**{**st.eff.__dict__, "max_steps": 6, "run_tests": False, "explore": False, "plan_first": False})
    specs = T.specs_for(plan=True, explore=False, web=False)
    specs = [s for s in specs if s["function"]["name"] in ("list_files", "glob", "read_file", "search_text", "symbol_context")]
    convo = [{"role": "system", "content": EXPLORER_SYSTEM.format(name=st.root.name, overview=overview)},
             {"role": "user", "content": question}]
    final, _ = yield from _loop(convo, sub, specs, question, 6, tag="explorer", depth=1)
    st.read_paths |= sub.read_paths
    return final or "El explorador no encontró una respuesta."


def _chat_with_progress(st: RunState, convo: list[dict], specs: list[dict], tag):
    """Llama al modelo en un hilo y emite `heartbeat` cada 10 s (la UI no parece colgada)."""
    box: dict = {}
    done = threading.Event()
    ctx = contextvars.copy_context()  # conserva esfuerzo/proveedor (ContextVars) en el hilo

    def run():
        try:
            box["message"] = ctx.run(_chat, st.model, convo, specs, st.eff, session_id=st.session_id, role=st.role,
                                     **cloud_kw(st))
        except BaseException as e:  # se relanza en el hilo del agente
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=run, daemon=True, name="smartorch-chat").start()
    started = time.time()
    while not done.wait(10.0):
        yield _tag({"type": "heartbeat", "waiting": round(time.time() - started)}, tag)
    if "error" in box:
        raise box["error"]
    return box.get("message") or {"role": "assistant", "content": ""}


# Tras una edición, volver a leer, probar o ejecutar lo mismo sí da un resultado nuevo.
_ONCE_PER_EDIT = frozenset(T.EDIT_TOOLS) - {"run_tests", "run_command"}


def _unstick_hint(st: RunState, args: dict, error: str) -> str:
    """Reorienta al modelo con el error y el archivo real, en vez de dejarle ver sus intentos fallidos."""
    text = (f"Tus últimos {STUCK_STEPS} intentos no avanzaron. El último error fue:\n{error[:600]}\n"
            "No repitas esa llamada. Elige otra herramienta u otros argumentos; si el cambio ya está hecho "
            "o no puedes hacerlo, responde con texto y dilo.")
    try:
        path = st.sandbox.resolve(str(args.get("path") or ""))
        if path.is_file():
            body = path.read_text(encoding="utf-8", errors="replace")
            if len(body) <= 4000:
                text += f"\n\nContenido actual de {args['path']}:\n```\n{body}\n```"
    except (T.SandboxError, OSError, ValueError):
        pass
    return text


def _stuck_message(st: RunState, error: str) -> str:
    files = sorted(e for e in st.edited if ":" not in e)
    if st.tests_fresh and st.last_tests_ok is True:
        state = f"Los cambios en {', '.join(files) or 'el proyecto'} están aplicados y los tests pasan, pero revisa si falta algo."
    elif st.edited:
        failing = " y los tests siguen fallando" if st.tests_fresh and st.last_tests_ok is False else " sin verificar con tests"
        state = f"Dejé cambios en {', '.join(files) or 'el proyecto'}{failing}."
    else:
        state = "No modifiqué ningún archivo."
    return (f"⚠ Me detuve: el modelo repetía pasos sin avanzar. {state}\n\nÚltimo error: {error[:300]}\n\n"
            "Prueba a acotar la tarea o a usar un modelo más capaz.")


EVIDENCE_CHARS = 6000


def _answer_now(st: RunState, question: str, evidence: dict[str, str]) -> str:
    """Pide la respuesta con lo ya encontrado y sin herramientas. '' si no hay con qué o no responde.

    Un modelo chico suele dar con el dato y seguir buscando. Con un contexto corto, solo con los
    hallazgos, no tiene otra cosa que hacer que contestar.
    """
    if not evidence:
        return ""
    room = max(400, EVIDENCE_CHARS // len(evidence))
    found = "\n\n".join(f"### {k}\n{v[:room]}" for k, v in evidence.items())[:EVIDENCE_CHARS]
    messages = [
        {"role": "system", "content": "Respondes preguntas sobre un proyecto de código usando SOLO los resultados que se te dan. "
         "Cita archivos y nombres exactos. Si los resultados no bastan, di qué falta; no inventes. Responde en el idioma de la pregunta."},
        {"role": "user", "content": f"Resultados obtenidos del proyecto:\n\n{found}\n\nPregunta: {question[:1500]}"}]
    try:
        message = _chat(st.model, messages, [], st.eff, session_id=st.session_id, role=st.role, **cloud_kw(st))
    except ConnectionError:
        return ""
    usage = message.get("_usage") or {}
    if st.budget is not None:
        try:
            st.budget.add(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        except budget_mod.BudgetExceeded:
            pass  # la respuesta ya está pagada
    return "" if _extract_calls(message) else _without_echo(message.get("content"))


def _loop(convo: list[dict], st: RunState, specs: list[dict], user_text: str, limit: int,
          tag: Optional[str], depth: int):
    """Bucle de pasos. Emite eventos y devuelve (respuesta final, pasos)."""
    final = ""
    step = 0
    nudges = {"act": 0, "repair": 0, "empty": 0, "force": 0, "more": 0, "announce": 0, "search": 0}
    seen: dict[str, int] = {}
    evidence: dict[str, str] = {}  # hallazgos de lectura, sin repetir
    idle, unstuck, idle_from = 0, False, None  # pasos seguidos sin avance; si ya se reorientó; dónde empezaron
    budget = int((providers.active_context_window(**({"force": True} if st.force_cloud else {})) or st.eff.num_ctx) * 3.2 * 0.7)
    action = wants_edits(user_text)
    asking = not st.plan and not action and not any(s["function"]["name"] in _ONCE_PER_EDIT for s in specs)
    if st.budget is None:
        st.budget = budget_mod.TaskBudget()

    for step in range(1, limit + 1):
        if st.cancelled.is_set():
            final = "⏹ Cancelado por el usuario."
            if depth == 0:
                yield _tag({"type": "final", "content": final}, tag)
            return final, step
        used = _size(convo)
        yield _tag({"type": "step", "n": step, "context_chars": used, "context_budget": budget}, tag)
        convo[:], changed = compact(convo, budget)
        if changed:
            yield _tag({"type": "compact", "before": used, "after": _size(convo)}, tag)
        try:
            message = yield from _chat_with_progress(st, convo, specs, tag)
        except budget_mod.BudgetExceeded as e:
            st.errored = True
            final = f"⛔ {e}"
            if depth == 0:
                yield _tag({"type": "final", "content": final}, tag)
            return final, step
        except ConnectionError as e:
            st.errored = True
            yield {"type": "error", "message": str(e)}
            return final, step
        usage = message.get("_usage") or {}
        try:
            budget_note = st.budget.add(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        except budget_mod.BudgetExceeded as e:
            st.errored = True
            final = f"⛔ {e}"
            if depth == 0:
                yield _tag({"type": "final", "content": final}, tag)
            return final, step
        if budget_note:
            yield _tag({"type": "text", "content": f"⚠ {budget_note}"}, tag)
        notice = _provider_notice(st, message, tag)
        if notice:
            yield notice
        reasoning = (message.get("reasoning_content") or "").strip()
        if reasoning:
            # DeepSeek V4 / modelos "thinking": se muestra plegado y se conserva para el siguiente turno.
            yield _tag({"type": "thinking", "text": reasoning}, tag)
        if st.cancelled.is_set():
            final = "⏹ Cancelado por el usuario."
            if depth == 0:
                yield _tag({"type": "final", "content": final}, tag)
            return final, step

        calls = _extract_calls(message)
        if len(calls) > MAX_CALLS_PER_STEP:
            calls = calls[:MAX_CALLS_PER_STEP]
            if message.get("tool_calls"):
                message = {**message, "tool_calls": message["tool_calls"][:MAX_CALLS_PER_STEP]}
        content = _without_echo(message.get("content"))
        if (not calls and depth == 0 and not st.plan and st.approval != "readonly" and action
                and not st.edited and nudges["act"] >= FORCE_AFTER[st.eff.name] and nudges["force"] < 1 and step < limit):
            nudges["force"] += 1
            calls = _forced_calls(st, convo, specs, content)
            if calls:
                message = {"tool_calls": [{"function": {"name": c["name"], "arguments": c["args"]}} for c in calls]}
                yield _tag({"type": "text", "content": "El modelo describió el cambio sin aplicarlo; le pido la herramienta en formato estructurado…"}, tag)
        if (not calls and content and depth == 0 and not st.plan and st.approval != "readonly" and action
                and st.edited and st.eff.name != "rapido" and nudges["more"] < 1 and step < limit):
            nudges["more"] += 1
            calls = _forced_calls(st, convo, specs, content, completion_of=user_text)
            if calls:
                message = {"tool_calls": [{"function": {"name": c["name"], "arguments": c["args"]}} for c in calls]}
                yield _tag({"type": "text", "content": "Revisando que la petición esté completa: falta un paso, lo aplico…"}, tag)
        if not calls and not content and asking:
            content = _answer_now(st, user_text, evidence)  # se quedó en blanco teniendo los hallazgos
        if not calls:
            if not content and nudges["empty"] < 1 and step < limit:
                nudges["empty"] += 1
                convo.append({"role": "assistant", "content": ""})
                convo.append({"role": "user", "content": "No escribiste ninguna respuesta. Responde ahora con lo que encontraste o continúa con la herramienta que necesites."})
                yield _tag({"type": "text", "content": "El modelo no respondió; se lo pido de nuevo…"}, tag)
                continue
            if depth == 0 and not st.plan and st.approval != "readonly":
                if action and not st.edited and nudges["act"] < 2 and step < limit:
                    nudges["act"] += 1
                    convo.append({"role": "assistant", "content": content})
                    convo.append({"role": "user", "content": _act_nudge(user_text, st)})
                    yield _tag({"type": "text", "content": "Aplicando el cambio…"}, tag)
                    continue
                if step < limit:
                    must_fix = yield from _auto_verify(st, specs, convo, tag)
                    if must_fix:
                        continue
                    if st.tests_fresh and st.last_tests_ok is False and st.repairs < st.eff.repair_attempts and nudges["repair"] < 1:
                        nudges["repair"] += 1
                        st.repairs += 1
                        convo.append({"role": "assistant", "content": content})
                        convo.append({"role": "user", "content": "Los tests siguen fallando. Corrige el código con edit_file."})
                        continue
            # Prometer un paso no es responder. Después de los tests: si fallan, su salida guía mejor que este aviso.
            # Editar y corregir ya tienen su propio empujón, y un plan con pasos es la entrega, no un anuncio.
            covered = (action and not st.edited and depth == 0 and st.approval != "readonly") or (
                st.tests_fresh and st.last_tests_ok is False) or (st.plan and lists_steps(content))
            stalled = bool(specs) and not covered and announces_step(content, edits=bool(st.edited))
            if stalled and nudges["announce"] < MAX_NUDGES and step < limit:
                nudges["announce"] += 1
                convo.append({"role": "assistant", "content": content})
                convo.append({"role": "user", "content": ANNOUNCE_NUDGE})
                yield _tag({"type": "text", "content": content}, tag)
                continue
            # «Eso no existe» sin haber usado ninguna herramienta es una suposición. Un archivo nombrado ya se le dio entero.
            unsearched = (bool(specs) and not covered and not stalled and not seen and gives_up(content)
                          and not _mentioned_files(user_text, st))
            if unsearched and nudges["search"] < 1 and step < limit:
                nudges["search"] += 1
                convo.append({"role": "assistant", "content": content})
                convo.append({"role": "user", "content": SEARCH_NUDGE})
                yield _tag({"type": "text", "content": "Lo busco en el proyecto antes de contestar…"}, tag)
                continue
            if stalled and asking:
                answer = _answer_now(st, user_text, evidence)
                if answer and not announces_step(answer):
                    content, stalled = answer, False
            if depth == 0 and not st.plan:
                if st.tests_fresh and st.last_tests_ok is False:
                    content = "⚠ Los tests siguen fallando.\n\n" + content
                elif st.tests_fresh and st.last_tests_ok is None and mentions_tests(content):
                    content = "⚠ Los tests no se ejecutaron: esto está sin comprobar.\n\n" + content
                elif st.rolled_back and not st.edited:
                    content = (f"⚠ Probé {st.rolled_back + 1} enfoques y ninguno logró que los tests pasen; "
                               "dejé el proyecto como estaba.\n\n") + content
                elif not st.edited and (claims_edit(content) or (action and st.approval != "readonly")):
                    content = "⚠ No modifiqué ningún archivo.\n\n" + content
            if stalled and depth == 0:
                content = "⚠ Me quedé a medias: el modelo anunció un paso y no lo dio. Pídemelo otra vez o usa un modelo más capaz.\n\n" + content
            elif unsearched and depth == 0 and denies(content):
                content = "⚠ Contesté sin buscar en el proyecto; puede que sí exista.\n\n" + content
            final = content
            if depth == 0:  # el final de una fase interna (TDD, explorador, auto-corrección) es interno: no se emite
                yield _tag({"type": "final", "content": final, **({"plan": True} if st.plan else {})}, tag)
            break

        content = _prose(content)
        if content:
            yield _tag({"type": "text", "content": content}, tag)
        # Las llamadas escritas como texto se guardan como llamadas: si el historial las muestra en
        # JSON suelto, el modelo sigue escribiéndolas así.
        assistant_msg = {"role": "assistant", "content": content, "tool_calls": message.get("tool_calls") or [
            {"function": {"name": c["name"], "arguments": c["args"]}} for c in calls]}
        if message.get("reasoning_content"):
            assistant_msg["reasoning_content"] = message["reasoning_content"]
        convo.append(assistant_msg)
        if idle == 0:
            idle_from = assistant_msg
        progress, last_args, last_error = False, {}, ""
        repeated = 0

        for call in calls:
            name = call["name"] or ""
            if depth == 0 and name in st.stashed:  # permitida pero no ofrecida: se la damos
                specs.append(st.stashed.pop(name))
            args = _clean_args(name, call["args"], specs)
            creating = _safe(new_function_call, st, name, args) if any(s["function"]["name"] == "append_file" for s in specs) else None
            if creating:
                fixed_note = f"({args['name']} no existía: la agregué al final de {creating['path']})"
                name, args = "append_file", creating
            else:
                fixed_note = _safe(repair_args, st, name, args) or ""
            key = name + json.dumps(args, sort_keys=True, ensure_ascii=False)
            seen[key] = seen.get(key, 0) + 1
            repeated += seen[key] > 1
            if seen[key] > MAX_REPEATS and name not in ("todo_write", "ask_user"):
                note = f"Ya ejecutaste {name} con esos mismos argumentos {seen[key] - 1} veces y el resultado no cambia. Cambia de estrategia o responde con lo que ya sabes."
                yield _tag({"type": "tool_call", "id": __import__("uuid").uuid4().hex[:10], "name": name, "args": args, "mutating": False,
                            "needs_approval": False, "preview": ""}, tag)
                result = {"ok": False, "output": note}
                yield _tag({"type": "tool_result", "id": __import__("uuid").uuid4().hex[:10], "name": name, "ok": False, "output": note}, tag)
            else:
                result = yield from _execute(st, specs, name, args, tag, depth)
            if name == "read_file" and result["ok"] and args.get("path"):
                st.read_paths.add(_norm(args["path"]))
            if result["ok"] and not T.is_mutating(name) and name != "todo_write":
                evidence[_describe(name, args)] = result["output"]
            if fixed_note and (result["ok"] or not creating):
                result = {**result, "output": f"{fixed_note}\n{result['output']}"}
            st.log.append(_describe(name, args) + ("" if result["ok"] else " — falló"))
            hint = "" if result["ok"] else "\n(La herramienta falló. Corrige los argumentos o usa otra herramienta y vuelve a intentarlo antes de responder.)"
            convo.append({"role": "tool", "content": result["output"] + hint, "tool_name": name})
            if result["ok"] and name in _ONCE_PER_EDIT:
                seen = {k: n for k, n in seen.items() if any(k.startswith(t + "{") for t in _ONCE_PER_EDIT)}
            # Unos tests en rojo son información nueva, salvo que se repitan sin haber editado nada.
            if result["ok"] or (name == "run_tests" and seen.get(key, 0) <= 1):
                progress = True
            else:
                last_args, last_error = args, result["output"]

        if asking and repeated == len(calls) and not st.cancelled.is_set():
            # Es una pregunta y vuelve a pedir lo que ya vio: tiene lo que necesita, que conteste.
            answer = _answer_now(st, user_text, evidence)
            if answer:
                final = answer
                if depth == 0:
                    yield _tag({"type": "final", "content": final}, tag)
                break
        if (depth == 0 and st.first_failure and st.edited and not st.tests_fresh and st.eff.run_tests
                and not st.cancelled.is_set()):
            # Había tests en rojo y acaba de editar: comprobarlo ya evita que siga cambiando lo que funciona.
            yield from _auto_verify(st, specs, convo, tag)
            if st.tests_fresh and st.last_tests_ok is True:
                convo[-1]["content"] += ("\n✔ Los tests que fallaban ahora pasan.")
        idle = 0 if progress else idle + 1
        if idle >= (STUCK_STEPS_AFTER if unstuck else STUCK_STEPS) and not st.cancelled.is_set():
            if depth == 0 and st.edited:  # quizá ya lo arregló y no se dio cuenta
                yield from _auto_verify(st, specs, convo, tag)
            fixed = bool(st.first_failure) and st.tests_fresh and st.last_tests_ok is True
            if fixed and depth == 0:
                files = sorted(e for e in st.edited if ":" not in e)
                final = f"Corregido: los tests que fallaban ahora pasan. Archivos modificados: {', '.join(files) or 'ver cambios'}."
                yield _tag({"type": "final", "content": final}, tag)
                break
            if unstuck:
                final = _stuck_message(st, last_error)
                if depth == 0:
                    st.stuck = True
                    yield _tag({"type": "final", "content": final}, tag)
                elif tag is None:
                    final = ""  # una corrección interna atascada no debe sustituir la respuesta buena
                break
            unstuck, idle = True, 0
            start = next((i for i, m in enumerate(convo) if m is idle_from), None)
            if start is not None:  # sus propios fallos en el contexto le invitan a repetirlos
                del convo[start:]
            convo.append({"role": "user", "content": _unstick_hint(st, last_args, last_error)})
            yield _tag({"type": "text", "content": "El modelo repite pasos sin avanzar; lo reoriento…"}, tag)
    else:
        final = f"Llegué al límite de {limit} pasos sin terminar. Pídeme que continúe o acota la tarea."
        answer = _answer_now(st, user_text, evidence) if asking and not st.cancelled.is_set() else ""
        if answer:
            final = answer
        if depth == 0 and st.edited:
            # Sin esto quedaba el resultado de los tests ANTERIOR a la edición: el escalado lo leía
            # como fallo y deshacía un arreglo correcto.
            yield from _auto_verify(st, specs, convo, tag)
            if st.tests_fresh and st.last_tests_ok is True:
                files = sorted(e for e in st.edited if ":" not in e)
                final = (f"Llegué al límite de {limit} pasos. Los cambios en {', '.join(files) or 'el proyecto'} "
                         "están aplicados y los tests pasan; revisa si falta algo.")
        if depth == 0:
            yield _tag({"type": "final", "content": final}, tag)
    return final, step


def _strong_cloud() -> bool:
    """True si el usuario forzó un proveedor cloud concreto (cloud_mode = <id>, no 'auto'/'ollama').

    Con un modelo fuerte (DeepSeek, OpenAI…) las pasadas de compensación —TDD automático,
    scratchpad, ensemble voting, borrador especulativo, self-critique y PRM— están pensadas
    para exprimir modelos locales chicos y solo gastan tokens. Aquí se saltan."""
    try:
        from smartorch.core import cloud_settings
        return cloud_settings.load().get("cloud_mode", "auto") not in ("auto", "ollama")
    except Exception as exc:
        logger.debug("[LOOP] _strong_cloud: %s: %s", type(exc).__name__, exc)
        return False


def _provider_notice(st, message: dict, tag) -> Optional[dict]:
    """Evento `provider` cuando la respuesta viene de otro sitio que la anterior (p. ej. de local a una API remota)."""
    prov = message.get("_provider", "ollama")
    if prov == st.provider:
        return None
    st.provider = prov
    return _tag({"type": "provider", "provider": prov, "remote": prov != "ollama",
                 "model": message.get("_model", st.model)}, tag)


def run(messages: list[dict], workspace: str, model: Optional[str] = None, approval: str = "ask",
        effort: str = "normal", plan: bool = False, web: bool = False, pentest: bool = False,
        max_steps: Optional[int] = None, session_id: Optional[str] = None) -> Iterator[dict]:
    """Punto de entrada: valida el workspace y evita dos tareas simultáneas en el mismo proyecto."""
    try:
        root = check_workspace(workspace)
    except ValueError as e:
        yield {"type": "error", "message": str(e)}
        return
    if not _claim_root(root):
        yield {"type": "error",
               "message": f"Ya hay una tarea de SmartOrch ejecutándose en «{root.name}». "
                          "Espera a que termine antes de lanzar otra."}
        return
    try:
        yield from _run(root, messages, model=model, approval=approval, effort=effort, plan=plan,
                        web=web, pentest=pentest, max_steps=max_steps, session_id=session_id)
    finally:
        with _runs_lock:
            _runs.pop(_run_key(root, session_id), None)
        _release_root(root)


def _run(root: Path, messages: list[dict], model: Optional[str] = None, approval: str = "ask",
         effort: str = "normal", plan: bool = False, web: bool = False, pentest: bool = False,
         max_steps: Optional[int] = None, session_id: Optional[str] = None) -> Iterator[dict]:
    approval = approval if approval in MODES else "ask"
    eff = effort_mod.get(effort)
    model = model or MODELS["agent"]
    started = time.time()

    web_on = bool(web) and W.enabled()
    st = RunState(root=root, sandbox=T.Sandbox(str(root)), eff=eff, approval=approval, plan=plan, web=web_on,
                  model=model, session_id=session_id)
    with _runs_lock:
        _runs[_run_key(root, session_id)] = st
    user_text = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
    st.protect_tests = _protects_tests(user_text)
    user_core = ATTACH_PREFIX.sub("", user_text).strip()
    st.request = user_core
    action = wants_edits(user_core)
    casual = gating.is_casual(user_core) and not action
    overview = ""
    if not casual:
        # Con 1M de contexto (DeepSeek V4) el modelo puede ver mucho más del proyecto: mapa y
        # visión general más ricos. En local se mantiene el presupuesto pequeño de siempre.
        try:
            big_ctx = (providers.active_context_window() or 0) >= 200_000
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)
            big_ctx = False
        try:
            overview = analysis.overview(analysis.get_profile(str(root)), 8000 if big_ctx else 1800)
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)
            overview = "(sin análisis disponible)"
        summary = ""
        if big_ctx or len(_project_files_cached(st)) >= 20:
            summary = codegraph.repo_map(str(root), user_text, 24000 if big_ctx else 5000)
        if not summary:
            summary = projectmap.render(str(root), 16000 if big_ctx else 1400)
        if summary:
            overview = "Mapa del repositorio (símbolos rankeados por dependencias):\n" + summary + "\n\n" + overview

    extra_auto = ", explore" if (eff.explore and not casual and len(_project_files_cached(st)) >= EXPLORE_MIN_FILES) else ""
    needs = "web_search, web_fetch" if web_on else ""
    if not plan:
        needs = "write_file, edit_file, edit_function, append_file, add_to_class, add_test, replace_in_files, run_command, run_tests" + (", " + needs if needs else "")
    ask_rule = ("- Si falta información o hay varias opciones razonables, pregunta con ask_user en vez de adivinar.\n" if plan else
                "- Si te falta información crítica, termina tu respuesta preguntándola; en lo demás, decide tú y actúa.\n")
    task_type = LN._task_type(user_text) if not casual else "general"
    st.task_type = task_type
    skills_text = ""
    if not casual:
        try:
            from smartorch.core import skills as skills_mod
            skills_text = skills_mod.format_skills_for_prompt(skills_mod.find_skills(str(root)), user_text)
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)
            skills_text = ""
    memory = _memory_text(root)
    if memory or skills_text or any(ATTACH_PREFIX.search(m.get("content") or "") for m in messages if m.get("role") == "user"):
        st.taint.add("proyecto")
    memory_block = memory + (("\n\n" + skills_text[:6000]) if skills_text else "")
    strong_cloud = _strong_cloud()
    # Con un modelo cloud fuerte y esfuerzo máximo sí merece la pena la auto-revisión:
    # es una llamada barata frente a entregar un cambio roto.
    keep_critique = strong_cloud and eff.name == "maximo"
    struct_rules = TASK_STRUCTURE.get(task_type, "") if (not plan and action) else ""
    from smartorch.core import security_profile
    sec_profile = security_profile.detect(user_text)
    sec_rules = security_profile.guidance_for(user_text)
    big = len(_project_files_cached(st)) >= EXPLORE_MIN_FILES
    specs = T.specs_for(plan=plan, explore=eff.explore and big and not casual, web=web_on, pentest=pentest, edits=action,
                        runs=is_action(user_core),  # «¿por qué fallan las pruebas?» necesita ejecutarlas, no editar
                        agents=(not casual and eff.name != "rapido"),
                        security=(not casual and sec_profile.name != "general"))
    # Los últimos turnos cuentan: «ahora hazlo» depende de lo que se pidió antes.
    recent = " ".join(m["content"] for m in [m for m in messages if m.get("role") == "user"][-3:])
    slim_keep = ("todo_write",) if (eff.plan_first or plan) else ()
    if not strong_cloud:
        specs, st.stashed = T.slim_specs(specs, ATTACH_PREFIX.sub("", recent), keep=slim_keep)
        needs = ", ".join(n for n in needs.split(", ") if n and n not in st.stashed)
    system = (CASUAL_SYSTEM if casual else without_tools(SYSTEM, st.stashed).format(
        ask_rule=ask_rule, name=root.name, extra_auto=extra_auto, needs_approval=needs or "ninguna",
        mode_rules=(PLAN_RULES if plan else "") + (PLAN_FIRST_RULES if (eff.plan_first and not plan) else "")
        + (ACTION_RULES if (action and not plan) else "") + struct_rules + sec_rules,
        web_rules=WEB_RULES if web_on else "", memory=memory_block, overview=overview))
    convo = [{"role": "system", "content": system}]
    convo += [{"role": m["role"], "content": m["content"]} for m in messages if m.get("role") != "system"]
    preload = "" if casual else _preload(user_text, st)
    st.preloaded = set(st.read_paths)
    if not plan and action:
        remembered = experience.render(_safe(experience.recall, str(root), user_text) or [])
        if remembered:
            preload = (preload + "\n\n" if preload else "") + remembered
        fewshot_examples = _safe(LN.get_similar_examples, user_text, 2, root.name) or []
        fewshot = LN.format_fewshot(fewshot_examples)
        if fewshot:
            preload = (preload + "\n\n" if preload else "") + fewshot
    if pentest and not SEC_RAG.needs_index():
        sec_results = _safe(SEC_RAG.search, user_text, 5) or []
        sec_ctx = SEC_RAG.format_context(sec_results)
        if sec_ctx:
            st.taint.add("externo")  # el corpus es de terceros
            sec_ctx = W.wrap_file(sec_ctx, "RAG de seguridad")
            preload = (preload + "\n\n" if preload else "") + sec_ctx
    if preload and convo[-1]["role"] == "user":
        convo[-1] = {**convo[-1], "content": convo[-1]["content"] + "\n\n" + preload}

    yield {"type": "start", "workspace": str(root), "model": model, "approval": approval,
           "effort": eff.name, "plan": plan, "web": web_on}

    mcp_specs: list[dict] = []
    if not plan and not casual and approval != "readonly":
        mcp_specs = yield from mcp_tools(st, "" if strong_cloud else recent)
        specs += mcp_specs

    limit = max_steps or (AGENT_MAX_STEPS or eff.max_steps)
    focus = yield from _failure_context(st, specs)
    if focus and convo[-1]["role"] == "user":
        convo[-1] = {**convo[-1], "content": convo[-1]["content"] + "\n\n" + focus}

    # ── Arquitecto (modelo deep) + editor (modelo fast) ─────────────────────────
    # Aider-style: en esfuerzo máximo con un proveedor cloud que tenga roles (DeepSeek),
    # Pro planifica y Flash aplica. Si el arquitecto falla, se sigue con el modelo deep.
    if (not plan and not casual and action and strong_cloud and eff.name == "maximo"
            and os.environ.get("SMARTORCH_ARCHITECT", "1") != "0" and providers.active_roles()):
        yield {"type": "text", "content": "🏛 Arquitecto (Pro): planificando el cambio…"}
        st.role = "deep"
        architect_msgs = list(convo) + [{"role": "user", "content": (
            "Como arquitecto de software, entrega un plan numerado y concreto para esta tarea: "
            "archivos exactos a tocar, cambio mínimo en cada uno, casos borde y cómo verificarlo. "
            "No escribas el código completo ni uses herramientas.")}]
        try:
            plan_msg = yield from _chat_with_progress(st, architect_msgs, [], "architect")
            architect_plan = (plan_msg.get("content") or "").strip()
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)
            architect_plan = ""
        if architect_plan:
            yield {"type": "text", "content": f"🗺️ Plan del arquitecto:\n{architect_plan[:1200]}"}
            if convo[-1]["role"] == "user":
                convo[-1] = {**convo[-1],
                             "content": convo[-1]["content"]
                             + "\n\n[PLAN DEL ARQUITECTO — síguelo al editar:]\n" + architect_plan[:6000]}
            st.role = "fast"
            yield {"type": "text", "content": "✍️ Editor (Flash): aplicando el plan…"}
        else:
            st.role = "deep"  # sin plan no bajamos de modelo

    # ── TDD automático ──────────────────────────────────────────────────────────
    tdd_test_written = False
    if (not plan and not casual and task_type == "bugfix" and (not strong_cloud or eff.name == "maximo")
            and eff.name in ("normal", "maximo") and action
            and not st.first_failure  # ya hay un test que reproduce el bug: escribir otro solo gasta
            and T.detect_test_command(st.root) is not None):
        tdd_specs = [s for s in specs if s["function"]["name"] in
                     ("read_file", "glob", "symbol_context", "search_text", "add_test", "run_tests")]
        if any(s["function"]["name"] == "add_test" for s in tdd_specs):
            tdd_convo = list(convo)
            tdd_msg = (
                "FASE TDD: Antes de arreglar nada, escribe un test que reproduzca el bug descrito. "
                "Usa add_test con assertions que fallen ahora y pasen cuando el bug esté corregido. "
                "Solo puedes leer archivos y agregar un test. NO edites código fuente aún."
            )
            if tdd_convo[-1]["role"] == "user":
                tdd_convo[-1] = {**tdd_convo[-1], "content": tdd_convo[-1]["content"] + "\n\n" + tdd_msg}
            yield {"type": "text", "content": "🧪 TDD: escribiendo test que reproduce el bug..."}
            tdd_before = set(st.edited)
            # tag="tdd" (no None): sin esto sus eventos "final"/"text" no quedan marcados como
            # de un sub-flujo y podrian colarse como si fueran la respuesta real al usuario
            # (igual que "explorer" en la linea de arriba).
            tdd_final, _ = yield from _loop(tdd_convo, st, tdd_specs, user_text, 4, tag="tdd", depth=1)
            tdd_test_written = bool(st.edited - tdd_before)
            if tdd_test_written:
                yield {"type": "text", "content": "✅ Test escrito. Ahora arreglo el código para que pase."}
            else:
                yield {"type": "text", "content": "⚠ No se pudo escribir el test TDD, continuando sin él."}

    # Pasadas previas a ciegas (scratchpad, ensemble, borrador): opinan sin haber leído el código, cuestan
    # hasta 6 llamadas y rompen la caché de prompt. Los evals no muestran que suban el acierto, así que
    # son opcionales. Tras un fallo real, el escalado sigue usando el ensemble.
    extra_passes = os.environ.get("SMARTORCH_EXTRA_PASSES", "0") == "1"

    # ── Scratchpad pass ─────────────────────────────────────────────────────────
    if (extra_passes and not plan and not casual and action and not strong_cloud
            and eff.name in ("normal", "maximo") and task_type in ("bugfix", "feature", "refactor")):
        scratch_system = (
            "Eres un ingeniero de software experto. Antes de tocar cualquier archivo, "
            "razona brevemente sobre la tarea: identifica la causa raiz, los archivos afectados "
            "y el cambio minimo necesario. Escribe tu razonamiento en 3-5 puntos. "
            "NO uses herramientas. NO escribas codigo aun. Solo piensa."
        )
        scratch_convo = [
            {"role": "system", "content": scratch_system},
            {"role": "user", "content": f"Tarea: {user_text[:500]}"},
        ]
        try:
            scratch_msg = _chat(model, scratch_convo, [], eff, session_id=session_id)
            notice = _provider_notice(st, scratch_msg, None)
            if notice:
                yield notice
            scratch_text = (scratch_msg.get("content") or "").strip()
            if scratch_text and len(scratch_text) > 50:
                yield {"type": "text", "content": f"💭 Análisis previo:\n{scratch_text}"}
                if convo[-1]["role"] == "user":
                    convo[-1] = {**convo[-1],
                                 "content": convo[-1]["content"]
                                 + f"\n\n[Análisis previo del problema:]\n{scratch_text[:1200]}"}
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)

    # ── Ensemble voting ─────────────────────────────────────────────────────────
    if (extra_passes and not plan and not casual and eff.name == "maximo" and not strong_cloud
            and task_type == "bugfix" and action):
        ensemble_ctx = _safe(CR.ensemble_vote, user_text, st.first_failure or "", 3)
        if ensemble_ctx:
            yield {"type": "text", "content": f"🗳️ Ensemble ({3} análisis): {ensemble_ctx.splitlines()[0]}"}
            if convo[-1]["role"] == "user":
                convo[-1] = {**convo[-1],
                             "content": convo[-1]["content"] + f"\n\n{ensemble_ctx}"}

    # ── Borrador especulativo ───────────────────────────────────────────────────
    if (extra_passes and not plan and not casual and eff.name == "maximo" and not strong_cloud
            and task_type in ("bugfix", "feature") and action):
        try:
            draft_prompt = (
                f"Tarea de programacion: {user_text[:400]}\n\n"
                "Genera SOLO el codigo del cambio minimo necesario (la funcion nueva o la linea corregida). "
                "Sin explicacion, sin texto, solo el bloque de codigo Python directamente."
            )
            draft_code = CR._ollama_chat(draft_prompt, temperature=0.2).strip()
            if draft_code and len(draft_code) > 20:
                yield {"type": "text", "content": "📝 Borrador especulativo generado por modelo draft"}
                if convo[-1]["role"] == "user":
                    convo[-1] = {**convo[-1],
                                 "content": convo[-1]["content"]
                                 + f"\n\n[Borrador especulativo del modelo draft — verifica que es correcto antes de aplicar:]\n{draft_code[:800]}"}
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)

    base_convo = list(convo)
    _set_active(+1)
    try:
        parts = split_request(user_text) if (action and not plan) else [user_text]
        final, steps = yield from _loop(convo, st, specs, parts[0], limit, tag=None, depth=0)
        for n, part in enumerate(parts[1:], start=2):
            if st.errored or st.stuck:
                break
            yield {"type": "text", "content": f"Paso {n} de {len(parts)}: {part}"}
            convo.append({"role": "user", "content": f"Ya está lo anterior. Ahora haz esto, con herramientas: {part}"})
            final, more = yield from _loop(convo, st, specs, part, limit, tag=None, depth=0)
            steps += more
        use_prm = (not strong_cloud and eff.name == "maximo" and task_type == "bugfix" and bool(st.first_failure))
        candidates: list[tuple[str, str]] = [(final, "")]
        tried_files: list[str] = []
        attempt = 1
        while not st.errored and _wants_retry(st, user_text, attempt):
            attempt += 1
            st.stuck = False  # se deshace y se prueba otro enfoque
            last_tried = sorted(e for e in st.edited if not e.startswith("replace_in_files:"))[:4]
            tried_files.append(", ".join(last_tried) if last_tried else "desconocido")
            hint = _retry_hint(st, attempt, tried_files[:-1])
            restored = _rollback(st)
            st.log.append(f"↺ intento {attempt}/{eff.candidates}: se deshicieron {restored} cambio(s)")
            yield {"type": "candidate", "attempt": attempt, "of": eff.candidates, "restored": restored}
            retry = list(base_convo)
            retry[-1] = {**retry[-1], "content": retry[-1]["content"] + "\n\n" + hint}
            final, more = yield from _loop(retry, st, specs, user_text, limit, tag=None, depth=0)
            steps += more
            if use_prm:
                candidates.append((final, hint))
        if use_prm and len(candidates) >= 2 and not st.errored and st.last_tests_ok is not True:
            # Si el estado actual ya pasa los tests, eso es evidencia dura: no lo descartamos
            # por el veredicto de un juez LLM (que si falla cae a "1" = preferir el primero).
            winner = _safe(CR.pick_best, st.first_failure, candidates[0][0], candidates[-1][0]) or 1
            if winner == 1 and candidates[0][0] != final:
                _rollback(st)
                rollback_convo = list(base_convo)
                final, more = yield from _loop(rollback_convo, st, specs, user_text, limit, tag=None, depth=0)
                steps += more
                yield {"type": "text", "content": "🏆 PRM eligió la primera solución como mejor candidato."}
    finally:
        _set_active(-1)

    st.role = "deep"  # la crítica final y el escalado usan el modelo fuerte
    # ── Self-critique ───────────────────────────────────────────────────────────
    critique_result = None
    conf_score, conf_reason = 10, ""
    # Tests en verde pesan más que la opinión de un modelo chico: no se le pregunta.
    unproven = strong_cloud or not (st.tests_fresh and st.last_tests_ok is True)
    unproven = unproven and not st.stuck
    if unproven and not plan and not casual and not st.errored and st.edited and final and (not strong_cloud or keep_critique) and task_type in ("bugfix", "feature", "test"):
        conf_score, conf_reason = _safe(CR.confidence_score, user_text, final) or (7, "")
        if conf_score < 6:
            yield {"type": "text", "content": f"⚠ Confianza baja ({conf_score}/10): {conf_reason} — activando revisión..."}
    if (unproven and not plan and not casual and not st.errored and st.edited and (not strong_cloud or keep_critique)
            and (eff.name in ("normal", "maximo") or conf_score < 6)
            and task_type in ("bugfix", "feature", "test")):
        issues = _safe(CR.critique, user_text, final or "", task_type)
        if issues:
            critique_result = issues
            critique_msg = CR.format_critique(issues)
            yield {"type": "text", "content": f"🔍 Auto-revisión: {issues[0]}"}
            if convo and steps < limit:
                convo.append({"role": "user", "content": critique_msg})
                correction, _ = yield from _loop(convo, st, specs, user_text, 2, tag=None, depth=1)
                if correction:
                    final = correction

    # ── Escalado adaptativo de esfuerzo ────────────────────────────────────────
    if (not plan and not casual and not st.errored and not st.stuck and eff.name == "normal"
            and st.last_tests_ok is False and action
            and task_type in ("bugfix", "feature")):
        yield {"type": "text", "content": "⬆ Escalando a esfuerzo máximo para resolver los tests fallidos..."}
        eff_max = effort_mod.get("maximo")
        st.eff = eff_max
        st.repairs = 0
        specs_max = T.specs_for(plan=False, explore=eff_max.explore and big and not casual,
                                web=web_on, pentest=pentest, edits=True, agents=not casual,
                                security=(not casual and sec_profile.name != "general"))
        if not strong_cloud:
            offered = {s["function"]["name"] for s in specs}  # mismas herramientas: conserva la caché del prompt
            specs_max, st.stashed = T.slim_specs(specs_max, recent, keep=tuple(offered))
        specs_max += mcp_specs
        limit_max = eff_max.max_steps
        ens_ctx = "" if strong_cloud else _safe(CR.ensemble_vote, user_text, st.last_failure or "", 3)
        escalate_convo = list(base_convo)
        escalate_hint = (
            f"[ESCALADO A MAXIMO] Los intentos anteriores fallaron. "
            f"Ahora tienes más pasos y todas las técnicas activas.\n"
            + (ens_ctx or "") + "\nLee el código antes de editar. Causa raíz primero."
        )
        escalate_convo[-1] = {**escalate_convo[-1],
                               "content": escalate_convo[-1]["content"] + "\n\n" + escalate_hint}
        # Sin snapshot no hay nada que deshacer: _rollback trata "sin snapshot" como "snapshot vacio"
        # y borraria cualquier archivo indexable del proyecto real (nada se habria editado todavia aqui).
        if st.snapshot_paths is not None:
            _rollback(st)
        final, more = yield from _loop(escalate_convo, st, specs_max, user_text, limit_max, tag=None, depth=0)
        steps += more

    # ── Nube como último recurso (SMARTORCH_CLOUD_ON_FAIL=1, apagado por defecto) ─
    # El modo híbrido solo mira la carga del equipo. Esto cubre el otro caso: el modelo local agotó sus
    # intentos (o se atascó) y los tests siguen en rojo. Envía código a la API: por eso hay que activarlo.
    still_red = st.last_tests_ok is False or (bool(st.first_failure) and st.last_tests_ok is not True)
    if (not plan and not casual and action and still_red and not st.errored and not st.cancelled.is_set()
            and st.approval != "readonly" and st.provider == "ollama" and providers.cloud_on_fail()):
        yield {"type": "text", "content": "☁ El modelo local agotó sus intentos y los tests siguen fallando: lo intento con la nube…"}
        cloud_specs = T.specs_for(plan=False, web=web_on, pentest=pentest, edits=True,
                                  security=(sec_profile.name != "general")) + mcp_specs
        cloud_convo = list(base_convo)
        cloud_convo[-1] = {**cloud_convo[-1], "content": cloud_convo[-1]["content"] + (
            "\n\nUn intento anterior falló y sus cambios se deshicieron. Los tests siguen fallando:\n"
            + (st.last_failure or st.first_failure)[:3000])}
        _rollback(st)  # sin snapshot no hace nada
        st.force_cloud, st.stuck, st.stashed, st.repairs = True, False, {}, 0
        before = final
        final, more = yield from _loop(cloud_convo, st, cloud_specs, user_text, max_steps or (AGENT_MAX_STEPS or st.eff.max_steps),
                                       tag=None, depth=0)
        steps += more
        if st.errored and st.last_tests_ok is not True:
            final = "⚠ La nube no pudo completarlo; el proyecto quedó como estaba antes de los intentos.\n\n" + (final or before)
            _rollback(st)
            yield {"type": "final", "content": final}

    # ── Registro en learning.py ─────────────────────────────────────────────────
    if not plan and not casual and st.edited and final:
        outcome = "success" if st.last_tests_ok is True else ("partial" if st.edited else "failure")
        files_changed = sorted(e for e in st.edited if not e.startswith("replace_in_files:"))
        _safe(LN.record, user_text, final, outcome, st.last_tests_ok is True, files_changed, root.name)
        if outcome == "success" and st.first_failure:
            try:
                m3 = re.search(r"(\w*Error|\w*Exception|AssertionError)", st.first_failure)
                if m3:
                    files_str = ", ".join(files_changed[:3]) or "desconocido"
                    strategy = f"Modificar {files_str} ({final[:120]})"
                    LN.record_error_pattern(m3.group(), task_type, strategy)
            except Exception as exc:
                logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)

    learned = _learn(st, user_text, final)
    checkpoint_id = ""
    if not plan and (st.edited or st.created) and st.snapshot_paths is not None:
        try:
            from smartorch.agent import checkpoints as CK
            checkpoint_id = CK.save(root, st) or ""
        except Exception as exc:
            logger.warning("[LOOP] _run: %s: %s", type(exc).__name__, exc)
            checkpoint_id = ""
    yield {"type": "done", "steps": steps, "model": model, "provider": st.provider, "elapsed": round(time.time() - started, 1),
           "tool_log": st.log, "final": final, "plan": plan, "effort": eff.name, "learned": learned,
           "critique": critique_result, "checkpoint": checkpoint_id,
           "prompt_tokens": st.budget.prompt if st.budget else 0,
           "completion_tokens": st.budget.completion if st.budget else 0}


def _project_files_cached(st: RunState) -> dict:
    """Cached project files via agent_context."""
    from smartorch.agent.agent_context import _project_files
    return _project_files(st)
