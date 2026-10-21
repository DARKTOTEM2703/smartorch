"""Compresión adaptativa de prompts: AST-based relevance filtering para preload de código."""
from __future__ import annotations

import ast
import re
from typing import Optional

_IMPORT_RE = re.compile(r"^(?:import|from)\s+\S+", re.MULTILINE)


def _score_relevance(name: str, query: str) -> float:
    """Puntúa la relevancia de un símbolo a la query. Simple pero efectivo."""
    q_lower = query.lower()
    n_lower = name.lower()
    if n_lower in q_lower:
        return 1.0
    # coincidencia parcial por tokens
    q_tokens = set(re.findall(r"\w+", q_lower))
    n_tokens = set(re.findall(r"\w+", n_lower))
    overlap = q_tokens & n_tokens
    if overlap:
        return len(overlap) / max(len(q_tokens), 1) * 0.8
    return 0.0


def _node_source(source: str, node: ast.AST) -> str:
    lines = source.splitlines()
    start = node.lineno - 1
    end = getattr(node, "end_lineno", node.lineno)
    return "\n".join(lines[start:end])


def _signature_only(source: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Devuelve solo la firma + docstring de una función."""
    lines = source.splitlines()
    start = node.lineno - 1
    # incluir decoradores
    dec_start = start
    if node.decorator_list:
        dec_start = node.decorator_list[0].lineno - 1
    sig_line = lines[start]
    parts = ["\n".join(lines[dec_start:start + 1])]
    # docstring si existe
    if (node.body and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)):
        doc_node = node.body[0]
        doc_lines = lines[doc_node.lineno - 1:doc_node.end_lineno]
        parts.append("\n".join(doc_lines))
    parts.append("    ...")
    return "\n".join(parts)


def compress_code_for_context(code: str, query: str, max_chars: int = 2000) -> str:
    """
    AST parse → extraer símbolos → puntuar por relevancia → devolver subset comprimido.
    Símbolos más relevantes: cuerpo completo. Resto: firma + docstring + '...'.
    Siempre incluye imports.
    """
    if len(code) <= max_chars:
        return code

    try:
        tree = ast.parse(code)
    except SyntaxError:
        # fallback: truncar crudo
        return code[:max_chars]

    # 1. Recopilar imports
    import_lines: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            import_lines.append(_node_source(code, node))

    imports_block = "\n".join(dict.fromkeys(import_lines))  # deduplicar

    # 2. Recopilar funciones y clases con score
    symbols: list[tuple[float, str, str]] = []  # (score, name, source_or_sig)
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            score = _score_relevance(node.name, query)
            full_src = _node_source(code, node)
            sig_src = _signature_only(code, node)
            symbols.append((score, node.name, full_src, sig_src))
        elif isinstance(node, ast.ClassDef):
            score = _score_relevance(node.name, query)
            # para clases: score los métodos también
            method_scores = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    method_scores.append(_score_relevance(item.name, query))
            if method_scores:
                score = max(score, max(method_scores))
            full_src = _node_source(code, node)
            symbols.append((score, node.name, full_src, f"class {node.name}: ..."))

    # 3. Ordenar por score desc
    symbols.sort(key=lambda x: x[0], reverse=True)

    # 4. Construir output dentro del budget
    budget = max_chars - len(imports_block) - 4
    parts = [imports_block] if imports_block else []
    for score, name, full_src, sig_src in symbols:
        if budget <= 0:
            break
        if score >= 0.5 and len(full_src) <= budget:
            parts.append(full_src)
            budget -= len(full_src)
        else:
            if len(sig_src) <= budget:
                parts.append(sig_src)
                budget -= len(sig_src)

    result = "\n\n".join(parts)
    if len(result) > max_chars:
        result = result[:max_chars]
    return result or code[:max_chars]


def compress_file_list(files: dict[str, str], query: str, max_chars_per_file: int = 2000,
                       total_budget: int = 8000) -> str:
    """
    Dado un dict {path: code}, comprime cada archivo y los combina dentro del budget total.
    """
    parts = []
    used = 0
    for path, code in files.items():
        if used >= total_budget:
            break
        compressed = compress_code_for_context(code, query, max_chars_per_file)
        header = f"# === {path} ===\n"
        entry = header + compressed
        if used + len(entry) > total_budget:
            remaining = total_budget - used
            if remaining > len(header) + 100:
                entry = header + compressed[:remaining - len(header)]
            else:
                break
        parts.append(entry)
        used += len(entry)
    return "\n\n".join(parts)
