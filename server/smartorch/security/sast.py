"""SAST engine: bandit para Python, semgrep si disponible."""
from smartorch.security.runner import python_tool, run_json


def _issue_text(issue: dict) -> str:
    text = issue.get("issue_text", "")
    # B105-B107 incluyen la contraseña encontrada en el mensaje.
    return text.split(":", 1)[0] + ": [oculto]" if issue.get("test_id") in ("B105", "B106", "B107") else text


def run_bandit(root: str, targets: list[str] | None = None, severity: str = "medium") -> dict:
    """Corre bandit en el proyecto o archivos específicos."""
    bandit = python_tool("bandit")
    if not bandit:
        return {"findings": [], "summary": {}, "error": "bandit no instalado. Instala: pip install bandit"}

    sev_map = {"low": "-l", "medium": "-ll", "high": "-lll"}
    sev_flag = sev_map.get(severity, "-ll")

    cmd = [bandit, "-r", "-f", "json", sev_flag]
    if targets:
        cmd += [str(t) for t in targets]
    else:
        cmd.append(str(root))

    try:
        data = run_json(cmd, root)
    except RuntimeError as e:
        return {"findings": [], "summary": {}, "error": f"bandit {e}"}

    findings = []
    for issue in data.get("results", []):
        findings.append({
            "file": issue.get("filename", ""),
            "line": issue.get("line_number", 0),
            "severity": issue.get("issue_severity", ""),
            "confidence": issue.get("issue_confidence", ""),
            "issue": _issue_text(issue),
            "cwe": issue.get("issue_cwe", {}).get("id", ""),
            "test_id": issue.get("test_id", ""),
        })

    meta = data.get("metrics", {}).get("_totals", {})
    summary = {
        "high": int(meta.get("SEVERITY.HIGH", 0)),
        "medium": int(meta.get("SEVERITY.MEDIUM", 0)),
        "low": int(meta.get("SEVERITY.LOW", 0)),
        "total": len(findings),
    }
    unread = [e.get("filename", "") for e in data.get("errors", [])]
    return {"findings": findings, "summary": summary, "unread": unread, "error": None}


def format_findings(result: dict, max_findings: int = 20) -> str:
    if result.get("error"):
        return f"[SAST] Error: {result['error']}"
    findings = result.get("findings", [])[:max_findings]
    unread = result.get("unread") or []
    note = f"\n[SAST] {len(unread)} archivo(s) no se pudieron analizar: {', '.join(unread[:5])}" if unread else ""
    if not findings:
        return "[SAST] Sin hallazgos de seguridad." + note
    s = result["summary"]
    lines = [f"[SAST] {s.get('total', 0)} hallazgos (High:{s.get('high',0)} Med:{s.get('medium',0)} Low:{s.get('low',0)}):"]
    for f in findings:
        cwe = f" CWE-{f['cwe']}" if f["cwe"] else ""
        lines.append(f"  {f['severity']} {f['file']}:{f['line']} — {f['issue']}{cwe}")
    if len(result.get("findings", [])) > max_findings:
        lines.append(f"  ... y {len(result['findings']) - max_findings} más.")
    return "\n".join(lines) + note
