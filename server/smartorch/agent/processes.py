"""Procesos largos en segundo plano (servidores, builds, suites lentas).

El agente los arranca con `run_command(background=true)` y sigue trabajando; luego consulta
con `process_status(id)` (o espera unos segundos) y los detiene con `process_stop(id)`.

Seguridad: el comando pasa por el mismo `check_command` y corre dentro del workspace. El
registro está separado por proyecto: un agente no puede ver ni matar procesos de otro.
"""
from __future__ import annotations

import atexit
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

MAX_PER_ROOT = 4
MAX_TOTAL = 8
MAX_BUFFER_CHARS = 48_000
MAX_TAIL_CHARS = 6_000


@dataclass
class ProcInfo:
    id: str
    root: str
    command: str
    started: float
    proc: subprocess.Popen
    lines: deque = field(default_factory=lambda: deque(maxlen=800))
    lock: threading.Lock = field(default_factory=threading.Lock)

    def running(self) -> bool:
        return self.proc.poll() is None

    def output(self, tail: int = MAX_TAIL_CHARS) -> str:
        with self.lock:
            text = "".join(self.lines)
        from smartorch.agent.tools import redact_env  # aquí para no importar en círculo
        return redact_env(text)[-tail:]

    def elapsed(self) -> float:
        return round(time.time() - self.started, 1)


_registry: dict[str, ProcInfo] = {}
_lock = threading.Lock()


def _reader(info: ProcInfo) -> None:
    stream = info.proc.stdout
    if stream is None:
        return
    try:
        for line in stream:
            with info.lock:
                info.lines.append(line)
    except (ValueError, OSError):
        pass


def _same_root(a: str, b: str) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return a == b


def start(root: Path, command: str) -> ProcInfo:
    """Arranca el comando y devuelve su registro. Lanza RuntimeError si no se puede."""
    with _lock:
        total = sum(1 for p in _registry.values() if p.running())
        if total >= MAX_TOTAL:
            raise RuntimeError("hay demasiados procesos en segundo plano; detén alguno con process_stop")
        mine = sum(1 for p in _registry.values() if p.running() and _same_root(p.root, str(root)))
        if mine >= MAX_PER_ROOT:
            raise RuntimeError(f"ya hay {mine} procesos en segundo plano en este proyecto; detén uno con process_stop")
    try:
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as e:
        raise RuntimeError(f"no se pudo iniciar el comando: {e}") from e

    info = ProcInfo(id="proc_" + uuid.uuid4().hex[:8], root=str(root), command=command,
                    started=time.time(), proc=proc)
    with _lock:
        _registry[info.id] = info
    threading.Thread(target=_reader, args=(info,), daemon=True, name=f"smartorch-{info.id}").start()
    return info


def get(root: Path, proc_id: str) -> Optional[ProcInfo]:
    with _lock:
        info = _registry.get(proc_id)
    if not info or not _same_root(info.root, str(root)):
        return None
    return info


def running_for(root: Path) -> list[ProcInfo]:
    with _lock:
        items = [p for p in _registry.values() if _same_root(p.root, str(root)) and p.running()]
    return items


def wait(info: ProcInfo, seconds: float) -> None:
    try:
        info.proc.wait(timeout=max(0.0, min(seconds, 30.0)))
    except subprocess.TimeoutExpired:
        pass


def describe(info: ProcInfo) -> str:
    state = "en ejecución" if info.running() else f"terminado (código {info.proc.returncode})"
    out = info.output()
    head = f"{info.id} — {state} — {info.elapsed()}s — `{info.command[:160]}`"
    return head + ("\n" + out if out.strip() else "\n(sin salida todavía)")


def list_text(root: Path) -> str:
    items = [p for p in _registry.values() if _same_root(p.root, str(root))]
    if not items:
        return "No hay procesos en segundo plano en este proyecto."
    rows = []
    for p in items[-12:]:
        state = "corriendo" if p.running() else f"terminado({p.proc.returncode})"
        rows.append(f"{p.id} — {state} — {p.elapsed()}s — {p.command[:100]}")
    return "\n".join(rows)


def stop(info: ProcInfo) -> str:
    if info.running():
        try:
            info.proc.terminate()
            info.proc.wait(timeout=3)
        except (subprocess.TimeoutExpired, OSError):
            try:
                info.proc.kill()
            except OSError:
                pass
            info.proc.wait(timeout=3) if info.proc.poll() is None else None
    tail = info.output(1500)
    return f"{info.id} detenido (código {info.proc.returncode})." + (f"\n{tail}" if tail.strip() else "")


def _kill_all() -> None:
    with _lock:
        infos = list(_registry.values())
    for info in infos:
        if info.running():
            try:
                info.proc.terminate()
            except OSError:
                pass


atexit.register(_kill_all)
