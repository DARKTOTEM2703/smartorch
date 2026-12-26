"""El servidor no se expone en red con la clave pública."""
import unittest
from unittest import mock

from smartorch import config
from smartorch.api import server


class ExposureTests(unittest.TestCase):
    def test_local_hosts_accept_the_default_key(self):
        for host in ("127.0.0.1", "127.0.1.1", "localhost", "LOCALHOST", "::1", "[::1]"):
            self.assertEqual(config.exposure_error(host, config.DEFAULT_API_KEY), "", host)

    def test_exposed_hosts_reject_default_and_empty_keys(self):
        for host in ("0.0.0.0", "", "::", "192.168.1.14", "100.64.0.1", "mi-pc"):
            for key in (config.DEFAULT_API_KEY, "", "  "):
                self.assertIn("No arranco", config.exposure_error(host, key), (host, key))

    def test_exposed_host_with_own_key(self):
        self.assertEqual(config.exposure_error("0.0.0.0", "una-clave-propia"), "")

    def test_start_refuses_before_listening(self):
        import uvicorn
        with mock.patch.object(config, "PUBLISHED_HOST", "0.0.0.0"), \
             mock.patch.object(config, "API_KEY", config.DEFAULT_API_KEY), mock.patch.object(uvicorn, "run") as run:
            with self.assertRaises(SystemExit):
                server.start()
        run.assert_not_called()
