"""
SmartOrch CLI — usa el poder de SmartOrch desde cualquier terminal.

Uso:
  smartorch                         # REPL interactivo
  smartorch "pregunta"              # Pregunta rápida
  smartorch chat "pregunta"         # Chat mode explícito
  smartorch refactor archivo.py     # Refactorizar archivo
  smartorch review archivo.py       # Code review
  smartorch test archivo.py         # Generar tests
  smartorch solid archivo.py        # Aplicar SOLID/DRY
  smartorch yara archivo.py         # Generar regla YARA
  smartorch sigma "descripción"     # Generar regla Sigma
  smartorch c2 archivo.py           # Análisis C2/malware
  smartorch pentest "objetivo"      # Guía de pentest
  smartorch web "descripción"       # Desarrollar feature web
  smartorch mobile "descripción"    # Desarrollar feature mobile
  smartorch explain archivo.py      # Explicar código
  smartorch doc archivo.py          # Generar documentación
  smartorch provider                 # Proveedor activo + modo actual y estado del sistema
  smartorch provider list            # Proveedores configurados (keys enmascaradas) y modo
  smartorch modo                     # Ver el modo (local | hibrido | proveedor)
  smartorch modo local               # Solo Ollama — nada sale de tu máquina
  smartorch modo hibrido             # Local; cloud solo si la máquina se satura
  smartorch modo proveedor           # Siempre usa el proveedor marcado como activo
  smartorch modelo                   # Ver el modelo del proveedor activo
  smartorch modelo list              # Ver modelos disponibles (p. ej. v4-pro / v4-flash)
  smartorch modelo deepseek-v4-flash # Cambiar de modelo
  smartorch status                  # Estado del servidor + métricas
  smartorch serve                   # Iniciar el servidor SmartOrch
  smartorch agent "tarea"           # Agente con herramientas (--plan, --effort, --max-steps, --web, --pentest, -y)
  smartorch data [carpeta]          # Ver o cambiar dónde se guardan historial, índice y RAG
  smartorch history                 # Conversaciones guardadas (web · CLI · editor)
  smartorch resume [id]             # Retomar una conversación (la última por defecto)
"""
import sys
import os
import json
import time
import argparse
import subprocess
import threading

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # salida redirigida a algo que no es una terminal: se queda como está
        pass

# ── Constantes ───────────────────────────────────────────────────────────────

SERVER_URL   = os.environ.get("SMARTORCH_URL") or f"http://localhost:{os.environ.get('SMARTORCH_PORT') or 8080}"
API_KEY      = os.environ.get("SMARTORCH_API_KEY", "smartorch-local-key")
SERVER_DIR   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVE_CMD    = [sys.executable, "-m", "smartorch.serve"]  # se lanza desde SERVER_DIR
HISTORY_FILE = os.path.join(os.path.expanduser("~"), ".smartorch_history")

# Conversacion activa en el historial compartido (web · CLI · editor)
_conv_id: str | None = None

# Nivel de esfuerzo de la sesion (rapido | normal | maximo)
_effort: list[str] = ["normal"]


def _new_conversation() -> str:
    global _conv_id  # noqa: PLW0603
    import uuid
    _conv_id = uuid.uuid4().hex[:12]
    return _conv_id

# ── Colores ANSI (sin dependencias externas) ──────────────────────────────────

class C:
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    CYAN    = "\033[36m"
    GREEN   = "\033[32m"
    YELLOW  = "\033[33m"
    RED     = "\033[31m"
    BLUE    = "\033[34m"
    MAGENTA = "\033[35m"
    WHITE   = "\033[37m"
    GRAY    = "\033[90m"

    @staticmethod
    def enabled() -> bool:
        return sys.stdout.isatty() and os.name != 'nt' or _win_ansi_enabled()


def _win_ansi_enabled() -> bool:
    if os.name != 'nt':
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
        return True
    except Exception:  # consola sin colores
        return False


_USE_COLOR = _win_ansi_enabled()


def _c(code: str, text: str) -> str:
    return f"{code}{text}{C.RESET}" if _USE_COLOR else text


def _print_banner():
    print(_c(C.CYAN + C.BOLD, """
  ███████╗███╗   ███╗ █████╗ ██████╗ ████████╗ ██████╗ ██████╗  ██████╗██╗  ██╗
  ██╔════╝████╗ ████║██╔══██╗██╔══██╗╚══██╔══╝██╔═══██╗██╔══██╗██╔════╝██║  ██║
  ███████╗██╔████╔██║███████║██████╔╝   ██║   ██║   ██║██████╔╝██║     ███████║
  ╚════██║██║╚██╔╝██║██╔══██║██╔══██╗   ██║   ██║   ██║██╔══██╗██║     ██╔══██║
  ███████║██║ ╚═╝ ██║██║  ██║██║  ██║   ██║   ╚██████╔╝██║  ██║╚██████╗██║  ██║
  ╚══════╝╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═╝   ╚═╝    ╚═════╝ ╚═╝  ╚═╝ ╚═════╝╚═╝  ╚═╝
"""))
    print(_c(C.GRAY, "  AI local con Ollama · SOLID/DRY · YARA/Sigma · Anti-alucinaciones"))
    print(_c(C.GRAY, f"  Servidor: {SERVER_URL}"))
    print()


# ── HTTP helpers (sin dependencias) ──────────────────────────────────────────

def _request(method: str, path: str, body: dict | None = None, timeout: int = 120) -> dict:
    """HTTP sin requests/httpx — solo stdlib."""
    import urllib.request
    import urllib.error

    url  = SERVER_URL.rstrip("/") + path
    data = json.dumps(body).encode() if body else None
    req  = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            body_txt = e.read().decode()
        except Exception:  # el código HTTP basta para el mensaje
            body_txt = ""
        raise RuntimeError(f"HTTP {e.code}: {body_txt[:300]}")


def _stream_request(path: str, body: dict, on_token, on_done, on_status=None, timeout: int = 300):
    """
    SSE streaming — llama on_token(text) por cada fragmento,
    on_status(step) para eventos de pipeline,
    on_done(stats_dict) al terminar.
    """
    import urllib.request
    import urllib.error

    url  = SERVER_URL.rstrip("/") + path
    data = json.dumps(body).encode()
    req  = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {API_KEY}",
            "Accept":        "text/event-stream",
        },
        method="POST",
    )

    stats = {}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            buffer = b""
            while True:
                chunk = resp.read(1)
                if not chunk:
                    break
                buffer += chunk
                if b"\n" in buffer:
                    lines = buffer.split(b"\n")
                    buffer = lines[-1]
                    for line in lines[:-1]:
                        line = line.decode("utf-8", errors="replace").rstrip("\r")
                        if line.startswith("data: "):
                            payload = line[6:]
                            if payload == "[DONE]":
                                break
                            try:
                                obj = json.loads(payload)
                                # OpenAI streaming chunk
                                if "choices" in obj:
                                    delta = obj["choices"][0].get("delta", {})
                                    text  = delta.get("content", "")
                                    if text:
                                        on_token(text)
                                # Pipeline status event
                                elif obj.get("type") == "status" and on_status:
                                    on_status(obj.get("step", ""))
                                    if obj.get("remote"):
                                        print(_c(C.YELLOW + C.BOLD, f"\n  ☁ Respondiendo {obj.get('provider')} (API remota): tu mensaje sale de tu máquina."))
                                # Step event (with context usage)
                                elif obj.get("type") == "step" and on_status:
                                    on_status("step", obj.get("context_chars", 0), obj.get("context_budget", 0))
                                # Token stats event
                                elif obj.get("type") == "token_stats":
                                    stats = obj
                            except json.JSONDecodeError:
                                pass
    except urllib.error.URLError as e:
        raise RuntimeError(f"No se puede conectar a SmartOrch en {SERVER_URL}: {e.reason}")
    on_done(stats)


def _server_alive() -> bool:
    try:
        _request("GET", "/health", timeout=3)
        return True
    except Exception:  # nada escucha: es justo lo que se pregunta
        return False


def _ollama_up() -> bool:
    """¿Responde Ollama? Si no podemos ni preguntar, no molestamos al usuario."""
    try:
        return bool(_request("GET", "/smartorch/ollama", timeout=8).get("running"))
    except Exception:  # noqa: BLE001
        return True


def _find_ollama() -> "str | None":
    import shutil
    from smartorch.config import OLLAMA_EXE
    return shutil.which("ollama") or (OLLAMA_EXE if OLLAMA_EXE and os.path.isfile(OLLAMA_EXE) else None)


def _ensure_ollama(ask: bool = True) -> bool:
    """Si Ollama esta apagado ofrece iniciarlo (igual que el boton de VS Code) y espera a que responda."""
    if _ollama_up():
        return True
    print(_c(C.YELLOW, "  Ollama no está corriendo."))
    exe = _find_ollama()
    if not exe:
        print(_c(C.GRAY, "  No encontré ollama.exe. Instálalo desde https://ollama.com/download y vuelve a intentarlo."))
        return False
    if ask:
        try:
            if input(_c(C.YELLOW, "  ¿Iniciarlo ahora? [S/n] ")).strip().lower() in ("n", "no"):
                return False
        except (EOFError, KeyboardInterrupt):
            return False
    try:
        subprocess.Popen([exe, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0,
                         start_new_session=(os.name != "nt"))
    except OSError as e:
        print(_c(C.RED, f"  No pude iniciar Ollama: {e}"))
        return False
    print(_c(C.GRAY, "  Iniciando Ollama"), end="", flush=True)
    for _ in range(40):
        time.sleep(1)
        print(".", end="", flush=True)
        if _ollama_up():
            print(_c(C.GREEN, " listo!"))
            return True
    print(_c(C.RED, "\n  Ollama no respondió a tiempo."))
    return False


def _auto_start_server() -> bool:
    """Pregunta si iniciar el servidor y lo arranca si el usuario acepta."""
    if _server_alive():
        return True

    try:
        resp = input(_c(C.YELLOW, "  El servidor SmartOrch no está corriendo. ¿Iniciarlo ahora? [S/n] ")).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    if resp in ("n", "no"):
        return False

    print(_c(C.GRAY, "  Iniciando SmartOrch..."))
    try:
        proc = subprocess.Popen(
            SERVE_CMD,
            cwd=SERVER_DIR,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0,
        )
        print(_c(C.GRAY, f"  PID {proc.pid} — esperando arranque..."), end="", flush=True)
        for _ in range(120):  # el primer arranque carga librerías pesadas y puede pasar de 10 s
            time.sleep(0.5)
            print(".", end="", flush=True)
            if _server_alive():
                print(_c(C.GREEN, " listo!"))
                return True
            if proc.poll() is not None:
                break
        print(_c(C.RED, "\n  El servidor no arrancó. Ejecuta 'smartorch serve' para ver el error."))
        return False
    except Exception as e:
        print(_c(C.RED, f"  Error al iniciar servidor: {e}"))
        return False


# ── Chat / send message ───────────────────────────────────────────────────────

def _send_chat(
    messages: list[dict],
    stream: bool = True,
    task_hint: str | None = None,
) -> str:
    """
    Envía mensajes al endpoint /v1/chat/completions.
    Con stream=True muestra tokens en tiempo real y devuelve el texto completo.
    """
    model = "hermes3:8b"
    if task_hint in ("code", "refactor", "test", "solid", "web", "mobile", "explain", "doc", "optimize"):
        model = "qwen2.5-coder:7b"
    elif task_hint in ("yara", "sigma", "c2", "pentest", "security-review"):
        model = "hermes3:8b"

    body = {
        "model":     model,
        "messages":  messages,
        "stream":    stream,
        "max_tokens": 2048,
        "effort":    _effort[0],
    }
    if _conv_id:
        body.update({"conversation_id": _conv_id, "source": "cli", "workspace": os.getcwd()})

    if not stream:
        result = _request("POST", "/v1/chat/completions", body, timeout=120)
        return result["choices"][0]["message"]["content"]

    # Streaming
    full_text  = []
    start      = time.time()
    _pipeline_step = [None]

    _STEP_LABELS = {
        "cache":     _c(C.BLUE,    "[cache]"),
        "route":     _c(C.GRAY,    "[router]"),
        "router":    _c(C.GRAY,    "[router]"),
        "rag":       _c(C.MAGENTA, "[RAG]"),
        "cot":       _c(C.CYAN,    "[CoT]"),
        "thinking":  _c(C.YELLOW,  "[💭 pensando]"),
        "llm":       _c(C.GREEN,   "[generando]"),
        "llm_start": _c(C.GREEN,   "[generando]"),
        "llm_end":   _c(C.GREEN,   "[generando]"),
        "verify":    _c(C.YELLOW,  "[verificando]"),
    }

    def _ctx_bar(used: int, budget: int) -> str:
        if not budget:
            return ""
        pct = min(used / budget, 1.0)
        filled = int(pct * 20)
        bar = "█" * filled + "░" * (20 - filled)
        color = C.RED if pct > 0.85 else (C.YELLOW if pct > 0.6 else C.GREEN)
        return _c(color, f" [{bar}] {int(pct*100)}%")

    def on_status(step: str, ctx_used: int = 0, ctx_budget: int = 0):
        if step == "step":
            bar = _ctx_bar(ctx_used, ctx_budget)
            if bar:
                print(f"\r  ctx{bar}          ", end="", flush=True)
            return
        label = _STEP_LABELS.get(step, f"[{step}]")
        print(f"\r  {label}          ", end="", flush=True)
        _pipeline_step[0] = step

    def on_token(text: str):
        if _pipeline_step[0]:
            print(f"\r{' ' * 30}\r", end="", flush=True)
            _pipeline_step[0] = None
        print(text, end="", flush=True)
        full_text.append(text)

    def on_done(stats: dict):
        elapsed = time.time() - start
        ptok = stats.get("prompt_tokens", 0)
        ctok = stats.get("completion_tokens", 0)
        tps  = stats.get("tokens_per_sec", 0)
        print()
        meta_parts = []
        if ptok:
            meta_parts.append(_c(C.GRAY, f"{ptok}↑"))
        if ctok:
            meta_parts.append(_c(C.GRAY, f"{ctok}↓"))
        if tps:
            meta_parts.append(_c(C.GRAY, f"{tps:.1f} tok/s"))
        meta_parts.append(_c(C.GRAY, f"{elapsed:.1f}s"))
        if meta_parts:
            print(_c(C.DIM, "  " + " · ".join(meta_parts)))

    try:
        _stream_request("/v1/chat/completions", body, on_token, on_done, on_status)
    except RuntimeError as e:
        print(_c(C.RED, f"\n  Error: {e}"))
        return ""

    return "".join(full_text)


# ── Lectura de archivos ───────────────────────────────────────────────────────

def _read_input(args_input: str | None, file_path: str | None) -> str:
    """Lee texto desde argumento o archivo."""
    if file_path:
        if not os.path.isfile(file_path):
            print(_c(C.RED, f"  Archivo no encontrado: {file_path}"))
            sys.exit(1)
        with open(file_path, encoding="utf-8", errors="replace") as f:
            content = f.read()
        return content
    return args_input or ""


# ── Comandos slash ────────────────────────────────────────────────────────────

# Tabla: comando → (template_text, task_hint)
_COMMANDS: dict[str, tuple[str, str]] = {
    "explain": (
        "Explica el siguiente código de forma detallada y clara:\n\n{code}",
        "explain",
    ),
    "refactor": (
        "Refactoriza el siguiente código aplicando SOLID, DRY, nombres descriptivos "
        "y clean architecture. Muestra el código refactorizado completo:\n\n{code}",
        "refactor",
    ),
    "solid": (
        "Aplica los principios SOLID y DRY al siguiente código. "
        "Para cada principio violado, muestra qué cambias y por qué:\n\n{code}",
        "refactor",
    ),
    "test": (
        "Escribe tests unitarios completos para el siguiente código. "
        "Cubre happy path, casos borde y casos de error:\n\n{code}",
        "test",
    ),
    "review": (
        "Haz un code review exhaustivo. Identifica bugs, problemas de SOLID/DRY, "
        "seguridad y rendimiento. Usa número de línea cuando sea posible:\n\n{code}",
        "refactor",
    ),
    "doc": (
        "Genera documentación profesional (docstrings/JSDoc/javadoc) para:\n\n{code}",
        "doc",
    ),
    "optimize": (
        "Analiza la complejidad actual O(?) y optimiza el siguiente código. "
        "Indica la mejora de complejidad conseguida:\n\n{code}",
        "refactor",
    ),
    "yara": (
        "Analiza el siguiente código/muestra y genera una regla YARA precisa "
        "(strings únicos, condición robusta, metadata completa con MITRE ATT&CK):\n\n{code}",
        "yara",
    ),
    "sigma": (
        "Genera una regla Sigma para detectar el siguiente comportamiento/IOC. "
        "Incluye logsource correcto, detection precisa y nivel justificado:\n\n{code}",
        "sigma",
    ),
    "c2": (
        "Analiza el siguiente código/tráfico C2 (contexto educativo/defensivo). "
        "Mapea a MITRE ATT&CK, extrae IoCs, documenta persistencia y evasión:\n\n{code}",
        "c2",
    ),
    "pentest": (
        "Analiza este objetivo/código desde perspectiva de pentesting "
        "(entorno controlado/educativo). Superficie de ataque, vectores, metodología:\n\n{code}",
        "pentest",
    ),
    "web": (
        "Desarrolla el siguiente requerimiento web (frontend/backend/fullstack) "
        "aplicando arquitectura limpia, SOLID/DRY y buenas prácticas del stack:\n\n{code}",
        "web",
    ),
    "mobile": (
        "Desarrolla el siguiente requerimiento para aplicación móvil "
        "(Flutter/React Native). Aplica SOLID, manejo de estado correcto, performance:\n\n{code}",
        "mobile",
    ),
}


def _run_command(cmd: str, content: str) -> str:
    template, hint = _COMMANDS[cmd]
    prompt = template.format(code=content)
    messages = [{"role": "user", "content": prompt}]

    print()
    print(_c(C.CYAN + C.BOLD, f"  /{cmd}"), _c(C.GRAY, f"— {len(content)} chars"))
    print(_c(C.GRAY, "  " + "─" * 60))
    print()

    return _send_chat(messages, stream=True, task_hint=hint)


# ── REPL interactivo ──────────────────────────────────────────────────────────

def _list_conversations(limit: int = 15) -> list[dict]:
    data = _request("GET", f"/smartorch/conversations?limit={limit}", timeout=10)
    return data.get("conversations", [])


def _print_conversations(convs: list[dict]) -> None:
    if not convs:
        print(_c(C.GRAY, "  Aún no hay conversaciones guardadas."))
        return
    print()
    for c in convs:
        when = time.strftime("%d/%m %H:%M", time.localtime(c.get("updated_at", 0)))
        src = _c(C.MAGENTA, f"{c.get('source', '?'):<6}")
        print(f"  {_c(C.CYAN, c['id'])}  {src} {_c(C.GRAY, when)}  {c['title']}")
    print()
    print(_c(C.GRAY, "  Continúa una con: smartorch resume <id>   (o /resume <id> en el chat)"))


def _load_conversation(conv_id: str) -> list[dict] | None:
    """Carga una conversación del historial compartido y la deja activa."""
    global _conv_id  # noqa: PLW0603
    if conv_id == "latest":
        convs = _list_conversations(1)
        if not convs:
            return None
        conv_id = convs[0]["id"]
    try:
        conv = _request("GET", f"/smartorch/conversations/{conv_id}", timeout=10)
    except Exception as e:
        print(_c(C.RED, f"  No pude abrir la conversación: {e}"))
        return None
    _conv_id = conv["id"]
    print(_c(C.GREEN, f"  Retomando: {conv['title']}"), _c(C.GRAY, f"({conv.get('message_count', 0)} mensajes)"))
    return [{"role": m["role"], "content": m["content"]}
            for m in conv.get("messages", []) if m["role"] in ("user", "assistant")]


def _repl(resume_id: str | None = None):
    """REPL interactivo con historial de conversación."""
    _print_banner()

    if not _auto_start_server():
        print(_c(C.RED, "  No se puede conectar al servidor SmartOrch."))
        print(_c(C.GRAY, "  Inicia el servidor con: smartorch serve"))
        sys.exit(1)

    print(_c(C.GREEN, "  Servidor conectado."))
    _ensure_ollama()
    print(_c(C.GRAY, "  Comandos: /yara /sigma /c2 /pentest /solid /refactor /review /test"))
    print(_c(C.GRAY, "  Escribe /help para ver todos los comandos · /exit para salir"))
    print()

    conversation: list[dict] = []
    if resume_id:
        loaded = _load_conversation(resume_id)
        if loaded is None:
            print(_c(C.YELLOW, "  No encontré esa conversación; empiezo una nueva."))
            _new_conversation()
        else:
            conversation = loaded
    else:
        _new_conversation()
    _load_readline()

    while True:
        try:
            raw = input(_c(C.CYAN + C.BOLD, "  >> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print("\n" + _c(C.GRAY, "  Hasta luego."))
            break

        if not raw:
            continue

        # Comandos de control del REPL
        if raw in ("/exit", "/quit", "exit", "quit"):
            print(_c(C.GRAY, "  Hasta luego."))
            break

        if raw == "/clear":
            conversation.clear()
            _new_conversation()
            print(_c(C.GRAY, "  Conversación nueva."))
            continue

        if raw == "/list":
            _print_conversations(_list_conversations())
            continue

        if raw.startswith("/resume"):
            target = raw.partition(" ")[2].strip() or "latest"
            loaded = _load_conversation(target)
            if loaded is None:
                print(_c(C.YELLOW, "  No encontré esa conversación (usa /list)."))
            else:
                conversation = loaded
            continue

        if raw == "/open":
            import webbrowser
            webbrowser.open(f"{SERVER_URL}/?c={_conv_id}")
            print(_c(C.GRAY, "  Abierta en el navegador."))
            continue

        if raw == "/help":
            _print_help()
            continue

        if raw == "/status":
            _cmd_status()
            continue

        if raw in ("/usage", "/cost"):
            _cmd_usage()
            continue

        if raw in ("/learn", "/learning"):
            _cmd_learning()
            continue

        if raw == "/export":
            _cmd_export()
            continue

        if raw in ("/rag-index", "/rag-security", "/sec-index"):
            _cmd_rag_index()
            continue

        if raw in ("/rag-status", "/sec-status"):
            _cmd_rag_status()
            continue

        if raw in ("/reconectar", "/reconnect"):
            if _ensure_ollama(ask=False):
                print(_c(C.GREEN, "  Ollama conectado."))
            continue

        if raw == "/history":
            for i, m in enumerate(conversation):
                role = _c(C.CYAN, "tú") if m["role"] == "user" else _c(C.GREEN, "SmartOrch")
                print(f"  [{i}] {role}: {m['content'][:80]}...")
            continue

        if raw.startswith(("/agent ", "/plan ")):
            from smartorch.cli_agent import agent_command
            task = raw.split(" ", 1)[1].strip()
            if task:
                agent_command(task, plan=raw.startswith("/plan "), effort=_effort[0], approval="ask",
                              web=False, workspace=None)
            continue

        if raw.startswith("/effort"):
            level = raw.partition(" ")[2].strip().lower()
            if level in ("rapido", "normal", "maximo"):
                _effort[0] = level
                print(_c(C.GRAY, f"  Esfuerzo: {level}"))
            else:
                print(_c(C.YELLOW, f"  Uso: /effort rapido|normal|maximo   (actual: {_effort[0]})"))
            continue

        # Slash commands que reciben input del REPL
        if raw.startswith("/") and " " in raw:
            parts = raw.split(" ", 1)
            cmd   = parts[0].lstrip("/")
            rest  = parts[1].strip()
            if cmd in _COMMANDS:
                # Si es ruta de archivo, leerlo
                if os.path.isfile(rest):
                    with open(rest, encoding="utf-8", errors="replace") as f:
                        content = f.read()
                else:
                    content = rest
                _run_command(cmd, content)
                continue
            print(_c(C.YELLOW, f"  Comando desconocido: /{cmd}"))
            continue

        if raw.startswith("/") and raw.lstrip("/") in _COMMANDS:
            cmd = raw.lstrip("/")
            print(_c(C.GRAY, f"  Pega el código para /{cmd} (termina con EOF en línea sola):"))
            lines = []
            try:
                while True:
                    line = input()
                    if line == "EOF":
                        break
                    lines.append(line)
            except EOFError:
                pass
            if lines:
                _run_command(cmd, "\n".join(lines))
            continue

        # Conversación normal
        conversation.append({"role": "user", "content": raw})
        print()
        response = _send_chat(list(conversation), stream=True, task_hint="chat")
        print()
        if response and "Ollama no disponible" in response and _ensure_ollama():
            print(_c(C.GRAY, "  Reenviando tu mensaje…"))
            print()
            response = _send_chat(list(conversation), stream=True, task_hint="chat")
            print()
        if response:
            conversation.append({"role": "assistant", "content": response})


def _load_readline():
    """Activa historial de readline si está disponible (Linux/Mac)."""
    try:
        import readline
        if os.path.isfile(HISTORY_FILE):
            readline.read_history_file(HISTORY_FILE)
        import atexit
        atexit.register(readline.write_history_file, HISTORY_FILE)
        readline.set_history_length(200)
    except ImportError:
        pass


def _print_help():
    cmds = [
        ("/clear",       "Nueva conversación"),
        ("/history",     "Ver mensajes de esta conversación"),
        ("/list",        "Conversaciones guardadas (web · CLI · editor)"),
        ("/resume [id]", "Retomar una conversación (la última si no hay id)"),
        ("/open",        "Abrir esta conversación en la web"),
        ("/agent <t>",   "Agente con herramientas (pide aprobación para editar)"),
        ("/plan <t>",    "Investigar y proponer un plan, sin modificar nada"),
        ("/effort <n>",  "Esfuerzo: rapido, normal o maximo"),
        ("/status",      "Estado del servidor y métricas"),
        ("/usage",       "Consumo de tokens/coste de hoy y presupuesto"),
        ("/learn",       "Estadísticas de aprendizaje acumulado"),
        ("/export",      "Exportar dataset de fine-tuning (JSONL Alpaca)"),
        ("/rag-index",   "Indexar RAG de seguridad (HackTricks + PayloadsAllTheThings)"),
        ("/rag-status",  "Estado del RAG de seguridad"),
        ("/reconectar",  "Comprobar Ollama y, si está apagado, iniciarlo"),
        ("/help",        "Este mensaje"),
        ("/exit",        "Salir"),
        ("",             ""),
        ("/explain <f>", "Explicar código de archivo o texto"),
        ("/refactor <f>","Refactorizar con SOLID/DRY"),
        ("/solid <f>",   "Aplicar principios SOLID explícitamente"),
        ("/review <f>",  "Code review exhaustivo"),
        ("/test <f>",    "Generar tests unitarios"),
        ("/doc <f>",     "Generar documentación"),
        ("/optimize <f>","Optimizar complejidad"),
        ("",             ""),
        ("/yara <f>",    "Generar regla YARA"),
        ("/sigma <f>",   "Generar regla Sigma"),
        ("/c2 <f>",      "Analizar código C2/malware"),
        ("/pentest <f>", "Guía de pentest"),
        ("/web <f>",     "Feature web (React/FastAPI/etc)"),
        ("/mobile <f>",  "Feature mobile (Flutter/RN)"),
    ]
    print()
    print(_c(C.BOLD, "  Comandos SmartOrch CLI"))
    print()
    for cmd, desc in cmds:
        if not cmd:
            continue
        print(f"  {_c(C.CYAN, cmd):<22} {_c(C.GRAY, desc)}")
    print()
    print(_c(C.GRAY, "  <f> puede ser un archivo o texto inline"))
    print()


# ── Subcomandos CLI ───────────────────────────────────────────────────────────

def _duration(seconds: int) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {secs}s" if minutes else f"{secs}s"


def _cmd_status() -> bool:
    """Muestra estado del servidor y métricas. False si no responde."""
    try:
        health  = _request("GET", "/health", timeout=5)
        metrics = _request("GET", "/smartorch/metrics", timeout=5)
    except Exception as e:
        print(_c(C.RED, f"  Error conectando: {e}"))
        return False

    print()
    print(_c(C.BOLD, "  SmartOrch — Estado"))
    print(_c(C.GRAY, "  " + "─" * 40))

    status_color = C.GREEN if health.get("status") == "ok" else C.RED
    print(f"  Estado:      {_c(status_color, health.get('status', '?'))}")
    print(f"  Uptime:      {_c(C.GRAY, _duration(metrics.get('uptime_s', 0)))}")
    print(f"  Modelos:     {_c(C.CYAN, ', '.join(dict.fromkeys(metrics.get('models', {}).values())))}")

    print()
    print(_c(C.BOLD, "  Sesión"))
    print(f"  Requests:    {_c(C.WHITE, str(metrics.get('requests', 0)))}")
    print(f"  Tokens ↑:    {_c(C.BLUE, str(metrics.get('tokens_in', 0)))}")
    print(f"  Tokens ↓:    {_c(C.GREEN, str(metrics.get('tokens_out', 0)))}")
    avg_p = metrics.get('avg_tokens_in', 0)
    avg_c = metrics.get('avg_tokens_out', 0)
    print(f"  Promedio:    {_c(C.GRAY, f'{avg_p}↑ / {avg_c}↓ tok por request')}")

    print()
    print(_c(C.BOLD, "  Cache Semántico"))
    print(f"  Hits:        {_c(C.WHITE, str(metrics.get('cache_hits', 0)))}")
    print(f"  Hit rate:    {_c(C.GRAY, str(metrics.get('cache_hit_pct', 0)) + '%')}")
    print(f"  Entradas:    {_c(C.GRAY, str(metrics.get('cache_entries', 0)))}")
    print()
    return True


def _cmd_usage():
    """Muestra el consumo de tokens/coste de hoy y el presupuesto."""
    try:
        data = _request("GET", "/smartorch/usage", timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  No pude leer el consumo: {e}"))
        return
    budget = data.get("budget") or {}
    today = budget.get("today") or {}
    prov = data.get("providers") or {}
    ctx = data.get("context") or {}
    print()
    print(_c(C.BOLD, "  SmartOrch — Consumo de hoy"))
    print(_c(C.GRAY, "  " + "─" * 40))
    print(f"  Tokens entrada : {today.get('prompt_tokens', 0):,}")
    print(f"  Tokens salida  : {today.get('completion_tokens', 0):,}")
    print(f"  Llamadas       : {today.get('calls', 0)}")
    print(f"  Cache hits     : {prov.get('cache_hit_pct', 0.0)}%")
    cost = budget.get("estimated_cost_usd")
    print(f"  Coste estimado : {'$' + format(cost, '.4f') if cost is not None else 'sin pricing.json'}")
    print(f"  Límite tarea   : {budget.get('max_task_tokens', 0):,} tokens")
    day = budget.get("max_day_tokens", 0)
    print(f"  Límite día     : {day:,} tokens" if day else "  Límite día     : sin límite")
    effective = ctx.get("effective_tokens") or ctx.get("local_num_ctx") or 0
    if effective:
        cap = ctx.get("cap_tokens")
        print(f"  Contexto       : {effective:,} tokens" + (f" (tope {cap:,})" if cap else ""))
    print()


def _cmd_learning():
    """Muestra estadisticas del aprendizaje acumulado."""
    try:
        data = _request("GET", "/smartorch/learning", timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  Error: {e}"))
        return
    print()
    print(_c(C.BOLD, "  SmartOrch — Aprendizaje acumulado"))
    print(_c(C.GRAY, "  " + "─" * 40))
    print(f"  Experiencias:   {_c(C.WHITE, str(data.get('total', 0)))}")
    print(f"  Exitosas:       {_c(C.GREEN, str(data.get('success', 0)))} ({int(data.get('success_rate', 0) * 100)}%)")
    by_type = data.get("by_type", {})
    if by_type:
        print(_c(C.BOLD, "\n  Por tipo:"))
        for ttype, count in sorted(by_type.items(), key=lambda x: -x[1]):
            bar = "█" * min(count, 20)
            print(f"    {ttype:<12} {_c(C.CYAN, bar)} {count}")
    print()
    print(_c(C.GRAY, "  Escribe /export para exportar el dataset de fine-tuning"))
    print()


def _cmd_export():
    """Exporta el dataset de fine-tuning en formato Alpaca (JSONL)."""
    try:
        data = _request("POST", "/smartorch/learning/export", {}, timeout=15)
    except Exception as e:
        print(_c(C.RED, f"  Error: {e}"))
        return
    rows = data.get("exported", 0)
    path = data.get("path", "")
    if rows:
        print(_c(C.GREEN, f"  Dataset exportado: {rows} ejemplos → {path}"))
        print(_c(C.GRAY, "  Para fine-tuning con LoRA: usa unsloth con ese JSONL como datos de entrenamiento"))
    else:
        print(_c(C.YELLOW, "  Aun no hay suficientes ejemplos. Usa el agente y deja que aprenda."))
    print()


def _cmd_rag_status():
    """Muestra el estado del RAG de seguridad."""
    try:
        data = _request("GET", "/smartorch/security/status", timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  Error: {e}"))
        return
    indexed = data.get("indexed", False)
    chunks  = data.get("chunks", 0)
    d       = data.get("dir", "")
    if indexed:
        print(_c(C.GREEN, f"  RAG de seguridad listo: {chunks:,} chunks en {d}"))
    else:
        print(_c(C.YELLOW, "  RAG de seguridad no indexado."))
        print(_c(C.GRAY,   "  Escribe /rag-index para clonar y indexar HackTricks + PayloadsAllTheThings"))
    print()


def _cmd_rag_index():
    """Clona y/o actualiza el RAG de seguridad (HackTricks + PayloadsAllTheThings)."""
    print(_c(C.YELLOW, "  Indexando RAG de seguridad... (puede tardar varios minutos la primera vez)"))
    try:
        data = _request("POST", "/smartorch/security/index", {}, timeout=600)
    except Exception as e:
        print(_c(C.RED, f"  Error: {e}"))
        return
    chunks  = data.get("chunks", 0)
    files   = data.get("files", 0)
    sources = data.get("sources", [])
    if chunks:
        print(_c(C.GREEN, f"  RAG indexado: {chunks:,} chunks de {files:,} archivos"))
        print(_c(C.GRAY,  f"  Fuentes: {', '.join(sources)}"))
        print(_c(C.GRAY,   "  Ahora el modo /pentest usa este conocimiento automaticamente"))
    else:
        print(_c(C.RED, "  No se pudo indexar. Revisa que git este disponible y haya conexion a internet."))
    print()


def _cmd_data(new_path: str | None, move: bool, reset: bool):
    """Muestra o cambia la carpeta donde SmartOrch guarda historial, indice y RAG."""
    from smartorch.core import datadir

    if reset or new_path:
        if _server_alive():
            print(_c(C.YELLOW, "  Detén el servidor antes de cambiar la carpeta de datos (Ctrl+C en su terminal)."))
            sys.exit(1)
        try:
            if reset:
                datadir.reset_data_dir()
                print(_c(C.GREEN, f"  Carpeta de datos restablecida: {datadir.BOOTSTRAP_DIR}"))
                return
            result = datadir.set_data_dir(new_path, move=move)
        except (OSError, PermissionError) as e:
            print(_c(C.RED, f"  {e}"))
            sys.exit(1)
        if not result["changed"]:
            print(_c(C.GRAY, "  Ya se usa esa carpeta."))
        else:
            print(_c(C.GREEN + C.BOLD, f"  Datos en: {result['data_dir']}"))
            if result["copied"]:
                print(_c(C.GRAY, f"  Copiado: {', '.join(result['copied'])}"))
                print(_c(C.GRAY, f"  Lo anterior sigue en {result['previous']} (bórralo cuando confirmes que todo funciona)."))
            print(_c(C.GRAY, "  Inicia el servidor de nuevo: smartorch serve"))
        return

    data = datadir.info()
    print()
    print(_c(C.BOLD, "  Datos de SmartOrch"))
    print(_c(C.GRAY, "  " + "─" * 50))
    print(f"  Carpeta:       {_c(C.CYAN, data['data_dir'])} {_c(C.GRAY, '(personalizada)' if data['custom'] else '(por defecto)')}")
    if data["free_gb"] is not None:
        print(f"  Espacio libre: {_c(C.WHITE, str(data['free_gb']) + ' GB')}")
    for item in data["items"]:
        mark = _c(C.GREEN, "✔") if item["exists"] else _c(C.GRAY, "·")
        print(f"  {mark} {item['label']:<28} {_c(C.GRAY, str(item['mb']) + ' MB')}")
    print()
    print(_c(C.GRAY, "  Cambiar:    smartorch data <carpeta>      (copia lo existente)"))
    print(_c(C.GRAY, "  Restablecer: smartorch data --reset"))
    print()


def _cmd_mcp(value: str | None = None):
    """Lista los servidores MCP del proyecto (o quita uno: mcp remove <nombre>)."""
    from smartorch.agent import mcp_client
    root = os.getcwd()
    arg = (value or "").strip()
    if arg.lower().startswith("remove"):
        name = arg[6:].strip()
        if not name:
            print(_c(C.RED, "  Uso: smartorch mcp remove <nombre>"))
            return
        if mcp_client.remove_mcp_server(root, name):
            print(_c(C.GREEN, f"  Servidor MCP '{name}' eliminado."))
        else:
            print(_c(C.YELLOW, f"  No existe el servidor '{name}'."))
        return
    servers = mcp_client.mcp_status(root)
    print()
    print(_c(C.BOLD, "  Servidores MCP"))
    print(_c(C.GRAY, "  " + "─" * 40))
    if not servers:
        print(_c(C.GRAY, "  No hay servidores. Añade uno desde VS Code: 'SmartOrch: Servidores MCP'."))
        print(_c(C.GRAY, f"  Archivo: {mcp_client.mcp_config_path(root)}"))
        print()
        return
    for s in servers:
        state = "activo" if s["running"] else "no arrancó" if s["trusted"] else "sin aprobar (el agente te preguntará)"
        color = C.GREEN if s["running"] else C.YELLOW
        tools = ", ".join(s["tools"][:4]) or "sin herramientas"
        print(f"  {_c(C.CYAN, s['name'])}  {_c(color, state)}  {s['command']} {' '.join(s['args'])}")
        print(_c(C.GRAY, f"    {tools}"))
    print()


def _cmd_permissions():
    """Muestra los permisos por grupo del proyecto actual."""
    from smartorch.core import permissions
    current = permissions.decisions(os.getcwd())
    print()
    print(_c(C.BOLD, "  Permisos de herramientas"))
    print(_c(C.GRAY, "  " + "─" * 40))
    for group in permissions.GROUPS:
        value = current[group]
        color = C.GREEN if value == "allow" else (C.RED if value == "deny" else C.YELLOW)
        print(f"  {group:<6} {_c(color, value)}")
    print()
    print(_c(C.GRAY, "  Configura en .smartorch/permissions.json o SMARTORCH_PERMISSIONS"))
    print(_c(C.GRAY, '  Ej: {"edit": "deny", "bash": "allow"}'))
    print()


def _cmd_checkpoints():
    """Lista los checkpoints (puntos de deshacer) del proyecto actual."""
    from smartorch.agent import checkpoints
    items = checkpoints.list_all(os.getcwd())
    print()
    print(_c(C.BOLD, "  Checkpoints del proyecto"))
    print(_c(C.GRAY, "  " + "─" * 44))
    if not items:
        print(_c(C.GRAY, "  No hay checkpoints. Se crean al editar archivos con el agente."))
        print()
        return
    for m in items[:20]:
        ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("ts", 0)))
        undone = bool(m.get("undone"))
        print(f"  {_c(C.CYAN, m['id'])}  {ts}  {_c(C.GRAY if undone else C.GREEN, 'deshecho' if undone else 'disponible')}"
              f"  {len(m.get('files', []))} restaurables, {len(m.get('created', []))} creados")
    print()
    print(_c(C.GRAY, "  Deshacer el ultimo:  smartorch undo"))
    print(_c(C.GRAY, "  Deshacer uno:        smartorch undo <id>"))
    print()


def _cmd_undo(value: str | None = None):
    """Deshace un checkpoint: restaura los originales y borra los archivos creados."""
    from smartorch.agent import checkpoints
    res = checkpoints.undo(os.getcwd(), value)
    if not res.get("ok"):
        print(_c(C.RED, f"  {res.get('error', 'no se pudo deshacer')}"))
        return
    print(_c(C.GREEN, f"  Checkpoint {res['id']} deshecho: "
                      f"{len(res['restored'])} archivo(s) restaurado(s), {len(res['removed'])} borrado(s)."))
    for rel in res["restored"][:10]:
        print(_c(C.GRAY, f"    restaure {rel}"))
    for rel in res["removed"][:10]:
        print(_c(C.GRAY, f"    borre {rel}"))


def _cmd_failures(n: int = 20):
    """Muestra los últimos N registros de llamadas al LLM (fallos + éxitos)."""
    try:
        data = _request("GET", f"/smartorch/failures?n={n}", timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  Error: {e}"))
        return

    entries = data.get("entries", [])
    stats   = data.get("stats", {})

    print()
    print(_c(C.BOLD, "  Últimas llamadas al LLM"))
    print(_c(C.GRAY, "  " + "─" * 60))

    for e in entries:
        ts       = time.strftime("%d/%m %H:%M:%S", time.localtime(e.get("ts", 0)))
        ok       = e.get("ok", True)
        mark     = _c(C.GREEN, "✔") if ok else _c(C.RED, "✖")
        provider = _c(C.CYAN, e.get("provider", "?"))
        model    = _c(C.GRAY, e.get("model", "?"))
        dur      = _c(C.WHITE, f"{e.get('duration_ms', 0):>6}ms")
        tok      = _c(C.GRAY, f"{e.get('completion_tokens', 0)}tok")
        err      = _c(C.RED, f"  {e['error'][:60]}") if not ok and e.get("error") else ""
        print(f"  {mark} {_c(C.GRAY, ts)}  {provider:<12} {model:<28} {dur}  {tok}{err}")

    print()
    print(_c(C.BOLD, "  Por proveedor"))
    print(_c(C.GRAY, "  " + "─" * 40))
    for prov, s in stats.get("by_provider", {}).items():
        rate  = s.get("success_rate", 0)
        col   = C.GREEN if rate >= 90 else (C.YELLOW if rate >= 70 else C.RED)
        print(f"  {_c(C.CYAN, prov):<14} {_c(col, f'{rate:.0f}% ok'):<12} "
              f"avg {_c(C.WHITE, str(s.get('avg_ms', 0)) + 'ms'):<10} "
              f"{_c(C.GRAY, str(s.get('total', 0)) + ' llamadas')}")
    total  = stats.get("total", 0)
    errors = stats.get("errors", 0)
    print()
    print(_c(C.GRAY, f"  Total: {total} llamadas, {errors} errores"))
    print()


def _cloud_cfg():
    """Config de proveedores cloud enmascarada, o None si el servidor no responde / está desactualizado."""
    try:
        return _request("GET", "/smartorch/cloud-config", timeout=8)
    except Exception:  # quien llama avisa: None = no disponible
        return None


def _mode_view(cfg):
    """(clave, texto legible, color) del modo configurado."""
    if cfg is None:
        return "?", "desconocido (el servidor no responde o está desactualizado — reinícialo con 'smartorch serve')", C.RED
    mode = cfg.get("cloud_mode", "auto")
    if mode == "ollama":
        return "local", "LOCAL — solo Ollama", C.GREEN
    if mode == "auto":
        return "hibrido", "HÍBRIDO — local; cloud solo si la máquina se satura", C.YELLOW
    label = (cfg.get("providers") or {}).get(mode, {}).get("label") or mode
    return "proveedor", f"PROVEEDOR — siempre {label}", C.CYAN


def _cmd_provider_list():
    """Lista los proveedores configurados (keys enmascaradas) y el modo actual."""
    cfg = _cloud_cfg()
    if cfg is None:
        print(_c(C.RED, "  No se pudo leer la configuración de proveedores (el servidor no responde o está desactualizado)."))
        return
    providers = cfg.get("providers", {})
    active = cfg.get("active_provider", "")
    mode_key, mode_text, color = _mode_view(cfg)
    print()
    print(_c(C.BOLD, "  Modo"))
    print(_c(C.GRAY, "  " + "─" * 40))
    print(f"  {_c(color + C.BOLD, mode_text)}")
    print()
    if not providers:
        print(_c(C.GRAY, "  Aún no hay proveedores configurados. Agrégalos en la web o en el chat de VS Code (⚙ Proveedores de IA)."))
        print()
        return
    print(_c(C.BOLD, "  Proveedores configurados"))
    print(_c(C.GRAY, "  " + "─" * 40))
    for pid, p in providers.items():
        mark = _c(C.GREEN, "●") if pid == active else " "
        label = p.get("label") or pid
        model = p.get("model") or "(sin modelo)"
        key   = p.get("api_key", "")
        print(f"  {mark} {_c(C.BOLD, label):<26} {_c(C.GRAY, pid):<18} modelo: {model}   key: {key}")
    print()
    print(_c(C.GRAY, "  El ● marca el proveedor activo (el que usa el modo Híbrido cuando la máquina se satura)."))
    print(_c(C.GRAY, "  Cambiar modo:  smartorch modo local | hibrido | proveedor"))
    print()


def _cmd_modo(value: str | None):
    """Ver o cambiar el modo de proveedor: local · hibrido · proveedor."""
    cfg = _cloud_cfg()
    if cfg is None:
        print(_c(C.RED, "  No se pudo leer la configuración (el servidor no responde o está desactualizado — reinícialo con 'smartorch serve')."))
        return
    if not value:
        _, mode_text, color = _mode_view(cfg)
        print()
        print(_c(C.BOLD, "  Modo de proveedor"))
        print(_c(C.GRAY, "  " + "─" * 40))
        print(f"  {_c(color + C.BOLD, mode_text)}")
        print()
        print(_c(C.GRAY, "  Cambiar con:  smartorch modo local | hibrido | proveedor"))
        print()
        return
    v = value.strip().lower()
    aliases = {"ollama": "local", "hibrido": "hibrido", "híbrido": "hibrido", "auto": "hibrido",
               "hybrid": "hibrido", "cloud": "proveedor", "proveedor": "proveedor"}
    v = aliases.get(v, v)
    if v == "local":
        patch = {"cloud_mode": "ollama"}
    elif v == "hibrido":
        patch = {"cloud_mode": "auto"}
    elif v == "proveedor":
        providers = cfg.get("providers", {})
        if not providers:
            print(_c(C.RED, "  No hay ningún proveedor configurado. Agrégalo primero en la web o en el chat de VS Code (⚙ Proveedores de IA)."))
            return
        active = cfg.get("active_provider") or next(iter(providers))
        if active not in providers:
            print(_c(C.RED, f"  El proveedor activo '{active}' no existe. Usa 'smartorch provider list' para ver los configurados."))
            return
        patch = {"cloud_mode": active, "active_provider": active}
    else:
        print(_c(C.YELLOW, f"  Modo desconocido: '{value}'. Usa: smartorch modo local | hibrido | proveedor"))
        return
    try:
        _request("POST", "/smartorch/cloud-config", patch, timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  No se pudo guardar el modo: {e}"))
        return
    _, mode_text, color = _mode_view(_cloud_cfg())
    print(f"  ✔ Modo guardado: {_c(color + C.BOLD, mode_text)}")


def _cmd_modelo(value: str | None):
    """Ver o cambiar el modelo del proveedor activo (p. ej. DeepSeek V4 Pro ↔ V4 Flash)."""
    cfg = _cloud_cfg()
    if cfg is None:
        print(_c(C.RED, "  No se pudo leer la configuración (el servidor no responde o está desactualizado — reinícialo con 'smartorch serve')."))
        return
    providers = cfg.get("providers", {})
    if not providers:
        print(_c(C.RED, "  No hay ningún proveedor configurado. Agrégalo primero en la web o en el chat de VS Code (⚙ Proveedores de IA)."))
        return
    pid = cfg.get("active_provider") or next(iter(providers))
    entry = providers.get(pid) or {}
    label = entry.get("label") or pid
    current = entry.get("model") or "(sin modelo)"

    if not value:
        print()
        print(_c(C.BOLD, "  Modelo del proveedor activo"))
        print(_c(C.GRAY, "  " + "─" * 40))
        print(f"  Proveedor:  {_c(C.CYAN + C.BOLD, label)}  {_c(C.GRAY, pid)}")
        print(f"  Modelo:     {_c(C.WHITE + C.BOLD, current)}")
        print()
        print(_c(C.GRAY, "  Ver disponibles:  smartorch modelo list"))
        print(_c(C.GRAY, "  Cambiar:          smartorch modelo <id>"))
        print()
        return

    if value.strip().lower() in ("list", "ls", "lista"):
        try:
            data = _request("GET", f"/smartorch/providers/models?provider_id={pid}", timeout=30)
            models = [m.get("id") or m for m in (data.get("models") or [])]
        except Exception as e:
            print(_c(C.RED, f"  No se pudo listar los modelos: {e}"))
            return
        if not models:
            print(_c(C.YELLOW, "  El proveedor no devolvió modelos."))
            return
        print()
        print(_c(C.BOLD, f"  Modelos de {label}"))
        print(_c(C.GRAY, "  " + "─" * 40))
        for m in models:
            mark = _c(C.GREEN, "●") if m == current else " "
            print(f"  {mark} {m}")
        print()
        return

    model = value.strip()
    try:
        _request("POST", "/smartorch/cloud-config", {"providers": {pid: {"model": model}}}, timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  No se pudo guardar el modelo: {e}"))
        return
    print(f"  ✔ Modelo de {_c(C.CYAN, label)}: {_c(C.WHITE + C.BOLD, model)}")


def _cmd_provider():
    """Muestra qué proveedor LLM está activo y el estado de carga del hardware."""
    try:
        data = _request("GET", "/smartorch/provider", timeout=8)
    except Exception as e:
        print(_c(C.RED, f"  Error: {e}"))
        return

    provider = data.get("provider", "?")
    load     = data.get("load", {})

    prov_color = C.CYAN if provider == "ollama" else C.YELLOW
    _, mode_text, mode_color = _mode_view(_cloud_cfg())
    print()
    print(_c(C.BOLD, "  Proveedor LLM activo"))
    print(_c(C.GRAY, "  " + "─" * 40))
    print(f"  Proveedor:  {_c(prov_color + C.BOLD, provider.upper())}")
    print(f"  Modo:       {_c(mode_color, mode_text)}")
    print()
    print(_c(C.BOLD, "  Carga del sistema"))

    def bar(pct: float, label: str, threshold: float = 85.0):
        col = C.GREEN if pct < threshold * 0.7 else (C.YELLOW if pct < threshold else C.RED)
        filled = int(pct / 5)
        bar_str = "█" * filled + "░" * (20 - filled)
        return f"  {label:<10} {_c(col, f'{pct:5.1f}%')}  {_c(C.GRAY, bar_str)}"

    cpu  = load.get("cpu_pct", 0)
    ram  = load.get("ram_pct", 0)
    vram = load.get("vram_used_pct", 0)
    print(bar(cpu,  "CPU"))
    print(bar(ram,  "RAM",  threshold=90))
    print(bar(vram, "VRAM"))
    avg_ms = load.get("avg_response_ms", 0)
    if avg_ms:
        print(f"  {'Resp. avg':<10} {_c(C.WHITE, str(int(avg_ms)) + 'ms')}")
    print()


def _cmd_serve(skip_prompt: bool = False):
    """Inicia el servidor SmartOrch en primer plano."""
    if _server_alive():
        print(_c(C.GREEN + C.BOLD, "  SmartOrch ya está corriendo ✔"))
        print(_c(C.GRAY, f"  URL: {SERVER_URL}  (usa 'smartorch' para chatear aquí en la terminal)"))
        return
    # --yes (o quien ya dio su consentimiento, como la extensión de VS Code al arrancar el
    # servidor por su cuenta): sin esto, un lanzador no interactivo se queda esperando una
    # respuesta que nunca llega y el caller termina creyendo que el servidor no arrancó.
    if not skip_prompt:
        try:
            resp = input(_c(C.YELLOW, "  ¿Iniciar el servidor SmartOrch? [S/n] ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if resp in ("n", "no"):
            return

    print(_c(C.CYAN + C.BOLD, "  Iniciando SmartOrch Server..."))
    print(_c(C.GRAY, f"  Directorio: {SERVER_DIR}"))
    print(_c(C.GRAY, f"  URL:        http://localhost:8080"))
    print(_c(C.GRAY, "  Ctrl+C para detener"))
    print()
    os.chdir(SERVER_DIR)
    os.execv(sys.executable, SERVE_CMD)


# ── Entry point ───────────────────────────────────────────────────────────────

def _cmd_map(folder: "str | None") -> None:
    """smartorch map [carpeta]: el modelo lee cada archivo una vez y resume el proyecto (incremental)."""
    import threading
    import time
    from smartorch.core import projectmap

    root = os.path.abspath(folder or os.getcwd())
    if not os.path.isdir(root):
        print(_c(C.RED, f"  No existe la carpeta: {root}"))
        sys.exit(1)
    print(_c(C.CYAN, f"  Construyendo el mapa de {root} (puede tardar; solo se re-resume lo que cambió)…"))
    result: dict = {}

    def work():
        try:
            result["stats"] = projectmap.build(root)
        except Exception as e:  # noqa: BLE001
            result["error"] = str(e)

    th = threading.Thread(target=work, daemon=True)
    th.start()
    key = os.path.abspath(root)
    try:
        while th.is_alive():
            p = projectmap.status(key).get("progress") or {}
            if p:
                print(f"\r  {p.get('phase', '')}: {p.get('done', 0)}/{p.get('total', 0)}   ", end="", flush=True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        print(_c(C.YELLOW, "\n  Interrumpido: lo ya resumido queda guardado; vuelve a correr el comando para continuar."))
        sys.exit(130)
    print()
    if "error" in result:
        print(_c(C.RED, f"  {result['error']}"))
        sys.exit(1)
    s = result["stats"]
    print(_c(C.GREEN, f"  Listo: {s['summarized']} resumidos, {s['reused']} sin cambios, {s['failed']} fallidos."))
    print(projectmap.render(root, 1800))


def main():
    global SERVER_URL  # noqa: PLW0603

    parser = argparse.ArgumentParser(
        prog="smartorch",
        description="SmartOrch — AI local con SOLID/DRY, YARA/Sigma y anti-alucinaciones",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "command",
        nargs="?",
        help="Comando o pregunta directa",
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="Archivo o texto de entrada",
    )
    parser.add_argument(
        "--file", "-f",
        help="Archivo de entrada (alternativo)",
        metavar="FILE",
    )
    parser.add_argument(
        "--no-stream",
        action="store_true",
        help="Desactivar streaming (esperar respuesta completa)",
    )
    parser.add_argument("--no-move", action="store_true", help="smartorch data: no copiar los datos existentes")
    parser.add_argument("--reset", action="store_true", help="smartorch data: volver a la carpeta por defecto")
    parser.add_argument("--plan", action="store_true", help="smartorch agent: investigar y proponer un plan, sin modificar nada")
    parser.add_argument("--effort", choices=("rapido", "normal", "maximo"), default="normal", help="esfuerzo: rapido, normal o maximo")
    parser.add_argument("--max-steps", type=int, default=None, help="smartorch agent: tope de pasos (default: el del esfuerzo)")
    parser.add_argument("--approval", choices=("ask", "auto_edits", "auto", "readonly"), default="ask", help="smartorch agent: permisos (auto = autopiloto: edita, ejecuta comandos y consulta web sin preguntar)")
    parser.add_argument("--web", action="store_true", help="smartorch agent: permitir buscar en internet (cada consulta se aprueba)")
    parser.add_argument("--pentest", action="store_true", help="smartorch agent: habilitar herramientas de pentesting (nmap, gobuster, sqlmap, ffuf, nikto)")
    parser.add_argument("--pentest-authorized", action="store_true", help="smartorch agent: confirmar autorización escrita para pentest (sin preguntar)")
    parser.add_argument("--cwd", default=None, help="smartorch agent: carpeta del proyecto (por defecto la actual)")
    parser.add_argument("--yes", "-y", action="store_true",
                        help="smartorch agent: aplicar ediciones sin preguntar · smartorch serve: arrancar sin confirmar")
    parser.add_argument(
        "--url",
        default=None,
        help=f"URL del servidor SmartOrch (default: {SERVER_URL})",
    )

    args = parser.parse_args()

    # Actualizar URL global si se pasa por argumento
    if args.url:
        SERVER_URL = args.url.rstrip("/")

    # Sin comando → REPL
    if not args.command:
        _repl()
        return

    # Comandos especiales que no necesitan el servidor para arrancar
    if args.command == "serve":
        _cmd_serve(skip_prompt=args.yes)
        return

    if args.command == "status":
        if not _cmd_status():
            sys.exit(1)
        return

    if args.command == "failures":
        _cmd_failures(int(args.input or 20))
        return

    if args.command == "provider":
        sub = (args.input or "").strip().lower()
        if sub == "list":
            _cmd_provider_list()
        else:
            _cmd_provider()
        return

    if args.command == "modo":
        _cmd_modo(args.input)
        return

    if args.command == "modelo":
        _cmd_modelo(args.input)
        return

    if args.command == "data":
        _cmd_data(args.input, move=not args.no_move, reset=args.reset)
        return

    if args.command == "map":
        _cmd_map(args.cwd or args.input)
        return

    if args.command == "checkpoints":
        _cmd_checkpoints()
        return

    if args.command == "permissions":
        _cmd_permissions()
        return

    if args.command == "mcp":
        _cmd_mcp(args.input)
        return

    if args.command == "undo":
        _cmd_undo(args.input)
        return

    # Auto-arrancar servidor para todo lo demás
    if not _auto_start_server():
        print(_c(C.RED, "  No se puede conectar al servidor SmartOrch."))
        print(_c(C.GRAY, "  Usa 'smartorch serve' para iniciarlo."))
        sys.exit(1)

    if args.command == "history":
        _print_conversations(_list_conversations(30))
        return

    if args.command == "resume":
        _repl(resume_id=args.input or "latest")
        return

    if args.command == "agent":
        if not _ensure_ollama():
            sys.exit(1)
        from smartorch.cli_agent import agent_command
        task = args.input or (sys.stdin.read().strip() if not sys.stdin.isatty() else "")
        if not task:
            print(_c(C.YELLOW, '  Uso: smartorch agent "tarea" [--plan] [--effort rapido|normal|maximo] [--max-steps N] [--web] [--pentest] [--pentest-authorized] [-y]'))
            sys.exit(1)
        _new_conversation()
        agent_command(task, plan=args.plan, effort=args.effort, approval=args.approval, web=args.web,
                      pentest=args.pentest, pentest_authorized=args.pentest_authorized,
                      workspace=args.cwd, yes=args.yes, max_steps=args.max_steps)
        return

    _new_conversation()  # cada llamada suelta queda guardada en el historial compartido

    cmd   = args.command
    fpath = args.file or args.input

    # Si el comando es un slash command conocido
    if cmd in _COMMANDS:
        content = _read_input(None, fpath) if fpath else ""
        if not content:
            # Leer de stdin si hay datos
            if not sys.stdin.isatty():
                content = sys.stdin.read()
            else:
                print(_c(C.YELLOW, f"  Uso: smartorch {cmd} <archivo> | <texto>"))
                print(_c(C.GRAY,   f"  Ejemplo: smartorch {cmd} mi_archivo.py"))
                print(_c(C.GRAY,   "  O pega código (termina con EOF en línea sola):"))
                lines = []
                try:
                    while True:
                        line = input()
                        if line == "EOF":
                            break
                        lines.append(line)
                except EOFError:
                    pass
                content = "\n".join(lines)
        if not content:
            print(_c(C.RED, "  Sin contenido para procesar."))
            sys.exit(1)
        _run_command(cmd, content)
        return

    # Si el comando parece un archivo existente → chat sobre ese archivo
    if os.path.isfile(cmd):
        with open(cmd, encoding="utf-8", errors="replace") as f:
            file_content = f.read()
        extra = args.input or ""
        prompt = f"{extra}\n\n```\n{file_content}\n```" if extra else f"Explica este código:\n\n```\n{file_content}\n```"
        messages = [{"role": "user", "content": prompt}]
        print()
        print(_c(C.CYAN, f"  Analizando: {cmd}"))
        print()
        _send_chat(messages, stream=not args.no_stream, task_hint="explain")
        return

    # Pregunta directa en lenguaje natural
    # e.g.: smartorch "cómo hago X"
    question = cmd
    if fpath:
        if os.path.isfile(fpath):
            with open(fpath, encoding="utf-8", errors="replace") as f:
                question += "\n\n```\n" + f.read() + "\n```"
        else:
            question += " " + fpath

    messages = [{"role": "user", "content": question}]
    print()
    _send_chat(messages, stream=not args.no_stream)
    print()


if __name__ == "__main__":
    main()
