"""
Herramientas del agente SmartOrch.

Seguridad (por diseno):
  - Todo ocurre dentro de UN workspace (Sandbox): no se puede salir con `..` ni por symlinks.
  - Archivos sensibles (.env, llaves, credenciales) no se leen ni se escriben.
  - Leer/buscar son automaticos; escribir, editar y ejecutar comandos requieren aprobacion.
  - Hay comandos que se rechazan siempre, aunque el usuario apruebe.
"""
import ast
import difflib
import fnmatch
import functools
import importlib.util
import inspect
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from smartorch.agent import processes as P
from smartorch.security.secrets import is_sensitive_name

logger = logging.getLogger(__name__)

MAX_READ_BYTES = 200_000
MAX_OUTPUT_CHARS = 8_000
MAX_LIST_ENTRIES = 300
MAX_SEARCH_HITS = 60
MAX_COMMAND_SECONDS = 120

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", "target", ".idea"}

BLOCKED_COMMANDS = [
    r"\brm\s+(-[a-z]*\s+)*(/|~|\*|\.\.)(\s|$)",
    r"\brm\s+(-[a-z]*\s+)*(\.|\./)(\s|$)",
    r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+/",
    r"\bdel\s+(/[a-z]\s+)*[a-z]:\\",
    r"\b(del|erase)\s+/[sq]\b",
    r"\brd\s+/s\b",
    r"remove-item\b.*-recurse.*([a-z]:\\|\\\\|~)",
    r"\bformat\s+[a-z]:",
    r"\b(mkfs|diskpart|shutdown|reboot|halt|poweroff)\b",
    r"\breg\s+delete\b",
    r":\(\)\s*\{",
    r"\b(curl|wget|iwr|invoke-webrequest)\b[^|]*\|\s*(sh|bash|zsh|iex|invoke-expression|powershell|pwsh)",
    r"-enc(odedcommand)?\s",
    r"\bchmod\s+-r\s+777\s+/",
    r">\s*/dev/sd[a-z]",
    r"\bgit\s+clean\s+-[a-z]*[fdx]",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+(checkout|restore)\s+(--\s+)?\.\s*$",
    r"\bfind\b.*-delete\b",
    r"\bxargs\b.*\brm\b",
    r"\bshred\b",
]

# Comandos que el modo "auto" sigue ejecutando sin preguntar después de leer archivos del proyecto: solo
# verifican o listan. No están `cat` y compañía (para eso está read_file, que respeta los archivos sensibles),
# ni `npx`/`dlx` (descargan paquetes).
_SAFE_COMMANDS = [
    r"^pytest\b",
    r"^(python|py)(\d(\.\d+)?)?\s+-m\s+(pytest|unittest|ruff|black|mypy|flake8|isort)\b",
    r"^(npm|pnpm|yarn|bun)\s+(test|run\s+(test|lint|build|typecheck|check))\b",
    r"^cargo\s+(test|check|build|clippy)\b",
    r"^go\s+(test|build|vet)\b",
    r"^dotnet\s+(test|build)\b",
    r"^(mvn|mvnw|gradle|gradlew)\s+(test|build|check)\b",
    r"^(ruff|black|mypy|flake8|isort|eslint|prettier|tsc)\b",
    r"^git\s+(status|diff|log|show|blame)\b",
    r"^(ls|dir|pwd|echo|wc)\b",
]
_SHELL_META = re.compile(r"[;&|><`\n$%]", re.IGNORECASE)
# rutas fuera del proyecto, URLs y opciones que escriben o ejecutan otra cosa
_UNSAFE_ARG = re.compile(r"""\.\.|://|(^|[\s="':])([~/\\]|[A-Za-z]:)|\s--?(output|exec|toolexec|ext-diff)\b""")


class SandboxError(Exception):
    """Operacion fuera de los limites permitidos."""


@dataclass
class ToolOutcome:
    ok: bool
    output: str
    file: "Optional[str]" = None  # ruta relativa del archivo escrito/editado (para abrir con un click)
    files: list = field(default_factory=list)  # varios archivos (apply_patch)


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... recortado, {len(text) - limit} caracteres mas]"


_SECRET_ENV = re.compile(r"(API_?KEY|TOKEN|SECRET|PASSWORD|PASSWD)", re.IGNORECASE)


def redact_env(text: str) -> str:
    """Los comandos heredan el entorno: el valor de una variable secreta no debe llegar al modelo (puede ser en la nube)."""
    values = [v for k, v in os.environ.items() if _SECRET_ENV.search(k) and len(v) >= 12]
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, "[oculto]")
    return text


def _plain_name(part: str) -> str:
    """Nombre tal como lo abriría Windows o macOS: `.GIT`, `.git.` y `.git::$DATA` son `.git`."""
    return part.split(":")[0].rstrip(". ").lower()


class Sandbox:
    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def resolve(self, rel: str) -> Path:
        candidate = (self.root / (rel or ".")).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise SandboxError(f"'{rel}' esta fuera del workspace")
        return candidate

    def rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root)).replace("\\", "/") or "."
        except ValueError:
            return str(path)

    def check_not_sensitive(self, path: Path) -> None:
        if is_sensitive_name(path.name):
            raise SandboxError(f"'{path.name}' parece contener secretos; el agente no lo toca")
        if ".git" in map(_plain_name, path.parts):
            raise SandboxError("el agente no modifica ni lee el interior de .git")

    def readable_files(self, base: Path):
        """Archivos bajo `base` cuyo contenido puede llegar al modelo."""
        for path in _iter_files(base):
            try:
                self.check_not_sensitive(path)
            except SandboxError:
                continue
            yield path

    def check_not_protected(self, path: Path) -> None:
        try:
            parts = path.resolve().relative_to(self.root).parts
        except ValueError:
            raise SandboxError(f"'{path}' esta fuera del workspace") from None
        if parts and _plain_name(parts[0]) == ".smartorch":
            raise SandboxError("el agente no puede escribir en .smartorch/ del proyecto")


def check_command(command: str) -> Optional[str]:
    """Devuelve el motivo si el comando se rechaza siempre, o None si puede pasar a aprobacion."""
    low = command.lower()
    for pattern in BLOCKED_COMMANDS:
        if re.search(pattern, low):
            return "comando bloqueado por seguridad (destructivo o de ejecucion remota)"
    if not command.strip():
        return "comando vacio"
    return None


def is_safe_command(command: str) -> bool:
    """True solo para comandos de verificación o listado dentro del proyecto (tests, lint, build, git de lectura)."""
    raw = (command or "").strip()
    if "\n" in raw or "\r" in raw:  # varias líneas son varios comandos; al normalizar espacios desaparecerían
        return False
    cmd = " ".join(raw.split())
    if not cmd or len(cmd) > 300:
        return False
    if check_command(cmd):
        return False
    if _SHELL_META.search(cmd) or _UNSAFE_ARG.search(cmd):
        return False
    if re.match(r"git\s", cmd, re.IGNORECASE) and any(
            is_sensitive_name(re.split(r"[:/\\]", word.strip("\"'"))[-1]) for word in cmd.split()[2:]):
        return False  # `git show HEAD:.env` enseñaría lo que read_file se niega a leer
    return any(re.match(pattern, cmd, re.IGNORECASE) for pattern in _SAFE_COMMANDS)


def is_mutating(tool: str) -> bool:
    """Herramientas que modifican archivos o ejecutan codigo: piden aprobacion y no corren en solo lectura."""
    return tool in ("write_file", "edit_file", "multi_replace", "append_file", "add_to_class", "add_test", "edit_function", "replace_in_files", "apply_patch", "run_command", "run_tests", "process_stop", "security_report",
                    "nmap_scan", "gobuster_scan", "ffuf_scan", "sqlmap_scan", "nikto_scan", "nuclei_scan", "diagnostics_exec")


def is_network(tool: str) -> bool:
    """Herramientas que salen a internet: siempre piden aprobacion (se muestra la consulta o la URL)."""
    return tool in ("web_search", "web_fetch", "platform_audit", "trivy_scan", "dep_audit", "nuclei_scan",
                    "nmap_scan", "gobuster_scan", "ffuf_scan", "sqlmap_scan", "nikto_scan")


# ── Implementaciones ─────────────────────────────────────────────────────────

def list_files(sb: Sandbox, path: str = ".") -> ToolOutcome:
    base = sb.resolve(path)
    if base.is_file():  # error tipico del modelo: orientarlo en vez de fallar
        lines = len(base.read_text(encoding="utf-8", errors="replace").splitlines()) if base.stat().st_size <= MAX_READ_BYTES else "muchas"
        return ToolOutcome(True, f"{sb.rel(base)} es un archivo ({lines} líneas), no una carpeta. Usa read_file para ver su contenido.")
    if not base.is_dir():
        return ToolOutcome(False, f"'{path}' no existe")
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        depth = len(Path(dirpath).relative_to(base).parts)
        if depth >= 3:
            dirnames[:] = []
        for name in sorted(filenames):
            if name.startswith(".") and name not in (".gitignore", ".env.example"):
                continue
            entries.append(sb.rel(Path(dirpath) / name))
            if len(entries) >= MAX_LIST_ENTRIES:
                entries.append("[... lista recortada]")
                return ToolOutcome(True, "\n".join(entries))
    return ToolOutcome(True, "\n".join(entries) or "(carpeta vacia)")


def read_file(sb: Sandbox, path: str, start_line: int = 1, end_line: int = 0) -> ToolOutcome:
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    if not p.is_file():
        return ToolOutcome(False, f"'{path}' no existe o no es un archivo")
    if p.stat().st_size > MAX_READ_BYTES:
        return ToolOutcome(False, f"'{path}' pesa {p.stat().st_size} bytes; pide un rango con start_line/end_line o usa search_text")
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, int(start_line or 1))
    end = int(end_line) if end_line and int(end_line) >= start else len(lines)
    numbered = [f"{i}: {line}" for i, line in enumerate(lines[start - 1:end], start=start)]
    return ToolOutcome(True, _truncate("\n".join(numbered)) or "(archivo vacio)")


def _iter_files(base: Path):
    """Recorre `base` sin seguir enlaces: podrían apuntar fuera del workspace o a un archivo sensible."""
    if base.is_file():
        yield base
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            path = Path(dirpath) / name
            if not path.is_symlink():
                yield path


def search_text(sb: Sandbox, pattern: str, path: str = ".") -> ToolOutcome:
    base = sb.resolve(path)
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return ToolOutcome(False, f"expresion regular invalida: {e}")
    hits: list[str] = []
    for fp in _iter_files(base):
        try:
            sb.check_not_sensitive(fp)
            if fp.stat().st_size > MAX_READ_BYTES:
                continue
            for n, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                if rx.search(line):
                    hits.append(f"{sb.rel(fp)}:{n}: {line.strip()[:200]}")
                    if len(hits) >= MAX_SEARCH_HITS:
                        return ToolOutcome(True, "\n".join(hits) + "\n[... mas resultados omitidos]")
        except (SandboxError, OSError):
            continue
    if hits and all(h.split(":", 1)[0].lower().endswith((".md", ".txt", ".rst")) for h in hits):
        hits.append("(Solo hay coincidencias en documentación, no en código. El código suele estar en inglés: prueba también "
                    "con el término en inglés, p. ej. 'discount' en vez de 'descuento'.)")
    return ToolOutcome(True, "\n".join(hits) or
                       "sin coincidencias. Prueba con otro término (el código suele estar en inglés: discount, price, user…), "
                       "uno más corto, o usa glob/list_files para ver los archivos.")


def _diff(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=f"a/{name}", tofile=f"b/{name}", n=2))


def _check_overwrite(p: Path, shown: str, content: str, overwrite: bool) -> None:
    """Sobrescribir un archivo existente borrando lo que tenia es el error mas caro de un modelo chico: se pide confirmacion explicita."""
    if overwrite or not p.is_file():
        return
    old = p.read_text(encoding="utf-8", errors="replace")
    if not old.strip():
        return
    lost = sorted(set(_DEF.findall(old)) - set(_DEF.findall(content))) if p.suffix == ".py" else []
    shrunk = p.suffix != ".py" and len(old) > 300 and len(content) < len(old) * 0.4
    if lost or shrunk:
        what = f"perdería: {', '.join(lost[:6])}" if lost else f"lo dejaría en {len(content)} de {len(old)} caracteres"
        raise SandboxError(
            f"write_file reemplazaría TODO {shown} y {what}. Para agregar código usa append_file o add_to_class; "
            "para cambiar algo concreto usa edit_file. Si de verdad quieres reescribir el archivo entero, "
            "repite con overwrite=true e incluye TODO lo que debe conservar.")


def preview_write(sb: Sandbox, path: str, content: str, overwrite: bool = False) -> str:
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    _check_overwrite(p, sb.rel(p), content, overwrite)
    if p.exists():
        return _truncate(_diff(p.read_text(encoding="utf-8", errors="replace"), content, sb.rel(p)) or "(sin cambios)", 6000)
    return _truncate(f"Archivo nuevo: {sb.rel(p)} ({len(content.splitlines())} lineas)\n\n{content}", 6000)


def write_file(sb: Sandbox, path: str, content: str, overwrite: bool = False) -> ToolOutcome:
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    sb.check_not_protected(p)
    if p.is_dir():
        return ToolOutcome(False, f"'{path}' es una carpeta")
    _check_overwrite(p, sb.rel(p), content, overwrite)
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="")
    return ToolOutcome(True, f"{'Sobrescrito' if existed else 'Creado'} {sb.rel(p)} ({len(content)} caracteres)", file=sb.rel(p))


_NUMBERED = re.compile(r"^\s*\d+[:|]\s?")


def _strip_line_numbers(text: str) -> str:
    """read_file muestra '9: codigo'; si el modelo copia esos prefijos, se quitan."""
    lines = text.split("\n")
    body = [l for l in lines if l.strip()]
    if body and all(_NUMBERED.match(l) for l in body):
        return "\n".join(_NUMBERED.sub("", l, count=1) for l in lines)
    return text


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _closest_hint(current: str, old_text: str) -> str:
    """Lo que el modelo necesita para reintentar: el archivo completo si es chico, o las lineas parecidas."""
    file_lines = current.splitlines()
    if not file_lines:
        return ""
    if len(current) <= 3500:
        shown = "\n".join(f"{n + 1}: {line}" for n, line in enumerate(file_lines))
        return f"\nContenido actual del archivo (copia el texto exacto, sin los números de línea):\n{shown}"
    target = next((l.strip() for l in old_text.splitlines() if l.strip()), "")
    best, score = 0, 0.0
    for i, line in enumerate(file_lines):
        ratio = difflib.SequenceMatcher(None, target, line.strip()).ratio()
        if ratio > score:
            best, score = i, ratio
    if not target or score < 0.5:
        return "\nLee el archivo con read_file y copia el texto exacto."
    lo, hi = max(0, best - 2), min(len(file_lines), best + 4)
    shown = "\n".join(f"{n + 1}: {file_lines[n]}" for n in range(lo, hi))
    return f"\nTexto parecido en el archivo (copia exactamente, sin los números de línea):\n{shown}"


def _compiles(code: str) -> bool:
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(code, "<edit>", "exec")
        return True
    except (SyntaxError, ValueError):
        return False


def _swap(current: str, old: str, new: str, python: bool) -> str:
    """Reemplaza `old` (único). Si se copió sin su sangría, solo la primera línea nueva la conserva:
    en Python, cuando eso rompe el archivo y sangrar el resto lo arregla, se sangra."""
    raw = current.replace(old, new, 1)
    at = current.index(old)
    lead = current[current.rfind("\n", 0, at) + 1: at]
    if not python or not lead or lead.strip() or "\n" not in new or _compiles(raw):
        return raw
    first, *rest = new.split("\n")
    shifted = current.replace(old, "\n".join([first] + [lead + l if l.strip() else l for l in rest]), 1)
    return shifted if _compiles(shifted) else raw


def _replace_unique(current: str, old_text: str, new_text: str, python: bool = False) -> str:
    if not old_text or not old_text.strip():
        raise SandboxError("old_text no puede estar vacío")

    # 1) coincidencia exacta (tambien tras quitar prefijos de numero de linea)
    for candidate in dict.fromkeys((old_text, _strip_line_numbers(old_text))):
        count = current.count(candidate)
        if count == 1:
            replacement = new_text if candidate == old_text else _strip_line_numbers(new_text)
            return _swap(current, candidate, replacement, python)
        if count > 1:
            raise SandboxError(f"old_text aparece {count} veces; incluye más contexto para que sea único")

    # 2) mismo bloque de lineas ignorando indentacion y espacios finales
    wanted = [l.strip() for l in _strip_line_numbers(old_text).strip("\n").split("\n")]
    lines = current.split("\n")
    stripped = [l.strip() for l in lines]
    hits = [i for i in range(len(lines) - len(wanted) + 1) if stripped[i : i + len(wanted)] == wanted]
    if len(hits) > 1:
        raise SandboxError(f"old_text coincide con {len(hits)} bloques; incluye más contexto para que sea único")
    if len(hits) == 1:
        i = hits[0]
        actual_indent = _indent(lines[i])
        given_first = _indent(next((l for l in _strip_line_numbers(old_text).split("\n") if l.strip()), ""))
        replacement = _strip_line_numbers(new_text).strip("\n").split("\n")
        if actual_indent != given_first:  # el modelo omitio o cambio la indentacion: se ajusta
            delta = actual_indent[len(given_first):] if actual_indent.startswith(given_first) else actual_indent
            replacement = [(delta + l) if l.strip() else l for l in replacement]
        return "\n".join(lines[:i] + replacement + lines[i + len(wanted):])

    raise SandboxError("old_text no aparece en el archivo; lee el archivo y copia el texto exacto." + _closest_hint(current, old_text))


def _edited(sb: Sandbox, path: str, old_text: str, new_text: str) -> tuple[Path, str, str]:
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    sb.check_not_protected(p)
    if p.is_dir():
        raise SandboxError(f"'{path}' es una carpeta; edit_file necesita la ruta de un archivo. Usa search_text para ver en qué "
                           "archivos aparece el texto, o replace_in_files para cambiarlo en todo el proyecto.")
    if not p.is_file():
        raise SandboxError(f"'{path}' no existe")
    current = p.read_text(encoding="utf-8", errors="replace")
    return p, current, _replace_unique(current, old_text, new_text, p.suffix == ".py")


def preview_edit(sb: Sandbox, path: str, old_text: str, new_text: str) -> str:
    p, current, updated = _edited(sb, path, old_text, new_text)
    return _truncate(_diff(current, updated, sb.rel(p)), 6000)


def edit_file(sb: Sandbox, path: str, old_text: str, new_text: str) -> ToolOutcome:
    p, _, updated = _edited(sb, path, old_text, new_text)
    p.write_text(updated, encoding="utf-8", newline="")
    return ToolOutcome(True, f"Editado {sb.rel(p)}", file=sb.rel(p))


def _multi_edited(sb: Sandbox, path: str, replacements: list[dict]) -> tuple[Path, str, str]:
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    sb.check_not_protected(p)
    if p.is_dir():
        raise SandboxError(f"'{path}' es una carpeta; multi_replace necesita la ruta de un archivo.")
    if not p.is_file():
        raise SandboxError(f"'{path}' no existe")
    if not replacements:
        raise SandboxError("replacements no puede estar vacío")
    current = p.read_text(encoding="utf-8", errors="replace")
    updated = current
    for item in replacements:
        old_text = item.get("old_text", "")
        new_text = item.get("new_text", "")
        updated = _replace_unique(updated, old_text, new_text, p.suffix == ".py")
    return p, current, updated


def preview_multi_replace(sb: Sandbox, path: str, replacements: list[dict]) -> str:
    p, current, updated = _multi_edited(sb, path, replacements)
    return _truncate(_diff(current, updated, sb.rel(p)), 6000)


def multi_replace(sb: Sandbox, path: str, replacements: list[dict]) -> ToolOutcome:
    p, _, updated = _multi_edited(sb, path, replacements)
    p.write_text(updated, encoding="utf-8", newline="")
    return ToolOutcome(True, f"Aplicados {len(replacements)} reemplazos en {sb.rel(p)}", file=sb.rel(p))



MAX_REPLACE_FILES = 60


def _replace_plan(sb: Sandbox, old: str, new: str, whole_word: bool, path: str) -> list[tuple[Path, str, str, int]]:
    if not old:
        raise SandboxError("'old' no puede estar vacío")
    base = sb.resolve(path or ".")
    use_word = whole_word and re.fullmatch(r"\w+", old) is not None
    rx = re.compile(r"\b" + re.escape(old) + r"\b" if use_word else re.escape(old))
    from smartorch.rag.chunker import is_indexable
    changes: list[tuple[Path, str, str, int]] = []
    for fp in _iter_files(base):
        try:
            sb.check_not_sensitive(fp)
            sb.check_not_protected(fp)
            if not is_indexable(fp) or fp.stat().st_size > MAX_READ_BYTES:
                continue
            text = fp.read_text(encoding="utf-8", errors="replace")
        except (SandboxError, OSError):
            continue
        updated, count = rx.subn(lambda _m: new, text)
        if count:
            changes.append((fp, text, updated, count))
        if len(changes) > MAX_REPLACE_FILES:
            raise SandboxError(f"Afecta a más de {MAX_REPLACE_FILES} archivos; acota con 'path'.")
    return changes


def preview_replace(sb: Sandbox, old: str, new: str, whole_word: bool = True, path: str = ".") -> str:
    changes = _replace_plan(sb, old, new, whole_word, path)
    if not changes:
        return f"No hay ninguna coincidencia de '{old}'."
    total = sum(c[3] for c in changes)
    lines = [f"Reemplazar '{old}' por '{new}': {total} ocurrencias en {len(changes)} archivos"]
    lines += [f"  {sb.rel(fp)} ({n})" for fp, _, _, n in changes]
    diffs = "\n".join(_diff(before, after, sb.rel(fp)) for fp, before, after, _ in changes[:6])
    return _truncate("\n".join(lines) + "\n\n" + diffs, 6000)


def replace_in_files(sb: Sandbox, old: str, new: str, whole_word: bool = True, path: str = ".") -> ToolOutcome:
    """Reemplaza un texto en todos los archivos de codigo del proyecto (renombrar funciones, variables...)."""
    changes = _replace_plan(sb, old, new, whole_word, path)
    if not changes:
        return ToolOutcome(False, f"No encontré '{old}' en ningún archivo. Usa search_text para ver cómo está escrito.")
    notes: list[str] = []
    for fp, _, updated, _ in changes:
        fp.write_text(updated, encoding="utf-8", newline="")
        problem = check_syntax(fp)
        if problem:
            notes.append(f"⚠ Error de sintaxis en {sb.rel(fp)}: {problem}")
    summary = ", ".join(f"{sb.rel(fp)} ({n})" for fp, _, _, n in changes)
    total = sum(c[3] for c in changes)
    out = f"Reemplazadas {total} ocurrencias en {len(changes)} archivos: {summary}"
    return ToolOutcome(True, out + ("\n" + "\n".join(notes) if notes else "\n✔ Sintaxis válida en los archivos modificados."))


_DEF = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+(\w+)", re.MULTILINE)


def _refuse_duplicate_append(path: str, current: str, content: str) -> None:
    """Un modelo chico suele volver a pegar lo que ya existe. Se rechaza con una guia de como hacerlo bien."""
    if not current.strip():
        return
    repeated = sorted(set(_DEF.findall(content)) & set(_DEF.findall(current)))
    if repeated:
        raise SandboxError(
            f"{', '.join(repeated)} ya existe en {path}; no lo repitas. Agrega solo lo que falta. "
            "Para cambiar algo existente usa edit_file; para añadir un método dentro de una clase "
            "(p. ej. un test de unittest) usa add_to_class(path, class_name, content).")
    existing = {line.strip() for line in current.splitlines() if line.strip()}
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if len(lines) >= 4 and sum(line in existing for line in lines) / len(lines) >= 0.7:
        raise SandboxError(f"Casi todo ese contenido ya está en {path}. Agrega solo lo NUEVO, no el archivo completo otra vez.")


def _appended(sb: Sandbox, path: str, content: str) -> tuple[Path, str, str]:
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    sb.check_not_protected(p)
    if p.is_dir():
        raise SandboxError(f"'{path}' es una carpeta; indica la ruta de un archivo.")
    if not content or not content.strip():
        raise SandboxError("content no puede estar vacío")
    current = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
    _refuse_duplicate_append(path, current, content)
    sep = ""
    if current:
        sep = ("" if current.endswith("\n") else "\n") + ("" if current.endswith("\n\n") else "\n")
    addition = content if content.endswith("\n") else content + "\n"
    return p, current, current + sep + addition


def preview_append(sb: Sandbox, path: str, content: str) -> str:
    p, current, updated = _appended(sb, path, content)
    return _truncate(_diff(current, updated, sb.rel(p)), 6000)


def append_file(sb: Sandbox, path: str, content: str) -> ToolOutcome:
    """Agrega codigo al final de un archivo (o lo crea). No requiere old_text."""
    p, _, updated = _appended(sb, path, content)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(updated, encoding="utf-8", newline="")
    return ToolOutcome(True, f"Agregado al final de {sb.rel(p)}", file=sb.rel(p))


class _NoSuchClass(SandboxError):
    """La clase pedida no existe en el archivo."""


def _only_plain_functions(content: str) -> bool:
    """True si el codigo son funciones de modulo (ninguna recibe self/cls): su sitio es el final del archivo, no una clase."""
    try:
        body = ast.parse(textwrap.dedent(content).strip("\n")).body
    except SyntaxError:
        return False
    fns = [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return bool(fns) and len(fns) == len(body) and all(
        not (f.args.args and f.args.args[0].arg in ("self", "cls")) for f in fns)


def _into_class(sb: Sandbox, path: str, class_name: str, content: str) -> tuple[Path, str, str]:
    """Inserta `content` al final del cuerpo de una clase Python (AST), con la sangria correcta."""
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    sb.check_not_protected(p)
    if not p.is_file() or p.suffix != ".py":
        raise SandboxError(f"'{path}' no es un archivo Python existente; add_to_class solo funciona con clases de Python.")
    if not content or not content.strip():
        raise SandboxError("content no puede estar vacío")
    current = p.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(current)
    except SyntaxError as e:
        raise SandboxError(f"{path} tiene un error de sintaxis y no se puede analizar: {e}") from e
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == class_name.strip()]
    if not classes:
        known = ", ".join(n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)) or "ninguna"
        raise _NoSuchClass(f"No hay una clase «{class_name}» en {path}. Clases que sí hay: {known}.")
    cls = classes[0]
    existing = {n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    clash = sorted(existing & set(_DEF.findall(content)))
    if clash:
        raise SandboxError(f"{', '.join(clash)} ya existe en la clase {class_name}; usa edit_file para cambiarlo o elige otro nombre.")
    try:
        block_tree = ast.parse(textwrap.dedent(content).strip("\n"))
    except SyntaxError as e:
        raise SandboxError(f"El código a agregar tiene un error de sintaxis: {e}") from e
    for fn in (n for n in block_tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        first = fn.args.args[0].arg if fn.args.args else ""
        static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list)
        if first not in ("self", "cls") and not static:
            raise SandboxError(
                f"{fn.name} no recibe self: parece una función normal, no un método de {class_name}. "
                f"Las funciones de un módulo se agregan con append_file en el archivo del módulo (no dentro de una clase de tests).")
    indent = " " * (cls.body[0].col_offset if cls.body else cls.col_offset + 4)
    block = textwrap.indent(textwrap.dedent(content).strip("\n"), indent)
    lines = current.splitlines(keepends=True)
    end = cls.end_lineno or cls.lineno
    head, tail = "".join(lines[:end]), "".join(lines[end:])
    if head and not head.endswith("\n"):
        head += "\n"
    return p, current, head + "\n" + block + "\n" + tail


def preview_add_to_class(sb: Sandbox, path: str, class_name: str, content: str) -> str:
    p, current, updated = _into_class(sb, path, class_name, content)
    return _truncate(_diff(current, updated, sb.rel(p)), 6000)


def add_to_class(sb: Sandbox, path: str, class_name: str, content: str) -> ToolOutcome:
    """Agrega un metodo (p. ej. un test de unittest) dentro de una clase existente, sin old_text."""
    try:
        p, _, updated = _into_class(sb, path, class_name, content)
    except _NoSuchClass:
        if not _only_plain_functions(content):
            raise
        # pidio una clase que no existe pero el codigo son funciones de modulo: es agregar al final del archivo
        out = append_file(sb, path, content)
        return ToolOutcome(out.ok, f"{out.output} (no hay una clase «{class_name}»: se agregó como función del módulo)")
    p.write_text(updated, encoding="utf-8", newline="")
    return ToolOutcome(True, f"Agregado a la clase {class_name} en {sb.rel(p)}", file=sb.rel(p))


def _function_edited(sb: Sandbox, path: str, name: str, new_code: str) -> tuple[Path, str, str]:
    from smartorch.agent import symbols_edit
    p = sb.resolve(path)
    sb.check_not_sensitive(p)
    sb.check_not_protected(p)
    try:
        current, updated = symbols_edit.replace_function(p, sb.rel(p), name, new_code)
    except symbols_edit.SymbolEditError as e:
        raise SandboxError(str(e)) from e
    return p, current, updated


def preview_edit_function(sb: Sandbox, path: str, name: str, new_code: str) -> str:
    p, current, updated = _function_edited(sb, path, name, new_code)
    return _truncate(_diff(current, updated, sb.rel(p)) or "(sin cambios)", 6000)


def edit_function(sb: Sandbox, path: str, name: str, new_code: str) -> ToolOutcome:
    """Sustituye una funcion o metodo Python completo, localizado por nombre (AST)."""
    p, _, updated = _function_edited(sb, path, name, new_code)
    p.write_text(updated, encoding="utf-8", newline="")
    return ToolOutcome(True, f"Función {name} reemplazada en {sb.rel(p)}", file=sb.rel(p))


def _test_added(sb: Sandbox, module: str, function: str, assertions) -> tuple[Path, str, str]:
    from smartorch.agent import testgen
    mod = sb.resolve(module)
    sb.check_not_sensitive(mod)
    try:
        path, current, updated = testgen.build(sb.root, sb.rel(mod), function, assertions)
    except testgen.TestGenError as e:
        raise SandboxError(str(e)) from e
    sb.check_not_sensitive(sb.resolve(sb.rel(path)))
    return path, current, updated


def preview_add_test(sb: Sandbox, module: str, function: str, assertions) -> str:
    path, current, updated = _test_added(sb, module, function, assertions)
    return _truncate(_diff(current, updated, sb.rel(path)) or "(sin cambios)", 6000)


def add_test(sb: Sandbox, module: str, function: str, assertions=None) -> ToolOutcome:
    """Escribe un test de `function` en el archivo de tests de `module` (lo crea si hace falta)."""
    path, _, updated = _test_added(sb, module, function, assertions)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(updated, encoding="utf-8", newline="")
    return ToolOutcome(True, f"Test de {function} agregado en {sb.rel(path)}", file=sb.rel(path))


def run_command(sb: Sandbox, command: str, timeout: int = 60, background: bool = False) -> ToolOutcome:
    reason = check_command(command)
    if reason:
        return ToolOutcome(False, reason)
    if background:
        try:
            info = P.start(sb.root, command)
        except RuntimeError as e:
            return ToolOutcome(False, str(e))
        return ToolOutcome(
            True,
            f"Proceso en segundo plano {info.id} (pid {info.proc.pid}). "
            f"Consulta con process_status(id=\"{info.id}\", wait_seconds=...) y detén con process_stop(id=\"{info.id}\").",
        )
    seconds = max(1, min(int(timeout or 60), MAX_COMMAND_SECONDS))
    try:
        r = subprocess.run(command, shell=True, cwd=str(sb.root), capture_output=True, text=True,
                           timeout=seconds, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return ToolOutcome(False, f"el comando excedio {seconds}s y se detuvo")
    combined = r.stdout
    if r.stderr.strip():
        combined += "\n[stderr]\n" + r.stderr
    out = _truncate(redact_env(combined.strip()) or "(sin salida)")
    return ToolOutcome(r.returncode == 0, f"codigo de salida {r.returncode}\n{out}")


def process_status(sb: Sandbox, id: str = "", wait_seconds: int = 0) -> ToolOutcome:
    """Estado y salida de un proceso en segundo plano (sin id: lista los del proyecto)."""
    if not id:
        return ToolOutcome(True, P.list_text(sb.root))
    info = P.get(sb.root, id)
    if not info:
        return ToolOutcome(False, f"No hay ningun proceso con id '{id}' en este proyecto. "
                                  "process_status sin id lista los activos.")
    if wait_seconds:
        P.wait(info, float(wait_seconds))
    return ToolOutcome(True, P.describe(info))


def process_stop(sb: Sandbox, id: str) -> ToolOutcome:
    """Detiene un proceso en segundo plano por id."""
    info = P.get(sb.root, id)
    if not info:
        return ToolOutcome(False, f"No hay ningun proceso con id '{id}' en este proyecto.")
    return ToolOutcome(True, P.stop(info))


def diagnostics(sb: Sandbox, path: str = ".") -> ToolOutcome:
    """Errores de sintaxis (y de tipos si hay checker instalado) de un archivo o carpeta.

    Es el "LSP-lite" del agente: se llama despues de editar para cerrar el bucle sin
    ejecutar toda la suite. Si la extension de VS Code empujo diagnosticos frescos (Pylance,
    tsc, ESLint...), se usan esos; si no, revisa hasta 80 archivos con check_syntax.

    Ejecutar tsc del repo o mypy (que carga plugins) requiere aprobación, así que
    eso lo hace diagnostics_exec, que está marcada como mutating.
    """
    try:
        from smartorch.core import diagnostics_store
        pushed = diagnostics_store.format_for(sb.root, path)
    except Exception as exc:
        logger.warning("[TOOLS] diagnostics: %s: %s", type(exc).__name__, exc)
        pushed = None
    if pushed is not None:
        return ToolOutcome("ERROR " not in pushed, "LSP (VS Code): " + pushed)
    target = sb.resolve(path)
    problems: list[str] = []
    if target.is_file():
        problem = check_syntax(target)
        if problem:
            problems.append(f"{sb.rel(target)}: {problem}")
    else:
        files = [p for p in _iter_files(target)][:80]
        for p in files:
            problem = check_syntax(p)
            if problem:
                problems.append(f"{sb.rel(p)}: {problem}")
    if not problems:
        return ToolOutcome(True, "Sin errores de sintaxis detectados.")
    return ToolOutcome(False, "Errores detectados:\n\n" + "\n\n".join(problems))


def diagnostics_exec(sb: Sandbox, path: str = ".") -> ToolOutcome:
    """Ejecuta checkers de tipos (tsc del repo, pyright, mypy) que requieren aprobación."""
    target = sb.resolve(path)
    problems: list[str] = []
    checker = ""
    if target.is_file() and target.suffix.lower() == ".py":
        for exe_name, args in (("pyright", ["--outputjson", str(target)]),
                               ("mypy", ["--no-error-summary", str(target)])):
            exe = shutil.which(exe_name)
            if not exe:
                continue
            checker = exe_name
            try:
                r = subprocess.run([exe, *args], cwd=str(sb.root), capture_output=True, text=True,
                                   timeout=60, encoding="utf-8", errors="replace")
            except (OSError, subprocess.TimeoutExpired) as e:
                problems.append(f"{exe_name} no terminó: {e}")
                break
            if r.returncode != 0 and (r.stdout.strip() or r.stderr.strip()):
                problems.append(_truncate(redact_env((r.stdout + r.stderr).strip()), 3000))
            break
    elif target.is_dir():
        tsc_name = "tsc.cmd" if os.name == "nt" else "tsc"
        tsc = sb.root / "node_modules" / ".bin" / tsc_name
        if (sb.root / "tsconfig.json").is_file() and tsc.exists():
            checker = "tsc"
            try:
                r = subprocess.run([str(tsc), "--noEmit", "--pretty", "false"], cwd=str(sb.root),
                                   capture_output=True, text=True, timeout=120, encoding="utf-8",
                                   errors="replace")
                if r.returncode != 0:
                    problems.append(_truncate((r.stdout + r.stderr).strip(), 4000))
            except (OSError, subprocess.TimeoutExpired):
                problems.append("tsc no terminó a tiempo")
    if not checker:
        return ToolOutcome(False, "No se revisaron los tipos: hace falta pyright o mypy (archivo .py), o tsc con "
                                  "tsconfig.json en el proyecto (carpeta).")
    if not problems:
        return ToolOutcome(True, f"Sin errores de tipos detectados ({checker}).")
    return ToolOutcome(False, "Errores de tipos:\n\n" + "\n\n".join(problems))


# ── apply_patch: crear/editar/borrar varios archivos con un solo patch de texto ──
# Formato (Codex/OpenCode):
#   *** Begin Patch
#   *** Add File: ruta/nueva.py
#   +linea
#   *** Update File: ruta/existente.py
#   @@
#    contexto
#   -viejo
#   +nuevo
#   *** Delete File: ruta/vieja.py
#   *** End Patch

PATCH_BEGIN = "*** Begin Patch"
PATCH_END = "*** End Patch"
MAX_PATCH_CHARS = 400_000


class PatchError(Exception):
    """Patch mal formado o que no encaja con el archivo."""


@dataclass
class PatchFile:
    op: str                      # add | update | delete
    path: str
    content: str = ""            # Add File
    hunks: list = field(default_factory=list)  # Update File (lineas crudas)


def parse_patch(text: str) -> list[PatchFile]:
    """Lee el patch de texto. Tolerante a espacios y a fences de markdown."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        raise PatchError("el patch esta vacio")
    if len(raw) > MAX_PATCH_CHARS:
        raise PatchError(f"el patch es demasiado grande ({len(raw)} caracteres)")
    lines = raw.split("\n")
    files: list[PatchFile] = []
    current: Optional[PatchFile] = None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            continue
        if stripped == PATCH_BEGIN or stripped == "" and current is None:
            continue
        if stripped == PATCH_END:
            break
        m = re.match(r"^\*\*\* (Add|Update|Delete) File:\s*(.+?)\s*$", stripped, re.IGNORECASE)
        if m:
            current = PatchFile(op=m.group(1).lower(), path=m.group(2).strip().strip("`"))
            files.append(current)
            continue
        if stripped.lower().startswith("*** move to:"):
            continue
        if current is None:
            raise PatchError("el patch debe empezar con '*** Begin Patch' y declarar '*** Add/Update/Delete File:'")
        if current.op == "add":
            if line.startswith("+"):
                current.content += line[1:] + "\n"
            elif line.startswith(" ") or line == "":
                current.content += line[1:] + "\n" if line.startswith(" ") else "\n"
            else:
                raise PatchError(f"linea invalida en Add File {current.path}: {line[:80]!r}")
        else:
            current.hunks.append(line)
    if not files:
        raise PatchError("el patch no declara ningun archivo")
    return files


def patch_paths(patch: str) -> list[str]:
    """Rutas del patch sin aplicarlo (para snapshot/aprobacion)."""
    try:
        return [f.path for f in parse_patch(patch)]
    except PatchError:
        return []


def _find_block(lines: list[str], block: list[str], start: int) -> int:
    if not block:
        return -1
    n = len(block)
    for i in range(max(0, start), len(lines) - n + 1):
        if all(lines[i + j].rstrip() == block[j].rstrip() for j in range(n)):
            return i
    return -1


def _apply_hunks(text: str, raw_lines: list[str], path: str) -> str:
    lines = text.split("\n")
    hunks: list[list[str]] = []
    current: list[str] = []
    for line in raw_lines:
        if line.strip().startswith("@@"):
            if current:
                hunks.append(current)
                current = []
            continue
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if line[:1] not in (" ", "+", "-"):
            if line.strip() == "":
                continue  # linea en blanco entre hunks: tolerante
            raise PatchError(f"linea invalida en Update File {path}: {line[:80]!r}")
        current.append(line)
    if current:
        hunks.append(current)
    cursor = 0
    for hunk in hunks:
        old = [ln[1:] for ln in hunk if ln[:1] in (" ", "-")]
        new = [ln[1:] for ln in hunk if ln[:1] in (" ", "+")]
        if not old or (not any(ln[:1] == "-" for ln in hunk) and not any(ln[:1] == " " for ln in hunk)):
            raise PatchError(f"cada bloque de Update File {path} necesita contexto (' ') y lineas '-' o '+'")
        found = _find_block(lines, old, cursor)
        if found < 0:
            found = _find_block(lines, old, 0)
        if found < 0:
            raise PatchError(
                f"no encontre el contexto en {path}. Copia lineas exactas del archivo "
                f"(con el prefijo ' ' para contexto, '-' para quitar). Contexto buscado:\n" + "\n".join(old[:6])
            )
        lines[found:found + len(old)] = new
        cursor = found + len(new)
    return "\n".join(lines)


def apply_patch(sb: Sandbox, patch: str) -> ToolOutcome:
    """Aplica un patch de texto con varios archivos. Requiere aprobacion.

    Primero valida y calcula todos los cambios; solo despues escribe. Asi un error en el
    ultimo archivo no deja los anteriores a medias.
    """
    try:
        files = parse_patch(patch)
    except PatchError as e:
        return ToolOutcome(False, f"Patch invalido: {e}")
    planned: list[tuple[PatchFile, Path, Optional[str]]] = []
    for f in files:
        try:
            p = sb.resolve(f.path)
            sb.check_not_sensitive(p)
            sb.check_not_protected(p)
        except SandboxError as e:
            return ToolOutcome(False, f"Error: {e}")
        if f.op == "add":
            if p.exists():
                return ToolOutcome(False, f"Error: {f.path} ya existe; usa '*** Update File:'")
            planned.append((f, p, f.content))
        elif f.op == "delete":
            if not p.is_file():
                return ToolOutcome(False, f"Error: {f.path} no existe")
            planned.append((f, p, None))
        else:
            if not p.is_file():
                return ToolOutcome(False, f"Error: {f.path} no existe; usa '*** Add File:'")
            try:
                current = p.read_text(encoding="utf-8", errors="replace")
                planned.append((f, p, _apply_hunks(current, f.hunks, f.path)))
            except (PatchError, OSError) as e:
                return ToolOutcome(False, f"Error: {e}")
    changed: list[str] = []
    for f, p, content in planned:
        try:
            if f.op == "delete":
                p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content or "", encoding="utf-8", newline="")
            changed.append(sb.rel(p))
        except OSError as e:
            return ToolOutcome(False, f"Error de escritura en {f.path}: {e}")
    if not changed:
        return ToolOutcome(False, "el patch no cambio nada")
    return ToolOutcome(True, "Patch aplicado:\n" + "\n".join(f"- {c}" for c in changed),
                       file=changed[0], files=changed)


def preview_apply_patch(sb: Sandbox, patch: str) -> str:
    """Resumen y diff de lo que hara el patch, sin escribir nada."""
    try:
        files = parse_patch(patch)
    except PatchError as e:
        return f"Patch invalido: {e}"
    out: list[str] = []
    for f in files:
        out.append(f"{f.op.upper()} {f.path}")
        if f.op == "add":
            out.append(_truncate(f.content, 2000))
        elif f.op == "update":
            try:
                p = sb.resolve(f.path)
                current = p.read_text(encoding="utf-8", errors="replace")
                updated = _apply_hunks(current, f.hunks, f.path)
                diff = "".join(difflib.unified_diff(current.splitlines(True), updated.splitlines(True),
                                                    f"{f.path} (antes)", f"{f.path} (despues)", n=2))
                out.append(_truncate(diff or "(sin cambios)", 4000))
            except (SandboxError, OSError, PatchError) as e:
                out.append(f"  (no se pudo previsualizar: {e})")
    return "\n".join(out)


def glob_files(sb: Sandbox, pattern: str) -> ToolOutcome:
    """Busca archivos por patron (p. ej. '*.py', 'src/**/*.ts', 'test_*')."""
    if not pattern or not pattern.strip():
        return ToolOutcome(False, "indica un patron, por ejemplo '*.py'")
    pat = pattern.strip().strip("'\"`").strip().replace("\\", "/").lstrip("./")
    hits: list[str] = []
    for fp in _iter_files(sb.root):
        rel = sb.rel(fp)
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, "*/" + pat) or fnmatch.fnmatch(fp.name, pat):
            hits.append(rel)
            if len(hits) >= 200:
                hits.append("[... mas resultados omitidos]")
                break
    if not hits:
        sample = [sb.rel(fp) for fp in _iter_files(sb.root)][:15]
        return ToolOutcome(True, "sin coincidencias. Archivos del proyecto:\n" + "\n".join(sample))
    return ToolOutcome(True, "\n".join(sorted(hits)))


def _project_python(root: Path) -> tuple[str, bool]:
    """(intérprete, tiene pytest). El del entorno virtual del proyecto, que es donde están sus dependencias."""
    for name in (".venv", "venv", "env"):
        venv = root / name
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if (venv / "pyvenv.cfg").is_file() and python.exists():
            packages = [venv / "Lib" / "site-packages", *venv.glob("lib/python*/site-packages")]
            return str(python), any((p / "pytest").is_dir() for p in packages)
    base = getattr(sys, "_base_executable", "") if sys.prefix != sys.base_prefix else ""
    if base and _has_pytest(base):
        return base, True
    return sys.executable, importlib.util.find_spec("pytest") is not None


@functools.lru_cache(maxsize=None)
def _has_pytest(python: str) -> bool:
    """Con el servidor en su propio entorno, las librerías del usuario están en el Python del que salió ese entorno."""
    try:
        # `-c` importa también del directorio actual, y el servidor arranca en la carpeta de sus propias librerías
        return subprocess.run([python, "-c", "import pytest"], capture_output=True, timeout=20,
                              cwd=os.path.dirname(python)).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_test_command(root: Path, targeted: Optional[list[str]] = None) -> Optional[list[str]]:
    """Comando de tests del proyecto, o None. No se acepta ninguno que el modelo invente.

    `targeted`: solo esos archivos de pytest (los relacionados con lo que se editó).
    """
    pkg = root / "package.json"
    if pkg.is_file() and not targeted:
        try:
            if "test" in (json.loads(pkg.read_text(encoding="utf-8", errors="ignore")).get("scripts") or {}):
                return ["npm", "test", "--silent"]
        except ValueError:
            pass
    if (root / "go.mod").is_file() and not targeted:
        return ["go", "test", "./..."]
    has_py_tests = any(
        (root / d).is_dir() for d in ("tests", "test")
    ) or any(root.glob("test_*.py")) or any(root.glob("*_test.py"))
    if has_py_tests or (root / "pytest.ini").is_file() or (root / "pyproject.toml").is_file() and "pytest" in (root / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"):
        python, has_pytest = _project_python(root)
        if has_pytest:
            return [python, "-m", "pytest", "-q", "-x", "--no-header", *(["--tb=short", *targeted] if targeted else [])]
        return [python, "-m", "unittest", "discover", "-q"]
    return None


def preview_tests(sb: Sandbox, targeted: Optional[list[str]] = None) -> str:
    cmd = detect_test_command(sb.root, targeted)
    return " ".join(cmd) if cmd else "(este proyecto no tiene tests detectables)"


TESTS_NOT_RUN = "TESTS NO EJECUTADOS"  # ni verde ni rojo: el agente no debe «corregir» código por esto
_NOTHING_RAN = re.compile(r"No module named '?pytest|^Ran 0 tests|^NO TESTS RAN|^no tests ran", re.MULTILINE)


def run_tests(sb: Sandbox, targeted: Optional[list[str]] = None) -> ToolOutcome:
    cmd = detect_test_command(sb.root, targeted)
    if not cmd:
        return ToolOutcome(False, f"{TESTS_NOT_RUN}: no detecté tests en este proyecto (ni carpeta tests/, ni script npm test, ni go.mod).")
    exe = shutil.which(cmd[0])  # ruta completa: en Windows npm es npm.cmd y por nombre no se encuentra
    if exe is None:
        return ToolOutcome(False, f"{TESTS_NOT_RUN}: no encuentro '{cmd[0]}' para correr los tests.")
    try:
        # sin bytecode: una edicion y su prueba en el mismo segundo y con igual tamano reutilizarian un .pyc viejo
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([exe, *cmd[1:]], cwd=str(sb.root), capture_output=True, text=True, timeout=MAX_COMMAND_SECONDS,
                           encoding="utf-8", errors="replace", env=env)
    except subprocess.TimeoutExpired:
        return ToolOutcome(False, f"los tests excedieron {MAX_COMMAND_SECONDS}s y se detuvieron")
    text = redact_env((r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip())
    nothing = r.returncode == 5 or bool(_NOTHING_RAN.search(text))
    # lo importante de una falla suele estar al final
    if len(text) > MAX_OUTPUT_CHARS:
        text = "[... recortado al inicio]\n" + text[-MAX_OUTPUT_CHARS:]
    verdict = TESTS_NOT_RUN if nothing else "TESTS OK" if r.returncode == 0 else "TESTS FALLARON"
    return ToolOutcome(r.returncode == 0 and not nothing,
                       f"{verdict} (codigo {r.returncode}) — {' '.join(cmd)}\n{text or '(sin salida)'}")


def check_syntax(path: Path) -> Optional[str]:
    """None si el archivo esta sintacticamente bien (o no se puede comprobar); si no, el error."""
    suffix = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".py":
            compile(text, str(path), "exec")
        elif suffix == ".json":
            json.loads(text)
        elif suffix in (".js", ".mjs", ".cjs") and shutil.which("node"):
            r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=15,
                               encoding="utf-8", errors="replace")
            if r.returncode != 0:
                return (r.stderr.strip().splitlines() or ["error de sintaxis"])[-1][:200]
    except SyntaxError as e:
        return f"{e.msg} (linea {e.lineno})"
    except ValueError as e:
        return str(e)[:200]
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def proposed_content(sb: Sandbox, name: str, args: dict) -> Optional[dict]:
    """Contenido final propuesto por write_file/edit_file, para mostrar un diff nativo en el editor."""
    try:
        if name == "write_file":
            content = args.get("content", "")
            path = sb.resolve(args.get("path", ""))
            _check_overwrite(path, sb.rel(path), content, bool(args.get("overwrite")))
        elif name == "edit_file":
            path, _, content = _edited(sb, args.get("path", ""), args.get("old_text", ""), args.get("new_text", ""))
        elif name == "multi_replace":
            path, _, content = _multi_edited(sb, args.get("path", ""), args.get("replacements", []))
        elif name == "append_file":
            path, _, content = _appended(sb, args.get("path", ""), args.get("content", ""))
        elif name == "edit_function":
            path, _, content = _function_edited(sb, args.get("path", ""), args.get("name", ""), args.get("new_code", ""))
        elif name == "add_test":
            path, _, content = _test_added(sb, args.get("module", ""), args.get("function", ""), args.get("assertions"))
        elif name == "add_to_class":
            path, _, content = _into_class(sb, args.get("path", ""), args.get("class_name", ""), args.get("content", ""))
        else:
            return None
    except (SandboxError, OSError):
        return None
    if len(content) > 200_000:
        return None
    return {"path": sb.rel(path), "content": content}


# ── Catalogo para el modelo ──────────────────────────────────────────────────

def _spec(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}}


TOOL_SPECS = [
    _spec("list_files", "Lista los archivos del proyecto (hasta 3 niveles).",
          {"path": {"type": "string", "description": "Carpeta relativa, '.' por defecto"}}, []),
    _spec("read_file", "Lee un archivo con numeros de linea.",
          {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    _spec("search_text", "Busca texto o una expresion regular en el proyecto.",
          {"pattern": {"type": "string"}, "path": {"type": "string"}}, ["pattern"]),
    _spec("write_file", "Crea un archivo nuevo o reescribe uno completo (NO para agregar código a uno existente: usa append_file). Requiere aprobacion del usuario.",
          {"path": {"type": "string"}, "content": {"type": "string"},
           "overwrite": {"type": "boolean", "description": "true solo si quieres reemplazar TODO el archivo existente"}}, ["path", "content"]),
    _spec("edit_file", "Reemplaza un fragmento exacto y unico de un archivo. Requiere aprobacion del usuario.",
          {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
          ["path", "old_text", "new_text"]),
    _spec("multi_replace", "Realiza múltiples reemplazos no contiguos en un mismo archivo de código en un solo paso. Requiere aprobación.",
          {"path": {"type": "string"},
           "replacements": {"type": "array", "items": {"type": "object", "properties": {
               "old_text": {"type": "string"}, "new_text": {"type": "string"}}, "required": ["old_text", "new_text"]}}},
          ["path", "replacements"]),
    _spec("run_command", "Ejecuta un comando de shell en la raiz del proyecto. Requiere aprobacion del usuario.",
          {"command": {"type": "string"},
           "timeout": {"type": "integer", "description": "segundos, maximo 120"},
           "background": {"type": "boolean", "description": "true para procesos largos (servidor, build, watcher): arranca y sigue; consulta con process_status"}},
          ["command"]),
    _spec("process_status", "Estado y salida de un proceso lanzado con run_command(background=true). Sin id lista los del proyecto; wait_seconds espera a que termine (max 30).",
          {"id": {"type": "string"}, "wait_seconds": {"type": "integer"}}, []),
    _spec("process_stop", "Detiene un proceso en segundo plano (servidor, watcher, build largo).",
          {"id": {"type": "string"}}, ["id"]),
    _spec("apply_patch",
          "Aplica un patch de texto para crear, editar o borrar VARIOS archivos de una vez. "
          "Formato: *** Begin Patch / *** Add File: ruta / +lineas / *** Update File: ruta / @@ / contexto con ' ', '-' para quitar, '+' para anadir / *** Delete File: ruta / *** End Patch. "
          "Sin numeros de linea. Requiere aprobacion.",
          {"patch": {"type": "string"}}, ["patch"]),
    _spec("diagnostics",
          "Revisa errores de sintaxis tras editar (archivo o carpeta). Mas rapido que correr toda la suite.",
          {"path": {"type": "string"}}, []),
    _spec("diagnostics_exec",
          "Ejecuta checkers de tipos (tsc del repo, pyright, mypy) sobre un archivo o carpeta. Requiere aprobación.",
          {"path": {"type": "string"}}, []),
]

EXTRA_SPECS = {
    "symbol_context": _spec("symbol_context",
                            "Dado el nombre de una función, método o clase, devuelve SOLO su código con números de línea, quién la llama y a quién llama. Úsalo antes de leer archivos enteros.",
                            {"name": {"type": "string", "description": "p. ej. 'calc_total' o 'Cart.add'"}}, ["name"]),
    "glob": _spec("glob", "Busca archivos por patron de nombre (por ejemplo '*.py' o 'src/**/*.ts').",
                  {"pattern": {"type": "string"}}, ["pattern"]),
    "edit_function": _spec("edit_function",
                           "Reemplaza una función o método de Python COMPLETO por su nombre: das el nombre y el código nuevo (def ...), sin copiar el texto viejo. Es la forma más fiable de corregir una función. Requiere aprobación.",
                           {"path": {"type": "string", "description": "archivo Python que contiene la función"},
                            "name": {"type": "string", "description": "p. ej. divide o Cart.total"},
                            "new_code": {"type": "string", "description": "la función completa y corregida, empezando por def"}},
                           ["path", "name", "new_code"]),
    "add_test": _spec("add_test",
                      "Agrega un TEST para una función de un módulo Python: tú solo das las comprobaciones y la herramienta lo escribe en el archivo de tests correcto, con su import y la sangría bien. Úsalo siempre que te pidan «un test para…». Requiere aprobación.",
                      {"module": {"type": "string", "description": "módulo que contiene la función, p. ej. calc.py"},
                       "function": {"type": "string", "description": "nombre de la función, p. ej. power"},
                       "assertions": {"type": "array", "items": {"type": "string"},
                                      "description": "comprobaciones que deben cumplirse, p. ej. [\"power(2, 3) == 8\", \"power(5, 0) == 1\"]"}},
                      ["module", "function", "assertions"]),
    "add_to_class": _spec("add_to_class",
                          "Agrega un método DENTRO de una clase Python existente, con la sangría correcta (p. ej. un nuevo test en una clase unittest.TestCase). No necesitas old_text. Requiere aprobación.",
                          {"path": {"type": "string"}, "class_name": {"type": "string"}, "content": {"type": "string", "description": "el método completo, empezando por def"}},
                          ["path", "class_name", "content"]),
    "append_file": _spec("append_file",
                         "Agrega código al FINAL de un archivo existente (o lo crea). Úsalo para añadir una función o un test nuevo: no necesitas old_text. Requiere aprobación.",
                         {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    "replace_in_files": _spec("replace_in_files",
                              "Reemplaza un texto en TODOS los archivos de código del proyecto en una sola llamada (renombrar una función o variable). Requiere aprobación.",
                              {"old": {"type": "string"}, "new": {"type": "string"},
                               "whole_word": {"type": "boolean", "description": "true (por defecto): solo palabras completas"},
                               "path": {"type": "string", "description": "carpeta o archivo a limitar; '.' por defecto"}}, ["old", "new"]),
    "run_tests": _spec("run_tests", "Ejecuta los tests del proyecto (el comando se detecta solo). Requiere aprobacion.", {}, []),
    "todo_write": _spec("todo_write", "Crea o actualiza tu lista de tareas del trabajo actual. Reescribe la lista completa cada vez.",
                        {"todos": {"type": "array", "items": {"type": "object", "properties": {
                            "text": {"type": "string"}, "done": {"type": "boolean"}}, "required": ["text"]}}}, ["todos"]),
    "ask_user": _spec("ask_user", "Hace una pregunta al usuario cuando falta informacion o hay que elegir entre opciones. No adivines.",
                      {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}, ["question"]),
    "explore": _spec("explore", "Delega una pregunta de investigacion a un explorador con contexto propio; devuelve un resumen con rutas y lineas. Util para no llenar tu contexto.",
                     {"question": {"type": "string"}}, ["question"]),
    "spawn_agents": _spec("spawn_agents",
                          "Lanza subagentes de SOLO LECTURA, cada uno con su propio contexto; si mandas varios, corren en paralelo. Ideal para investigar varios frentes a la vez (codigo, riesgos, tests) sin llenar tu contexto. Roles: explorer, reviewer, tester o los definidos en .smartorch/agents/*.md.",
                          {"agents": {"type": "array", "maxItems": 4, "items": {"type": "object",
                              "properties": {
                                  "role": {"type": "string", "description": "explorer | reviewer | tester | rol de .smartorch/agents"},
                                  "task": {"type": "string", "description": "que debe investigar y que debe devolver"}},
                              "required": ["role", "task"]}}},
                          ["agents"]),
    "web_search": _spec("web_search", "Busca en internet (documentacion, versiones, errores). El usuario ve y aprueba la consulta. No incluyas codigo ni rutas privadas.",
                        {"query": {"type": "string"}}, ["query"]),
    "web_fetch": _spec("web_fetch", "Lee el texto de una pagina publica. El usuario aprueba la URL.",
                       {"url": {"type": "string"}}, ["url"]),
    "web_inspect": _spec("web_inspect", "Inspecciona un servidor web local (dev server) verificando su estado HTTP, título y contenido.",
                         {"url": {"type": "string", "description": "URL local o dev server, p. ej. http://127.0.0.1:8080"}}, ["url"]),
    # ── Pentest tools ───────────────────────────────────────────────────────────
    "nmap_scan": _spec("nmap_scan", "Escaneo de puertos y servicios con nmap. Requiere aprobación del usuario.",
                       {"target": {"type": "string", "description": "IP o hostname a escanear"},
                        "flags": {"type": "string", "description": "flags adicionales, por defecto -sV -T4 --top-ports 1000"}},
                       ["target"]),
    "gobuster_scan": _spec("gobuster_scan", "Enumeración de directorios y archivos con gobuster. Requiere aprobación.",
                           {"url": {"type": "string", "description": "URL base, debe empezar con http:// o https://"},
                            "wordlist": {"type": "string", "description": "ruta al wordlist"},
                            "flags": {"type": "string", "description": "flags adicionales"}},
                           ["url"]),
    "ffuf_scan": _spec("ffuf_scan", "Fuzzing de URLs con ffuf. La URL debe contener el marcador FUZZ. Requiere aprobación.",
                       {"url": {"type": "string", "description": "URL con marcador FUZZ, p. ej. http://target/FUZZ"},
                        "wordlist": {"type": "string", "description": "ruta al wordlist"},
                        "flags": {"type": "string", "description": "flags adicionales"}},
                       ["url"]),
    "sqlmap_scan": _spec("sqlmap_scan", "Detección de inyecciones SQL con sqlmap. Requiere aprobación.",
                         {"url": {"type": "string", "description": "URL con parámetro vulnerable"},
                          "flags": {"type": "string", "description": "flags adicionales, por defecto --batch --level=2 --risk=1"}},
                         ["url"]),
    "nikto_scan": _spec("nikto_scan", "Escaneo de vulnerabilidades web con nikto. Requiere aprobación.",
                        {"target": {"type": "string", "description": "IP, hostname o URL del objetivo"},
                         "flags": {"type": "string", "description": "flags adicionales"}},
                        ["target"]),
    "nuclei_scan": _spec("nuclei_scan",
                         "Escaneo activo con plantillas de Nuclei (web, CVEs, exposiciones). Solo objetivos autorizados; requiere modo pentest y aprobación.",
                         {"url": {"type": "string", "description": "URL objetivo, p. ej. https://midominio.com"},
                          "flags": {"type": "string", "description": "flags adicionales, p. ej. -severity critical,high"}},
                         ["url"]),
    # ── Security analysis tools ─────────────────────────────────────────────
    "sast_scan": _spec("sast_scan", "Análisis estático de seguridad con bandit (Python). Detecta vulnerabilidades en código.",
                       {"path": {"type": "string", "description": "directorio o archivo Python a escanear"},
                        "severity": {"type": "string", "description": "nivel mínimo: low|medium|high (default: medium)"}},
                       []),
    "secret_scan": _spec("secret_scan", "Busca secretos hardcodeados (API keys, passwords, tokens) en el proyecto.",
                         {"path": {"type": "string", "description": "directorio a escanear (default: workspace raíz)"}},
                         []),
    "dep_audit": _spec("dep_audit", "Audita dependencias Python y npm en busca de vulnerabilidades conocidas (CVEs).",
                       {"path": {"type": "string", "description": "directorio del proyecto"}},
                       []),
    "ioc_extract": _spec("ioc_extract", "Extrae IoCs de un texto o de archivos: IPs, dominios, URLs, emails, hashes, CVEs y técnicas MITRE.",
                         {"text": {"type": "string"}, "path": {"type": "string"}}, []),
    "log_triage": _spec("log_triage", "Resume logs: severidades, IPs frecuentes y líneas que casan con un patrón (auth fallida, errores...).",
                        {"path": {"type": "string"}, "pattern": {"type": "string"}}, ["path"]),
    "security_report": _spec("security_report",
                             "Genera un informe de seguridad (Markdown o JSON) con resumen por severidad, evidencia y remediación. Requiere aprobación.",
                             {"title": {"type": "string"}, "scope": {"type": "string"},
                              "findings": {"type": "array", "items": {"type": "object", "properties": {
                                  "title": {"type": "string"}, "severity": {"type": "string"},
                                  "asset": {"type": "string"}, "evidence": {"type": "string"},
                                  "impact": {"type": "string"}, "remediation": {"type": "string"},
                                  "mitre": {"type": "string"}, "cwe": {"type": "string"},
                                  "cvss": {"type": "string"}}}},
                              "format": {"type": "string", "enum": ["markdown", "json"]},
                              "path": {"type": "string"}},
                             ["title"]),
    "yara_scan": _spec("yara_scan", "Escanea archivos con una regla YARA. Útil para detectar malware, patrones o IOCs.",
                       {"rule": {"type": "string", "description": "texto de la regla YARA completa"},
                        "target": {"type": "string", "description": "archivo o directorio a escanear"}},
                       ["rule", "target"]),
    "binary_info": _spec("binary_info", "Analiza un archivo binario: tipo, tamaño, entropía, magic bytes.",
                         {"path": {"type": "string", "description": "ruta al archivo binario"}},
                         ["path"]),
    "binary_strings": _spec("binary_strings", "Extrae strings ASCII/UTF-16 de un binario (como el comando 'strings').",
                            {"path": {"type": "string", "description": "ruta al archivo binario"},
                             "min_length": {"type": "integer", "description": "longitud mínima de string (default: 6)"}},
                            ["path"]),
    "platform_audit": _spec("platform_audit",
                            "Auditoría pasiva de una plataforma web (solo lectura): estado HTTP, cabeceras de seguridad, cookies, certificado/protocolo TLS y DNS (A/AAAA/PTR). Sale a internet, pide aprobación; no ejecuta exploits.",
                            {"url": {"type": "string", "description": "URL completa, p. ej. https://midominio.com"}},
                            ["url"]),
    "trivy_scan": _spec("trivy_scan",
                        "Escanea vulnerabilidades con Trivy: sistema de archivos, imagen de contenedor o IaC (Dockerfile, Kubernetes, Terraform). Necesita trivy instalado y aprobación (actualiza su base de datos).",
                        {"target": {"type": "string", "description": "ruta o imagen, p. ej. . o alpine:latest"},
                         "scan_type": {"type": "string", "description": "fs | image | config | repo (default: fs)"},
                         "severity": {"type": "string", "description": "HIGH,CRITICAL (default)"}},
                        ["target"]),
}

READ_TOOLS = ["list_files", "glob", "read_file", "search_text", "symbol_context", "todo_write", "process_status", "diagnostics", "ioc_extract", "log_triage", "web_inspect"]
EDIT_TOOLS = ["write_file", "edit_file", "multi_replace", "edit_function", "append_file", "add_to_class", "add_test", "replace_in_files", "apply_patch", "security_report", "run_command", "run_tests", "process_stop", "diagnostics_exec"]

RUN_TOOLS = ["run_command", "run_tests", "process_stop"]  # ejecutar sin editar: para responder preguntas


def specs_for(plan: bool = False, explore: bool = False, web: bool = False, edits: bool = True,
              pentest: bool = False, agents: bool = False,
              security: bool = False, runs: bool = False) -> list[dict]:
    """Herramientas ofrecidas al modelo segun el modo (plan = solo investigar), esfuerzo y si hay web. Las MCP las añade execute.mcp_tools."""
    by_name = {s["function"]["name"]: s for s in TOOL_SPECS}
    by_name.update(EXTRA_SPECS)
    # ask_user solo en modo plan: en modo agente un modelo chico lo usa para esquivar el trabajo
    names = list(READ_TOOLS) + (["ask_user"] if plan else (EDIT_TOOLS if edits else RUN_TOOLS if runs else []))
    names += list(PASSIVE_SECURITY_TOOLS)
    if explore:
        names.append("explore")
    if agents:
        names.append("spawn_agents")
    if web:
        names += ["web_search", "web_fetch"]
    if security or pentest:
        # Análisis defensivo (SAST, secretos, dependencias, YARA, binarios): no requiere autorización.
        names += list(SECURITY_ANALYSIS_TOOLS)
    if pentest:
        names += list(PENTEST_TOOLS)
    return [by_name[n] for n in names]


# Herramientas que solo se ofrecen si la petición da pie a ellas. Cada definición cuesta ~100 tokens en
# CADA paso y un modelo chico elige peor entre 27 opciones que entre 11. Lo que no está aquí va siempre.
_ON_DEMAND: dict[str, str] = {
    "add_to_class": r"clase|class\b|metodo|method",
    "replace_in_files": r"renombr|rename|reemplaz|replace|todo el (proyecto|codigo|repo)|todos los|en todas",
    "apply_patch": r"patch|parche|diff\b",
    "multi_replace": r"varios (cambios|bloques)|multi",
    "todo_write": r"\bplan|pasos|luego|despues|primero|ademas|tareas",
    "process_status": r"servidor|server|watch|background|segundo plano|proceso|build|compil|arranc|levant",
    "process_stop": r"servidor|server|watch|background|segundo plano|proceso|build|compil|arranc|levant",
    "diagnostics": r"diagnost|sintaxis|syntax|tipos|types?\b|lint|mypy|tsc|compil",
    "diagnostics_exec": r"\btipos\b|\btypes?\b|mypy|pyright|\btsc\b|typescript",
    "spawn_agents": r"subagent|agentes|paralelo|parallel|audit|a fondo",
    "web_inspect": r"https?://|\bweb\b|pagina|sitio|\burl|cabecera|header",
    "ioc_extract": r"\bioc|indicador|malware|amenaza|threat|forens|phish",
    "log_triage": r"\blogs?\b|bitacora|registros|incidente|siem|eventos",
    "security_report": r"segurid|security|vulnerab|pentest|audit|informe|hallazgo",
    "platform_audit": r"segurid|security|audit|plataforma|https?://|\btls|certificado|\bdns|cabecera|header",
    "trivy_scan": r"trivy|segurid|security|vulnerab|contenedor|container|docker|imagen|terraform|\biac|dependenc|\bcve",
}


def slim_specs(specs: list[dict], text: str, keep: tuple[str, ...] = ()) -> tuple[list[dict], dict[str, dict]]:
    """Separa las herramientas que la petición necesita de las que se guardan. Devuelve (ofrecidas, guardadas).

    No es un permiso: si el modelo pide una guardada, el bucle se la entrega. El permiso lo da specs_for.
    """
    import unicodedata
    plain = "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")
    offered, stashed = [], {}
    for spec in specs:
        name = spec["function"]["name"]
        pattern = _ON_DEMAND.get(name)
        if pattern is None or name in keep or re.search(pattern, plain):
            offered.append(spec)
        else:
            stashed[name] = spec
    return offered, stashed


_graph_built: dict[str, float] = {}
GRAPH_REFRESH_SECONDS = 20


def symbol_context(sb: Sandbox, name: str) -> ToolOutcome:
    """Codigo de un simbolo y sus vecinos, desde el grafo (se actualiza solo, es incremental)."""
    import time
    from smartorch.core import codegraph
    name = (name or "").strip()
    if not name:
        raise SandboxError("name no puede estar vacío")
    root = str(sb.root)
    if time.time() - _graph_built.get(root, 0) > GRAPH_REFRESH_SECONDS:
        codegraph.build(root)
        _graph_built[root] = time.time()
    text = codegraph.slice_for(root, name)
    return ToolOutcome(not text.startswith("No hay ningún símbolo"), text)


def web_inspect(sb: Sandbox, url: str) -> ToolOutcome:
    from smartorch.agent.web import inspect_local_web
    res = inspect_local_web(url)
    if res.get("error"):
        return ToolOutcome(False, f"Error al inspeccionar {url}: {res['error']}")
    return ToolOutcome(True, f"Estado HTTP: {res['status']}\nTítulo: {res['title']}\nTexto:\n{res['text']}")


def web_search(sb: Sandbox, query: str) -> ToolOutcome:
    from smartorch.agent import web as W
    if not W.enabled():
        return ToolOutcome(False, "La búsqueda web está desactivada (SMARTORCH_WEB=0).")
    try:
        results = W.search(query)
        return ToolOutcome(True, W.format_results(results))
    except W.WebError as e:
        return ToolOutcome(False, f"Búsqueda fallida: {e}")


def web_fetch(sb: Sandbox, url: str) -> ToolOutcome:
    from smartorch.agent import web as W
    if not W.enabled():
        return ToolOutcome(False, "El acceso web está desactivado (SMARTORCH_WEB=0).")
    try:
        result = W.fetch(url)
        body = f"URL: {result['url']}\nTítulo: {result['title']}\n\n{result['text']}"
        return ToolOutcome(True, W.wrap_untrusted(body, result['url']))
    except W.WebError as e:
        return ToolOutcome(False, f"No se pudo leer {url}: {e}")


# ── Herramientas de pentesting ───────────────────────────────────────────────

def _pentest_cmd(tool: str, args_list: list[str], timeout: int = 60) -> ToolOutcome:
    if not shutil.which(tool):
        hint = INSTALL_HINTS.get(tool, "Instálalo y reinicia el servidor.")
        return ToolOutcome(False, f"'{tool}' no está instalado. {hint}")
    try:
        r = subprocess.run([tool, *args_list], shell=False, capture_output=True, text=True,
                           timeout=min(timeout, MAX_COMMAND_SECONDS), encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return ToolOutcome(False, f"{tool} excedió {timeout}s")
    combined = (r.stdout + ("\n[stderr]\n" + r.stderr if r.stderr.strip() else "")).strip()
    return ToolOutcome(r.returncode == 0 or bool(r.stdout.strip()),
                       _truncate(combined or "(sin salida)"))


# Opciones que admite cada escáner. Lista cerrada: casi todos tienen parámetros que escriben donde se les diga
# (-oN, -o, --output-dir, --log…) y varios aceptan abreviaturas, así que vetar nombres no basta.
_SWITCH, _VALUE = False, True
_SCAN_FLAGS: dict[str, dict[str, bool]] = {
    "nmap": {**dict.fromkeys("-sV -sS -sT -sU -sn -sC -Pn -n -O -A -F -v -vv -6 --open --reason".split(), _SWITCH),
             **dict.fromkeys("-p --top-ports --max-retries --host-timeout --min-rate --max-rate --version-intensity --script".split(), _VALUE)},
    "gobuster": {**dict.fromkeys("-q -k -r -e -f -n --no-error --random-agent".split(), _SWITCH),
                 **dict.fromkeys("-t -x -s -b --timeout --delay --status-codes --exclude-length".split(), _VALUE)},
    "ffuf": {**dict.fromkeys("-s -v -ac -recursion".split(), _SWITCH),
             **dict.fromkeys("-mc -fc -fs -fw -fl -ms -mw -ml -t -rate -timeout -recursion-depth -e -H -X -d".split(), _VALUE)},
    "sqlmap": {**dict.fromkeys("--batch --random-agent --forms --dbs --tables --columns --current-user --current-db --banner -b --smart".split(), _SWITCH),
               **dict.fromkeys("--level --risk --threads --timeout --retries --delay --technique --dbms -p --data --cookie --crawl".split(), _VALUE)},
    "nikto": {**dict.fromkeys("-nointeractive -ssl -nossl -no404".split(), _SWITCH),
              **dict.fromkeys("-port -Tuning -timeout -maxtime -Display -vhost -root".split(), _VALUE)},
    "nuclei": {**dict.fromkeys("-silent -nc -duc".split(), _SWITCH),
               **dict.fromkeys("-severity -tags -etags -rl -c -timeout -retries".split(), _VALUE)},
}


def scan_flags(tool: str, flags: str) -> list[str]:
    """Separa `flags` y rechaza cualquier opción fuera de la lista (podría escribir fuera del proyecto)."""
    allowed = _SCAN_FLAGS[tool]
    tokens = shlex.split(flags or "")
    pending = ""
    for token in tokens:
        if pending:
            name, value, pending = pending, token, ""
        elif tool == "nmap" and re.fullmatch(r"-T[0-5]|-p[0-9TU:,-]+", token):
            continue
        else:
            name, eq, value = token.partition("=")
            takes_value = allowed.get(name)
            if takes_value is None or (eq and not takes_value):
                raise SandboxError(f"opción no permitida para {tool}: {name}. Permitidas: {' '.join(sorted(allowed))}")
            if not takes_value:
                continue
            if not eq:
                pending = name
                continue
        # nombres de script, no rutas ni archivos .nse
        if value.startswith("-") or (name == "--script" and not re.fullmatch(r"[A-Za-z0-9_,*-]+", value)):
            raise SandboxError(f"valor no permitido para {name}: {value}")
    if pending:
        raise SandboxError(f"falta el valor de {pending}")
    return tokens


def _no_option(value: str) -> str:
    """Un objetivo que empieza por '-' el escáner lo leería como opción."""
    value = (value or "").strip()
    if value.startswith("-"):
        raise SandboxError("el objetivo no puede empezar con '-'")
    return value


def nmap_scan(sb: Sandbox, target: str, flags: str = "-sV -T4 --top-ports 1000") -> ToolOutcome:
    """Escaneo de puertos y servicios con nmap."""
    if not target or not target.strip():
        return ToolOutcome(False, "target no puede estar vacío")
    safe_target = _no_option(re.sub(r"[^a-zA-Z0-9./:_-]", "", target.strip()))
    return _pentest_cmd("nmap", scan_flags("nmap", flags) + [safe_target], timeout=120)


def gobuster_scan(sb: Sandbox, url: str, wordlist: str = "/usr/share/wordlists/dirb/common.txt",
                  flags: str = "-t 50 -q") -> ToolOutcome:
    """Enumeración de directorios y archivos con gobuster."""
    if not url or not url.strip():
        return ToolOutcome(False, "url no puede estar vacío")
    if not url.startswith(("http://", "https://")):
        return ToolOutcome(False, "url debe empezar con http:// o https://")
    wl = wordlist if os.path.isfile(wordlist) else "common.txt"
    return _pentest_cmd("gobuster", ["dir", "-u", url, "-w", wl] + scan_flags("gobuster", flags), timeout=120)


def ffuf_scan(sb: Sandbox, url: str, wordlist: str = "/usr/share/wordlists/dirb/common.txt",
              flags: str = "-mc 200,301,302,403") -> ToolOutcome:
    """Fuzzing de URLs/parámetros con ffuf."""
    if not url or "FUZZ" not in url:
        return ToolOutcome(False, "url debe contener el marcador FUZZ (p. ej. http://target/FUZZ)")
    wl = wordlist if os.path.isfile(wordlist) else "common.txt"
    return _pentest_cmd("ffuf", ["-u", url, "-w", wl] + scan_flags("ffuf", flags), timeout=120)


def sqlmap_scan(sb: Sandbox, url: str, flags: str = "--batch --level=2 --risk=1") -> ToolOutcome:
    """Detección de inyecciones SQL con sqlmap."""
    if not url or not url.strip():
        return ToolOutcome(False, "url no puede estar vacío")
    if not url.startswith(("http://", "https://")):
        return ToolOutcome(False, "url debe empezar con http:// o https://")
    return _pentest_cmd("sqlmap", ["-u", url] + scan_flags("sqlmap", flags), timeout=120)


def nikto_scan(sb: Sandbox, target: str, flags: str = "-nointeractive") -> ToolOutcome:
    """Escaneo de vulnerabilidades web con nikto."""
    if not target or not target.strip():
        return ToolOutcome(False, "target no puede estar vacío")
    return _pentest_cmd("nikto", ["-h", _no_option(target)] + scan_flags("nikto", flags), timeout=120)


PENTEST_TOOLS = {"nmap_scan", "gobuster_scan", "ffuf_scan", "sqlmap_scan", "nikto_scan", "nuclei_scan"}
PENTEST_BINARIES = {
    "nmap_scan": "nmap",
    "gobuster_scan": "gobuster",
    "ffuf_scan": "ffuf",
    "sqlmap_scan": "sqlmap",
    "nikto_scan": "nikto",
    "nuclei_scan": "nuclei",
}
SECURITY_BINARIES = {"trivy_scan": "trivy"}
INSTALL_HINTS = {
    "nmap": "Windows: winget install Insecure.Nmap · Debian/Ubuntu: sudo apt install nmap · macOS: brew install nmap",
    "gobuster": "go install github.com/OJ/gobuster/v3@latest (o descarga el binario de GitHub)",
    "ffuf": "go install github.com/ffuf/ffuf/v2@latest (o descarga el binario de GitHub)",
    "sqlmap": "pip install sqlmap (o git clone https://github.com/sqlmapproject/sqlmap)",
    "nikto": "Debian/Ubuntu: sudo apt install nikto · macOS: brew install nikto",
    "nuclei": "go install github.com/projectdiscovery/nuclei/v3/cmd/nuclei@latest",
    "trivy": "Windows: winget install aquasecurity.trivy · Debian/Ubuntu: sudo apt install trivy · macOS: brew install trivy",
}


def pentest_binaries_status() -> dict:
    """Qué binarios de pentest están instalados y cuáles faltan."""
    return {
        tool: {"binary": binary, "installed": bool(shutil.which(binary))}
        for tool, binary in PENTEST_BINARIES.items()
    }


def security_binaries_status() -> dict:
    """Qué binarios de auditoría defensiva externa están instalados."""
    return {
        tool: {"binary": binary, "installed": bool(shutil.which(binary))}
        for tool, binary in SECURITY_BINARIES.items()
    }


SECURITY_ANALYSIS_TOOLS = [
    "sast_scan", "secret_scan", "dep_audit", "yara_scan", "binary_info", "binary_strings",
]
# Auditoría pasiva (no explota nada, solo consulta HTTP/TLS/DNS o escanea archivos):
# disponible sin el toggle de pentest; sigue pidiendo aprobación por ser de red.
PASSIVE_SECURITY_TOOLS = ["platform_audit", "trivy_scan"]


def sast_scan(sb: Sandbox, path: str = ".", severity: str = "medium") -> ToolOutcome:
    """Análisis estático de seguridad (bandit) en código Python."""
    from smartorch.security.sast import run_bandit, format_findings
    resolved = str(sb.root) if path == "." else str(sb.resolve(path))
    result = run_bandit(resolved, severity=severity)
    return ToolOutcome(result.get("error") is None, format_findings(result))


def secret_scan(sb: Sandbox, path: str = ".") -> ToolOutcome:
    """Detecta secretos hardcodeados en el proyecto."""
    from smartorch.security.secrets import scan_project, format_findings
    resolved = str(sb.root) if path == "." else str(sb.resolve(path))
    result = scan_project(resolved)
    return ToolOutcome(True, format_findings(result))


def dep_audit(sb: Sandbox, path: str = ".") -> ToolOutcome:
    """Audita vulnerabilidades en dependencias Python y npm."""
    from smartorch.security.deps import scan_python_deps, scan_npm_deps, format_findings
    resolved = str(sb.root) if path == "." else str(sb.resolve(path))
    py_result = scan_python_deps(resolved)
    npm_result = scan_npm_deps(resolved)
    return ToolOutcome(True, format_findings(py_result, npm_result))


_IOC_PATTERNS = [
    ("URLs", re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)),
    ("Emails", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("SHA-256", re.compile(r"\b[a-fA-F0-9]{64}\b")),
    ("SHA-1", re.compile(r"\b[a-fA-F0-9]{40}\b")),
    ("MD5", re.compile(r"\b[a-fA-F0-9]{32}\b")),
    ("CVE", re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.IGNORECASE)),
    ("MITRE", re.compile(r"\bT\d{4}(?:\.\d{3})?\b")),
    ("IPv4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("Dominios", re.compile(
        r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
        r"(?:com|net|org|io|dev|app|info|biz|ru|cn|xyz|top|onion|local|internal)\b",
        re.IGNORECASE)),
]


def ioc_extract(sb: Sandbox, text: str = "", path: str = "") -> ToolOutcome:
    """Extrae IoCs (IPs, dominios, URLs, emails, hashes, CVEs, MITRE) de texto o archivos."""
    chunks = [text or ""]
    if path:
        p = sb.resolve(path)
        sb.check_not_sensitive(p)
        try:
            if p.is_file():
                chunks.append(p.read_text(encoding="utf-8", errors="replace")[:MAX_READ_BYTES])
            elif p.is_dir():
                for fp in list(sb.readable_files(p))[:20]:
                    try:
                        chunks.append(fp.read_text(encoding="utf-8", errors="replace")[:20_000])
                    except OSError:
                        continue
        except OSError as e:
            return ToolOutcome(False, f"no pude leer {path}: {e}")
    blob = "\n".join(chunks)
    if not blob.strip():
        return ToolOutcome(False, "indica text o path")
    lines: list[str] = []
    for label, pattern in _IOC_PATTERNS:
        hits = sorted(set(pattern.findall(blob)))[:40]
        if hits:
            lines.append(f"{label} ({len(hits)}):\n  " + "\n  ".join(hits))
    if not lines:
        return ToolOutcome(True, "No se encontraron IoCs.")
    return ToolOutcome(True, "IoCs encontrados:\n\n" + "\n\n".join(lines))


def log_triage(sb: Sandbox, path: str, pattern: str = "", limit: int = 20) -> ToolOutcome:
    """Resume logs: severidades, IPs frecuentes, líneas que casan con `pattern`."""
    target = sb.resolve(path)
    sb.check_not_sensitive(target)
    files = [target] if target.is_file() else list(sb.readable_files(target))[:5]
    if not files:
        return ToolOutcome(False, f"no hay archivos en {path}")
    levels = {"CRITICAL": 0, "ERROR": 0, "WARN": 0, "FAILED": 0, "DENIED": 0}
    ips: Counter = Counter()
    samples: list[str] = []
    total = 0
    matched = 0
    for fp in files:
        try:
            if fp.stat().st_size > MAX_READ_BYTES:
                continue
            text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines()[:20000]:
            total += 1
            up = line.upper()
            for key in levels:
                if key in up:
                    levels[key] += 1
            for ip in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", line):
                ips[ip] += 1
            if pattern and re.search(pattern, line, re.IGNORECASE):
                matched += 1
                if len(samples) < max(1, min(limit, 50)):
                    samples.append(line.strip()[:300])
    out = [f"Logs analizados: {len(files)} archivo(s), {total} líneas.",
           "Severidades: " + ", ".join(f"{k}={v}" for k, v in levels.items())]
    if ips:
        out.append("IPs más frecuentes: " + ", ".join(f"{ip} ({n})" for ip, n in ips.most_common(10)))
    if pattern:
        out.append(f"Líneas que casan con /{pattern}/: {matched}")
        if samples:
            out.append("Muestras:\n" + "\n".join(f"  {s}" for s in samples))
    return ToolOutcome(True, "\n".join(out))


_SEVERITIES = ("critical", "high", "medium", "low", "info")


def security_report(sb: Sandbox, title: str, scope: str = "", findings: list = None,
                    format: str = "markdown", path: str = "") -> ToolOutcome:
    """Genera un informe de seguridad (Markdown/JSON) con evidencia y remediación."""
    findings = [f for f in (findings or []) if isinstance(f, dict)][:100]
    clean: list[dict] = []
    for f in findings:
        severity = str(f.get("severity") or "medium").lower()
        if severity not in _SEVERITIES:
            severity = "medium"
        clean.append({
            "title": str(f.get("title") or "Hallazgo")[:200],
            "severity": severity,
            "asset": str(f.get("asset") or scope or "")[:200],
            "evidence": str(f.get("evidence") or "")[:2000],
            "impact": str(f.get("impact") or "")[:1000],
            "remediation": str(f.get("remediation") or "")[:1500],
            "mitre": str(f.get("mitre") or "")[:80],
            "cwe": str(f.get("cwe") or "")[:40],
            "cvss": str(f.get("cvss") or "")[:20],
        })
    counts = Counter(f["severity"] for f in clean)
    fmt = (format or "markdown").lower()
    fmt = "json" if fmt == "json" else "markdown"
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "reporte").lower()).strip("-")[:40] or "reporte"
    ext = "json" if fmt == "json" else "md"
    if path:
        try:
            target = sb.resolve(path)
        except SandboxError as e:
            return ToolOutcome(False, str(e))
    else:
        target = sb.resolve(f"security-reports/{slug}-{time.strftime('%Y%m%d-%H%M%S')}.{ext}")
    try:
        sb.check_not_sensitive(target)
        sb.check_not_protected(target)
    except SandboxError as e:
        return ToolOutcome(False, str(e))
    generated = time.strftime("%Y-%m-%d %H:%M")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "json":
            payload = {"title": title, "scope": scope, "generated": generated,
                       "summary": {k: counts.get(k, 0) for k in _SEVERITIES}, "findings": clean}
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            md = [f"# {title}", "", f"**Fecha:** {generated}  ", f"**Alcance:** {scope or '(no indicado)'}", "",
                  "## Resumen ejecutivo", ""]
            md.append(" | ".join(f"{k}: {counts.get(k, 0)}" for k in _SEVERITIES))
            md += ["", "## Hallazgos", "", "| # | Severidad | Título | Activo | MITRE |", "|---|---|---|---|---|"]
            for i, f in enumerate(clean, 1):
                md.append(f"| {i} | {f['severity']} | {f['title']} | {f['asset']} | {f['mitre']} |")
            md += ["", "## Detalle", ""]
            for i, f in enumerate(clean, 1):
                md += [f"### {i}. [{f['severity'].upper()}] {f['title']}", ""]
                if f["asset"]:
                    md.append(f"- **Activo:** {f['asset']}")
                if f["evidence"]:
                    md += ["- **Evidencia:**", "```", f["evidence"], "```"]
                if f["impact"]:
                    md.append(f"- **Impacto:** {f['impact']}")
                if f["remediation"]:
                    md.append(f"- **Remediación:** {f['remediation']}")
                meta = " ".join(x for x in (f"MITRE {f['mitre']}" if f["mitre"] else "",
                                            f"CWE {f['cwe']}" if f["cwe"] else "",
                                            f"CVSS {f['cvss']}" if f["cvss"] else "") if x)
                if meta:
                    md.append(f"- **Referencias:** {meta}")
                md.append("")
            if not clean:
                md.append("_Sin hallazgos registrados._")
            target.write_text("\n".join(md), encoding="utf-8", newline="")
    except OSError as e:
        return ToolOutcome(False, f"no pude escribir el reporte: {e}")
    return ToolOutcome(True, f"Reporte escrito en {sb.rel(target)} "
                             f"({counts.get('critical', 0)} críticas, {counts.get('high', 0)} altas, "
                             f"{counts.get('medium', 0)} medias).",
                       file=sb.rel(target), files=[sb.rel(target)])


def yara_scan(sb: Sandbox, rule: str, target: str) -> ToolOutcome:
    """Escanea archivos con una regla YARA."""
    from smartorch.security.yara_runner import scan_with_rule, format_matches
    path = sb.resolve(target)
    sb.check_not_sensitive(path)
    resolved = str(path)
    try:
        matches = scan_with_rule(rule, resolved, is_text=True)
        if path.is_dir():  # una coincidencia en .env o tras un enlace ya revela qué contiene
            readable = {str(p) for p in sb.readable_files(path)}
            matches = [m for m in matches if m["file"] in readable]
        return ToolOutcome(True, format_matches(matches))
    except (RuntimeError, ValueError) as e:
        return ToolOutcome(False, str(e))


def binary_info(sb: Sandbox, path: str) -> ToolOutcome:
    """Analiza un archivo binario."""
    from smartorch.security.binary import file_info, format_info
    target = sb.resolve(path)
    sb.check_not_sensitive(target)
    info = file_info(str(target))
    return ToolOutcome("error" not in info, format_info(info))


def binary_strings(sb: Sandbox, path: str, min_length: int = 6) -> ToolOutcome:
    """Extrae strings de un binario."""
    from smartorch.security.binary import file_info, extract_strings, format_info
    target = sb.resolve(path)
    sb.check_not_sensitive(target)
    resolved = str(target)
    info = file_info(resolved)
    strings = extract_strings(resolved, min_length=min_length)
    return ToolOutcome(True, format_info(info, strings))


def platform_audit(sb: Sandbox, url: str) -> ToolOutcome:
    """Auditoría pasiva de una plataforma web (HTTP, cabeceras, TLS y DNS)."""
    from smartorch.security.platform import platform_audit as _audit, format_report
    try:
        report = _audit(url)
        return ToolOutcome(not report.get("error"), format_report(report))
    except ValueError as e:
        return ToolOutcome(False, str(e))
    except Exception as e:
        return ToolOutcome(False, f"Error auditando {url}: {e}")


def trivy_scan(sb: Sandbox, target: str = ".", scan_type: str = "fs",
               severity: str = "HIGH,CRITICAL") -> ToolOutcome:
    """Escaneo de vulnerabilidades con Trivy (fs/image/config/repo)."""
    if not shutil.which("trivy"):
        return ToolOutcome(False, "trivy no está instalado. " + INSTALL_HINTS["trivy"])
    kind = scan_type if scan_type in ("fs", "image", "config", "repo") else "fs"
    if kind == "image" or (kind == "repo" and "://" in target):
        if target.startswith("-"):
            return ToolOutcome(False, "target no puede empezar con '-'")
        path = target
    else:
        path = str(sb.root) if target in ("", ".") else str(sb.resolve(target))
    cmd = ["trivy", kind, path, "--format", "table", "--severity", severity, "--quiet", "--no-progress"]
    reason = check_command(" ".join(cmd))
    if reason:
        return ToolOutcome(False, reason)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=MAX_COMMAND_SECONDS,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return ToolOutcome(False, f"trivy excedió {MAX_COMMAND_SECONDS}s")
    out = (r.stdout + ("\n[stderr]\n" + r.stderr if r.stderr.strip() else "")).strip()
    return ToolOutcome(r.returncode == 0 or bool(r.stdout.strip()), _truncate(out or "(sin hallazgos)"))


def nuclei_scan(sb: Sandbox, url: str, flags: str = "-severity critical,high") -> ToolOutcome:
    """Escaneo activo con plantillas de Nuclei (solo pentest autorizado)."""
    if not url or not url.startswith(("http://", "https://")):
        return ToolOutcome(False, "url debe empezar con http:// o https://")
    safe_url = re.sub(r"[^a-zA-Z0-9:/?&=._~%+-]", "", url)
    return _pentest_cmd("nuclei", ["-u", safe_url] + scan_flags("nuclei", flags), timeout=180)


TOOLS = {
    "symbol_context": symbol_context,
    "list_files": list_files, "read_file": read_file, "search_text": search_text,
    "write_file": write_file, "edit_file": edit_file, "multi_replace": multi_replace, "run_command": run_command,
    "process_status": process_status, "process_stop": process_stop, "apply_patch": apply_patch,
    "diagnostics": diagnostics, "diagnostics_exec": diagnostics_exec,
    "glob": glob_files, "run_tests": run_tests, "replace_in_files": replace_in_files, "append_file": append_file, "add_to_class": add_to_class, "add_test": add_test, "edit_function": edit_function,
    "web_inspect": web_inspect, "web_search": web_search, "web_fetch": web_fetch,
    "nmap_scan": nmap_scan, "gobuster_scan": gobuster_scan, "ffuf_scan": ffuf_scan,
    "sqlmap_scan": sqlmap_scan, "nikto_scan": nikto_scan, "nuclei_scan": nuclei_scan,
    "sast_scan": sast_scan, "secret_scan": secret_scan, "dep_audit": dep_audit,
    "ioc_extract": ioc_extract, "log_triage": log_triage, "security_report": security_report,
    "yara_scan": yara_scan, "binary_info": binary_info, "binary_strings": binary_strings,
    "platform_audit": platform_audit, "trivy_scan": trivy_scan,
}


def _scan_preview(name: str, args: dict) -> str:
    """Lo que se va a ejecutar, con los valores por defecto que el modelo no escribió."""
    params = inspect.signature(TOOLS[name]).parameters.values()
    shown = {p.name: p.default for p in params if p.default is not p.empty} | args
    binary = PENTEST_BINARIES.get(name) or SECURITY_BINARIES[name]
    return f"Ejecutar {binary}\n" + "\n".join(f"{k}: {v}" for k, v in shown.items())


def preview(sb: Sandbox, name: str, args: dict) -> str:
    """Texto para mostrar al usuario antes de aprobar (diff o comando)."""
    if name == "write_file":
        return preview_write(sb, args.get("path", ""), args.get("content", ""), bool(args.get("overwrite")))
    if name == "edit_file":
        return preview_edit(sb, args.get("path", ""), args.get("old_text", ""), args.get("new_text", ""))
    if name == "multi_replace":
        return preview_multi_replace(sb, args.get("path", ""), args.get("replacements", []))
    if name == "run_command":
        return str(args.get("command", "")) + ("  [segundo plano]" if args.get("background") else "")
    if name == "platform_audit":
        return f"Auditar plataforma: {args.get('url', '')}"
    if name == "dep_audit":
        return "Consultar en internet las vulnerabilidades de las dependencias (envía nombres y versiones, no código)"
    if name == "diagnostics_exec":
        return f"Ejecutar el verificador de tipos del proyecto (tsc, pyright o mypy) en {args.get('path') or '.'}"
    if name in PENTEST_BINARIES and args.get("flags"):
        scan_flags(PENTEST_BINARIES[name], str(args["flags"]))  # se rechaza antes de pedir aprobación
    if name in PENTEST_BINARIES or name in SECURITY_BINARIES:
        return _scan_preview(name, args)
    if name == "process_status":
        return f"Proceso {args.get('id') or '(listar activos)'}"
    if name == "process_stop":
        return f"Detener proceso {args.get('id', '')}"
    if name == "apply_patch":
        return preview_apply_patch(sb, str(args.get("patch", "")))
    if name == "security_report":
        return f"Informe de seguridad: {args.get('title', '')} -> {args.get('path') or 'security-reports/…'}"
    if name == "run_tests":
        return preview_tests(sb, args.get("targeted"))
    if name == "append_file":
        return preview_append(sb, args.get("path", ""), args.get("content", ""))
    if name == "edit_function":
        return preview_edit_function(sb, args.get("path", ""), args.get("name", ""), args.get("new_code", ""))
    if name == "add_test":
        return preview_add_test(sb, args.get("module", ""), args.get("function", ""), args.get("assertions"))
    if name == "add_to_class":
        return preview_add_to_class(sb, args.get("path", ""), args.get("class_name", ""), args.get("content", ""))
    if name == "replace_in_files":
        return preview_replace(sb, str(args.get("old", "")), str(args.get("new", "")),
                               bool(args.get("whole_word", True)), str(args.get("path", ".") or "."))
    return ""
