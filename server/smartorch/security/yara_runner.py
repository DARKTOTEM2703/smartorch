"""Ejecución de reglas YARA para análisis de malware."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _has_yara_python() -> bool:
    try:
        import yara  # noqa: F401
        return True
    except ImportError:
        return False


def _has_yara_cli() -> bool:
    return bool(shutil.which("yara"))


def _write_rule(text: str) -> str:
    with tempfile.NamedTemporaryFile(suffix=".yar", delete=False, mode="w", encoding="utf-8") as tmp:
        tmp.write(text)
    return tmp.name


def _yara_cli(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["yara", *args], capture_output=True, text=True, timeout=60,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("yara no terminó en 60 s") from e


def compile_rule(rule_text: str) -> str:
    """Compila una regla YARA. Returns ruta al .yar temporal. Raises RuntimeError si YARA no disponible."""
    if _has_yara_python():
        import yara
        try:
            yara.compile(source=rule_text)
        except yara.SyntaxError as e:
            raise ValueError(f"Regla YARA inválida: {e}") from e
        return _write_rule(rule_text)
    elif _has_yara_cli():
        rule_path = _write_rule(rule_text)
        r = _yara_cli(rule_path, rule_path)  # se prueba contra su propio archivo: solo interesa si compila
        if r.returncode != 0:
            os.unlink(rule_path)
            raise ValueError(f"Regla YARA inválida: {r.stderr[:200]}")
        return rule_path
    else:
        raise RuntimeError("YARA no disponible. Instala: pip install yara-python")


def scan_with_rule(rule_path_or_text: str, target_path: str, is_text: bool = False) -> list[dict]:
    """Escanea target_path con regla YARA. Returns lista de matches."""
    if is_text:
        rule_path = compile_rule(rule_path_or_text)
        cleanup = True
    else:
        rule_path = rule_path_or_text
        cleanup = False

    matches = []
    try:
        if _has_yara_python():
            import yara
            rules = yara.compile(filepath=rule_path)
            target = Path(target_path)
            paths = list(target.rglob("*")) if target.is_dir() else [target]
            for p in paths:
                if not p.is_file():
                    continue
                try:
                    for m in rules.match(str(p)):
                        matches.append({"rule": m.rule, "file": str(p),
                                        "tags": list(m.tags), "meta": dict(m.meta)})
                except yara.Error:
                    pass
        elif _has_yara_cli():
            r = _yara_cli("-r", rule_path, target_path)
            if r.returncode != 0 and not r.stdout.strip():
                raise RuntimeError(f"yara falló: {r.stderr.strip()[:200]}")
            for line in r.stdout.splitlines():
                parts = line.split(" ", 1)
                if len(parts) == 2:
                    matches.append({"rule": parts[0], "file": parts[1], "tags": [], "meta": {}})
    finally:
        if cleanup and os.path.exists(rule_path):
            os.unlink(rule_path)

    return matches


def format_matches(matches: list[dict]) -> str:
    if not matches:
        return "[YARA] Sin matches."
    lines = [f"[YARA] {len(matches)} match(es):"]
    for m in matches[:20]:
        tags = f" [{', '.join(m['tags'])}]" if m["tags"] else ""
        lines.append(f"  {m['rule']}{tags} → {m['file']}")
    return "\n".join(lines)
