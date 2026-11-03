"""Eval de formatos de edición: ¿el modelo produce un `apply_patch` que se aplica bien?

Mide lo que de verdad importa con un modelo cloud: si la edición se aplica y el archivo
queda como se esperaba. No usa el bucle del agente: una sola llamada por caso, así el
resultado mide el formato del modelo y no la suerte del loop.

Uso (desde `server/`):

    python -m evals.edit_eval                 # todos los casos, esfuerzo normal
    python -m evals.edit_eval --case crear
    python -m evals.edit_eval --effort maximo # usa Pro si está configurado

Necesita un proveedor cloud configurado (web/CLI → Configuración cloud).
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from smartorch.agent import tools as T  # noqa: E402
from smartorch.core import effort as effort_mod  # noqa: E402
from smartorch.core import providers  # noqa: E402

PATCH_SPEC = [{
    "type": "function",
    "function": {
        "name": "apply_patch",
        "description": "Aplica un patch de texto con *** Begin Patch ... *** End Patch.",
        "parameters": {
            "type": "object",
            "properties": {"patch": {"type": "string"}},
            "required": ["patch"],
        },
    },
}]

CASES = [
    {
        "name": "crear",
        "files": {},
        "task": "Crea el archivo utils.py con una funcion sumar(a, b) que devuelva a + b, "
                "con un docstring corto. Usa apply_patch.",
        "checks": [("utils.py", ["def sumar", "return a + b"])],
    },
    {
        "name": "actualizar",
        "files": {"app.py": "def hola():\n    return 1\n"},
        "task": "En app.py cambia el valor de retorno de hola de 1 a 42. Usa apply_patch con contexto.",
        "checks": [("app.py", ["return 42"])],
    },
    {
        "name": "multi-archivo",
        "files": {"a.py": "VALOR = 1\n", "b.py": "OTRO = 1\n"},
        "task": "En a.py y b.py renombra la constante VALOR a TOTAL si existe; en b.py no hay VALOR, "
                "asi que solo cambia a.py. Usa un solo apply_patch.",
        "checks": [("a.py", ["TOTAL"]), ("b.py", ["OTRO = 1"])],
    },
    {
        "name": "borrar",
        "files": {"obsoleto.py": "print('viejo')\n", "main.py": "print('ok')\n"},
        "task": "Borra obsoleto.py y deja main.py intacto. Usa apply_patch.",
        "checks": [("main.py", ["print('ok')"])],
        "gone": ["obsoleto.py"],
    },
]


def _read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


def _files_block(files: dict[str, str]) -> str:
    if not files:
        return ""
    parts = ["\n\nContenido actual de los archivos:"]
    for rel, content in files.items():
        parts.append(f"\n--- {rel} ---\n{content}")
    return "".join(parts)


def run_case(case: dict, effort: str) -> dict:
    root = Path(tempfile.mkdtemp(prefix="so-eval-"))
    try:
        for rel, content in case["files"].items():
            (root / rel).write_text(content, encoding="utf-8")
        sb = T.Sandbox(str(root))
        effort_mod.use(effort)
        target = providers.cloud_target()
        if not target:
            raise SystemExit("No hay proveedor cloud configurado (web/CLI → Configuración cloud).")
        messages = [
            {"role": "system", "content": "Eres un editor de codigo. Responde SOLO llamando a la "
                                          "herramienta apply_patch con el patch completo. Copia el "
                                          "contexto exacto del archivo; no inventes valores."},
            {"role": "user", "content": case["task"] + _files_block(case["files"])},
        ]
        t0 = time.time()
        msg = providers.cloud_agent_chat(target, messages, PATCH_SPEC, 4096, effort=effort)
        elapsed = round(time.time() - t0, 1)
        calls = msg.get("tool_calls") or []
        if not calls:
            return {"case": case["name"], "ok": False, "detail": "sin tool_call", "elapsed": elapsed,
                    "provider": msg.get("_provider"), "model": msg.get("_model")}
        args = calls[0]["function"].get("arguments") or {}
        patch = args.get("patch", "") if isinstance(args, dict) else ""
        result = T.apply_patch(sb, patch)
        problems = []
        if not result.ok:
            problems.append(result.output[:160])
        for rel, needles in case["checks"]:
            text = _read(root, rel)
            for needle in needles:
                if needle not in text:
                    problems.append(f"{rel} no contiene {needle!r}")
        for rel in case.get("gone", []):
            if (root / rel).exists():
                problems.append(f"{rel} sigue existiendo")
        return {"case": case["name"], "ok": not problems, "detail": "; ".join(problems),
                "elapsed": elapsed, "provider": msg.get("_provider"), "model": msg.get("_model")}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Eval de edición con apply_patch")
    ap.add_argument("--case", help="solo este caso")
    ap.add_argument("--effort", default="normal", choices=["rapido", "normal", "maximo"])
    args = ap.parse_args()
    cases = [c for c in CASES if not args.case or c["name"] == args.case]
    if not cases:
        print("Caso desconocido. Disponibles:", ", ".join(c["name"] for c in CASES))
        return 2
    print(f"Eval de edición · esfuerzo={args.effort} · {len(cases)} caso(s)\n")
    results = []
    for case in cases:
        r = run_case(case, args.effort)
        results.append(r)
        mark = "OK  " if r["ok"] else "FALLA"
        detail = f" — {r['detail']}" if r["detail"] else ""
        print(f"[{mark}] {r['case']:<14} {r['elapsed']:>5}s  {r['provider']}/{r['model']}{detail}")
    ok = sum(1 for r in results if r["ok"])
    print(f"\n{ok}/{len(results)} casos correctos ({round(100 * ok / len(results))}%)")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
