"""Diagnósticos LSP empujados por la extensión de VS Code.

La extensión escucha `vscode.languages.onDidChangeDiagnostics` y hace POST a
`/smartorch/diagnostics` con los errores/warnings del proyecto (Pylance, tsc, ESLint…).
La herramienta `diagnostics` del agente los usa si están frescos; si no, cae a la
comprobación de sintaxis local.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

MAX_ITEMS = 500
MAX_AGE = 120.0

_lock = threading.Lock()
_store: dict[str, dict] = {}


def save(root, items) -> int:
    clean: list[dict] = []
    for it in (items or [])[:MAX_ITEMS]:
        if not isinstance(it, dict):
            continue
        file = str(it.get("file") or "").replace("\\", "/").lstrip("./")
        if not file:
            continue
        try:
            line = int(it.get("line") or 0)
            character = int(it.get("character") or 0)
        except (TypeError, ValueError):
            line = character = 0
        clean.append({
            "file": file,
            "severity": str(it.get("severity") or "error")[:10],
            "message": str(it.get("message") or "")[:300],
            "line": line,
            "character": character,
            "source": str(it.get("source") or "")[:40],
        })
    with _lock:
        _store[str(Path(root).resolve())] = {"ts": time.time(), "items": clean}
    return len(clean)


def get(root, max_age: float = MAX_AGE) -> Optional[list[dict]]:
    with _lock:
        entry = _store.get(str(Path(root).resolve()))
    if not entry:
        return None
    if time.time() - entry["ts"] > max_age:
        return None
    return list(entry["items"])


def clear(root) -> None:
    with _lock:
        _store.pop(str(Path(root).resolve()), None)


def format_for(root, path: str = "", max_age: float = MAX_AGE) -> Optional[str]:
    """Texto listo para el modelo, o None si la extensión no ha empujado diagnósticos."""
    items = get(root, max_age)
    if items is None:
        return None
    norm = str(path or "").replace("\\", "/").lstrip("./").lower()
    if norm.endswith("/"):
        norm = norm[:-1]
    if norm and norm != ".":
        items = [i for i in items if i["file"].lower() == norm or i["file"].lower().startswith(norm + "/")]
    errors = [i for i in items if i["severity"] == "error"]
    warns = [i for i in items if i["severity"] in ("warning", "warn")]
    if not errors and not warns:
        return "sin errores ni warnings"
    lines = [f"{len(errors)} error(es), {len(warns)} warning(s)"]
    for i in errors[:40]:
        extra = f" [{i['source']}]" if i["source"] else ""
        lines.append(f"ERROR {i['file']}:{i['line']}:{i['character']} {i['message']}{extra}")
    for i in warns[:20]:
        lines.append(f"WARN  {i['file']}:{i['line']}:{i['character']} {i['message']}")
    return "\n".join(lines)
