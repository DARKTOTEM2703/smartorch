#!/usr/bin/env python3
"""
SmartOrch — wizard de instalacion en un solo comando.

Uso:
  python install.py              # instalacion interactiva
  python install.py --auto       # sin preguntas, usa defaults
  python install.py --model qwen2.5-coder:7b   # elige modelo
  python install.py --no-vscode  # no instala la extension de VS Code

Que hace:
  1. Verifica Python 3.10+
  2. Crea venv en ./server/.venv (o lo detecta existente)
  3. Instala dependencias (pip install -e server/)
  4. Verifica que Ollama esta corriendo (lo abre si no)
  5. Descarga el modelo elegido via ollama pull
  6. Instala la extension de VS Code (via codigo CLI)
  7. Inicia el servidor y confirma que responde
  8. Imprime el resumen final con el puerto y el comando de arranque
"""
import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request


def _detect_ram_gb() -> float:
    """Devuelve la RAM total del sistema en GB (best-effort, 0 si no se puede detectar)."""
    try:
        if platform.system() == "Windows":
            import ctypes
            class _MEMSTATUS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                             ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                             ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                             ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                             ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = _MEMSTATUS()
            ms.dwLength = ctypes.sizeof(_MEMSTATUS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return ms.ullTotalPhys / 1_073_741_824
        elif platform.system() == "Linux":
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) / 1_048_576
        elif platform.system() == "Darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True)
            return int(out.strip()) / 1_073_741_824
    except Exception:
        pass
    return 0.0


def _recommend_model(ram_gb: float) -> str:
    """Elige el modelo más capaz que cabe en la RAM/VRAM disponible."""
    # Mismos umbrales que hardware.MODEL_TIERS del servidor (hay un test que los compara).
    if ram_gb >= 46:
        return "qwen2.5-coder:32b"
    if ram_gb >= 15:
        return "qwen2.5-coder:14b"
    if ram_gb >= 10 or ram_gb <= 0:
        return "qwen2.5-coder:7b"
    return "qwen2.5-coder:1.5b"

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.join(HERE, "server")
VENV_DIR = os.path.join(SERVER_DIR, ".venv")
PORT = int(os.environ.get("SMARTORCH_PORT", "8080"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
SERVER_URL = f"http://localhost:{PORT}/health"  # sin clave: /smartorch/health responde 401

# Modelos disponibles por VRAM (en GB)
MODELS = [
    ("qwen2.5-coder:1.5b", 2,  "1.5B — muy rapido, baja calidad"),
    ("qwen2.5-coder:7b",   6,  "7B — buen balance velocidad/calidad"),
    ("qwen2.5-coder:14b",  9,  "14B — calidad alta (RTX 2070 8GB)"),
    ("qwen2.5-coder:32b",  20, "32B — maxima calidad (requiere 20+ GB VRAM o RAM)"),
]
_RAM_GB     = _detect_ram_gb()
DEFAULT_MODEL = _recommend_model(_RAM_GB)

IS_WIN = platform.system() == "Windows"

VSCODE_CLI = (
    r"C:\Users\%s\AppData\Local\Programs\Microsoft VS Code\bin\code.cmd" % os.environ.get("USERNAME", "")
    if IS_WIN else shutil.which("code") or "code"
)

VSIX_PATH = os.path.join(HERE, "extension", "dist", "smartorch-*.vsix")
VSIX_PATH_LEGACY = os.path.join(HERE, "extension", "smartorch-*.vsix")


def _c(text, color):
    codes = {"green": "\033[92m", "red": "\033[91m", "yellow": "\033[93m",
             "blue": "\033[94m", "bold": "\033[1m", "reset": "\033[0m"}
    return f"{codes.get(color,'')}{text}{codes['reset']}"


def _ok(msg):   print(_c("  ✓ " + msg, "green"))
def _err(msg):  print(_c("  ✗ " + msg, "red"))
def _warn(msg): print(_c("  ! " + msg, "yellow"))
def _info(msg): print("    " + msg)


def _run(cmd, **kwargs):
    return subprocess.run(cmd, **kwargs)


def _pip(*args):
    r = _run([_python(), "-m", "pip", *args], cwd=SERVER_DIR, capture_output=True, text=True)
    if r.returncode != 0:
        _err("pip no pudo instalar las dependencias (¿hay internet?):")
        print("\n".join((r.stderr or r.stdout).strip().splitlines()[-5:]))
        sys.exit(1)


def _python():
    if IS_WIN:
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python")


def step_python():
    print(_c("\n[1/7] Verificando Python 3.10+", "bold"))
    v = sys.version_info
    if v < (3, 10):
        _err(f"Python {v.major}.{v.minor} detectado. Se requiere 3.10+")
        sys.exit(1)
    _ok(f"Python {v.major}.{v.minor}.{v.micro}")


def step_venv():
    print(_c("\n[2/7] Entorno virtual", "bold"))
    if os.path.exists(_python()):
        _ok(f"venv ya existe en {VENV_DIR}")
    else:
        _info(f"Creando venv en {VENV_DIR} ...")
        if _run([sys.executable, "-m", "venv", VENV_DIR]).returncode != 0:
            _err("No se pudo crear el venv. En Debian/Ubuntu: sudo apt install python3-venv")
            sys.exit(1)
        _ok("venv creado")
    _pip("install", "--upgrade", "pip", "-q")


def step_deps():
    print(_c("\n[3/7] Instalando dependencias", "bold"))
    _info("pip install -e server/ ...")
    _pip("install", "-e", ".", "-q")
    _ok("Dependencias instaladas")


def step_ollama(auto: bool = False) -> bool:
    """True si Ollama está listo para descargar el modelo."""
    print(_c("\n[4/7] Verificando Ollama", "bold"))
    if not shutil.which("ollama"):
        _warn("'ollama' no encontrado en PATH.")
        _info("Descarga Ollama en: https://ollama.com/download")
        if not auto and not _ask("Continuar de todas formas?", default=False):
            sys.exit(0)
        return False
    try:
        urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=3)
        _ok(f"Ollama corriendo en {OLLAMA_URL}")
        return True
    except Exception:
        _warn("Ollama no responde. Intentando iniciar...")
        if IS_WIN:
            subprocess.Popen(["ollama", "serve"], creationflags=subprocess.DETACHED_PROCESS,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(3)
        try:
            urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=5)
            _ok("Ollama iniciado")
            return True
        except Exception:
            _err("No se pudo iniciar Ollama. Inicialo manualmente con: ollama serve")
            sys.exit(1)


def step_model(model: str, auto: bool, ollama_ready: bool = True):
    print(_c("\n[5/7] Modelo de lenguaje", "bold"))
    if not auto:
        model = _choose_model(model)
    if not ollama_ready:
        _warn(f"Cuando instales Ollama, descarga el modelo con: ollama pull {model}")
        return model

    try:
        data = urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=5).read()
        import json
        tags = json.loads(data)
        existing = [m["name"] for m in tags.get("models", [])]
        if any(model in e for e in existing):
            _ok(f"Modelo '{model}' ya descargado")
            return model
    except Exception:
        pass

    _info(f"Descargando {model} (puede tardar varios minutos)...")
    result = _run(["ollama", "pull", model])
    if result.returncode == 0:
        _ok(f"Modelo '{model}' listo")
    else:
        _err(f"No se pudo descargar '{model}'")
        sys.exit(1)
    return model


def save_model(model: str):
    """Deja el modelo elegido donde el servidor lo lee (config.MODEL_FILE), sea como sea que arranque."""
    import json
    code = "from smartorch.core import datadir; print(datadir.DATA_DIR)"
    out = _run([_python(), "-c", code], cwd=SERVER_DIR, capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        _warn(f"No pude guardar el modelo; arranca el servidor con MODEL_AGENT={model} MODEL_CODE={model} MODEL_CHAT={model}")
        return
    data_dir = out.stdout.strip().splitlines()[-1]
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "models.json"), "w", encoding="utf-8") as f:
        json.dump({"main": model}, f)
    _ok(f"SmartOrch usará '{model}'")


def step_extension(skip: bool):
    print(_c("\n[6/7] Extension VS Code", "bold"))
    if skip:
        _warn("Saltada (--no-vscode)")
        return

    import glob
    vsix_files = glob.glob(VSIX_PATH) or glob.glob(VSIX_PATH_LEGACY)
    cli = VSCODE_CLI if IS_WIN else (shutil.which("code") or "")

    if not vsix_files:
        _warn("No se encontro el archivo .vsix compilado.")
        _info("Para compilar: cd extension && npm install && npm run package")
        _info(f"Luego instala con: {cli} --install-extension extension/dist/smartorch-*.vsix")
        return

    if not os.path.exists(cli if IS_WIN else cli):
        _warn(f"VS Code CLI no encontrado en: {cli}")
        _info("Instala la extension manualmente desde VS Code > Extensions > Install from VSIX")
        return

    vsix = sorted(vsix_files)[-1]
    cmd = [cli, "--install-extension", vsix]
    result = _run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        _ok(f"Extension instalada: {os.path.basename(vsix)}")
    else:
        _warn(f"No se pudo instalar la extension: {result.stderr.strip()[:200]}")


def step_server():
    print(_c("\n[7/7] Iniciando servidor SmartOrch", "bold"))
    try:
        urllib.request.urlopen(SERVER_URL, timeout=2)
        _ok(f"Servidor ya corriendo en localhost:{PORT}")
        return
    except Exception:
        pass

    _info(f"Arrancando servidor en puerto {PORT}...")
    python = _python()
    log = os.path.join(HERE, "smartorch-server.log")
    # run.py es el entrypoint documentado (singleton + auto-detección de workspace + indexado TF-IDF)
    env = dict(os.environ, SMARTORCH_PORT=str(PORT))
    run_py = os.path.join(SERVER_DIR, "run.py")
    if IS_WIN:
        subprocess.Popen(
            [python, run_py],
            cwd=SERVER_DIR, stdout=open(log, "w"), stderr=subprocess.STDOUT,
            creationflags=subprocess.DETACHED_PROCESS, env=env,
        )
    else:
        subprocess.Popen(
            [python, run_py],
            cwd=SERVER_DIR, stdout=open(log, "w"), stderr=subprocess.STDOUT,
            start_new_session=True, env=env,
        )

    for _ in range(15):
        time.sleep(1)
        try:
            urllib.request.urlopen(SERVER_URL, timeout=2)
            _ok(f"Servidor listo en localhost:{PORT}")
            return
        except Exception:
            pass
    _err(f"El servidor no respondio. Revisa el log: {log}")


def _ask(question: str, default: bool = True) -> bool:
    suffix = " [S/n]" if default else " [s/N]"
    try:
        resp = input("    " + question + suffix + " ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    if not resp:
        return default
    return resp in ("s", "si", "sí", "y", "yes")


def _choose_model(default: str) -> str:
    print()
    _info("Modelos disponibles (elige segun tu VRAM):")
    for i, (name, vram, desc) in enumerate(MODELS, 1):
        marker = " <-- default" if name == default else ""
        _info(f"  {i}. {name:30s}  {vram:2d} GB VRAM  {desc}{marker}")
    try:
        resp = input("    Numero (Enter = default): ").strip()
        idx = int(resp) - 1
        if 0 <= idx < len(MODELS):
            return MODELS[idx][0]
    except (ValueError, EOFError, KeyboardInterrupt):
        pass
    return default


def _print_summary(model: str):
    print(_c("\n" + "=" * 60, "bold"))
    print(_c("  SmartOrch instalado correctamente", "green"))
    print(_c("=" * 60, "bold"))
    print(f"""
  Modelo activo : {model}
  Servidor      : http://localhost:{PORT}
  UI web        : http://localhost:{PORT}/   (chat)   |   http://localhost:{PORT}/docs   (API)

  Para iniciar el servidor manualmente:
    cd server && python run.py        (o: smartorch serve, si instalaste el paquete)

  Para usar el CLI:
    smartorch                         (o: python -m smartorch.cli desde server/)

  Para instalar la extension de VS Code:
    cd extension && npm install && npm run package
    {VSCODE_CLI} --install-extension extension/dist/smartorch-*.vsix
""")


def main():
    parser = argparse.ArgumentParser(description="SmartOrch install wizard")
    parser.add_argument("--auto", action="store_true", help="Sin preguntas interactivas")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Modelo Ollama (default: {DEFAULT_MODEL})")
    parser.add_argument("--no-vscode", action="store_true", help="No instalar la extension VS Code")
    parser.add_argument("--no-server", action="store_true", help="No iniciar el servidor al final")
    args = parser.parse_args()

    print(_c("\nSmartOrch — Asistente de programacion local con IA", "bold"))
    print(_c("=" * 52, "blue"))
    if _RAM_GB:
        print(f"  RAM detectada: {_RAM_GB:.1f} GB  →  modelo recomendado: {_c(DEFAULT_MODEL, 'bold')}")

    step_python()
    step_venv()
    step_deps()
    ollama_ready = step_ollama(args.auto)
    model = step_model(args.model, args.auto, ollama_ready)
    save_model(model)
    step_extension(args.no_vscode)
    if not args.no_server:
        step_server()
    _print_summary(model)


if __name__ == "__main__":
    main()
