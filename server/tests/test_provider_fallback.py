import unittest
from unittest import mock

from smartorch.core import providers


CFG = {
    "cloud_mode": "auto",
    "active_provider": "deepseek",
    "providers": {
        "deepseek": {"base_url": "https://api.deepseek.com/v1", "api_key": "k1", "model": "deepseek-flash"},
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

        target = ("deepseek", "https://api.deepseek.com/v1", "k1", "deepseek-flash")
        with mock.patch.object(providers, "_configured_targets", return_value=providers._configured_targets(CFG)), \
             mock.patch.object(providers, "_post_json", side_effect=fake_post):
            msg = providers.cloud_agent_chat(target, [{"role": "user", "content": "hola"}], [], 100)

        self.assertEqual(usadas, ["k1", "k2"])
        self.assertEqual(msg["_provider"], "openrouter")
        self.assertEqual(msg["_model"], "vendor/model")


class LegacyModelMigrationTests(unittest.TestCase):
    def test_deepseek_chat_migrates_to_flash(self):
        from smartorch.core import cloud_settings
        cfg = {"providers": {"deepseek": {"model": "deepseek-chat"}}}
        out = cloud_settings._normalize_models(cfg)
        entry = out["providers"]["deepseek"]
        self.assertEqual(entry["model"], "deepseek-flash")
        self.assertEqual(entry["model_roles"], {"fast": "deepseek-flash", "deep": "deepseek-v4-pro"})


class ReasoningRoundTripTests(unittest.TestCase):
    def test_reasoning_survives_the_tool_turn(self):
        msg = {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}],
            "reasoning_content": "primero leo el archivo",
        }
        internal = providers._from_openai_message(msg)
        self.assertEqual(internal["reasoning_content"], "primero leo el archivo")
        convo = [
            {"role": "user", "content": "mira a.py"},
            internal,
            {"role": "tool", "content": "print(1)", "tool_name": "read_file"},
        ]
        out = providers._to_openai_messages(convo)
        assistant = next(m for m in out if m["role"] == "assistant")
        self.assertEqual(assistant["reasoning_content"], "primero leo el archivo")
        self.assertEqual(assistant["tool_calls"][0]["function"]["name"], "read_file")

    def test_messages_without_reasoning_are_unchanged(self):
        internal = providers._from_openai_message({"role": "assistant", "content": "hola"})
        self.assertNotIn("reasoning_content", internal)
        out = providers._to_openai_messages([internal])
        self.assertNotIn("reasoning_content", out[0])


class ModelRoutingTests(unittest.TestCase):
    def setUp(self):
        from smartorch.core import effort as effort_mod
        effort_mod.use("normal")

    def tearDown(self):
        from smartorch.core import effort as effort_mod
        effort_mod.use("normal")

    def test_normal_effort_uses_flash(self):
        targets = providers._configured_targets(CFG)
        self.assertEqual(targets[0][0], "deepseek")
        self.assertEqual(targets[0][3], "deepseek-flash")

    def test_max_effort_uses_pro(self):
        from smartorch.core import effort as effort_mod
        effort_mod.use("maximo")
        targets = providers._configured_targets(CFG)
        self.assertEqual(targets[0][0], "deepseek")
        self.assertEqual(targets[0][3], "deepseek-v4-pro")

    def test_other_providers_keep_their_model(self):
        from smartorch.core import effort as effort_mod
        effort_mod.use("maximo")
        targets = providers._configured_targets(CFG)
        self.assertEqual(targets[1][0], "openrouter")
        self.assertEqual(targets[1][3], "vendor/model")


if __name__ == "__main__":
    unittest.main()
