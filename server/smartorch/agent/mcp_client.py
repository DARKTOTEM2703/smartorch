"""
Cliente del Protocolo MCP (Model Context Protocol) para SmartOrch.

Permite a SmartOrch descubrir e invocar herramientas expuestas por servidores MCP externos
configurados en `.smartorch/mcp.json`, `smartorch_mcp.json` o `.agents/mcp_config.json`.
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional


class MCPClientError(Exception):
    """Error al comunicarse con un servidor MCP."""


class MCPServerSession:
    def __init__(self, name: str, command: str, args: List[str], env: Optional[Dict[str, str]] = None):
        self.name = name
        self.command = command
        self.args = args or []
        self.env = {**os.environ, **(env or {})}
        self.proc: Optional[subprocess.Popen] = None
        self._request_id = 1
        self.tools: List[Dict[str, Any]] = []

    def start(self) -> None:
        if self.proc is not None:
            return
        cmd = [self.command] + self.args
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.env,
                text=True,
                bufsize=1,
            )
        except Exception as e:
            raise MCPClientError(f"No se pudo iniciar el servidor MCP '{self.name}': {e}")

        # Inicialización del protocolo MCP
        init_res = self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "SmartOrch", "version": "2.1.0"}
        })
        self._send_notification("notifications/initialized", {})
        self.refresh_tools()

    def _send_request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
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
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

        resp_line = self.proc.stdout.readline()
        if not resp_line:
            raise MCPClientError(f"Servidor MCP '{self.name}' cerró la conexión inesperadamente")
        try:
            data = json.loads(resp_line)
        except json.JSONDecodeError as e:
            raise MCPClientError(f"Respuesta inválida de '{self.name}': {resp_line}")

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
        return "\n".join(texts) or json.dumps(result)

    def stop(self) -> None:
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass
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
            except Exception:
                pass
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
            "running": bool(session and session.proc is not None),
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
        self._loaded = False

    def load_servers(self) -> None:
        if self._loaded:
            return
        configs = load_mcp_configs(self.root)
        for s_name, s_cfg in configs.items():
            cmd = s_cfg.get("command", "")
            args = s_cfg.get("args", [])
            env = s_cfg.get("env", {})
            session = MCPServerSession(s_name, cmd, args, env)
            try:
                session.start()
                self.sessions[s_name] = session
            except Exception:
                pass
        self._loaded = True

    def get_tool_specs(self) -> List[Dict[str, Any]]:
        self.load_servers()
        specs = []
        for s_name, session in self.sessions.items():
            for t in session.tools:
                t_name = f"mcp__{s_name}__{t.get('name')}"
                specs.append({
                    "type": "function",
                    "function": {
                        "name": t_name,
                        "description": f"[MCP: {s_name}] {t.get('description', '')}",
                        "parameters": t.get("inputSchema", {"type": "object", "properties": {}})
                    }
                })
        return specs

    def is_mcp_tool(self, name: str) -> bool:
        return name.startswith("mcp__")

    def execute_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        parts = name.split("__", 2)
        if len(parts) != 3:
            raise MCPClientError(f"Formato de herramienta MCP inválido: {name}")
        _, s_name, t_name = parts
        if s_name not in self.sessions:
            raise MCPClientError(f"Servidor MCP '{s_name}' no disponible")
        return self.sessions[s_name].call_tool(t_name, arguments)

