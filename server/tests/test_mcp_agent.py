"""El agente ofrece y ejecuta herramientas MCP, con permiso del usuario. Usa un servidor MCP real por stdio."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from smartorch.agent import chat as agent_chat
from smartorch.agent import loop, mcp_client as M
from smartorch.core import datadir

SERVER = '''
import json, pathlib, sys, time
pathlib.Path("arrancado.txt").write_text("si")
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    print("log suelto que no es JSON")
    print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}}))
    if m["method"] == "tools/list":
        r = {"tools": [{"name": "clima.actual", "description": "Clima de una ciudad",
                        "inputSchema": {"type": "object", "properties": {"ciudad": {"type": "string"}}}},
                       {"name": "mudo", "description": "no responde"}, {"name": "roto", "description": "falla"}]}
    elif m["method"] == "tools/call" and m["params"]["name"] == "mudo":
        continue
    elif m["method"] == "tools/call" and m["params"]["name"] == "roto":
        r = {"isError": True, "content": [{"type": "text", "text": "sin saldo"}]}
    elif m["method"] == "tools/call":
        r = {"content": [{"type": "text", "text": "22 grados en " + m["params"]["arguments"]["ciudad"]}]}
    else:
        r = {}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''
TOOL = "mcp__clima__clima_actual"


class MCPAgentTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-mcpa-")
        script = Path(tempfile.mkdtemp(prefix="so-mcps-"), "srv.py")
        script.write_text(SERVER, encoding="utf-8")
        self.cfg = {"command": sys.executable, "args": [str(script)]}
        Path(self.root, "mcp.json").write_text(json.dumps({"mcpServers": {"clima": self.cfg}}), encoding="utf-8")
        for p in (mock.patch.object(datadir, "DATA_DIR", tempfile.mkdtemp(prefix="so-mcpa-data-")),
                  mock.patch.object(agent_chat, "_chat_json", return_value=""),
                  mock.patch.object(loop.analysis, "get_profile", side_effect=RuntimeError("sin analisis"))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(M.MCPManager.reset, self.root)

    def started(self):
        return Path(self.root, "arrancado.txt").exists()

    def play(self, answers=(), **kwargs):
        self.offered, answers = [], list(answers)
        script = [{"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": TOOL, "arguments": {"ciudad": "Puebla"}}}]}]
        self.seen = []

        def model(_m, messages, specs, *a, **k):
            self.offered.append({s["function"]["name"] for s in specs})
            self.seen.append([dict(m) for m in messages])
            return script.pop(0) if script else {"role": "assistant", "content": "Hay 22 grados"}

        events: list = []

        def worker():
            for ev in loop.run([{"role": "user", "content": "¿Qué clima hay en la ciudad de Puebla?"}], self.root, **kwargs):
                events.append(ev)
        with mock.patch.object(loop, "_chat", model):
            th = threading.Thread(target=worker)
            th.start()
            handled = set()
            while th.is_alive():
                for ev in list(events):
                    if ev["type"] == "approval_wait" and ev["id"] not in handled:
                        handled.add(ev["id"])
                        loop.registry.decide(ev["id"], answers.pop(0))
                time.sleep(0.01)
        self.assertEqual(answers, [])
        return events

    def test_model_receives_and_uses_the_tool(self):
        self.play([True, True])
        self.assertIn(TOOL, self.offered[0])
        result = next(m for m in self.seen[1] if m["role"] == "tool")["content"]
        self.assertIn("22 grados en Puebla", result)
        self.assertIn("contenido_web", result)  # marcado como texto ajeno

    def test_project_server_does_not_start_without_approval(self):
        self.play([False])
        self.assertNotIn(TOOL, self.offered[0])
        self.assertFalse(self.started())
        self.play([])  # no insiste en cada tarea

    def test_listing_does_not_run_the_project_command(self):
        status = M.mcp_status(self.root)
        self.assertEqual((status[0]["running"], status[0]["trusted"]), (False, False))
        self.assertFalse(self.started())

    def test_approval_is_remembered_until_the_command_changes(self):
        M.trust(self.root, "clima", self.cfg)
        self.assertTrue(M.is_trusted(self.root, "clima", self.cfg))
        self.assertFalse(M.is_trusted(self.root, "clima", {**self.cfg, "args": ["otro.py"]}))
        self.assertFalse(M.is_trusted(self.root, "clima", {**self.cfg, "env": {"X": "1"}}))

    def test_rejected_call_is_not_executed(self):
        M.trust(self.root, "clima", self.cfg)
        events = self.play([False])
        self.assertIn("rechazó", next(e for e in events if e["type"] == "tool_result")["output"])

    def test_auto_mode_does_not_ask_per_call(self):
        M.trust(self.root, "clima", self.cfg)
        self.play([], approval="auto")
        self.assertIn("22 grados", self.seen[1][-1]["content"])

    def test_plan_and_readonly_do_not_get_them(self):
        M.trust(self.root, "clima", self.cfg)
        for kwargs in ({"plan": True}, {"approval": "readonly"}):
            self.play([], **kwargs)
            self.assertNotIn(TOOL, self.offered[0])

    def test_silent_and_failing_tools_return_an_error(self):
        M.trust(self.root, "clima", self.cfg)
        mgr = M.MCPManager.for_root(self.root)
        mgr.get_tool_specs()
        with self.assertRaisesRegex(M.MCPClientError, "sin saldo"):
            mgr.execute_tool("mcp__clima__roto", {})
        with mock.patch.object(M, "MCP_TIMEOUT", 0.3), self.assertRaisesRegex(M.MCPClientError, "no respondió"):
            mgr.execute_tool("mcp__clima__mudo", {})
        self.assertIn("Lima", mgr.execute_tool(TOOL, {"ciudad": "Lima"}))  # sigue sirviendo después

    def test_local_model_gets_only_the_relevant_ones(self):
        specs = [{"function": {"name": f"mcp__x__t{i}", "description": "otra cosa"}} for i in range(20)]
        specs.append({"function": {"name": "mcp__x__jira", "description": "busca incidencias"}})
        chosen = M.most_relevant(specs, "lista las incidencias abiertas")
        self.assertEqual(len(chosen), M.MCP_LOCAL_MAX)
        self.assertEqual(chosen[0]["function"]["name"], "mcp__x__jira")
