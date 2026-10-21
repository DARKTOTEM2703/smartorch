#!/usr/bin/env python3
"""
SmartOrch Benchmark Runner

Mide cuanto mejoran las tecnicas de SmartOrch (self-critique, PRM, few-shot,
structured reasoning) en tareas reales sobre un proyecto de e-commerce de ~25 archivos.

Uso:
  python runner.py                          # corre todas las tareas con todas las tecnicas
  python runner.py --task bugfix-01         # solo una tarea
  python runner.py --effort maximo          # nivel de esfuerzo (rapido|normal|maximo)
  python runner.py --type bugfix            # solo tareas de un tipo
  python runner.py --dry-run               # muestra las tareas sin ejecutarlas
  python runner.py --server http://localhost:8700  # URL del servidor SmartOrch

Ablacion (compara con/sin tecnicas):
  python runner.py --ablate rapido,normal,maximo   # corre con 3 niveles y compara
  Los niveles mapean a:
    rapido  → sin self-critique, sin PRM, sin few-shot (efecto minimo)
    normal  → con self-critique, con few-shot, sin PRM
    maximo  → todo activado (self-critique + PRM + few-shot + structured reasoning)
"""
import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

HERE        = Path(__file__).parent
PROJECT_DIR = HERE / "project"
TASKS_FILE  = HERE / "tasks.json"
REPORT_DIR  = HERE / "reports"


# ── SSE streaming client ──────────────────────────────────────────────────────

def _stream_agent(server: str, task_text: str, workspace: str,
                  effort: str = "normal", pentest: bool = False,
                  timeout: int = 300) -> dict:
    """
    Calls SmartOrch SSE endpoint and collects metrics.
    Returns {"steps": int, "elapsed": float, "edited_files": list, "response": str, "error": str|None}
    """
    body = json.dumps({
        "messages": [{"role": "user", "content": task_text}],
        "workspace": workspace,
        "effort": effort,
        "approval": "auto_edits",
        "pentest": pentest,
    }).encode()

    req = urllib.request.Request(
        f"{server}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )

    steps = 0
    edited_files: list[str] = []
    response_parts: list[str] = []
    started = time.time()
    buffer = b""

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            while True:
                chunk = resp.read(512)
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line_bytes, buffer = buffer.split(b"\n", 1)
                    line = line_bytes.decode("utf-8", errors="replace").rstrip("\r")
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:]
                    if payload in ("[DONE]", ""):
                        continue
                    try:
                        ev = json.loads(payload)
                    except json.JSONDecodeError:
                        continue

                    ev_type = ev.get("type", "")
                    if ev_type == "step":
                        steps = max(steps, ev.get("n", steps))
                    elif ev_type == "text":
                        response_parts.append(ev.get("content", ""))
                    elif ev_type in ("write_file", "edit_file", "multi_replace",
                                     "append_file", "edit_function", "add_to_class"):
                        f = ev.get("file") or ev.get("path") or ""
                        if f and f not in edited_files:
                            edited_files.append(f)
                    elif ev_type == "done":
                        steps = ev.get("steps", steps)
    except Exception as e:
        return {"steps": steps, "elapsed": round(time.time() - started, 1),
                "edited_files": edited_files, "response": "".join(response_parts),
                "error": str(e)}

    return {"steps": steps, "elapsed": round(time.time() - started, 1),
            "edited_files": edited_files, "response": "".join(response_parts), "error": None}


# ── Git reset ─────────────────────────────────────────────────────────────────

def _reset_project(project_dir: Path) -> bool:
    """Reset project directory to original state using git checkout."""
    r = subprocess.run(
        ["git", "checkout", "--", "."],
        cwd=project_dir,
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        # If not in git, restore from backup
        backup = project_dir.parent / "project_backup"
        if backup.exists():
            shutil.rmtree(project_dir)
            shutil.copytree(backup, project_dir)
            return True
        return False
    return True


def _ensure_backup(project_dir: Path) -> None:
    """Create a backup of the original project if not in git."""
    try:
        r = subprocess.run(["git", "status"], cwd=project_dir, capture_output=True)
        if r.returncode == 0:
            return  # in git, no backup needed
    except FileNotFoundError:
        pass
    backup = project_dir.parent / "project_backup"
    if not backup.exists():
        shutil.copytree(project_dir, backup)


# ── Test runner ───────────────────────────────────────────────────────────────

def _run_tests(test_path: str, project_dir: Path) -> dict:
    """Run pytest on a specific test path. Returns {"passed": bool, "output": str, "duration": float}."""
    # test_path is relative to benchmark dir, e.g. "project/tests/test_cart.py::TestRemoveItem"
    abs_path = HERE / test_path if not os.path.isabs(test_path) else Path(test_path)
    started = time.time()
    r = subprocess.run(
        [sys.executable, "-m", "pytest", str(abs_path), "-v", "--tb=short", "-q"],
        cwd=HERE,
        capture_output=True, text=True,
        timeout=60,
    )
    return {
        "passed": r.returncode == 0,
        "output": (r.stdout + r.stderr)[-3000:],
        "duration": round(time.time() - started, 2),
    }


# ── Benchmark core ────────────────────────────────────────────────────────────

def run_task(task: dict, server: str, effort: str, project_dir: Path,
             dry_run: bool = False) -> dict:
    """Run one benchmark task. Returns result dict."""
    print(f"\n{'='*60}")
    print(f"[{task['id']}] {task['title']}")
    print(f"  Type: {task['type']}  Difficulty: {task.get('difficulty','?')}  Effort: {effort}")

    if dry_run:
        print("  [DRY RUN] skipping execution")
        return {"task_id": task["id"], "dry_run": True}

    # Reset project to original state
    print("  Resetting project...", end=" ", flush=True)
    if not _reset_project(project_dir):
        print("WARN: could not reset (no git or backup)")
    else:
        print("ok")

    # Run tests BEFORE to establish baseline
    baseline = _run_tests(task["verification_group"], project_dir)
    print(f"  Baseline tests: {'PASS' if baseline['passed'] else 'FAIL'} ({baseline['duration']}s)")

    # Call SmartOrch agent
    print(f"  Calling SmartOrch (effort={effort})...", flush=True)
    agent_result = _stream_agent(
        server=server,
        task_text=task["description"],
        workspace=str(project_dir),
        effort=effort,
    )

    if agent_result["error"]:
        print(f"  Agent ERROR: {agent_result['error']}")
        return {
            "task_id": task["id"], "type": task["type"], "effort": effort,
            "steps": 0, "elapsed": 0, "edited_files": [],
            "tests_passed": False, "error": agent_result["error"],
        }

    print(f"  Agent: {agent_result['steps']} steps, {agent_result['elapsed']}s")
    print(f"  Edited: {agent_result['edited_files'] or '(none)'}")

    # Check if the right file was edited
    expected_file = task.get("file", "")
    edited_correct = any(expected_file in f for f in agent_result["edited_files"])

    # Run verification tests
    test_result = _run_tests(task["verification_group"], project_dir)
    print(f"  Tests after: {'PASS ✓' if test_result['passed'] else 'FAIL ✗'} ({test_result['duration']}s)")

    return {
        "task_id":       task["id"],
        "task_title":    task["title"],
        "type":          task["type"],
        "difficulty":    task.get("difficulty", "?"),
        "effort":        effort,
        "steps":         agent_result["steps"],
        "elapsed":       agent_result["elapsed"],
        "edited_files":  agent_result["edited_files"],
        "edited_correct_file": edited_correct,
        "baseline_pass": baseline["passed"],
        "tests_passed":  test_result["passed"],
        "test_output":   test_result["output"] if not test_result["passed"] else "",
        "error":         None,
    }


def run_benchmark(tasks: list[dict], server: str, efforts: list[str],
                  project_dir: Path, dry_run: bool = False) -> list[dict]:
    results = []
    for effort in efforts:
        print(f"\n{'#'*60}")
        print(f"# EFFORT LEVEL: {effort.upper()}")
        print(f"{'#'*60}")
        for task in tasks:
            r = run_task(task, server, effort, project_dir, dry_run)
            results.append(r)
    return results


# ── Report ────────────────────────────────────────────────────────────────────

def generate_report(results: list[dict], efforts: list[str]) -> str:
    lines = [
        "# SmartOrch Benchmark Report",
        f"\nGenerated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]

    for effort in efforts:
        effort_results = [r for r in results if r.get("effort") == effort]
        if not effort_results:
            continue
        passed = sum(1 for r in effort_results if r.get("tests_passed"))
        total  = len(effort_results)
        avg_steps = sum(r.get("steps", 0) for r in effort_results) / max(total, 1)
        avg_time  = sum(r.get("elapsed", 0) for r in effort_results) / max(total, 1)

        lines.append(f"\n## Effort: {effort.upper()}")
        lines.append(f"\n**Score: {passed}/{total} ({100*passed//max(total,1)}%)** | "
                     f"avg steps: {avg_steps:.1f} | avg time: {avg_time:.1f}s\n")
        lines.append("| Task | Type | Diff | Steps | Time | Edited OK | Tests |")
        lines.append("|------|------|------|-------|------|-----------|-------|")
        for r in effort_results:
            tests = "✅" if r.get("tests_passed") else "❌"
            edited = "✅" if r.get("edited_correct_file") else "⚠️"
            err = f" `{r['error'][:40]}`" if r.get("error") else ""
            lines.append(
                f"| {r.get('task_id','')} | {r.get('type','')} | {r.get('difficulty','')} "
                f"| {r.get('steps','-')} | {r.get('elapsed','-')}s "
                f"| {edited} | {tests}{err} |"
            )

    # Comparison table if multiple efforts
    if len(efforts) > 1:
        lines.append("\n## Comparison by Task\n")
        task_ids = sorted({r.get("task_id") for r in results if r.get("task_id")})
        header = "| Task | " + " | ".join(e.upper() for e in efforts) + " |"
        sep    = "|------|" + "|".join("------" for _ in efforts) + "|"
        lines.append(header)
        lines.append(sep)
        for tid in task_ids:
            row = f"| {tid} |"
            for effort in efforts:
                r = next((x for x in results if x.get("task_id") == tid and x.get("effort") == effort), None)
                if r is None:
                    row += " - |"
                elif r.get("tests_passed"):
                    row += f" ✅ {r.get('elapsed',0):.0f}s |"
                else:
                    row += f" ❌ {r.get('elapsed',0):.0f}s |"
            lines.append(row)

    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="SmartOrch benchmark runner")
    parser.add_argument("--server", default="http://localhost:8700",
                        help="SmartOrch server URL (default: http://localhost:8700)")
    parser.add_argument("--task", help="Run only this task id")
    parser.add_argument("--type", dest="task_type", help="Filter by task type (bugfix|feature|refactor|test)")
    parser.add_argument("--effort", default="normal",
                        help="Effort level: rapido|normal|maximo (default: normal)")
    parser.add_argument("--ablate", help="Comma-separated list of effort levels to compare, e.g. rapido,normal,maximo")
    parser.add_argument("--dry-run", action="store_true", help="Show tasks without running them")
    parser.add_argument("--output", help="Output report path (default: reports/YYYYMMDD_HHMMSS.md)")
    args = parser.parse_args()

    # Load tasks
    with open(TASKS_FILE, encoding="utf-8") as f:
        tasks = json.load(f)

    if args.task:
        tasks = [t for t in tasks if t["id"] == args.task]
        if not tasks:
            print(f"Task '{args.task}' not found")
            sys.exit(1)

    if args.task_type:
        tasks = [t for t in tasks if t["type"] == args.task_type]

    efforts = [e.strip() for e in args.ablate.split(",")] if args.ablate else [args.effort]

    print(f"SmartOrch Benchmark — {len(tasks)} tasks × {len(efforts)} effort level(s)")
    print(f"Server: {args.server}")
    print(f"Project: {PROJECT_DIR}")

    _ensure_backup(PROJECT_DIR)

    results = run_benchmark(tasks, args.server, efforts, PROJECT_DIR, args.dry_run)

    report = generate_report(results, efforts)
    print("\n" + "=" * 60)
    print(report)

    REPORT_DIR.mkdir(exist_ok=True)
    out_path = args.output or str(REPORT_DIR / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.md")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"\nReport saved: {out_path}")

    # JSON results
    json_path = out_path.replace(".md", ".json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"JSON data:   {json_path}")


if __name__ == "__main__":
    main()
