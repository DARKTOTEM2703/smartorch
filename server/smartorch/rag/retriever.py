"""
Retriever — interfaz unificada de búsqueda RAG.
Usa ChromaDB semántico si está disponible, TF-IDF como fallback.
"""
import logging
from .store import search as semantic_search, collection_ready
import re

from smartorch.core import workspaces
from smartorch.core.gating import MIN_RAG_SCORE

logger = logging.getLogger(__name__)

PATH_BOOST   = 0.15
SYMBOL_BOOST = 0.2
CALLER_BOOST = 0.25   # archivos que LLAMAN a la funcion bugueada — señal fuerte en bugfixes
_STOPWORDS = {
    "donde", "esta", "este", "esta", "como", "para", "pero", "cual", "cuales", "sobre", "hace", "hacer",
    "archivo", "archivos", "codigo", "proyecto", "workspace", "funcion", "clase", "metodo", "that", "this",
    "what", "where", "which", "file", "code", "with", "from", "have", "tiene", "tengo", "puedo", "quiero",
}


def search(query: str, top_k: int = 5, roots: list[str] | None = None,
           task_type: str = "general") -> list[dict]:
    """
    Busca contexto relevante. Devuelve lista de {"text", "file", "score"}.
    Sin `roots` usa los workspaces registrados (workspaces.active_roots).
    task_type="bugfix" activa el boost por call-graph (archivos que llaman a la funcion).
    """
    if roots is None:
        current = workspaces.current_root()
        roots = [current] if current else workspaces.active_roots()
    pool = semantic_search(query, n_results=max(top_k * 3, top_k), roots=roots)
    terms = {w for w in re.findall(r"[a-zA-Z_]{4,}", query.lower()) if w not in _STOPWORDS}
    for r in pool:
        path = r["file"].lower()
        if any(t in path for t in terms):
            r["score"] = round(min(1.0, r["score"] + PATH_BOOST), 3)
    # Un simbolo (clase/funcion) nombrado en la pregunta lleva al archivo que lo define
    defining = _defining_files(query, roots)
    for r in pool:
        if r["file"] in defining:
            r["score"] = round(min(1.0, r["score"] + SYMBOL_BOOST), 3)
    # RAG por call-graph: en bugfixes, boost a los archivos que LLAMAN a los implicados
    # El bug suele estar en quien usa la funcion, no en la funcion misma
    if task_type == "bugfix":
        callers = _caller_files(query, defining, roots)
        for r in pool:
            if r["file"] in callers:
                r["score"] = round(min(1.0, r["score"] + CALLER_BOOST), 3)
    pool.sort(key=lambda r: r["score"], reverse=True)
    return pool[:top_k]


def _defining_files(query: str, roots: list[str]) -> set[str]:
    try:
        from smartorch.core import analysis
        files: set[str] = set()
        for root in roots[:2]:
            files.update(analysis.symbol_files(analysis.get_profile(root), query))
        return files
    except Exception as exc:
        logger.warning("[RETRIEVER] _defining_files: %s: %s", type(exc).__name__, exc)
        return set()


def _caller_files(query: str, defining: set[str], roots: list[str]) -> set[str]:
    """
    Devuelve archivos que importan o llaman a los simbolos/archivos implicados en la query.
    Usa el codegraph si está disponible; fallback a busqueda de texto simple.
    """
    callers: set[str] = set()
    try:
        from smartorch.core import codegraph
        symbols = {w for w in re.findall(r"[a-zA-Z_]{4,}", query.lower()) if w not in _STOPWORDS}
        for root in roots[:2]:
            try:
                codegraph.build(root)
                for sym in symbols:
                    for caller in codegraph.callers_of(root, sym):
                        callers.add(caller)
            except Exception as exc:
                logger.warning("[RETRIEVER] _caller_files: %s: %s", type(exc).__name__, exc)
    except ImportError:
        pass
    # si el codegraph no tiene datos, buscar por texto: archivos que importan los modulos implicados
    if not callers and defining:
        try:
            from smartorch.core.indexer import CodeIndex
            import json as _json
            from smartorch.core.datadir import INDEX_FILE
            idx = CodeIndex()
            idx.load(INDEX_FILE)
            for def_file in defining:
                mod = def_file.replace("/", ".").replace("\\", ".").removesuffix(".py")
                stem = def_file.split("/")[-1].removesuffix(".py")
                for chunk in idx.chunks:
                    if (mod in chunk.get("content", "") or f"import {stem}" in chunk.get("content", "")):
                        callers.add(chunk["path"])
        except Exception as exc:
            logger.warning("[RETRIEVER] _caller_files: %s: %s", type(exc).__name__, exc)
    return callers - defining  # no contarse a si misma


def search_formatted(query: str, top_k: int = 5, max_chars: int = 3000,
                     roots: list[str] | None = None, task_type: str = "general") -> str:
    """
    Busca y formatea el contexto para inyectar en el prompt.
    Devuelve string vacío si no hay resultados.
    """
    if not collection_ready():
        return ""

    results = [r for r in search(query, top_k=top_k, roots=roots, task_type=task_type) if r["score"] >= MIN_RAG_SCORE]
    if not results:
        return ""

    parts    = []
    consumed = 0

    for r in results:
        if consumed >= max_chars:
            break
        snippet = r["text"]
        # Truncar si excede el espacio restante
        remaining = max_chars - consumed
        if len(snippet) > remaining:
            snippet = snippet[:remaining] + "\n[...truncado]"

        score_pct = int(r["score"] * 100)
        parts.append(f"[{r['file']} — relevancia {score_pct}%]\n{snippet}")
        consumed += len(snippet)

    return "\n\n---\n\n".join(parts)
