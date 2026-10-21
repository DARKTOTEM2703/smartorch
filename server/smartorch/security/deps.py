"""Escaneo de vulnerabilidades en dependencias — pip-audit y npm audit."""
import json
import shutil
import subprocess
from pathlib import Path


def scan_python_deps(root: str) -> dict:
    if not shutil.which("pip-audit"):
        return {"vulnerabilities": [], "summary": {},
                "error": "pip-audit no instalado. Instala: pip install pip-audit"}

    root_path = Path(root)
    cmd = ["pip-audit", "-f", "json"]
    if (root_path / "requirements.txt").exists():
        cmd += ["-r", str(root_path / "requirements.txt")]

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=root)
        data = json.loads(r.stdout or "[]")
    except Exception as e:
        return {"vulnerabilities": [], "summary": {}, "error": str(e)}

    vulns = []
    if isinstance(data, list):
        for pkg in data:
            for vuln in pkg.get("vulns", []):
                vulns.append({
                    "package": pkg.get("name", ""),
                    "version": pkg.get("version", ""),
                    "vuln_id": vuln.get("id", ""),
                    "description": vuln.get("description", "")[:200],
                    "fix_version": (vuln.get("fix_versions") or [""])[0],
                })

    return {
        "vulnerabilities": vulns,
        "summary": {"total": len(vulns), "packages_affected": len({v["package"] for v in vulns})},
        "error": None,
    }


def scan_npm_deps(root: str) -> dict:
    if not shutil.which("npm"):
        return {"vulnerabilities": [], "summary": {}, "error": "npm no instalado."}
    if not (Path(root) / "package.json").exists():
        return {"vulnerabilities": [], "summary": {}, "error": "No se encontró package.json"}

    try:
        r = subprocess.run(["npm", "audit", "--json"], capture_output=True, text=True,
                           timeout=120, cwd=root)
        data = json.loads(r.stdout or "{}")
    except Exception as e:
        return {"vulnerabilities": [], "summary": {}, "error": str(e)}

    vulns = []
    for name, info in data.get("vulnerabilities", {}).items():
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
        lines.append("[Deps Python] Sin vulnerabilidades conocidas.")
    else:
        lines.append(f"[Deps Python] {len(py_vulns)} vulnerabilidad(es):")
        for v in py_vulns[:10]:
            fix = f" → actualizar a {v['fix_version']}" if v.get("fix_version") else ""
            lines.append(f"  {v['package']}=={v['version']} {v['vuln_id']}{fix}")

    if npm_result:
        npm_vulns = npm_result.get("vulnerabilities", [])
        if npm_result.get("error"):
            lines.append(f"[Deps npm] Error: {npm_result['error']}")
        elif not npm_vulns:
            lines.append("[Deps npm] Sin vulnerabilidades conocidas.")
        else:
            s = npm_result.get("summary", {})
            lines.append(f"[Deps npm] Critical:{s.get('critical',0)} High:{s.get('high',0)} Mod:{s.get('moderate',0)}")
    return "\n".join(lines)
