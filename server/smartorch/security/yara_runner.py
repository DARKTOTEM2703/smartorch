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


def compile_rule(rule_text: str) -> str:
    """Compila una regla YARA. Returns ruta al .yar temporal. Raises RuntimeError si YARA no disponible."""
    if _has_yara_python():
        import yara
        try:
            yara.compile(source=rule_text)
        except yara.SyntaxError as e:
            raise ValueError(f"Regla YARA inválida: {e}") from e
        tmp = tempfile.NamedTemporaryFile(suffix=".yar", delete=False, mode="w")
        tmp.write(rule_text)
        tmp.close()
        return tmp.name
    elif _has_yara_cli():
        tmp = tempfile.NamedTemporaryFile(suffix=".yar", delete=False, mode="w")
        tmp.write(rule_text)
        tmp.close()
        r = subprocess.run(["yara", tmp.name, os.devnull],
                           capture_output=True, text=True, timeout=10)
        if r.returncode not in (0, 1):
            os.unlink(tmp.name)
            raise ValueError(f"Regla YARA inválida: {r.stderr[:200]}")
        return tmp.name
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
            r = subprocess.run(["yara", "-r", rule_path, target_path],
                               capture_output=True, text=True, timeout=60)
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
