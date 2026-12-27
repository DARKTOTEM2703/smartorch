"""`smartorch serve` y `smartorch status` funcionan sin los archivos sueltos del repo."""
import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

from fastapi.testclient import TestClient

from smartorch import cli, config, serve, singleton
from smartorch.api import server
from smartorch.core import indexer


class ServeTests(unittest.TestCase):
    def test_serve_launches_a_module_of_the_package(self):
        with mock.patch.object(cli, "_server_alive", return_value=False), mock.patch.object(os, "chdir") as cd, \
                mock.patch.object(os, "execv") as execv, redirect_stdout(io.StringIO()):
            cli._cmd_serve(skip_prompt=True)
        cd.assert_called_once_with(cli.SERVER_DIR)
        execv.assert_called_once_with(sys.executable, [sys.executable, "-m", "smartorch.serve"])

    def test_auto_start_launches_the_same_module(self):
        with mock.patch.object(cli, "_server_alive", side_effect=[False, True]), \
                mock.patch("builtins.input", return_value="s"), mock.patch.object(cli.time, "sleep"), \
                mock.patch.object(subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            self.assertTrue(cli._auto_start_server())
        self.assertEqual(popen.call_args.args[0], [sys.executable, "-m", "smartorch.serve"])

    def test_the_module_can_be_imported(self):
        code = "import smartorch.serve as s; assert callable(s.main)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=cli.SERVER_DIR).returncode, 0)

    def test_refuses_an_exposed_host_with_the_default_key_before_indexing(self):
        with mock.patch.object(singleton, "running_server", return_value=None), \
                mock.patch.object(config, "PUBLISHED_HOST", "0.0.0.0"), \
                mock.patch.object(config, "API_KEY", config.DEFAULT_API_KEY), \
                mock.patch.object(sys, "argv", ["serve"]), mock.patch.object(indexer, "get_index") as index, \
                mock.patch.object(server, "start") as start:
            with self.assertRaises(SystemExit) as stop:
                serve.main()
        self.assertIn("No arranco", str(stop.exception))
        index.assert_not_called()
        start.assert_not_called()


class StatusTests(unittest.TestCase):
    def test_requests_carry_the_configured_key(self):
        reply = mock.MagicMock()
        reply.__enter__.return_value.read.return_value = b"{}"
        with mock.patch.object(cli, "API_KEY", "otra-clave"), \
                mock.patch("urllib.request.urlopen", return_value=reply) as urlopen:
            cli._request("GET", "/smartorch/metrics")
        self.assertEqual(urlopen.call_args.args[0].get_header("Authorization"), "Bearer otra-clave")

    def test_status_with_the_server_down_explains_it(self):
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", side_effect=OSError("Connection refused")), redirect_stdout(out):
            self.assertFalse(cli._cmd_status())
        self.assertIn("Error conectando", out.getvalue())

    def test_the_command_exits_with_an_error_only_when_the_server_is_down(self):
        with mock.patch.object(sys, "argv", ["smartorch", "status"]):
            with mock.patch.object(cli, "_cmd_status", return_value=False), self.assertRaises(SystemExit) as stop:
                cli.main()
            self.assertEqual(stop.exception.code, 1)
            with mock.patch.object(cli, "_cmd_status", return_value=True):
                cli.main()

    def test_usage_data_needs_the_key(self):
        client = TestClient(server.app)
        with mock.patch.object(server, "API_KEY", "clave-propia"):
            for method, path in (("GET", "/smartorch/metrics"), ("GET", "/smartorch/usage"),
                                 ("GET", "/smartorch/cache"), ("DELETE", "/smartorch/cache")):
                for headers, code in (({}, 401), ({"Authorization": f"Bearer {config.DEFAULT_API_KEY}"}, 401),
                                      ({"Authorization": "Bearer clave-propia"}, 200)):
                    self.assertEqual(client.request(method, path, headers=headers).status_code, code, (method, path))

    def test_only_public_routes_skip_the_key(self):
        def protected(route):
            return any(d.call is server.verify_key for d in route.dependant.dependencies)
        open_routes = {r.path for r in server.app.routes if hasattr(r, "dependant") and not protected(r)}
        self.assertEqual(open_routes, {"/", "/health", "/smartorch/ui-config", "/smartorch/dashboard"})

    def test_status_shows_what_the_real_endpoints_return(self):
        client = TestClient(server.app)
        auth = {"Authorization": f"Bearer {server.API_KEY}"}
        usage = {"total_requests": 2, "total_prompt_tokens": 300, "total_completion_tokens": 50,
                 "session_start": server.time.time() - 3725}
        out = io.StringIO()
        with mock.patch.dict(server._usage, usage), mock.patch.dict(server.MODELS, {"main": "modelo-x"}), \
                mock.patch.object(cli, "_request", side_effect=lambda m, path, **k: client.request(m, path, headers=auth).json()), \
                redirect_stdout(out):
            cli._cmd_status()
        text = out.getvalue()
        for expected in ("1h 2m", "modelo-x", "300", "50", "150↑ / 25↓"):
            self.assertIn(expected, text)
