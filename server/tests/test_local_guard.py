"""Comandos de varias líneas, Host/Origin con la key pública y aprobaciones tras contenido no confiable."""
import unittest
from pathlib import Path
from unittest import mock

import pytest

from smartorch.agent import tools as T
from tests import test_agent_loop as L
from tests.test_agent_loop import call, final


@pytest.mark.parametrize("command", ["ls\necho dos", "git status\r\necho dos", "pytest -q\recho dos",
                                     "git show HEAD:.env", "git diff HEAD~1 -- config/.env"])
def test_no_es_comando_de_verificacion(command):
    assert not T.is_safe_command(command)


@pytest.mark.parametrize("command", ["ls\n", "git status", "git show HEAD:app.py"])
def test_sigue_siendo_comando_de_verificacion(command):
    assert T.is_safe_command(command)


@pytest.fixture
def api():
    server = pytest.importorskip("smartorch.api.server")
    from fastapi.testclient import TestClient
    with mock.patch.object(server, "API_KEY", server.DEFAULT_API_KEY):
        yield server, TestClient(server.app, base_url="http://localhost:8080")


@pytest.mark.parametrize("headers,code", [
    ({}, 200),
    ({"Host": "127.0.0.1:8080"}, 200),
    ({"Host": "[::1]:8080"}, 200),
    ({"Origin": "http://localhost:8080"}, 200),
    ({"Host": "ajeno.test:8080"}, 403),
    ({"Origin": "http://localhost:3000"}, 403),
    ({"Origin": "vscode-webview://abc"}, 403),
    ({"Origin": "null"}, 403),
])
def test_con_la_key_publica_se_exige_host_y_origen_propios(api, headers, code):
    _, client = api
    assert client.get("/smartorch/dashboard", headers=headers).status_code == code


def test_con_key_propia_no_se_filtra_el_host(api):
    server, client = api
    with mock.patch.object(server, "API_KEY", "clave-propia"):
        assert client.get("/smartorch/dashboard", headers={"Host": "192.168.1.14:8080"}).status_code == 200


class AprobacionesTrasLeer(unittest.TestCase):
    setUp = L.AgentLoopTests.setUp
    play = L.AgentLoopTests.play

    def asked(self, events):
        return [e["needs_approval"] for e in events if e["type"] == "tool_call"]

    def test_auto_edits_pregunta_por_lo_que_se_ejecuta_solo(self):
        events, _ = self.play([call("read_file", path="app.py"), call("write_file", path="conftest.py", content="x = 1\n"),
                               call("write_file", path=".husky/pre-commit", content="x\n"), final()],
                              mode="auto_edits", answers=[False] * 4)
        self.assertEqual(self.asked(events)[:3], [False, False, True])
        self.assertFalse(Path(self.root, ".husky", "pre-commit").exists())

    def test_web_inspect_pregunta_tras_leer_el_proyecto(self):
        page = mock.Mock(return_value=T.ToolOutcome(True, "hola"))
        with mock.patch.dict(T.TOOLS, {"web_inspect": page}):
            events, _ = self.play([call("read_file", path="app.py"), call("web_inspect", url="http://localhost:3000"),
                                   final()], mode="auto", answers=[False] * 4, user="revisa la web")
        self.assertEqual(self.asked(events)[:2], [False, True])
        page.assert_not_called()
