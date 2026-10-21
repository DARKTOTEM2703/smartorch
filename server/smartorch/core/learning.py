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
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Optional

from smartorch.core import datadir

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
    except Exception:
        pass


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
    except Exception:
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
    except Exception:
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
    except Exception:
        return {"total": 0, "success": 0, "by_type": {}, "success_rate": 0}
