"""El instalador es lo primero que ve un usuario nuevo."""
import contextlib
import importlib.util
import io
import subprocess
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

from fastapi.testclient import TestClient

from smartorch.api import server

_spec = importlib.util.spec_from_file_location("so_install_wizard", Path(__file__).resolve().parents[2] / "install.py")
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)


def quiet(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args)
    return result, out.getvalue()


class InstallTests(unittest.TestCase):
    def test_server_check_does_not_need_the_key(self):
        """Miraba una ruta con clave: recibía 401 y decía que el servidor no respondió."""
        self.assertEqual(TestClient(server.app).get(urlparse(install.SERVER_URL).path).status_code, 200)

    def test_without_ollama_it_goes_on_and_says_what_is_missing(self):
        with mock.patch.object(install.shutil, "which", return_value=None), \
                mock.patch.object(install, "_run", side_effect=FileNotFoundError("ollama")):
            ready, _ = quiet(install.step_ollama, True)
            model, out = quiet(install.step_model, "qwen2.5-coder:7b", True, ready)
        self.assertIs(ready, False)
        self.assertEqual(model, "qwen2.5-coder:7b")
        self.assertIn("ollama pull qwen2.5-coder:7b", out)

    def test_pip_failure_shows_the_reason(self):
        failed = subprocess.CompletedProcess([], 1, "", "ERROR: No matching distribution found for chromadb")
        out = io.StringIO()
        with mock.patch.object(install, "_run", return_value=failed), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit):
            install._pip("install", "x")
        self.assertIn("No matching distribution", out.getvalue())


if __name__ == "__main__":
    unittest.main()
