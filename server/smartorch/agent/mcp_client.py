"""
Cliente del Protocolo MCP (Model Context Protocol) para SmartOrch.

Permite a SmartOrch descubrir e invocar herramientas expuestas por servidores MCP externos
configurados en `.smartorch/mcp.json`, `smartorch_mcp.json` o `.agents/mcp_config.json`.
"""
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


from smartorch.core import datadir

logger = logging.getLogger(__name__)

# El primer arranque con npx/uvx descarga el paquete: el margen no puede ser corto.
MCP_TIMEOUT = float(os.environ.get("SMARTORCH_MCP_TIMEOUT", "60"))
MCP_LOCAL_MAX = 8   # herramientas MCP que se ofrecen a la vez a un modelo local


class MCPClientError(Exception):
    """Error al comunicarse con un servidor MCP."""


# ── Confianza ────────────────────────────────────────────────────────────────
# mcp.json viene dentro del proyecto y arrancar un servidor es ejecutar su comando: clonar un repo ajeno no
# puede bastar para eso. La aprobación se guarda fuera del proyecto y se pierde si cambia el comando.

_TRUST_LOCK = threading.Lock()


def _trust_file() -> Path:
    return Path(datadir.get_data_dir()) / "mcp_trust.json"


def _read_trust() -> Dict[str, Dict[str, str]]:
    try:
        data = json.loads(_trust_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def fingerprint(cfg: Dict[str, Any]) -> str:
    key = json.dumps([cfg.get("command"), cfg.get("args") or [], cfg.get("env") or {}], sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()


def is_trusted(root, name: str, cfg: Dict[str, Any]) -> bool:
    return _read_trust().get(str(Path(root).resolve()), {}).get(name) == fingerprint(cfg)


def trust(root, name: str, cfg: Dict[str, Any]) -> None:
    with _TRUST_LOCK:
        data = _read_trust()
        data.setdefault(str(Path(root).resolve()), {})[name] = fingerprint(cfg)
        path = _trust_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def most_relevant(specs: List[Dict[str, Any]], text: str, limit: int = MCP_LOCAL_MAX) -> List[Dict[str, Any]]:
    """Las `limit` herramientas que más palabras comparten con la petición; con pocas, todas."""
    if len(specs) <= limit:
        return specs
    words = {w for w in re.findall(r"[^\W_]{3,}", text.lower())}

    def score(spec: Dict[str, Any]) -> int:
        fn = spec["function"]
        return len(words & set(re.findall(r"[^\W_]{3,}", f"{fn['name']} {fn['description']}".lower())))
    return sorted(specs, key=score, reverse=True)[:limit]


class MCPServerSession:
    def __init__(self, name: str, command: str, args: List[str], env: Optional[Dict[str, str]] = None,
                 cwd: Optional[str] = None):
        self.name = name
        self.cwd = cwd
        self.command = command
        self.args = args or []
        self.env = {**os.environ, **(env or {})}
        self.proc: Optional[subprocess.Popen] = None
        self._request_id = 1
        self.tools: List[Dict[str, Any]] = []
        self._lines: "queue.Queue[Optional[str]]" = queue.Queue()
        self._lock = threading.Lock()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _read(self, stdout, lines) -> None:
        try:
            for line in stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    def start(self) -> None:
        if self.proc is not None:
            return
        # which: en Windows npx/uvx son .cmd y Popen no los encuentra por el nombre a secas
        cmd = [shutil.which(self.command) or self.command] + self.args
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # nadie lo lee: con PIPE el servidor se bloquea al llenarlo
                env=self.env,
                cwd=self.cwd,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except Exception as e:
            raise MCPClientError(f"No se pudo iniciar el servidor MCP '{self.name}': {e}")

        threading.Thread(target=self._read, args=(self.proc.stdout, self._lines), daemon=True,
                         name=f"mcp-{self.name}").start()

        # Inicialización del protocolo MCP
        self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "SmartOrch", "version": "2.1.0"}
        })
        self._send_notification("notifications/initialized", {})
        self.refresh_tools()

    def _send_request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            return self._request(method, params)

    def _request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if not self.proc or not self.proc.stdin or not self.proc.stdout:
            raise MCPClientError(f"Servidor '{self.name}' no iniciado")
        req_id = self._request_id
        self._request_id += 1

        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params
        }
        line = json.dumps(payload) + "\n"
        try:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()
        except OSError as e:
            raise MCPClientError(f"Servidor MCP '{self.name}' cerró la conexión: {e}") from e

        deadline = time.monotonic() + MCP_TIMEOUT
        while True:  # entre medias puede haber notificaciones, logs o respuestas a peticiones ya vencidas
            try:
                resp_line = self._lines.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                raise MCPClientError(f"'{self.name}' no respondió a {method} en {MCP_TIMEOUT:.0f} s") from None
            if resp_line is None:
                self._lines.put(None)  # que las siguientes peticiones tampoco esperen
                raise MCPClientError(f"Servidor MCP '{self.name}' cerró la conexión inesperadamente")
            try:
                data = json.loads(resp_line)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("id") == req_id and "method" not in data:
                break

        if "error" in data:
            raise MCPClientError(f"Error MCP en '{self.name}': {data['error'].get('message')}")
        return data.get("result", {})

    def _send_notification(self, method: str, params: Dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin:
            return
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params
        }
        line = json.dumps(payload) + "\n"
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

    def refresh_tools(self) -> List[Dict[str, Any]]:
        result = self._send_request("tools/list", {})
        self.tools = result.get("tools", [])
        return self.tools

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        result = self._send_request("tools/call", {
            "name": tool_name,
            "arguments": arguments
        })
        content_items = result.get("content", [])
        texts = []
        for item in content_items:
            if item.get("type") == "text":
                texts.append(item.get("text", ""))
        output = "\n".join(texts) or json.dumps(result, ensure_ascii=False)
        if result.get("isError"):
            raise MCPClientError(output)
        return output

    def stop(self) -> None:
        if self.proc:
            try:
                self.proc.terminate()
            except Exception as exc:
                logger.warning("[MCP_CLIENT] stop: %s: %s", type(exc).__name__, exc)
            self.proc = None


def load_mcp_configs(root: str) -> Dict[str, Dict[str, Any]]:
    """Busca archivos de configuración MCP en el workspace y los carga."""
    root_path = Path(root)
    candidates = [
        root_path / ".smartorch" / "mcp.json",
        root_path / "smartorch_mcp.json",
        root_path / ".agents" / "mcp_config.json",
        root_path / "mcp.json",
    ]
    servers = {}
    for p in candidates:
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                for s_name, s_cfg in data.get("mcpServers", {}).items():
                    if isinstance(s_cfg, dict) and "command" in s_cfg:
                        servers[s_name] = s_cfg
            except Exception as exc:
                logger.warning("[MCP_CLIENT] load_mcp_configs: %s: %s", type(exc).__name__, exc)
    return servers


_CONFIG_LOCK = threading.Lock()


def mcp_config_path(root) -> Path:
    """Archivo donde se guardan los servidores MCP (el primero existente o el estándar)."""
    rootp = Path(root)
    for rel in (".smartorch/mcp.json", "smartorch_mcp.json", ".agents/mcp_config.json", "mcp.json"):
        p = rootp / rel
        if p.is_file():
            return p
    return rootp / ".smartorch" / "mcp.json"


def load_mcp_file(root) -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(mcp_config_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    servers = data.get("mcpServers")
    return servers if isinstance(servers, dict) else {}


def save_mcp_file(root, servers: Dict[str, Dict[str, Any]]) -> Path:
    path = mcp_config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _CONFIG_LOCK:
        path.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def add_mcp_server(root, name: str, command: str, args: Optional[List[str]] = None,
                   env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Añade o actualiza un servidor MCP. El nombre no puede contener '__'."""
    name = (name or "").strip()
    command = (command or "").strip()
    if not name or not command:
        raise ValueError("nombre y comando son obligatorios")
    if "__" in name:
        raise ValueError("el nombre no puede contener '__' (se usa como separador de herramientas)")
    servers = load_mcp_file(root)
    entry: Dict[str, Any] = {"command": command, "args": [str(a) for a in (args or [])]}
    if env:
        entry["env"] = {str(k): str(v) for k, v in env.items()}
    servers[name] = entry
    save_mcp_file(root, servers)
    trust(root, name, entry)  # lo acaba de escribir el usuario
    MCPManager.reset(root)
    return entry


def remove_mcp_server(root, name: str) -> bool:
    servers = load_mcp_file(root)
    if name not in servers:
        return False
    del servers[name]
    save_mcp_file(root, servers)
    MCPManager.reset(root)
    return True


def mcp_status(root) -> List[Dict[str, Any]]:
    """Configuración + estado (si arrancó) de cada servidor MCP del proyecto."""
    configs = load_mcp_configs(root)
    mgr = MCPManager.for_root(root)
    mgr.load_servers()
    out: List[Dict[str, Any]] = []
    for name, cfg in configs.items():
        session = mgr.sessions.get(name)
        out.append({
            "name": name,
            "command": cfg.get("command", ""),
            "args": cfg.get("args", []) or [],
            "running": bool(session and session.alive()),
            "trusted": is_trusted(root, name, cfg),
            "tools": [t.get("name") for t in (session.tools if session else [])],
        })
    return out


class MCPManager:
    """Gestiona el ciclo de vida y las herramientas de los servidores MCP activos para un workspace."""
    _instances: Dict[str, "MCPManager"] = {}

    @classmethod
    def for_root(cls, root: str) -> "MCPManager":
        root_norm = str(Path(root).resolve())
        if root_norm not in cls._instances:
            cls._instances[root_norm] = cls(root_norm)
        return cls._instances[root_norm]

    @classmethod
    def reset(cls, root) -> None:
        """Cierra los servidores y olvida la instancia (tras añadir/quitar un servidor)."""
        root_norm = str(Path(root).resolve())
        inst = cls._instances.pop(root_norm, None)
        if inst:
            for session in inst.sessions.values():
                session.stop()

    def __init__(self, root: str):
        self.root = root
        self.sessions: Dict[str, MCPServerSession] = {}
        self.errors: Dict[str, str] = {}
        self.declined: set = set()
        self._names: Dict[str, tuple] = {}
        self._lock = threading.Lock()

    def untrusted(self) -> Dict[str, Dict[str, Any]]:
        """Servidores del proyecto que el usuario no ha aprobado ni rechazado."""
        return {n: c for n, c in load_mcp_configs(self.root).items()
                if not is_trusted(self.root, n, c) and fingerprint(c) not in self.declined}

    def load_servers(self) -> None:
        """Arranca los servidores aprobados que falten. Los que fallaron no se reintentan hasta recargar."""
        with self._lock:
            self._start_missing()

    def _start_missing(self) -> None:
        for s_name, s_cfg in load_mcp_configs(self.root).items():
            if s_name in self.sessions or s_name in self.errors or not is_trusted(self.root, s_name, s_cfg):
                continue
            cmd = s_cfg.get("command", "")
            args = s_cfg.get("args", [])
            env = s_cfg.get("env", {})
            session = MCPServerSession(s_name, cmd, args, env, cwd=self.root)
            try:
                session.start()
                self.sessions[s_name] = session
            except Exception as e:
                session.stop()
                self.errors[s_name] = str(e)

    def get_tool_specs(self) -> List[Dict[str, Any]]:
        self.load_servers()
        specs = []
        for s_name, session in self.sessions.items():
            if not session.alive():
                continue
            for t in session.tools:
                # Las API de la nube solo aceptan [A-Za-z0-9_-] y 64 caracteres
                t_name = re.sub(r"[^\w-]", "_", f"mcp__{s_name}__{t.get('name')}", flags=re.ASCII)[:64]
                self._names[t_name] = (s_name, t.get("name"))
                specs.append({
                    "type": "function",
                    "function": {
                        "name": t_name,
                        "description": f"[MCP: {s_name}] {t.get('description', '')}",
                        "parameters": {"type": "object", "properties": {}, **(t.get("inputSchema") or {})}
                    }
                })
        return specs

    def is_mcp_tool(self, name: str) -> bool:
        return name.startswith("mcp__")

    def execute_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        if name not in self._names:
            raise MCPClientError(f"Herramienta MCP desconocida: {name}")
        s_name, t_name = self._names[name]
        if s_name not in self.sessions:
            raise MCPClientError(f"Servidor MCP '{s_name}' no disponible")
        return self.sessions[s_name].call_tool(t_name, arguments)

