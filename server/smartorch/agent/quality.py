"""Verificación automática de calidad tras edición."""
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from smartorch.agent import tools as T
from smartorch.agent.state import RunState
from smartorch.agent.agent_context import _targeted_test_files
from smartorch.core import experience


def _auto_verify(st: RunState, specs: list[dict], convo: list[dict], tag):
    """Tras editar, corre los tests relevantes y devuelve True si el modelo debe corregir."""
    if st.plan or not st.eff.run_tests or not st.edited or st.tests_fresh:
        return False
    if "run_tests" not in {s["function"]["name"] for s in specs} or T.detect_test_command(st.root) is None:
        return False

    targeted = _targeted_test_files(st.edited, st.root)
    ok = False
    output = ""
    if targeted:
        import uuid
        call_id = uuid.uuid4().hex[:10]
        ev_extra = {"agent": tag} if tag else {}
        yield {"type": "tool_call", "id": call_id, "name": "run_tests",
               "args": {"targeted": targeted}, "mutating": False, "needs_approval": False,
               "preview": f"pytest {' '.join(targeted)}", **ev_extra}
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            r = subprocess.run(
                [sys.executable, "-m", "pytest", *targeted, "-x", "-q", "--tb=short"],
                cwd=str(st.root), capture_output=True, text=True, timeout=60,
                encoding="utf-8", errors="replace", env=env,
            )
            ok = r.returncode == 0
            text = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
            if len(text) > 3000:
                text = "[... recortado]\n" + text[-3000:]
            verdict = "TESTS OK" if ok else "TESTS FALLARON"
            output = f"{verdict} — {' '.join(targeted)}\n{text or '(sin salida)'}"
            st.last_tests_ok = ok
            st.tests_fresh = True
        except Exception:
            targeted = []
            output = ""
        if targeted:
            yield {"type": "tool_result", "id": call_id, "name": "run_tests", "ok": ok, "output": output, **ev_extra}

    if not targeted:
        from smartorch.agent.execute import _execute
        result = yield from _execute(st, specs, "run_tests", {}, tag, 0)
        from smartorch.agent.parsing import _describe
        st.log.append(_describe("run_tests", {}) + ("" if result["ok"] else " — falló"))
        output = result["output"]
        ok = result["ok"]
    else:
        from smartorch.agent.parsing import _describe
        st.log.append(f"targeted_tests({', '.join(targeted)})" + ("" if ok else " — falló"))

    must_fix = (not ok) and st.last_tests_ok is False and st.repairs < st.eff.repair_attempts
    if must_fix:
        st.repairs += 1
        output += (f"\n→ Los tests fallan. Corrige el código con edit_file; los volveré a ejecutar al terminar "
                   f"(intento {st.repairs}/{st.eff.repair_attempts}).")
    convo.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "run_tests", "arguments": {}}}]})
    convo.append({"role": "tool", "content": output, "tool_name": "run_tests"})
    return must_fix


def _learn(st: RunState, user_text: str, final: str) -> bool:
    """Guarda la tarea como experiencia SOLO si se editó y los tests pasaron."""
    if st.plan or not st.edited or st.last_tests_ok is not True or st.approval == "readonly":
        return False
    files = sorted(e for e in st.edited if not e.startswith("replace_in_files:"))
    if not files:
        return False
    lesson = ""
    if st.first_failure:
        lesson = f"los tests fallaron con «{st.first_failure[:200]}» y se resolvió editando {', '.join(files[:4])}."
    return bool(_safe(experience.record, str(st.root), user_text, files, final or "", lesson))


def verify_edit_sanity(original: str, edited: str, intent: str = "") -> list[str]:
    """
    Verifica integridad de una edición usando AST — cero GPU, cero I/O.
    Detecta: funciones eliminadas, firmas cambiadas, imports borrados que siguen en uso.
    Returns lista de advertencias (vacía = OK).
    """
    import ast

    def _names(tree, node_type) -> dict[str, ast.AST]:
        return {n.name: n for n in ast.walk(tree)
                if isinstance(n, node_type)}

    def _imports(tree) -> set[str]:
        names: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names.update(a.asname or a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                names.update(a.asname or a.name for a in n.names)
        return names

    def _calls(tree) -> set[str]:
        return {n.func.id for n in ast.walk(tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}

    warnings: list[str] = []
    try:
        orig_tree = ast.parse(original)
        edit_tree = ast.parse(edited)
    except SyntaxError as e:
        return [f"SyntaxError en código editado: {e}"]

    # 1. Funciones eliminadas
    FuncDef = (ast.FunctionDef, ast.AsyncFunctionDef)
    orig_funcs = {n.name for n in ast.walk(orig_tree) if isinstance(n, FuncDef)}
    edit_funcs = {n.name for n in ast.walk(edit_tree) if isinstance(n, FuncDef)}
    dropped = orig_funcs - edit_funcs
    if dropped:
        warnings.append(f"Funciones eliminadas: {', '.join(sorted(dropped))}")

    # 2. Firmas cambiadas (solo funciones top-level)
    orig_top = _names(orig_tree, ast.FunctionDef) | _names(orig_tree, ast.AsyncFunctionDef)
    edit_top = _names(edit_tree, ast.FunctionDef) | _names(edit_tree, ast.AsyncFunctionDef)
    for name, node in orig_top.items():
        if name in edit_top:
            orig_args = [a.arg for a in node.args.args]
            edit_args = [a.arg for a in edit_top[name].args.args]
            if orig_args != edit_args:
                warnings.append(
                    f"Firma cambiada en '{name}': {orig_args} → {edit_args}"
                )

    # 3. Imports borrados que siguen usándose
    orig_imp = _imports(orig_tree)
    edit_imp = _imports(edit_tree)
    removed_imp = orig_imp - edit_imp
    edit_calls = _calls(edit_tree)
    broken = removed_imp & edit_calls
    if broken:
        warnings.append(f"Imports eliminados pero usados: {', '.join(sorted(broken))}")

    return warnings


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception:
        return None
