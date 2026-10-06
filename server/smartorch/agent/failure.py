"""
Contexto "primero el fallo": de la salida de los tests saca QUE fallo y DONDE esta el codigo implicado.

Un humano arregla un bug mirando el traceback y la funcion que falla. Un modelo chico, si se lo dejamos descubrir,
se pierde (edita los tests, lee el archivo equivocado). Aqui el codigo hace esa parte y le entrega al modelo el
traceback y el codigo de la funcion implicada.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Optional

FRAME = re.compile(r'File "([^"]+)", line (\d+), in ([^\s]+)')
PYTEST_FRAME = re.compile(r"^([\w./\\:-]+\.py):(\d+): ", re.MULTILINE)
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)(test_[^/]*|[^/]*_test\.\w+)$")
SKIP_NAMES = {"<module>", "<lambda>", "<listcomp>", "<genexpr>", "setUp", "tearDown"}
NOT_CALLS = {"self", "cls", "print", "len", "range", "str", "int", "float", "list", "dict", "set", "tuple", "isinstance", "super"}
MAX_TRACE_CHARS = 1500


def _rel(root: Path, raw: str) -> Optional[str]:
    try:
        p = Path(raw)
        p = p if p.is_absolute() else (root / p)
        return p.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def _is_test(rel: str) -> bool:
    return bool(TEST_PATH.search(rel.lower()))


def _called_names(source_line: str) -> list[str]:
    """Nombres que se llaman en una linea de test: assertEqual(divide(6, 3), 2) -> ['assertEqual', 'divide']."""
    try:
        tree = ast.parse(source_line.strip())
    except SyntaxError:
        return re.findall(r"\b([A-Za-z_]\w*)\s*\(", source_line)
    names: list[str] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name and name not in names:
                names.append(name)
    return names


def implicated_symbols(output: str, root: Path, known: set[str], limit: int = 2) -> list[str]:
    """
    Funciones del proyecto (no de tests) implicadas en el fallo, mejores primero:
    1) frames del traceback fuera de los tests (la mas profunda primero);
    2) si el fallo es una aserción (no hay frame de codigo), lo que llama la linea del test que fallo.
    """
    root = Path(root)
    frames = []
    for raw, line, fn in FRAME.findall(output):
        rel = _rel(root, raw)
        if rel:
            frames.append((rel, int(line), fn))
    if not frames:  # formato de pytest
        for raw, line in PYTEST_FRAME.findall(output):
            rel = _rel(root, raw)
            if rel:
                frames.append((rel, int(line), ""))

    out: list[str] = []
    for rel, _, fn in reversed(frames):
        if not _is_test(rel) and fn and fn not in SKIP_NAMES and fn in known and fn not in out:
            out.append(fn)
    if len(out) < limit:
        for rel, line, _ in reversed(frames):
            if not _is_test(rel):
                continue
            try:
                text = (root / rel).read_text(encoding="utf-8", errors="replace").split("\n")[line - 1]
            except (OSError, IndexError):
                continue
            for name in _called_names(text):
                if name in known and name not in NOT_CALLS and not name.startswith(("assert", "test_")) and name not in out:
                    out.append(name)
            break  # la linea del test que fallo basta
    return out[:limit]


def trim_trace(output: str) -> str:
    """La parte util de la salida de los tests: desde el primer fallo, recortada."""
    start = max(output.find("FAIL:"), output.find("ERROR:"), 0)
    for marker in ("FAIL:", "ERROR:", "Traceback"):
        i = output.find(marker)
        if i != -1:
            start = i if start in (0, -1) else min(start, i)
    text = output[start:].strip()
    return text if len(text) <= MAX_TRACE_CHARS else text[:MAX_TRACE_CHARS] + "\n[... recortado]"
