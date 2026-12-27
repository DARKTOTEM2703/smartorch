"""Ollama y servidor de mentira/verdad para las pruebas de flujo completo.

`FakeOllama` habla el mismo HTTP que Ollama y responde con un guion. `RealServer` arranca SmartOrch en un
proceso aparte, como lo haría el usuario, con carpeta personal y datos temporales.
"""
import json
import os
import shutil
import site
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
API_KEY = "clave-de-prueba"


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def say(text):
    return {"role": "assistant", "content": text}


class FakeOllama:
    """Responde el guion en orden. Las fases internas (TDD, revisión) reciben una respuesta neutra."""

    def __init__(self):
        self.replies: list[dict] = []
        self.received: list[dict] = []
        self.delay = 0.0
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _send(self, data: dict, status: int = 200):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/version":
                    return self._send({"version": "9.9.9"})
                if self.path == "/api/tags":
                    return self._send({"models": [{"name": "modelo-falso:7b"}]})
                self._send({"error": "no existe"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path != "/api/chat":
                    return self._send({"error": "no existe"}, 404)
                time.sleep(fake.delay)
                self._send({"message": fake.answer(body), "done": True, "prompt_eval_count": 10, "eval_count": 5})

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def answer(self, body: dict) -> dict:
        last = (body.get("messages") or [{}])[-1].get("content") or ""
        if body.get("format"):
            return say('{"complete": true}')
        if "FASE TDD" in last or not body.get("tools"):
            return say("")
        with self._lock:
            self.received.append(body)
            return self.replies.pop(0) if self.replies else say("fin")

    def script(self, *replies: dict) -> None:
        with self._lock:
            self.replies, self.received = list(replies), []
        self.delay = 0.0

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class RealServer:
    def __init__(self, ollama_url: str, **env):
        self.home = tempfile.mkdtemp(prefix="so-home-")
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log_path = Path(self.home, "server.log")
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("SMARTORCH_", "OLLAMA_", "MODEL_", "DEEPSEEK_", "OPENAI_", "OPENCODE_"))}
        # Con otra HOME, Python deja de ver lo instalado con `pip install --user`: se le indica dónde está.
        clean.setdefault("PYTHONUSERBASE", site.getuserbase())
        self.env = {**clean, "HOME": self.home, "USERPROFILE": self.home, "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONUTF8": "1", "SMARTORCH_DATA_DIR": str(Path(self.home, "data")),
                    "AGENT_WORK_DIR": str(Path(self.home, "sin-proyecto")), "CLOUD_PROVIDER": "ollama",
                    "SMARTORCH_PORT": str(self.port), "SMARTORCH_API_KEY": API_KEY, "OLLAMA_URL": ollama_url,
                    "OLLAMA_NUM_CTX": "8192", "MODEL_AGENT": "modelo-falso:7b", **env}
        with open(self.log_path, "w", encoding="utf-8") as log:
            self.proc = subprocess.Popen([sys.executable, str(SERVER_DIR / "run.py"), "--no-watch", "--no-rag"],
                                         cwd=self.home, env=self.env, stdout=log, stderr=subprocess.STDOUT)
        self._wait_ready()

    def _wait_ready(self, seconds: int = 120) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(self.url + "/health", timeout=2).close()
                return
            except OSError:
                time.sleep(0.2)
        log = self.log()
        self.close()
        raise RuntimeError(f"el servidor no arrancó:\n{log[-3000:]}")

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def open(self, method: str, path: str, body=None, key: str = API_KEY, timeout: float = 60):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=timeout)

    def request(self, method: str, path: str, body=None, key: str = API_KEY) -> tuple[int, dict]:
        try:
            with self.open(method, path, body, key) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def agent(self, text: str, workspace, on_event=None, **options) -> list[dict]:
        """Lanza una tarea y devuelve todos los eventos. `on_event(ev)` puede aprobar, responder o cancelar."""
        events = []
        body = {"messages": [{"role": "user", "content": text}], "workspace": str(workspace), **options}
        with self.open("POST", "/smartorch/agent/run", body) as resp:
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                events.append(json.loads(line[5:]))
                if on_event:
                    on_event(events[-1])
        return events

    def decide(self, approve: bool):
        def handler(ev):
            if ev["type"] == "approval_wait":
                self.request("POST", "/smartorch/agent/approve", {"call_id": ev["id"], "approve": approve})
        return handler

    def close(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        shutil.rmtree(self.home, ignore_errors=True)
