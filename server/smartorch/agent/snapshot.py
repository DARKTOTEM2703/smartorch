"""Snapshot del proyecto y backtracking inteligente."""
import logging
import re
from pathlib import Path
from typing import Optional

from smartorch.agent.state import RunState, SNAPSHOT_MAX_BYTES
from smartorch.agent.agent_context import wants_edits
from smartorch.core import analysis

logger = logging.getLogger(__name__)


def _take_snapshot(st: RunState) -> None:
    """Marca el estado inicial del proyecto. Los bytes se copian al editar cada archivo (lazy)."""
    st.snapshot_paths = set(analysis._walk(st.root))


def _snapshot_file(st: RunState, path) -> None:
    """Copia un archivo antes de modificarlo (copy-on-write), sin recorrer todo el proyecto."""
    if st.snapshot_paths is None:
        return
    try:
        p = Path(path).resolve()
    except OSError:
        return
    if p in st.snapshot or p in st.snapshot_skipped:
        return
    try:
        if p.is_file() and p.stat().st_size <= SNAPSHOT_MAX_BYTES:
            st.snapshot[p] = p.read_bytes()
        elif p.is_file():
            st.snapshot_skipped.add(p)
    except OSError:
        pass


def _rollback(st: RunState) -> int:
    """
    Deja el proyecto como estaba antes del intento. Devuelve cuántos archivos tocó.

    Solo borra archivos que el agente creó (st.created): un archivo nuevo del usuario o
    generado por otra herramienta durante la tarea no se toca. Los archivos copiados en
    st.snapshot se restauran; los que superan SNAPSHOT_MAX_BYTES se avisan en el log.
    """
    if st.snapshot_paths is None:
        return 0
    touched = 0
    for p, data in st.snapshot.items():
        try:
            if not p.exists() or p.read_bytes() != data:
                p.write_bytes(data)
                touched += 1
        except OSError:
            pass
    for p in list(st.created):
        try:
            if Path(p).exists():
                Path(p).unlink()
                touched += 1
        except OSError:
            pass
    st.created.clear()
    if st.snapshot_skipped:
        st.log.append(f"⚠ {len(st.snapshot_skipped)} archivo(s) grandes no se pudieron restaurar")
        st.snapshot_skipped.clear()
    st.edited.clear()
    st.read_paths = set(st.preloaded)
    st.listing.clear()
    st.tests_fresh = False
    st.last_tests_ok = None
    st.repairs = 0
    st.rolled_back += 1
    return touched


def _wants_retry(st: RunState, user_text: str, attempt: int) -> bool:
    """Los tests siguen fallando tras agotar las reparaciones: si quedan intentos, se deshace y se prueba otro enfoque."""
    return (not st.plan and st.approval != "readonly" and attempt < st.eff.candidates and bool(st.edited)
            and st.last_tests_ok is False and st.snapshot_paths is not None and wants_edits(user_text))


def _retry_hint(st: RunState, attempt: int = 2, tried_files: Optional[list] = None) -> str:
    """Backtracking inteligente: hint que registra qué se intentó y por qué falló."""
    files = sorted(e for e in st.edited if not e.startswith("replace_in_files:"))[:4]
    files_str = ", ".join(files) if files else "algunos archivos"
    tried_str = ""
    if tried_files:
        tried_str = ("\n[Enfoques ya intentados que fallaron:]\n"
                     + "\n".join(f"  • intento {i+1}: {f}" for i, f in enumerate(tried_files)))
    failure = st.last_failure or "(sin detalle)"
    err_type = ""
    err_class = ""
    m = re.search(r"(\w*Error|\w*Exception|AssertionError)[^\n]*", failure)
    if m:
        err_type = f" El error concreto fue: {m.group()[:120]}"
        err_class = m.group().split(":")[0].strip()
    pattern_hint = ""
    try:
        from smartorch.core import learning as LN
        patterns = LN.get_error_patterns(st.task_type, err_class)
        patterns = [p for p in patterns if p != "pendiente"]
        if patterns:
            pattern_hint = "\n[Estrategias que funcionaron para este tipo de error antes:]\n" + \
                           "\n".join(f"  • {p}" for p in patterns)
    except Exception as exc:
        logger.warning("[SNAPSHOT] _retry_hint: %s: %s", type(exc).__name__, exc)
    return (
        f"[Intento {attempt-1} FALLIDO] Editaste {files_str} pero los tests siguieron fallando.{err_type}\n"
        f"Esos cambios se deshicieron.{tried_str}{pattern_hint}\n\n"
        "Para este intento:\n"
        "1. Lee el código con read_file o symbol_context ANTES de editar (no asumas dónde está el bug).\n"
        "2. Prueba un archivo o función DIFERENTE a los que ya tocaste.\n"
        "3. Considera: ¿el bug está en quien llama a la función, no en la función misma?\n"
        "4. Si el error es de tipo, considera que el problema puede ser un None inesperado o un índice fuera de rango."
    )
