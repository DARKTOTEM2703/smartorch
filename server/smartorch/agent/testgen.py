"""
add_test: escribe un test para una funcion de forma determinista.

Un modelo chico sabe QUE quiere comprobar («power(2, 3) == 8») pero se equivoca en el COMO: pega el test en el
archivo equivocado, olvida importar la funcion, repite una clase o rompe la sangria. Aqui el modelo solo aporta
las comprobaciones; el sitio, el import, la clase y la sangria los resuelve el codigo.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

SKELETON = '''import unittest

from {dotted} import {function}


class {cls}(unittest.TestCase):
{method}


if __name__ == "__main__":
    unittest.main()
'''


class TestGenError(Exception):
    """Peticion que no se puede cumplir; el mensaje dice como corregirla."""


def _dotted(module_rel: str) -> str:
    return Path(module_rel).with_suffix("").as_posix().replace("/", ".")


def test_file_for(root: Path, module_rel: str) -> Path:
    """El archivo de tests del modulo (tests/test_x.py, test_x.py, x_test.py...) o el que se debe crear."""
    stem = Path(module_rel).stem
    folder = Path(module_rel).parent
    candidates = [root / "tests" / f"test_{stem}.py", root / "test" / f"test_{stem}.py",
                  root / folder / f"test_{stem}.py", root / folder / f"{stem}_test.py",
                  root / "tests" / f"{stem}_test.py"]
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0] if (root / "tests").is_dir() else root / folder / f"test_{stem}.py"


def _plain_expression(text: str) -> str:
    """«assert x == 1» y «self.assertEqual(x, 1)» → «x == 1». Envolver un assert en otro da un test que siempre falla."""
    text = re.sub(r"^assert\s+", "", text.strip())
    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        return text
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not node.keywords:
        args = [ast.unparse(a) for a in node.args]
        kind = node.func.attr
        if kind in ("assertEqual", "assertEquals") and len(args) >= 2:
            return f"{args[0]} == {args[1]}"
        if kind == "assertTrue" and args:
            return args[0]
        if kind == "assertFalse" and args:
            return f"not ({args[0]})"
    return text


def _assertion_lines(function: str, assertions: list[str], style: str) -> list[str]:
    """«power(2, 3) == 8» -> self.assertEqual(power(2, 3), 8) (unittest) o assert ... (pytest)."""
    if isinstance(assertions, str):
        assertions = [assertions]
    clean = [a.strip() for a in (assertions or []) if isinstance(a, str) and a.strip()]
    if not clean:
        raise TestGenError("assertions necesita al menos una comprobación, p. ej. [\"power(2, 3) == 8\"].")
    out: list[str] = []
    for text in map(_plain_expression, clean):
        try:
            node = ast.parse(text, mode="eval").body
        except SyntaxError as e:
            raise TestGenError(f"La comprobación «{text}» no es una expresión de Python válida: {e.msg}.") from e
        if not any(isinstance(n, ast.Name) and n.id == function for n in ast.walk(node)):
            raise TestGenError(f"La comprobación «{text}» no llama a {function}(...). Cada una debe usar la función que se prueba.")
        if style == "pytest":
            out.append(f"assert {ast.unparse(node)}")
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
            out.append(f"self.assertEqual({ast.unparse(node.left)}, {ast.unparse(node.comparators[0])})")
        else:
            out.append(f"self.assertTrue({ast.unparse(node)})")
    return out


def _unique(name: str, taken: set[str]) -> str:
    if name not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def _with_import(text: str, dotted: str, function: str) -> str:
    """Garantiza `from <dotted> import <function>`: amplia el import existente o agrega uno."""
    tree = ast.parse(text)
    lines = text.split("\n")
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == dotted and node.level == 0:
            names = [a.name if not a.asname else f"{a.name} as {a.asname}" for a in node.names]
            if "*" in names or function in names:
                return text
            new = f"from {dotted} import {', '.join(sorted(set(names + [function])))}"
            return "\n".join(lines[:node.lineno - 1] + [new] + lines[node.end_lineno:])
    new = f"from {dotted} import {function}"
    last = max((n.end_lineno for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))), default=0)
    if last == 0:  # sin imports: despues de la docstring, si la hay
        first = tree.body[0] if tree.body else None
        last = first.end_lineno if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) else 0
    return "\n".join(lines[:last] + ([""] if last and last == len(lines) else []) + [new] + lines[last:])


def build(root: Path, module_rel: str, function: str, assertions: list[str]) -> tuple[Path, str, str]:
    """(archivo de tests, contenido actual, contenido nuevo). No escribe nada."""
    module_path = root / module_rel
    if not module_path.is_file() or module_path.suffix != ".py":
        raise TestGenError(f"'{module_rel}' no es un módulo Python existente; indica la ruta del módulo que contiene {function}, p. ej. «calc.py».")
    try:
        mod_tree = ast.parse(module_path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError as e:
        raise TestGenError(f"{module_rel} tiene un error de sintaxis ({e.msg}); corrígelo antes de probarlo.") from e
    if not re.fullmatch(r"[A-Za-z_]\w*", function or ""):
        raise TestGenError("function debe ser el nombre de la función, p. ej. «power».")
    if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == function for n in mod_tree.body):
        raise TestGenError(f"No hay una función «{function}» en {module_rel}. Agrégala primero con append_file(path=\"{module_rel}\", content=\"def {function}(...): ...\") y después su test.")

    dotted = _dotted(module_rel)
    path = test_file_for(root, module_rel)
    current = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    base = f"test_{function}"

    if not current.strip():
        method = "\n".join("    " + l if l else l for l in
                           [f"def {base}(self):"] + ["    " + a for a in _assertion_lines(function, assertions, "unittest")])
        cls = "".join(p.capitalize() for p in Path(module_rel).stem.split("_")) + "Tests"
        return path, current, SKELETON.format(dotted=dotted, function=function, cls=cls, method=method)

    try:
        tree = ast.parse(current)
    except SyntaxError as e:
        raise TestGenError(f"{path.name} tiene un error de sintaxis ({e.msg}); corrígelo antes de agregarle tests.") from e

    def is_testcase(c: ast.ClassDef) -> bool:
        return any((isinstance(b, ast.Attribute) and b.attr == "TestCase") or (isinstance(b, ast.Name) and b.id == "TestCase")
                   for b in c.bases)

    cases = [n for n in tree.body if isinstance(n, ast.ClassDef) and is_testcase(n)]
    if cases:
        cls = cases[0]
        name = _unique(base, {n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))})
        indent = " " * (cls.body[0].col_offset if cls.body else cls.col_offset + 4)
        body = [f"def {name}(self):"] + ["    " + a for a in _assertion_lines(function, assertions, "unittest")]
        block = "\n".join(indent + l for l in body)
        lines = current.split("\n")
        end = cls.end_lineno
        updated = "\n".join(lines[:end] + [""] + block.split("\n") + lines[end:])
    else:  # estilo pytest: funciones sueltas
        name = _unique(base, {n.name for n in tree.body if isinstance(n, ast.FunctionDef)})
        block = "\n".join([f"def {name}():"] + ["    " + a for a in _assertion_lines(function, assertions, "pytest")])
        updated = current.rstrip("\n") + "\n\n\n" + block + "\n"
    updated = _with_import(updated, dotted, function)
    try:
        ast.parse(updated)
    except SyntaxError as e:  # no deberia pasar; si pasa, no se escribe un archivo roto
        raise TestGenError(f"No pude insertar el test de forma segura en {path.name}: {e.msg}.") from e
    return path, current, updated
