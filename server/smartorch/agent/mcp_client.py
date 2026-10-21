"""
Cliente del Protocolo MCP (Model Context Protocol) para SmartOrch.

Permite a SmartOrch descubrir e invocar herramientas expuestas por servidores MCP externos
configurados en `.smartorch/mcp.json`, `smartorch_mcp.json` o `.agents/mcp_config.json`.
"""
import json
import os
import subprocess
import sys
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


class MCPManager:
    """Gestiona el ciclo de vida y las herramientas de los servidores MCP activos para un workspace."""
    _instances: Dict[str, "MCPManager"] = {}

    @classmethod
    def for_root(cls, root: str) -> "MCPManager":
        root_norm = str(Path(root).resolve())
        if root_norm not in cls._instances:
            cls._instances[root_norm] = cls(root_norm)
        return cls._instances[root_norm]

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

