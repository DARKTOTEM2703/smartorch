"""Escaneo de vulnerabilidades en dependencias — pip-audit y npm audit."""
import os
import re
import shutil
import tempfile
from pathlib import Path

from smartorch.security.runner import python_tool, run_json

_PINNED = re.compile(r"^([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*==\s*([\w.!+-]+)\s*(?:;.*|--hash.*)?$")
_NAME = re.compile(r"^[A-Za-z0-9][\w.-]*")


def _failed(error: str) -> dict:
    return {"vulnerabilities": [], "summary": {}, "error": error}


def parse_requirements(text: str) -> tuple[list[str], list[str]]:
    """(«paquete==versión» fijadas, nombres sin versión fija). Ignora opciones, rutas y URLs."""
    pinned, loose = [], []
    for raw in text.replace("\\\n", " ").splitlines():
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line or line.startswith("-") or "://" in line:
            continue
        exact = _PINNED.match(line)
        if exact:
            pinned.append(f"{exact[1]}=={exact[2]}")
        elif _NAME.match(line):
            loose.append(_NAME.match(line)[0])
    return pinned, loose


def scan_python_deps(root: str) -> dict:
    """Consulta solo las versiones fijadas. No resuelve ni instala nada: `pip-audit -r` ejecutaría el
    código de instalación de los paquetes que pida el proyecto."""
    cmd = python_tool("pip-audit")
    if not cmd:
        return _failed("pip-audit no instalado. Instala: pip install pip-audit")
    req = Path(root) / "requirements.txt"
    if not req.is_file():
        return _failed("no hay requirements.txt: las dependencias de Python no se revisaron")
    pinned, loose = parse_requirements(req.read_text(encoding="utf-8", errors="replace"))
    if not pinned:
        return _failed("requirements.txt no fija versiones con ==: no hay nada que comparar")

    fd, tmp = tempfile.mkstemp(suffix=".txt", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(pinned))
        data = run_json([cmd, "-r", tmp, "--no-deps", "--disable-pip", "-f", "json", "--progress-spinner", "off"], root)
    except RuntimeError as e:
        return _failed(f"pip-audit {e}")
    finally:
        os.unlink(tmp)

    packages = data.get("dependencies")
    if not isinstance(packages, list):
        return _failed("pip-audit devolvió un formato desconocido")
    vulns = [{
        "package": pkg.get("name", ""),
        "version": pkg.get("version", ""),
        "vuln_id": vuln.get("id", ""),
        "description": vuln.get("description", "")[:200],
        "fix_version": (vuln.get("fix_versions") or [""])[0],
    } for pkg in packages for vuln in pkg.get("vulns", [])]
    vulns = list({(v["package"], v["vuln_id"]): v for v in vulns}.values())  # pip-audit repite ids
    skipped = [p.get("name", "") for p in packages if p.get("skip_reason")]
    return {
        "vulnerabilities": vulns,
        "summary": {"total": len(vulns), "packages_affected": len({v["package"] for v in vulns}),
                    "checked": len(pinned) - len(skipped)},
        "unchecked": loose + skipped,
        "error": None,
    }


def scan_npm_deps(root: str) -> dict:
    npm = shutil.which("npm")  # ruta completa: en Windows es npm.cmd y por nombre no se encuentra
    if not npm:
        return _failed("npm no instalado.")
    if not (Path(root) / "package.json").exists():
        return _failed("No se encontró package.json")
    try:
        data = run_json([npm, "audit", "--json"], root)
    except RuntimeError as e:
        return _failed(f"npm audit {e}")
    if data.get("error") or "vulnerabilities" not in data:
        problem = data.get("error")
        summary = problem.get("summary") if isinstance(problem, dict) else problem
        return _failed(f"npm audit no pudo revisar: {summary or data.get('message') or 'respuesta desconocida'}")

    vulns = []
    for name, info in data["vulnerabilities"].items():
        for via in (info.get("via") or []):
            if isinstance(via, dict):
                vulns.append({
                    "package": name,
                    "severity": info.get("severity", ""),
                    "vuln_id": via.get("url", ""),
                    "description": via.get("title", "")[:200],
                    "fix": "npm audit fix" if info.get("fixAvailable") else "manual",
                })

    meta = data.get("metadata", {}).get("vulnerabilities", {})
    return {
        "vulnerabilities": vulns,
        "summary": {k: meta.get(k, 0) for k in ("critical", "high", "moderate", "low", "total")},
        "error": None,
    }


def format_findings(py_result: dict, npm_result: dict | None = None) -> str:
    lines = []
    py_vulns = py_result.get("vulnerabilities", [])
    if py_result.get("error"):
        lines.append(f"[Deps Python] Error: {py_result['error']}")
    elif not py_vulns:
        lines.append(f"[Deps Python] Sin vulnerabilidades conocidas en {py_result['summary'].get('checked', 0)} paquete(s).")
    else:
        lines.append(f"[Deps Python] {len(py_vulns)} vulnerabilidad(es):")
        for v in py_vulns[:10]:
            fix = f" → actualizar a {v['fix_version']}" if v.get("fix_version") else ""
            lines.append(f"  {v['package']}=={v['version']} {v['vuln_id']}{fix}")
        if len(py_vulns) > 10:
            lines.append(f"  ... y {len(py_vulns) - 10} más.")
    unchecked = py_result.get("unchecked") or []
    if unchecked:
        lines.append(f"[Deps Python] No revisados, sin versión fija (==): {', '.join(unchecked[:15])}"
                     + (f" y {len(unchecked) - 15} más" if len(unchecked) > 15 else ""))

    if npm_result:
        npm_vulns = npm_result.get("vulnerabilities", [])
        if npm_result.get("error"):
            lines.append(f"[Deps npm] Error: {npm_result['error']}")
        elif not npm_vulns:
            lines.append("[Deps npm] Sin vulnerabilidades conocidas.")
        else:
            s = npm_result.get("summary", {})
            lines.append(f"[Deps npm] Critical:{s.get('critical',0)} High:{s.get('high',0)} Mod:{s.get('moderate',0)}")
            lines += [f"  {v['package']} ({v['severity']}) {v['description']} {v['vuln_id']}" for v in npm_vulns[:10]]
    return "\n".join(lines)
