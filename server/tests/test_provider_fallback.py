import unittest
from unittest import mock

from smartorch.core import providers


CFG = {
    "cloud_mode": "auto",
    "active_provider": "deepseek",
    "providers": {
        "deepseek": {"base_url": "https://api.deepseek.com/v1", "api_key": "k1", "model": "deepseek-chat"},
        "openrouter": {"base_url": "https://openrouter.ai/api/v1", "api_key": "k2", "model": "vendor/model"},
        # incompleto: sin key, no debe intentarse
        "sin-key": {"base_url": "https://example.com/v1", "api_key": "", "model": "m"},
    },
}


class ProviderFallbackTests(unittest.TestCase):
    def test_configured_targets_orden_y_filtrado(self):
        ids = [t[0] for t in providers._configured_targets(CFG)]
        self.assertEqual(ids, ["deepseek", "openrouter"])

    def test_ollama_no_devuelve_proveedores(self):
        cfg = {**CFG, "cloud_mode": "ollama"}
        self.assertEqual(providers._configured_targets(cfg), [])

    def test_agent_cae_al_siguiente_proveedor(self):
        usadas = []

        def fake_post(base_url, api_key, body, timeout=120, session_id=None):
            usadas.append(api_key)
            if api_key == "k1":
                raise ConnectionError("401 invalid key")
            return {
                "choices": [{"message": {"content": "ok", "tool_calls": []}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }

        target = ("deepseek", "https://api.deepseek.com/v1", "k1", "deepseek-chat")
        with mock.patch.object(providers, "_configured_targets", return_value=providers._configured_targets(CFG)), \
             mock.patch.object(providers, "_post_json", side_effect=fake_post):
            msg = providers.cloud_agent_chat(target, [{"role": "user", "content": "hola"}], [], 100)

        self.assertEqual(usadas, ["k1", "k2"])
        self.assertEqual(msg["_provider"], "openrouter")
        self.assertEqual(msg["_model"], "vendor/model")


if __name__ == "__main__":
    unittest.main()
