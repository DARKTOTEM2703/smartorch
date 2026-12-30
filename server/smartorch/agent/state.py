"""Estado compartido del agente y sistema de aprobaciones."""
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from smartorch.agent import tools as T
from smartorch.core import effort as effort_mod

APPROVAL_TIMEOUT = int(os.environ.get("AGENT_APPROVAL_TIMEOUT", "90"))
MODES = ("ask", "auto_edits", "auto", "readonly")
MAX_NUDGES = 2
MEMORY_FILES = ("SMARTORCH.md", "AGENTS.md", "CLAUDE.md")
MEMORY_CHARS = 2500
EXPLORE_MIN_FILES = 30
MAX_REPEATS = 2
MAX_CALLS_PER_STEP = 4
STUCK_STEPS = 3          # pasos seguidos sin avance antes de reorientar al modelo
STUCK_STEPS_AFTER = 2    # y los que se toleran después, antes de parar
FORCE_AFTER = {"rapido": 0, "normal": 1, "maximo": 1}
SNAPSHOT_MAX_BYTES = 200_000


class Approvals:
    """Respuestas pendientes del usuario (aprobaciones y preguntas), por id de llamada."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending: dict[str, dict] = {}

    def create(self, call_id: str) -> None:
        with self._lock:
            self._pending[call_id] = {"event": threading.Event(), "value": None}

    def decide(self, call_id: str, value) -> bool:
        with self._lock:
            entry = self._pending.get(call_id)
            if not entry:
                return False
            entry["value"] = value
            entry["event"].set()
            return True

    def wait(self, call_id: str, timeout: float, cancel: Optional[threading.Event] = None):
        with self._lock:
            entry = self._pending.get(call_id)
        if not entry:
            return None
        # Espera en tramos cortos para atender una cancelación del usuario sin esperar el timeout completo.
        deadline = time.time() + timeout
        answered = False
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            if entry["event"].wait(min(0.5, remaining)):
                answered = True
                break
            if cancel is not None and cancel.is_set():
                break
        with self._lock:
            self._pending.pop(call_id, None)
        return entry["value"] if answered else None


registry = Approvals()


@dataclass
class RunState:
    root: Path
    sandbox: "T.Sandbox"
    eff: "effort_mod.Effort"
    approval: str
    plan: bool
    web: bool
    model: str
    todos: list = field(default_factory=list)
    read_paths: set = field(default_factory=set)
    edited: set = field(default_factory=set)
    protect_tests: bool = False
    tests_fresh: bool = False
    first_failure: str = ""
    last_failure: str = ""
    snapshot: dict = field(default_factory=dict)
    snapshot_paths: Optional[set] = None
    snapshot_skipped: set = field(default_factory=set)   # archivos > SNAPSHOT_MAX_BYTES: no restaurables
    created: set = field(default_factory=set)            # archivos que creó el agente (para borrarlos al deshacer)
    rolled_back: int = 0
    errored: bool = False
    stuck: bool = False      # se detuvo por repetir fallos: reintentar igual con el mismo modelo no ayuda
    preloaded: set = field(default_factory=set)
    last_tests_ok: Optional[bool] = None
    repairs: int = 0
    listing: dict = field(default_factory=dict)
    log: list = field(default_factory=list)
    task_type: str = "general"
    provider: str = "ollama"   # de donde vino la ultima respuesta; si cambia a una API remota se avisa
    session_id: Optional[str] = None  # x-opencode-session estable por conversación (OpenCode Go)
    force_cloud: bool = False         # escalado por tests en rojo (SMARTORCH_CLOUD_ON_FAIL): sin vuelta a local
    role: Optional[str] = None        # "deep" (arquitecto/crítico) o "fast" (editor)
    cancelled: threading.Event = field(default_factory=threading.Event)  # el usuario pulsó detener
    request: str = ""         # lo que pidió el usuario, sin adjuntos
    stashed: dict = field(default_factory=dict)  # herramientas permitidas pero no ofrecidas (T.slim_specs)
    budget: Optional[object] = None  # core.budget.TaskBudget compartido con subagentes
    taint: set = field(default_factory=set)  # "externo" (web, MCP) y "proyecto" (archivos); compartido con subagentes
    taint_notified: bool = False
