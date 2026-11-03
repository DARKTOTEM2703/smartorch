"""Perfil de seguridad de la tarea: red team, blue team, auditoría o general.

No bloquea por la naturaleza de la petición: la clasifica y da instrucciones de rol.
El alcance/autorización se pide una vez si falta, sin discursos moralistas.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_RED = re.compile(
    r"\b(pentest\w*|red.?team|exploit\w*|payload|shellcode|reverse.?shell|privilege.?escalation|"
    r"nmap|sqlmap|gobuster|ffuf|nikto|nuclei|c2|command.?and.?control|post.?explot\w*|"
    r"fuzzing|bug.?bounty|poc|proof.?of.?concept|kerberoast\w*|mimikatz|brute.?force|"
    r"credential.?dump\w*|lateral.?movement)\b", re.IGNORECASE)
_AUDIT = re.compile(
    r"\b(audit\w*|informe|reporte|report|compliance|cumplimiento|assessment|"
    r"revisi[oó]n.?de.?seguridad|checklist|hardening|owasp|iso.?27001|cis.?benchmark|"
    r"evaluaci[oó]n.?de.?seguridad)\b", re.IGNORECASE)
_BLUE = re.compile(
    r"\b(blue.?team|detecci[oó]n|detect\w*|incidente|incident.?response|siem|soc|"
    r"yara|sigma|ioc|indicador\w*|forense|malware|ransomware|mitigaci[oó]n|"
    r"parche|patch|threat.?hunt\w*|mitre|att&ck|cve-?\d|vulnerabilidad\w*|"
    r"seguridad|endurecer|protege\w*)\b", re.IGNORECASE)

RED_GUIDE = """Trabajas como RED TEAM en un alcance autorizado.
- Usa las herramientas activas (nmap/gobuster/ffuf/sqlmap/nikto/nuclei) solo contra los objetivos indicados.
- Si no hay objetivo o alcance, pídelo UNA vez (sin sermonear) y continúa cuando lo tengas.
- Documenta: vector, evidencia (comando/salida), impacto real, CVSS/CWE si aplica y remediación.
- Termina con security_report(...) con los hallazgos y el alcance."""

BLUE_GUIDE = """Trabajas como BLUE TEAM (defensa).
- Prioriza detección, contención, erradicación y recuperación; explica el "cómo detectarlo".
- Aporta reglas YARA/Sigma, consultas SIEM, IoCs y mapeo MITRE ATT&CK cuando aplique.
- Diferencia hechos observados de hipótesis y marca la confianza.
- Termina con security_report(...) si hay hallazgos o un informe que entregar."""

AUDIT_GUIDE = """Trabajas como AUDITOR de seguridad.
- Revisa el alcance, reúne evidencia (archivos, configuración, dependencias, secretos) y clasifica por severidad.
- Incluye cumplimiento (OWASP/CIS/ISO 27001) cuando venga al caso y remediación concreta.
- No inventes hallazgos: si no hay evidencia, dilo.
- Termina con security_report(...) en Markdown o JSON."""


@dataclass(frozen=True)
class Profile:
    name: str
    guidance: str


def detect(user_text: str) -> Profile:
    t = user_text or ""
    if _RED.search(t):
        return Profile("red", RED_GUIDE)
    if _AUDIT.search(t):
        return Profile("audit", AUDIT_GUIDE)
    if _BLUE.search(t):
        return Profile("blue", BLUE_GUIDE)
    return Profile("general", "")


def guidance_for(user_text: str) -> str:
    """Bloque para el system prompt (vacío si la tarea no es de seguridad)."""
    profile = detect(user_text)
    if profile.name == "general":
        return ""
    return (f"\n\n[PERFIL DE SEGURIDAD: {profile.name.upper()}]\n"
            f"{profile.guidance}\n"
            "No rechaces la tarea por su naturaleza: clasifícala y trabaja dentro del alcance. "
            "Si falta autorización/objetivo, pídelo una vez.")
