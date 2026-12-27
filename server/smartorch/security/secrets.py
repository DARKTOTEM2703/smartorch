"""Detección de secretos hardcodeados — regex pura, sin dependencias externas."""
import fnmatch
import os
import re
from pathlib import Path

# Archivos que ni el agente ni los índices leen: su contenido acabaría en el contexto del modelo.
SENSITIVE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "*.pfx", "*.p12",
                      "credentials*", "*.kdbx", "*.keystore", ".npmrc", ".pypirc", ".netrc")

SECRET_PATTERNS = [
    ("AWS Access Key",       re.compile(r"AKIA[0-9A-Z]{16}")),
    ("AWS Secret Key",       re.compile(r"(?i)aws_secret_access_key\s*[=:]\s*['\"]?[A-Za-z0-9/+=]{40}['\"]?")),
    ("GitHub Token",         re.compile(r"gh[pso]_[A-Za-z0-9_]{36,255}")),
    ("Google API Key",       re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("Stripe Secret Key",    re.compile(r"sk_live_[0-9a-zA-Z]{24,}")),
    ("Private Key Header",   re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY")),
    ("JWT Token",            re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("Generic API Key",      re.compile(r"(?i)(api[_-]?key|apikey|api[_-]?secret)\s*[=:]\s*['\"][A-Za-z0-9/+=_-]{20,}['\"]")),
    ("Generic Password",     re.compile(r"(?i)(password|passwd|pwd|secret)\s*[=:]\s*['\"][^'\"]{8,}['\"]")),
    ("Database URL",         re.compile(r"(?i)(postgresql|mysql|mongodb|redis)://[^:]+:[^@]+@")),
    ("Slack Token",          re.compile(r"xox[baprs]-[0-9A-Za-z\-]{10,}")),
    ("Discord Token",        re.compile(r"(?i)discord[_-]?token\s*[=:]\s*['\"][A-Za-z0-9_-]{59,}['\"]")),
    ("Telegram Bot Token",   re.compile(r"[0-9]{8,10}:[A-Za-z0-9_-]{35}")),
    ("Bearer Token",         re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-\.]{20,}")),
]

EXCLUDE_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".env", "dist", "build"}
EXCLUDE_EXTS = {".pyc", ".pyo", ".so", ".dll", ".exe", ".bin", ".lock", ".png", ".jpg",
                ".jpeg", ".gif", ".ico", ".woff", ".ttf"}
TEXT_EXTS = {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml",
             ".env", ".cfg", ".ini", ".sh", ".bash", ".rb", ".go", ".rs", ".java",
             ".cs", ".php", ".html", ".xml", ".md", ".txt"}


_NAME = re.compile(r"([A-Za-z_][\w.-]{0,50})[\"']?\s*[:=]")


def is_sensitive_name(name: str) -> bool:
    return any(fnmatch.fnmatch(name.lower(), pat) for pat in SENSITIVE_PATTERNS)


def _redacted(line: str) -> str:
    """Solo el nombre de la variable: el resto de la línea puede contener más partes del secreto."""
    m = _NAME.search(line)
    if not m or any(p.search(m.group(1)) for _, p in SECRET_PATTERNS):
        return "[oculto]"
    return f"{m.group(1)} = [oculto]"


def scan_file(path: str) -> list[dict]:
    p = Path(path)
    if p.suffix.lower() in EXCLUDE_EXTS:
        return []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except (OSError, PermissionError):
        return []
    findings = []
    for line_num, line in enumerate(text.splitlines(), 1):
        for name, pattern in SECRET_PATTERNS:
            m = pattern.search(line)
            if m:
                findings.append({
                    "file": str(path),
                    "line": line_num,
                    "type": name,
                    "snippet": _redacted(line),
                })
    return findings


def scan_project(root: str, exclude_patterns: list[str] | None = None) -> dict:
    root_path = Path(root)
    all_findings: list[dict] = []
    files_scanned = 0

    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".")]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            if fpath.is_symlink() or fpath.suffix.lower() in EXCLUDE_EXTS:
                continue
            if fpath.suffix and fpath.suffix.lower() not in TEXT_EXTS:
                try:
                    if fpath.stat().st_size > 1_000_000:
                        continue
                except OSError:
                    continue
            files_scanned += 1
            all_findings.extend(scan_file(str(fpath)))

    by_type: dict[str, int] = {}
    for f in all_findings:
        by_type[f["type"]] = by_type.get(f["type"], 0) + 1

    return {"findings": all_findings, "summary": by_type,
            "files_scanned": files_scanned, "total": len(all_findings)}


def format_findings(result: dict, max_findings: int = 20) -> str:
    total = result.get("total", 0)
    if total == 0:
        return f"[Secretos] Sin secretos detectados ({result.get('files_scanned', 0)} archivos)."
    lines = [f"[Secretos] ⚠ {total} secreto(s) en {result.get('files_scanned', 0)} archivos:"]
    for f in result.get("findings", [])[:max_findings]:
        lines.append(f"  {f['file']}:{f['line']} — {f['type']}: {f['snippet'][:80]}")
    if total > max_findings:
        lines.append(f"  ... y {total - max_findings} más.")
    return "\n".join(lines)
