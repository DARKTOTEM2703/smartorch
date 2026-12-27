"""Localiza y ejecuta analizadores externos sin confundir «falló» con «no encontró nada»."""
import json
import shutil
import subprocess
import sysconfig
from typing import Optional


def python_tool(binary: str) -> Optional[str]:
    """Ruta de un analizador de Python: el del entorno del servidor (aunque no esté en el PATH) o el global.

    Nunca `python -m`: con el proyecto como carpeta actual, importaría un `bandit.py` que traiga el repo.
    """
    return shutil.which(binary, path=sysconfig.get_path("scripts")) or shutil.which(binary)


def run_json(cmd: list[str], cwd: str, timeout: int = 120) -> dict:
    """Ejecuta y devuelve el objeto JSON de la salida. RuntimeError si no lo hay: nunca un resultado vacío."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"no terminó en {timeout} s") from e
    except OSError as e:
        raise RuntimeError(str(e)) from e
    try:
        data = json.loads(r.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        detail = (r.stderr.strip() or r.stdout.strip() or "sin salida").splitlines()[-1][:300]
        raise RuntimeError(f"terminó con código {r.returncode}: {detail}")
    return data
