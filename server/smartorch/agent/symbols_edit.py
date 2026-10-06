"""
edit_function: reemplaza una funcion o metodo completo POR NOMBRE, usando el AST.

El punto donde mas falla un modelo chico al editar es copiar exactamente el texto viejo (old_text). Aqui no hace
falta: da el nombre y el codigo nuevo; el rango, la sangria y los decoradores los resuelve el codigo.
"""
from __future__ import annotations

import ast
import textwrap
from pathlib import Path


class SymbolEditError(Exception):
    """Peticion que no se puede cumplir; el mensaje dice como corregirla."""


def _functions(tree: ast.AST) -> dict[str, list[ast.AST]]:
    """qual ('Clase.metodo' o 'funcion') -> nodos; las duplicadas quedan agrupadas."""
    found: dict[str, list[ast.AST]] = {}

    def walk(body, prefix: str):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.setdefault(f"{prefix}{node.name}", []).append(node)
                walk(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}.")
    walk(tree.body, "")
    return found


def replace_function(path: Path, rel: str, name: str, new_code: str) -> tuple[str, str]:
    """(contenido actual, contenido nuevo) con la funcion `name` sustituida. No escribe nada."""
    if path.suffix != ".py" or not path.is_file():
        raise SymbolEditError(f"'{rel}' no es un archivo Python existente; edit_function solo cambia funciones de Python.")
    if not (new_code or "").strip():
        raise SymbolEditError("new_code no puede estar vacío: escribe la función completa, empezando por def.")
    current = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(current)
    except SyntaxError as e:
        raise SymbolEditError(f"{rel} tiene un error de sintaxis ({e.msg}) y no se puede analizar.") from e

    wanted = (name or "").strip()
    funcs = _functions(tree)
    matches = funcs.get(wanted) or [n for q, ns in funcs.items() if q.split(".")[-1] == wanted for n in ns]
    quals = [q for q, ns in funcs.items() if q == wanted or q.split(".")[-1] == wanted]
    if not matches:
        known = ", ".join(sorted(funcs)[:15]) or "ninguna"
        raise SymbolEditError(f"No hay una función «{wanted}» en {rel}. Funciones que sí hay: {known}.")
    if len(matches) > 1:
        raise SymbolEditError(f"«{wanted}» aparece más de una vez en {rel} ({', '.join(quals)}). Indica el nombre completo, p. ej. «Clase.metodo».")

    node = matches[0]
    short = node.name
    try:
        block = ast.parse(textwrap.dedent(new_code).strip("\n"))
    except SyntaxError as e:
        raise SymbolEditError(f"El código nuevo tiene un error de sintaxis: {e.msg} (línea {e.lineno}).") from e
    defs = [n for n in block.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if len(defs) != 1 or len(block.body) != 1 or defs[0].name != short:
        raise SymbolEditError(f"new_code debe contener SOLO la función «{short}» completa (def {short}(...): ...), sin otras definiciones.")

    start = min([node.lineno] + [d.lineno for d in node.decorator_list])
    lines = current.split("\n")
    indent = " " * node.col_offset
    body = textwrap.indent(textwrap.dedent(new_code).strip("\n"), indent)
    updated = "\n".join(lines[:start - 1] + body.split("\n") + lines[node.end_lineno:])
    try:
        ast.parse(updated)
    except SyntaxError as e:  # no deberia pasar; si pasa, no se escribe un archivo roto
        raise SymbolEditError(f"No pude insertar la función de forma segura: {e.msg}.") from e
    return current, updated
