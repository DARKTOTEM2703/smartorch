"""Permisos por grupo de herramientas (estilo OpenCode): read / edit / bash / web / mcp.

Dos fuentes de configuración, con distinto alcance:

  1. Variable de entorno ``SMARTORCH_PERMISSIONS`` (JSON) o archivo en la carpeta
     de datos del usuario (``~/.smartorch/permissions.json``): **confiable**.
     Puede subir o bajar cualquier permiso respecto al default.

  2. ``.smartorch/permissions.json`` dentro del proyecto: **no confiable**.
     Solo puede *restringir* (``ask`` o ``deny``); un ``allow`` del repo se ignora
     para que un repositorio ajeno no pueda autorizar comandos sin preguntar.

Valores posibles:

    allow -> se ejecuta sin pedir aprobación  (solo desde fuente confiable)
    ask   -> lo decide el modo (en "auto" puede ejecutarse sin preguntar)
    deny  -> se bloquea siempre

Los modos globales (``readonly``, ``plan``) siguen mandando: nunca permiten
editar ni ejecutar, aunque el permiso diga ``allow``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

GROUPS = ("read", "edit", "bash", "web", "mcp")
DEFAULTS: dict[str, str] = {"read": "allow", "edit": "ask", "bash": "ask", "web": "ask", "mcp": "ask"}

_RANK = {"allow": 0, "ask": 1, "deny": 2}

_READ = {"list_files", "glob", "read_file", "search_text", "symbol_context", "todo_write",
         "process_status", "diagnostics", "web_inspect", "ask_user", "explore", "spawn_agents",
         "sast_scan", "secret_scan", "ioc_extract", "log_triage", "yara_scan", "binary_info", "binary_strings"}
_EDIT = {"write_file", "edit_file", "multi_replace", "edit_function", "append_file",
         "add_to_class", "add_test", "replace_in_files", "apply_patch", "security_report"}
_BASH = {"run_command", "run_tests", "process_stop", "nmap_scan", "gobuster_scan", "ffuf_scan",
         "sqlmap_scan", "nikto_scan", "nuclei_scan", "trivy_scan", "diagnostics_exec"}
_WEB = {"web_search", "web_fetch", "platform_audit", "dep_audit"}

_cache: dict[str, tuple[float, dict]] = {}

_PROTECTED_PATHS = {".smartorch/permissions.json", ".smartorch/permissions.json".replace("/", os.sep)}


def is_protected_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").strip("/").lower()
    return norm.startswith(".smartorch/")


def group_of(tool: str) -> str:
    """Grupo de una herramienta; desconocidas -> 'ask' (mcp para las de servidores MCP)."""
    if tool.startswith("mcp__"):
        return "mcp"
    if tool in _READ:
        return "read"
    if tool in _EDIT:
        return "edit"
    if tool in _BASH:
        return "bash"
    if tool in _WEB:
        return "web"
    return "mcp"


def _load_json(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k).lower(): str(v).lower() for k, v in raw.items()}
    except (OSError, ValueError):
        pass
    return {}


def _user_config_path() -> Path:
    return Path(os.path.expanduser("~")) / ".smartorch" / "permissions.json"


def _repo_config_path(root) -> Path:
    return Path(root) / ".smartorch" / "permissions.json"


def _read_configs(root) -> tuple[dict, dict]:
    repo_path = _repo_config_path(root)
    try:
        repo_mtime = repo_path.stat().st_mtime
    except OSError:
        repo_mtime = 0.0

    key = str(repo_path)
    cached = _cache.get(key)
    if cached and cached[0] == repo_mtime:
        return cached[1]  # type: ignore[return-value]

    user_cfg: dict = {}
    env = os.environ.get("SMARTORCH_PERMISSIONS", "").strip()
    if env:
        try:
            raw = json.loads(env)
            if isinstance(raw, dict):
                user_cfg = {str(k).lower(): str(v).lower() for k, v in raw.items()}
        except ValueError:
            pass
    if not user_cfg:
        user_cfg = _load_json(_user_config_path())

    repo_cfg = _load_json(repo_path) if repo_mtime else {}

    _cache[key] = (repo_mtime, (user_cfg, repo_cfg))
    return user_cfg, repo_cfg


def decisions(root) -> dict:
    """Configuración efectiva por grupo.

    El repo solo puede restringir: su valor efectivo es el más restrictivo
    entre el default del usuario y lo que pida el repo, pero nunca más
    permisivo que el default/usuario.
    """
    user_cfg, repo_cfg = _read_configs(root)
    out = dict(DEFAULTS)
    for group in GROUPS:
        user_val = user_cfg.get(group)
        if user_val in ("allow", "ask", "deny"):
            out[group] = user_val

        repo_val = repo_cfg.get(group)
        if repo_val in ("ask", "deny"):
            if _RANK.get(repo_val, 1) > _RANK.get(out[group], 1):
                out[group] = repo_val
    return out


def decide(root, tool: str) -> str:
    """allow | ask | deny para una herramienta concreta."""
    return decisions(root)[group_of(tool)]
