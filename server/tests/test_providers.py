import json

from smartorch.core import load_monitor, providers
from smartorch.rag import store


def _asst(*names):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": n, "arguments": {"path": n}}} for n in names]}


def test_tool_messages_get_matching_ids():
    out = providers._to_openai_messages([
        {"role": "user", "content": "hola"},
        _asst("read_file", "glob"),
        {"role": "tool", "content": "A", "tool_name": "read_file"},
        {"role": "tool", "content": "B", "tool_name": "glob"},
    ])
    calls = out[1]["tool_calls"]
    assert [t["function"]["name"] for t in calls] == ["read_file", "glob"]
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "read_file"}
    assert [m["tool_call_id"] for m in out[2:]] == [c["id"] for c in calls]


def test_unanswered_tool_calls_are_dropped():
    out = providers._to_openai_messages([_asst("read_file"), {"role": "user", "content": "sigue"}])
    assert out == [{"role": "user", "content": "sigue"}]


def test_orphan_tool_result_becomes_user_message():
    out = providers._to_openai_messages([{"role": "tool", "content": "salida", "tool_name": "run_tests"}])
    assert out[0]["role"] == "user" and "run_tests" in out[0]["content"] and "salida" in out[0]["content"]


def test_response_arguments_are_parsed():
    msg = providers._from_openai_message({"content": None, "tool_calls": [
        {"function": {"name": "a", "arguments": '{"x": 1}'}},
        {"function": {"name": "b", "arguments": "{roto"}},
    ]})
    assert msg["content"] == ""
    assert [c["function"]["arguments"] for c in msg["tool_calls"]] == [{"x": 1}, {}]


class _Col:
    def __init__(self, stored):
        self.stored = stored

    def get(self, ids, include):
        found = [i for i in ids if i in self.stored]
        return {"ids": found, "metadatas": [{"h": self.stored[i]} for i in found]}


def test_only_changed_chunks_are_re_embedded():
    chunks = [{"id": "same", "metadata": {"h": "1"}}, {"id": "edited", "metadata": {"h": "2"}},
              {"id": "new", "metadata": {"h": "3"}}, {"id": "legacy", "metadata": {}}]
    out = store._changed_only(_Col({"same": "1", "edited": "OLD"}), chunks)
    assert sorted(c["id"] for c in out) == ["edited", "legacy", "new"]


def test_opencode_session_normalization():
    assert providers._opencode_session("abc123") == "ses_abc123"
    assert providers._opencode_session("ses_ya") == "ses_ya"
    assert providers._opencode_session("espacios y/símbolos") == "ses_espaciosysmbolos"
    assert providers._opencode_session(None).startswith("ses_")
    assert providers._opencode_session("").startswith("ses_")


def test_opencode_headers_include_session(monkeypatch):
    captured = {}

    class _Resp:
        def read(self):
            return b'{"choices": [{"message": {"content": "ok"}}]}'
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        captured["headers"] = dict(req.headers)
        return _Resp()

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    providers._post_json("https://opencode.ai/inference/go/openai/v1", "oc_sk_test",
                         {"model": "glm-5.3-flash", "messages": []}, session_id="turno-42")
    h = {k.lower(): v for k, v in captured["headers"].items()}
    assert h["user-agent"].startswith("smartorch/")
    assert h["x-opencode-session"] == "ses_turno-42"


def test_non_opencode_urls_get_no_session_header(monkeypatch):
    captured = {}

    class _Resp:
        def read(self):
            return b'{"choices": [{"message": {"content": "ok"}}]}'
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        captured["headers"] = dict(req.headers)
        return _Resp()

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    providers._post_json("https://api.openai.com/v1", "sk-test",
                         {"model": "gpt-4o-mini", "messages": []}, session_id="turno-42")
    h = {k.lower(): v for k, v in captured["headers"].items()}
    assert h["user-agent"].startswith("smartorch/")
    assert "x-opencode-session" not in h


def test_cloud_config_prefers_forced_provider(monkeypatch):
    """cloud_mode = un id concreto ignora la carga y usa siempre ese proveedor."""
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "load", lambda: {
        "cloud_mode": "opencode-go",
        "active_provider": "groq",
        "providers": {
            "groq": {"label": "Groq", "api_key": "", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b"},
            "opencode-go": {"label": "OpenCode Go", "api_key": "oc_sk_test",
                           "base_url": "https://opencode.ai/inference/go/openai/v1", "model": "glm-5.3-flash"},
        },
    })
    cfg = providers._cloud_config()
    assert cfg == ("opencode-go", "https://opencode.ai/inference/go/openai/v1", "oc_sk_test", "glm-5.3-flash")
    assert providers.current_provider() == "opencode-go"


def test_cloud_config_auto_mode_uses_active_provider_only_when_configured(monkeypatch):
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "load", lambda: {
        "cloud_mode": "auto", "active_provider": "groq",
        "providers": {"groq": {"api_key": "gsk_test", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b"}},
    })
    cfg = providers._cloud_config()
    assert cfg == ("groq", "https://api.groq.com/openai/v1", "gsk_test", "openai/gpt-oss-120b")


def test_cloud_config_missing_provider_returns_none(monkeypatch):
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "load", lambda: {"cloud_mode": "auto", "active_provider": "nope", "providers": {}})
    assert providers._cloud_config() is None


def test_cloud_config_ollama_mode_ignores_configured_providers(monkeypatch):
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "load", lambda: {
        "cloud_mode": "ollama", "active_provider": "groq",
        "providers": {"groq": {"api_key": "gsk_test", "base_url": "https://api.groq.com/openai/v1", "model": "x"}},
    })
    assert providers._cloud_config() is None
    assert providers.current_provider() == "ollama"


def test_env_defaults_seed_opencode_go_from_env(monkeypatch):
    """Primera ejecución con CLOUD_PROVIDER=opencode + OPENCODE_GO_API_KEY: siembra opencode-go y lo activa."""
    import smartorch.config as cfg_mod
    monkeypatch.setattr(cfg_mod, "CLOUD_PROVIDER", "opencode")
    monkeypatch.setattr(cfg_mod, "DEEPSEEK_API_KEY", "")
    monkeypatch.setattr(cfg_mod, "OPENAI_API_KEY", "")
    monkeypatch.setattr(cfg_mod, "OPENCODE_GO_API_KEY", "oc_sk_test")
    from smartorch.core import cloud_settings
    out = cloud_settings._env_defaults()
    assert out["cloud_mode"] == "opencode-go"           # alias legacy normalizado
    assert out["providers"]["opencode-go"]["api_key"] == "oc_sk_test"
    assert out["providers"]["opencode-go"]["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert out["active_provider"] == "opencode-go"


def test_a_key_in_the_environment_does_not_send_code_to_the_cloud(monkeypatch, tmp_path):
    """Mucha gente ya tiene OPENAI_API_KEY por otras herramientas: hasta que elija un modo, todo es local."""
    import smartorch.config as cfg_mod
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "_path", lambda: tmp_path / "cloud_config.json")
    monkeypatch.setattr(cloud_settings, "_cache", None)
    monkeypatch.setattr(cfg_mod, "OPENAI_API_KEY", "sk-de-otra-herramienta")
    monkeypatch.setattr(load_monitor, "is_overloaded", lambda: True)
    assert "openai" in cloud_settings.load()["providers"]  # se ofrece, sin usarse
    assert providers.cloud_target() is None and providers.cloud_target(force=True) is None
    cloud_settings.save({"cloud_mode": "auto"})            # la persona elige Híbrido
    assert providers.cloud_target()[0] == "openai"


def test_removing_the_forced_provider_does_not_switch_to_another(monkeypatch, tmp_path):
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "_path", lambda: tmp_path / "cloud_config.json")
    entry = {"api_key": "k", "base_url": "https://ejemplo.test/v1", "model": "m"}
    cloud_settings.save({"cloud_mode": "a", "active_provider": "a", "providers": {"a": entry, "b": entry}})
    assert cloud_settings.save({"providers": {"a": None}})["cloud_mode"] == "ollama"


def test_env_defaults_opencode_without_key_stays_local(monkeypatch):
    import smartorch.config as cfg_mod
    monkeypatch.setattr(cfg_mod, "CLOUD_PROVIDER", "opencode")
    monkeypatch.setattr(cfg_mod, "DEEPSEEK_API_KEY", "")
    monkeypatch.setattr(cfg_mod, "OPENAI_API_KEY", "")
    monkeypatch.setattr(cfg_mod, "OPENCODE_GO_API_KEY", "")
    from smartorch.core import cloud_settings
    out = cloud_settings._env_defaults()
    assert out["cloud_mode"] == "ollama"
    assert out["providers"] == {}


def test_migrate_legacy_opencode_go():
    from smartorch.core import cloud_settings
    legacy = {"cloud_provider": "opencode", "opencode_go_api_key": "oc_sk_x",
              "opencode_go_base_url": "https://opencode.ai/inference/go/openai/v1",
              "opencode_go_model": "glm-5.3-flash"}
    out = cloud_settings._migrate_legacy(legacy)
    assert out["cloud_mode"] == "opencode-go"
    assert out["providers"]["opencode-go"]["api_key"] == "oc_sk_x"
    assert out["active_provider"] == "opencode-go"


def test_catalog_includes_opencode_go():
    from smartorch.core import cloud_settings
    entry = next(p for p in cloud_settings.PROVIDER_CATALOG if p["id"] == "opencode-go")
    assert entry["base_url"].startswith("https://opencode.ai/inference/go/")
    assert entry["docs"].startswith("https://opencode.ai/")


def test_overload_has_hysteresis(monkeypatch):
    monkeypatch.setattr(load_monitor, "_thresholds", lambda: (90.0, 90.0, 101.0))
    monkeypatch.setattr(load_monitor, "_overloaded", False)
    monkeypatch.setitem(load_monitor._stats, "ram_pct", 10.0)
    for cpu, expected in ((95, True), (85, True), (70, False)):
        load_monitor._cpu_win.clear()
        load_monitor._cpu_win.extend([cpu] * 6)
        assert load_monitor.is_overloaded() is expected


def test_legacy_flat_config_migrates_into_providers_dict():
    from smartorch.core import cloud_settings
    legacy = {
        "cloud_provider": "deepseek",
        "deepseek_api_key": "ds-key", "deepseek_base_url": "https://api.deepseek.com/v1", "deepseek_model": "deepseek-chat",
        "openai_api_key": "", "openai_base_url": "https://api.openai.com/v1", "openai_model": "gpt-4o-mini",
    }
    out = cloud_settings._migrate_legacy(legacy)
    assert out["cloud_mode"] == "deepseek"
    assert out["active_provider"] == "deepseek"
    assert out["providers"]["deepseek"]["api_key"] == "ds-key"
    assert "openai" not in out["providers"]  # sin key: no se migra un proveedor vacío


def test_save_merges_without_wiping_other_providers(tmp_path, monkeypatch):
    from smartorch.core import cloud_settings
    monkeypatch.setattr(cloud_settings, "_path", lambda: tmp_path / "cloud_config.json")
    cloud_settings.save({"providers": {"groq": {"api_key": "gsk_1", "base_url": "https://api.groq.com/openai/v1", "model": "m1"}}})
    cloud_settings.save({"providers": {"deepseek": {"api_key": "ds_1", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"}}})
    cfg = cloud_settings.load()
    assert set(cfg["providers"]) == {"groq", "deepseek"}
    cloud_settings.save({"providers": {"groq": None}})
    assert set(cloud_settings.load()["providers"]) == {"deepseek"}


def test_agent_turn_through_a_cloud_api(monkeypatch):
    import http.server
    import threading

    from smartorch.agent import chat as agent_chat
    from smartorch.core import effort

    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["auth"] = self.headers["Authorization"]
            reply = {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "x", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "app.py"}'}}]}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
            raw = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(providers, "cloud_target",
                            lambda effort=None, **_: ("deepseek", f"http://127.0.0.1:{server.server_port}", "k-123", "deepseek-chat"))
        monkeypatch.setattr(providers, "record_call", lambda *a, **k: None)
        specs = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
        msg = agent_chat._chat("qwen2.5-coder:14b", [{"role": "user", "content": "lee app.py"}], specs, effort.get("normal"))
    finally:
        server.shutdown()

    assert msg["_provider"] == "deepseek" and msg["_model"] == "deepseek-chat"
    assert msg["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "app.py"}}}]
    assert seen["auth"] == "Bearer k-123"
    assert seen["body"]["model"] == "deepseek-chat" and seen["body"]["tools"] == specs
