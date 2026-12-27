"""
SmartOrch Learning — mejora continua sin fine-tuning externo.

Tres capas:
  1. Recoleccion de experiencias: guarda (tarea, solucion, resultado) en SQLite.
  2. Few-shot dinamico: inyecta ejemplos similares exitosos como contexto.
  3. Dataset export: genera JSONL en formato Alpaca para LoRA fine-tuning offline.

La mejora ocurre en dos velocidades:
  - Inmediata: few-shot dinamico mejora cada respuesta usando lo que ya funciono.
  - Offline: el dataset crece y permite un LoRA que se incorpora al modelo base.
"""
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Optional

from smartorch.core import datadir

logger = logging.getLogger(__name__)

_DB_PATH = os.path.join(datadir.DATA_DIR, "learning.db")
_EXPORT_PATH = os.path.join(datadir.DATA_DIR, "finetune_dataset.jsonl")

MAX_EXAMPLES = 2          # few-shot: maximo ejemplos por consulta (mas = mas contexto)
SIMILARITY_THRESHOLD = 0.3
MAX_DATASET_ROWS = 5000   # limite de filas en el dataset de fine-tuning


def _db() -> sqlite3.Connection:
    os.makedirs(datadir.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(_DB_PATH, timeout=10)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS examples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            task_hash TEXT NOT NULL,
            task TEXT NOT NULL,
            task_type TEXT NOT NULL,
            solution TEXT NOT NULL,
            outcome TEXT NOT NULL,        -- 'success' | 'failure' | 'partial'
            tests_passed INTEGER NOT NULL,
            files_changed TEXT NOT NULL,  -- JSON list
            project TEXT NOT NULL,
            score REAL DEFAULT 1.0
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_type ON examples(task_type, outcome)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_hash ON examples(task_hash)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS error_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            error_type TEXT NOT NULL,
            task_type TEXT NOT NULL,
            fix_strategy TEXT NOT NULL,
            count INTEGER DEFAULT 1
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_err ON error_patterns(error_type, task_type)")
    conn.commit()
    return conn


def _task_hash(task: str) -> str:
    return hashlib.sha1(task.lower().strip().encode()).hexdigest()[:12]


def _task_type(task: str) -> str:
    t = task.lower()
    if any(w in t for w in ("pentest", "exploit", "vuln", "nmap", "sql injection", "xss")):
        return "security"
    if any(w in t for w in ("arregla", "fix", "bug", "error", "falla", "crash", "exception")):
        return "bugfix"
    if any(w in t for w in ("refactor", "mejora", "limpia", "simplifica", "clean", "rename")):
        return "refactor"
    if any(w in t for w in ("test", "prueba", "cobertura", "coverage")):
        return "test"
    if any(w in t for w in ("agrega", "añade", "crea", "implementa", "add", "create", "implement")):
        return "feature"
    if any(w in t for w in ("explica", "explain", "que hace", "como funciona", "what")):
        return "explain"
    return "general"


def _similarity(a: str, b: str) -> float:
    """Jaccard sobre tokens — rapido, sin dependencias."""
    ta = set(re.findall(r"\w+", a.lower()))
    tb = set(re.findall(r"\w+", b.lower()))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def record(task: str, solution: str, outcome: str, tests_passed: bool,
           files_changed: list[str], project: str) -> None:
    """Guarda una experiencia. outcome: 'success' | 'failure' | 'partial'."""
    try:
        score = 1.0 if outcome == "success" else (0.5 if outcome == "partial" else 0.0)
        conn = _db()
        conn.execute(
            "INSERT INTO examples (ts, task_hash, task, task_type, solution, outcome, tests_passed, files_changed, project, score)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (time.time(), _task_hash(task), task[:500], _task_type(task),
             solution[:4000], outcome, int(tests_passed),
             json.dumps(files_changed), project, score)
        )
        # no acumular demasiado: borrar los peores si se supera el limite
        count = conn.execute("SELECT COUNT(*) FROM examples").fetchone()[0]
        if count > MAX_DATASET_ROWS:
            conn.execute(
                "DELETE FROM examples WHERE id IN "
                "(SELECT id FROM examples ORDER BY score ASC, ts ASC LIMIT ?)",
                (count - MAX_DATASET_ROWS,)
            )
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("[LEARNING] record: %s: %s", type(exc).__name__, exc)


def get_similar_examples(task: str, n: int = MAX_EXAMPLES, project: str = "") -> list[dict]:
    """
    Devuelve hasta n ejemplos exitosos similares a la tarea.
    Se inyectan como few-shot al inicio del contexto del agente.
    """
    try:
        conn = _db()
        rows = conn.execute(
            "SELECT task, solution, task_type, files_changed FROM examples "
            "WHERE outcome='success' AND (project=? OR project='') "
            "ORDER BY score DESC, ts DESC LIMIT 50",
            (project,)
        ).fetchall()
        conn.close()
    except Exception as exc:
        logger.warning("[LEARNING] get_similar_examples: %s: %s", type(exc).__name__, exc)
        return []

    scored = []
    ttype = _task_type(task)
    for row in rows:
        sim = _similarity(task, row[0])
        type_bonus = 0.2 if row[2] == ttype else 0.0
        scored.append((sim + type_bonus, row))

    scored.sort(key=lambda x: x[0], reverse=True)
    results = []
    for score, row in scored[:n]:
        if score < SIMILARITY_THRESHOLD:
            break
        results.append({
            "task": row[0],
            "solution": row[1],
            "task_type": row[2],
            "files": json.loads(row[3] or "[]"),
        })
    return results


def format_fewshot(examples: list[dict]) -> str:
    """Texto para inyectar antes del mensaje del usuario como contexto de aprendizaje."""
    if not examples:
        return ""
    parts = ["[Ejemplos de tareas similares resueltas exitosamente — úsalos como referencia:]"]
    for i, ex in enumerate(examples, 1):
        parts.append(f"\nEjemplo {i} ({ex['task_type']}):\nTarea: {ex['task'][:200]}\nSolución aplicada:\n{ex['solution'][:600]}")
    return "\n".join(parts)


# ── Patrones de error ─────────────────────────────────────────────────────────

def record_error_pattern(error_type: str, task_type: str, fix_strategy: str) -> None:
    """
    Guarda un patron de error y la estrategia de fix que lo resolvio.
    Si el mismo triplete ya existe, incrementa el contador.
    """
    if not error_type or not fix_strategy:
        return
    try:
        conn = _db()
        row = conn.execute(
            "SELECT id FROM error_patterns WHERE error_type=? AND task_type=? AND fix_strategy=?",
            (error_type[:80], task_type, fix_strategy[:200])
        ).fetchone()
        if row:
            conn.execute("UPDATE error_patterns SET count=count+1, ts=? WHERE id=?",
                         (time.time(), row[0]))
        else:
            conn.execute(
                "INSERT INTO error_patterns (ts, error_type, task_type, fix_strategy, count)"
                " VALUES (?,?,?,?,1)",
                (time.time(), error_type[:80], task_type, fix_strategy[:200])
            )
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("[LEARNING] record_error_pattern: %s: %s", type(exc).__name__, exc)


def get_error_patterns(task_type: str, error_type: str = "") -> list[str]:
    """
    Devuelve hasta 3 estrategias de fix conocidas para este tipo de error y tarea.
    Se inyectan en _retry_hint() para guiar el reintento.
    """
    try:
        conn = _db()
        if error_type:
            rows = conn.execute(
                "SELECT fix_strategy FROM error_patterns "
                "WHERE task_type=? AND error_type LIKE ? "
                "ORDER BY count DESC LIMIT 3",
                (task_type, f"%{error_type[:30]}%")
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT fix_strategy FROM error_patterns "
                "WHERE task_type=? ORDER BY count DESC LIMIT 2",
                (task_type,)
            ).fetchall()
        conn.close()
        return [r[0] for r in rows]
    except Exception as exc:
        logger.warning("[LEARNING] get_error_patterns: %s: %s", type(exc).__name__, exc)
        return []


def export_dataset(path: str = _EXPORT_PATH) -> int:
    """
    Exporta el dataset en formato Alpaca (JSONL) para LoRA fine-tuning.
    Devuelve el numero de filas exportadas.

    Formato de cada linea:
      {"instruction": <tarea>, "input": "", "output": <solucion>}
    """
    try:
        conn = _db()
        rows = conn.execute(
            "SELECT task, solution FROM examples WHERE outcome='success' ORDER BY score DESC, ts DESC"
        ).fetchall()
        conn.close()
    except Exception as exc:
        logger.warning("[LEARNING] export_dataset: %s: %s", type(exc).__name__, exc)
        return 0

    os.makedirs(os.path.dirname(path), exist_ok=True)
    written = 0
    with open(path, "w", encoding="utf-8") as f:
        for task, solution in rows:
            f.write(json.dumps({"instruction": task, "input": "", "output": solution},
                               ensure_ascii=False) + "\n")
            written += 1
    return written


def stats() -> dict:
    """Estadisticas del aprendizaje acumulado."""
    try:
        conn = _db()
        total = conn.execute("SELECT COUNT(*) FROM examples").fetchone()[0]
        by_type = dict(conn.execute(
            "SELECT task_type, COUNT(*) FROM examples WHERE outcome='success' GROUP BY task_type"
        ).fetchall())
        success = conn.execute("SELECT COUNT(*) FROM examples WHERE outcome='success'").fetchone()[0]
        conn.close()
        return {"total": total, "success": success, "by_type": by_type,
                "success_rate": round(success / total, 2) if total else 0}
    except Exception as exc:
        logger.warning("[LEARNING] stats: %s: %s", type(exc).__name__, exc)
        return {"total": 0, "success": 0, "by_type": {}, "success_rate": 0}
