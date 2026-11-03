"""Permisos por grupo de herramientas (estilo OpenCode): read / edit / bash / web / mcp.

Configuración opcional en `.smartorch/permissions.json` del proyecto:

    {"read": "allow", "edit": "ask", "bash": "ask", "web": "ask", "mcp": "ask"}

o con la variable `SMARTORCH_PERMISSIONS` (mismo JSON). Valores:

    allow -> se ejecuta sin pedir aprobación
    ask   -> lo decide el modo (en "auto" puede ejecutarse sin preguntar)
    deny  -> se bloquea siempre

Los modos globales (`readonly`, `plan`) siguen mandando: nunca permiten editar ni ejecutar,
aunque el permiso diga "allow".
"""
from __future__ import annotations

import json
import os
from pathlib import Path

GROUPS = ("read", "edit", "bash", "web", "mcp")
DEFAULTS: dict[str, str] = {"read": "allow", "edit": "ask", "bash": "ask", "web": "ask", "mcp": "ask"}

_READ = {"list_files", "glob", "read_file", "search_text", "symbol_context", "todo_write",
         "process_status", "diagnostics", "web_inspect", "ask_user"}
_EDIT = {"write_file", "edit_file", "multi_replace", "edit_function", "append_file",
         "add_to_class", "add_test", "replace_in_files", "apply_patch"}
_BASH = {"run_command", "run_tests", "process_stop"}
_WEB = {"web_search", "web_fetch"}

_cache: dict[str, tuple[float, dict]] = {}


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


def _config_path(root) -> Path:
    return Path(root) / ".smartorch" / "permissions.json"


def _read_config(root) -> dict:
    path = _config_path(root)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    key = str(path)
    cached = _cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    config: dict = {}
    if mtime:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                config = {str(k).lower(): str(v).lower() for k, v in raw.items()}
        except (OSError, ValueError):
            config = {}
    if not config:
        env = os.environ.get("SMARTORCH_PERMISSIONS", "").strip()
        if env:
            try:
                raw = json.loads(env)
                if isinstance(raw, dict):
                    config = {str(k).lower(): str(v).lower() for k, v in raw.items()}
            except ValueError:
                config = {}
    _cache[key] = (mtime, config)
    return config


def decisions(root) -> dict:
    """Configuración efectiva por grupo (defaults + archivo/env)."""
    config = _read_config(root)
    out = dict(DEFAULTS)
    for group in GROUPS:
        value = config.get(group)
        if value in ("allow", "ask", "deny"):
            out[group] = value
    return out


def decide(root, tool: str) -> str:
    """allow | ask | deny para una herramienta concreta."""
    return decisions(root)[group_of(tool)]
