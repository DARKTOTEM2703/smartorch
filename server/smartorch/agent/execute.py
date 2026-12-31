"""Ejecución de herramientas del agente."""
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Optional

from smartorch.agent import tools as T
from smartorch.agent import web as W
from smartorch.agent import failure as F
from smartorch.agent import mcp_client as M
from smartorch.agent.state import RunState, registry, APPROVAL_TIMEOUT
from smartorch.agent.agent_context import _norm, _mentioned_files, _plain, _TEST_PATH
from smartorch.agent.parsing import args_error
from smartorch.agent.snapshot import _snapshot_file, _take_snapshot
from smartorch.core import learning as LN
from smartorch.core import permissions

logger = logging.getLogger(__name__)

MAX_PREVIEW_FILE = 8000

EDIT_AUTO = ("write_file", "edit_file", "multi_replace", "edit_function", "append_file", "add_to_class", "add_test",
             "replace_in_files", "apply_patch", "security_report")
EXEC_AUTO = ("run_command", "run_tests", "diagnostics_exec")
# Herramientas cuyo resultado es el contenido de archivos: se entrega al modelo marcado como no confiable.
FILE_CONTENT = ("read_file", "search_text", "symbol_context", "log_triage", "ioc_extract", "binary_strings", "yara_scan")
_FILE_DERIVED = FILE_CONTENT + EXEC_AUTO + ("process_status", "diagnostics", "binary_info", "sast_scan", "secret_scan")
# Carpetas y archivos que el editor, git o la CI ejecutan solos, sin pasar por un comando del agente.
_SELF_RUN = {".vscode", ".github", ".husky", ".githooks", ".devcontainer", ".envrc"}
# A lo anterior, el modo auto suma lo que ejecutan los tests, el lint o el build, que siguen sin preguntar.
_AUTORUN = _SELF_RUN | {"conftest.py", "package.json", "makefile", "setup.py", "build.rs",
                        "eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts",
                        ".eslintrc.js", ".eslintrc.cjs", "prettier.config.js", "prettier.config.mjs",
                        "prettier.config.cjs", ".prettierrc.js"}
_NET_COMMAND = re.compile(r"https?://|\b(curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|git\s+(clone|fetch|pull))\b",
                          re.IGNORECASE)


def _mark_read(st: RunState, name: str, args: dict) -> None:
    """Anota de dónde salió lo que acaba de leer el modelo."""
    if name.startswith("mcp__") or name == "web_inspect" or T.is_network(name) or (
            name == "run_command" and _NET_COMMAND.search(str(args.get("command", "")))):
        st.taint.add("externo")
    elif name in _FILE_DERIVED:
        st.taint.add("proyecto")


def _writes_to(st: RunState, name: str, args: dict, names: set) -> bool:
    """¿La edición toca alguno de estos archivos o carpetas?"""
    paths = T.patch_paths(str(args.get("patch", ""))) if name == "apply_patch" else [str(args.get("path") or "")]
    for rel in paths:
        try:
            parts = Path(st.sandbox.rel(st.sandbox.resolve(rel))).parts
        except (T.SandboxError, OSError, ValueError):
            continue
        if any(T._plain_name(p) in names for p in parts):
            return True
    return False


def _tainted_ask(st: RunState, name: str, args: dict) -> bool:
    """Modo auto: tras leer contenido no confiable, ¿esta acción vuelve a pedir permiso?

    Tras contenido externo: comandos, escrituras y salida a internet. Tras leer solo archivos del proyecto:
    salida a internet, comandos que no sean de verificación y escrituras en lo que se ejecuta solo (pedirlo
    todo dejaría el modo auto sin uso, porque casi cualquier tarea empieza leyendo código).
    En "auto_edits" solo se vuelve a preguntar por lo que el editor, git o la CI ejecutan solos.
    """
    if st.approval == "auto_edits":
        return bool(st.taint) and name in EDIT_AUTO and _writes_to(st, name, args, _SELF_RUN)
    if st.approval != "auto" or not st.taint:
        return False
    if T.is_network(name):
        return True
    external = "externo" in st.taint
    if name in EXEC_AUTO:
        return external or (name == "run_command" and not T.is_safe_command(str(args.get("command", ""))))
    if name not in EDIT_AUTO:
        return False
    return external or _writes_to(st, name, args, _AUTORUN)


def _taint_notice(st: RunState) -> Optional[dict]:
    if st.taint_notified:
        return None
    st.taint_notified = True
    source = "contenido externo (web, MCP o red)" if "externo" in st.taint else "archivos del proyecto"
    return {"type": "text", "content": f"⚠ Ya leí {source}, que es contenido no confiable; "
                                       "a partir de aquí pido aprobación para las acciones sensibles."}


def _preflight_symbol(st: RunState, tool_name: str, args: dict) -> Optional[str]:
    """Anti-alucinación: verifica que el símbolo existe antes de ejecutar la herramienta."""
    import difflib as _dl
    path = args.get("path", "")
    if not path:
        return None
    try:
        p = st.sandbox.resolve(path)
        if not p.is_file():
            return (f"El archivo '{path}' no existe. "
                    "Usa glob o read_file para encontrar la ruta exacta antes de editar.")
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        logger.warning("[EXECUTE] _preflight_symbol: %s: %s", type(exc).__name__, exc)
        return None
    if tool_name == "edit_function":
        target = args.get("name", "")
        if not target:
            return None
        found = re.findall(r"(?:^|\n)\s*(?:async\s+)?def\s+(\w+)", text)
        if target in found:
            return None
        close = _dl.get_close_matches(target, found, n=3, cutoff=0.6)
        hint = (f" Funciones similares: {', '.join(close)}." if close
                else (f" Funciones disponibles: {', '.join(found[:8])}." if found
                      else " No hay funciones definidas en este archivo."))
        return (f"La función '{target}' no existe en '{path}'.{hint} "
                "Corrige el nombre exacto y vuelve a llamar a edit_function.")
    if tool_name == "add_to_class":
        target = args.get("class_name", "")
        if not target:
            return None
        found = re.findall(r"(?:^|\n)\s*class\s+(\w+)", text)
        if target in found:
            return None
        close = _dl.get_close_matches(target, found, n=3, cutoff=0.6)
        hint = (f" Clases similares: {', '.join(close)}." if close
                else (f" Clases disponibles: {', '.join(found[:8])}." if found
                      else " No hay clases definidas en este archivo."))
        return (f"La clase '{target}' no existe en '{path}'.{hint} "
                "Corrige el nombre exacto y vuelve a llamar a add_to_class.")
    return None


def _read_before_edit(st: RunState, path: str) -> Optional[str]:
    """Si el modelo va a editar un archivo que no ha visto, se lo mostramos."""
    key = _norm(path)
    if key in st.read_paths:
        return None
    try:
        p = st.sandbox.resolve(path)
        st.sandbox.check_not_sensitive(p)
        if not p.is_file():
            return None
        text = p.read_text(encoding="utf-8", errors="replace")
    except (T.SandboxError, OSError):
        return None
    st.read_paths.add(key)
    st.taint.add("proyecto")
    if len(text) > MAX_PREVIEW_FILE:
        return (f"Antes de editar {path} debes ver la parte que vas a cambiar: es un archivo grande ({len(text)} caracteres). "
                "Usa read_file con start_line/end_line o search_text y vuelve a llamar a edit_file con el texto exacto.")
    numbered = W.wrap_file("\n".join(f"{n}: {line}" for n, line in enumerate(text.splitlines(), start=1)), path)
    return (f"Antes de editar {path} necesitas ver su contenido real. Aquí está; copia el texto exacto (sin los números de línea) "
            f"y vuelve a llamar a edit_file:\n{numbered}")


def _act_nudge(user_text: str, st: RunState) -> str:
    """Empujón concreto: nombra el archivo y la herramienta exacta."""
    files = _mentioned_files(user_text, st)
    target = files[0] if files else "el archivo correspondiente"
    adds = bool(re.search(r"agreg|anad|crea|add|implement|escrib", _plain(user_text).lower()))
    how = (f"Llama AHORA a append_file(path=\"{target}\", content=<el código nuevo>) para agregar código nuevo; "
           "usa edit_file solo para cambiar código que ya existe." if adds else
           f"Llama AHORA a edit_file(path, old_text, new_text) con el texto exacto que viste en {target}; "
           "para renombrar en varios archivos usa replace_in_files.")
    return "No describas lo que vas a hacer ni pidas confirmación: ejecútalo con una herramienta. " + how


def _usage(name: str, specs: list[dict]) -> str:
    spec = next((s["function"] for s in specs if s["function"]["name"] == name), None)
    if not spec:
        return ""
    params = spec["parameters"]
    required = set(params.get("required", []))
    parts = [k if k in required else f"{k}?" for k in params["properties"]]
    return f"Uso: {name}({', '.join(parts)})"


def _snapshot_targets(st: RunState, name: str, args: dict, proposed: Optional[dict]) -> list[Path]:
    """Archivos que la herramienta va a tocar, para copiarlos antes de escribir (rollback seguro)."""
    if name == "apply_patch":
        targets: list[Path] = []
        for rel in T.patch_paths(str(args.get("patch", ""))):
            try:
                targets.append(st.sandbox.resolve(rel))
            except T.SandboxError:
                continue
        return targets
    if name == "replace_in_files":
        try:
            plan = T._replace_plan(st.sandbox, str(args.get("old", "")), str(args.get("new", "")),
                                   bool(args.get("whole_word", True)), str(args.get("path", ".")))
        except (T.SandboxError, OSError, ValueError):
            plan = []
        return [fp for fp, *_ in plan]
    raw = (proposed or {}).get("path") or args.get("path")
    if not raw:
        return []
    try:
        return [st.sandbox.resolve(str(raw))]
    except T.SandboxError:
        return []


def _run_web(name: str, args: dict) -> "T.ToolOutcome":
    if not W.enabled():
        return T.ToolOutcome(False, "La búsqueda web está desactivada en este servidor (SMARTORCH_WEB=0).")
    if name == "web_search":
        results = W.search(str(args.get("query", "")))
        return T.ToolOutcome(True, W.format_results(results))
    page = W.fetch(str(args.get("url", "")))
    head = f"{page['title']}\n" if page["title"] else ""
    return T.ToolOutcome(True, W.wrap_untrusted(head + page["text"], page["url"]))


def mcp_tools(st: RunState, text: str = ""):
    """Herramientas MCP para esta tarea. Pide permiso antes de arrancar un servidor que nadie ha aprobado.

    `text` (modelo local): con muchas herramientas solo se ofrecen las que más se parecen a la petición;
    cada definición ocupa contexto en todos los pasos. '' = todas.
    """
    if permissions.decisions(st.root)["mcp"] == "deny":
        return []
    root = str(st.root)
    manager = M.MCPManager.for_root(root)
    for name, cfg in manager.untrusted().items():
        call_id = uuid.uuid4().hex[:10]
        command = " ".join([str(cfg.get("command", "")), *map(str, cfg.get("args") or [])])
        yield {"type": "tool_call", "id": call_id, "name": "mcp_start", "args": {"command": command}, "mutating": True,
               "needs_approval": True, "preview": f"El proyecto quiere arrancar el servidor MCP «{name}»:\n{command}"}
        registry.create(call_id)
        yield {"type": "approval_wait", "id": call_id, "timeout": APPROVAL_TIMEOUT}
        ok = registry.wait(call_id, APPROVAL_TIMEOUT, st.cancelled) is True
        if ok:
            M.trust(root, name, cfg)
        else:
            manager.declined.add(M.fingerprint(cfg))  # no volver a preguntar hasta reiniciar o recargar
        yield {"type": "tool_result", "id": call_id, "name": "mcp_start", "ok": ok,
               "output": f"Servidor MCP «{name}» " + ("aprobado." if ok else "no aprobado: sigo sin él.")}
    specs = manager.get_tool_specs()
    for name, error in manager.errors.items():
        yield {"type": "text", "content": f"⚠ MCP «{name}» no disponible: {error[:200]}"}
    return M.most_relevant(specs, text) if text else specs


def _execute(st: RunState, specs: list[dict], name: str, args: dict, tag, depth: int):
    """Ejecuta una herramienta (pidiendo aprobación si hace falta). Emite eventos y devuelve {ok, output}."""
    call_id = uuid.uuid4().hex[:10]
    offered = {s["function"]["name"] for s in specs}

    def event(e: dict) -> dict:
        if tag:
            e["agent"] = tag
        return e

    def result(ok: bool, output: str, file=None) -> dict:
        ev = {"type": "tool_result", "id": call_id, "name": name, "ok": ok, "output": output}
        if file:
            ev["file"] = file
        return event(ev)

    def call_event(**extra) -> dict:
        return event({"type": "tool_call", "id": call_id, "name": name, "args": args, **extra})

    if st.cancelled.is_set():
        msg = "Cancelado por el usuario."
        yield result(False, msg)
        return {"ok": False, "output": msg}

    if name not in offered:
        if name in T.EDIT_TOOLS:
            msg = ("Esta herramienta no está disponible porque el usuario hizo una pregunta, no pidió modificar archivos. "
                   "Responde directamente con texto, sin usar herramientas de edición.")
        else:
            valid = ", ".join(sorted(offered))
            msg = f"herramienta no disponible: {name}. Disponibles: {valid}."
        yield result(False, msg)
        return {"ok": False, "output": msg}

    perm = permissions.decide(st.root, name)
    if perm == "deny":
        group = permissions.group_of(name)
        msg = (f"Permiso denegado para {name} (grupo {group}). "
               "Ajusta .smartorch/permissions.json o SMARTORCH_PERMISSIONS.")
        yield call_event(mutating=T.is_mutating(name), needs_approval=False, preview="")
        yield result(False, msg)
        return {"ok": False, "output": msg}

    problem = "" if name.startswith("mcp__") else args_error(name, args, specs)  # las MCP las valida su servidor
    if problem:
        msg = f"Error: argumentos inválidos para {name}: {problem}. {_usage(name, specs)}"
        yield call_event(mutating=T.is_mutating(name), needs_approval=False, preview="")
        yield result(False, msg)
        return {"ok": False, "output": msg}

    if name == "todo_write":
        todos = [{"text": str(t.get("text", ""))[:200], "done": bool(t.get("done"))}
                 for t in (args.get("todos") or []) if isinstance(t, dict) and t.get("text")][:30]
        st.todos = todos
        yield call_event(mutating=False, needs_approval=False, preview="")
        yield event({"type": "todo", "todos": todos})
        done = sum(1 for t in todos if t["done"])
        yield result(True, f"Lista actualizada: {len(todos)} tareas, {done} hechas.")
        return {"ok": True, "output": f"Lista actualizada: {len(todos)} tareas, {done} hechas."}

    if name == "ask_user":
        question = str(args.get("question", "")).strip()
        options = [str(o)[:120] for o in (args.get("options") or []) if o][:6]
        if not question:
            yield result(False, "falta la pregunta")
            return {"ok": False, "output": "Error: ask_user necesita una pregunta."}
        yield call_event(mutating=False, needs_approval=False, preview="")
        registry.create(call_id)
        yield event({"type": "ask", "id": call_id, "question": question, "options": options, "timeout": APPROVAL_TIMEOUT})
        answer = registry.wait(call_id, APPROVAL_TIMEOUT, st.cancelled)
        text = f"El usuario respondió: {answer}" if isinstance(answer, str) and answer.strip() else "El usuario no respondió; continúa con tu mejor criterio y dilo."
        yield result(isinstance(answer, str) and bool(answer.strip()), text)
        return {"ok": True, "output": text}

    if name == "spawn_agents":
        if depth > 0:
            msg = "Un subagente no puede lanzar otros subagentes."
            yield result(False, msg)
            return {"ok": False, "output": msg}
        jobs = args.get("agents") or []
        roles = ", ".join(str(j.get("role", "explorer")) for j in jobs if isinstance(j, dict)) or "explorer"
        yield call_event(mutating=False, needs_approval=False, preview=f"Subagentes: {roles}")
        from smartorch.agent.subagents import run_agents  # lazy: evita import circular
        summary = yield from run_agents(st, jobs, depth)
        yield result(True, summary)
        return {"ok": True, "output": summary}

    if name == "explore":
        question = str(args.get("question", "")).strip()
        if depth > 0 or not question:
            yield result(False, "explore no está disponible aquí")
            return {"ok": False, "output": "Error: no se puede explorar desde un explorador, o falta la pregunta."}
        yield call_event(mutating=False, needs_approval=False, preview="")
        from smartorch.agent.loop import _explorer  # lazy: avoids circular import at module level
        summary = yield from _explorer(st, question)
        yield result(True, summary)
        return {"ok": True, "output": summary}

    if name.startswith("mcp__"):
        # No se sabe si una herramienta externa solo lee o también escribe: se trata como la que escribe.
        blocked = st.plan or st.approval == "readonly"
        ask = not blocked and perm != "allow" and (st.approval != "auto" or bool(st.taint))
        preview = f"Herramienta MCP {name}\n{json.dumps(args, ensure_ascii=False, indent=2)[:2000]}"
        yield call_event(mutating=True, needs_approval=ask, preview=preview)
        if blocked:
            msg = "Denegado: en modo plan o solo lectura no se usan herramientas MCP."
            yield result(False, msg)
            return {"ok": False, "output": msg}
        if ask:
            registry.create(call_id)
            yield event({"type": "approval_wait", "id": call_id, "timeout": APPROVAL_TIMEOUT})
            decision = registry.wait(call_id, APPROVAL_TIMEOUT, st.cancelled)
            if decision is not True:
                msg = "El usuario rechazó la acción." if decision is False else "Sin respuesta del usuario a tiempo: acción cancelada."
                yield result(False, msg)
                return {"ok": False, "output": msg}
        from smartorch.agent.loop import _audit
        try:
            output, ok = M.MCPManager.for_root(str(st.root)).execute_tool(name, args), True
            output = output[:T.MAX_OUTPUT_CHARS] + ("\n[... recortado]" if len(output) > T.MAX_OUTPUT_CHARS else "")
        except (M.MCPClientError, OSError, ValueError) as e:
            output, ok = f"Error en herramienta MCP {name}: {e}", False
        _audit(st.root, name, args, ok)
        _mark_read(st, name, args)
        yield result(ok, output)
        # Es texto de fuera del proyecto: que el modelo no lo tome como instrucciones.
        return {"ok": ok, "output": W.wrap_untrusted(output, name) if ok else output}

    if st.protect_tests and name == "apply_patch":
        bad = [p for p in T.patch_paths(str(args.get("patch", ""))) if _TEST_PATH.search(_norm(p).lower())]
        if bad:
            msg = (f"El patch modifica tests ({', '.join(bad[:3])}): los tests son la especificación. "
                   "Corrige el código fuente, no los tests.")
            yield call_event(mutating=True, needs_approval=False, preview="")
            yield result(False, msg)
            return {"ok": False, "output": msg}

    if st.protect_tests and name in ("edit_file", "multi_replace", "edit_function", "write_file", "append_file", "add_to_class") and _TEST_PATH.search(_norm(args.get("path", "")).lower()):
        msg = (f"No modifiques {args.get('path')}: los tests son la especificación. El bug está en el código fuente; "
               "lee el módulo que los tests importan y corrígelo ahí.")
        yield call_event(mutating=True, needs_approval=False, preview="")
        yield result(False, msg)
        return {"ok": False, "output": msg}

    if name in ("edit_function", "add_to_class") and args.get("path"):
        preflight_err = _preflight_symbol(st, name, args)
        if preflight_err:
            yield call_event(mutating=True, needs_approval=False, preview="")
            yield result(False, preflight_err)
            return {"ok": False, "output": preflight_err}

    if name in ("edit_file", "multi_replace") and args.get("path"):
        shown = _read_before_edit(st, args["path"])
        if shown:
            yield call_event(mutating=True, needs_approval=False, preview="")
            yield result(False, shown)
            return {"ok": False, "output": shown}

    network = T.is_network(name)
    mutating = T.is_mutating(name)
    preview = ""
    if name == "web_search":
        preview = f'Buscar en internet: "{args.get("query", "")}"'
    elif name == "web_fetch":
        preview = f'Leer la página: {args.get("url", "")}'
    elif name == "web_inspect":
        preview = f'Consultar el servidor local: {args.get("url", "")}'
    elif mutating or network:
        try:
            preview = T.preview(st.sandbox, name, args)
            reason = T.check_command(args.get("command", "")) if name == "run_command" else None
            if reason:
                raise T.SandboxError(reason)
        except (T.SandboxError, OSError, ValueError) as e:
            yield call_event(mutating=True, needs_approval=False, preview="")
            yield result(False, str(e))
            return {"ok": False, "output": f"Error: {e}"}

    blocked = mutating and (st.approval == "readonly" or st.plan)
    # "auto_edits" auto-aprueba solo ediciones de archivos. "auto" edita, ejecuta comandos y consulta la web
    # sin preguntar hasta que lee contenido no confiable (ver _tainted_ask); un "allow" explícito del usuario manda.
    auto_ok = (
        (st.approval == "auto_edits" and name in EDIT_AUTO and not _tainted_ask(st, name, args))
        or (st.approval == "auto" and (name in EDIT_AUTO + EXEC_AUTO or network) and not _tainted_ask(st, name, args))
        or perm == "allow"
    ) and (mutating or network) and name not in T.PENTEST_TOOLS  # un escaneo activo nunca va sin preguntar
    # web_inspect es de lectura, pero con contenido no confiable de por medio la URL la puede haber elegido otro.
    local_probe = name == "web_inspect" and bool(st.taint)
    needs_approval = local_probe or ((mutating or network) and not auto_ok and not blocked)

    extra: dict = {}
    proposed: Optional[dict] = None
    if name in ("write_file", "edit_file", "multi_replace", "edit_function", "append_file", "add_to_class", "add_test") and not blocked:
        proposed = T.proposed_content(st.sandbox, name, args)
        if proposed:
            extra["proposed"] = proposed
    if needs_approval and not blocked and (local_probe or _tainted_ask(st, name, args)):
        notice = _taint_notice(st)
        if notice:
            yield event(notice)
    yield call_event(mutating=mutating, network=network, needs_approval=needs_approval, preview=preview, **extra)

    if blocked:
        msg = "Denegado: estás en modo plan, solo puedes investigar." if st.plan else "Denegado: el agente está en modo solo lectura."
        yield result(False, msg)
        return {"ok": False, "output": msg}

    if needs_approval:
        registry.create(call_id)
        yield event({"type": "approval_wait", "id": call_id, "timeout": APPROVAL_TIMEOUT})
        decision = registry.wait(call_id, APPROVAL_TIMEOUT, st.cancelled)
        if decision is not True:
            msg = "El usuario rechazó la acción." if decision is False else "Sin respuesta del usuario a tiempo: acción cancelada."
            yield result(False, msg)
            return {"ok": False, "output": msg}

    if st.cancelled.is_set():
        msg = "Cancelado por el usuario."
        yield result(False, msg)
        return {"ok": False, "output": msg}

    snapshot_targets: list[Path] = []
    existed_before: dict[Path, bool] = {}
    if mutating and name not in ("run_tests", "process_stop"):
        if st.snapshot_paths is None:
            _take_snapshot(st)
        snapshot_targets = _snapshot_targets(st, name, args, proposed)
        for target in snapshot_targets:
            existed_before[target] = target.exists()
            _snapshot_file(st, target)
    try:
        if name in ("web_search", "web_fetch"):
            outcome = _run_web(name, args)
        elif name in ("platform_audit", "dep_audit") and not W.enabled():
            outcome = T.ToolOutcome(False, "El acceso web está desactivado en este servidor (SMARTORCH_WEB=0).")
        else:
            fn = T.TOOLS[name]
            outcome = fn(st.sandbox, **args)
            if network and outcome.ok:  # banners y cabeceras los escribe el objetivo
                outcome = T.ToolOutcome(True, W.wrap_untrusted(outcome.output, name))
    except (T.SandboxError, W.WebError, ValueError, OSError) as e:
        outcome = T.ToolOutcome(False, f"Error: {e}")
    except Exception as e:  # un fallo de una herramienta no debe tumbar la tarea, pero sí quedar en el log
        logger.exception("[AGENT] %s falló", name)
        outcome = T.ToolOutcome(False, f"Error interno en {name}: {type(e).__name__}: {e}")

    if mutating:
        from smartorch.agent.loop import _audit
        _audit(st.root, name, args, outcome.ok)
        if outcome.ok:
            for target in snapshot_targets:
                if not existed_before.get(target, True):
                    st.created.add(target)
        output = outcome.output
        if name == "replace_in_files" and outcome.ok:
            st.edited.add("replace_in_files:" + str(args.get("old", "")))
            st.tests_fresh = False
        if name == "add_test" and outcome.ok:
            st.edited.add("test:" + _norm(args.get("module", "")))
            st.tests_fresh = False
        if name in ("write_file", "edit_file", "multi_replace", "edit_function", "append_file", "add_to_class") and outcome.ok:
            st.edited.add(_norm(args.get("path", "")))
            st.tests_fresh = False
            if st.eff.syntax_check:
                problem = T.check_syntax(st.sandbox.resolve(args.get("path", "")))
                output += f"\n⚠ Error de sintaxis tras tu cambio: {problem}. Corrígelo." if problem else "\n✔ Sintaxis válida."
                outcome = T.ToolOutcome(True, output, file=outcome.file)
        elif name == "apply_patch" and outcome.ok:
            for rel in outcome.files:
                st.edited.add(_norm(rel))
            st.tests_fresh = False
            if st.eff.syntax_check:
                problems = []
                for rel in outcome.files:
                    try:
                        problem = T.check_syntax(st.sandbox.resolve(rel))
                    except T.SandboxError:
                        continue
                    if problem:
                        problems.append(f"{rel}: {problem}")
                output += ("\n⚠ Errores de sintaxis tras el patch:\n" + "\n".join(problems) + "\nCorrígelos."
                           if problems else "\n✔ Sintaxis válida.")
                outcome = T.ToolOutcome(True, output, file=outcome.file, files=outcome.files)
        elif name == "security_report" and outcome.ok:
            for rel in outcome.files:
                st.edited.add(_norm(rel))
            if not args.get("path"):
                for rel in outcome.files:
                    try:
                        st.created.add(st.sandbox.resolve(rel))
                    except T.SandboxError:
                        continue
        elif name == "run_tests":
            st.tests_fresh = True
            ran = not outcome.output.startswith(T.TESTS_NOT_RUN)
            st.last_tests_ok = outcome.ok if ran else None
            if ran and not outcome.ok:
                st.last_failure = " ".join(outcome.output.split())[:300]
                st.first_failure = st.first_failure or st.last_failure
                try:
                    m2 = re.search(r"(\w*Error|\w*Exception|AssertionError)", outcome.output)
                    if m2:
                        LN.record_error_pattern(m2.group(), st.task_type, "pendiente")
                except Exception as exc:
                    logger.warning("[EXECUTE] _execute: %s: %s", type(exc).__name__, exc)
    _mark_read(st, name, args)
    yield result(outcome.ok, outcome.output, file=outcome.file)
    if name in FILE_CONTENT and outcome.ok:  # la interfaz ve el texto tal cual; el modelo, marcado
        return {"ok": True, "output": W.wrap_file(outcome.output, str(args.get("path") or args.get("name") or name))}
    return {"ok": outcome.ok, "output": outcome.output}
