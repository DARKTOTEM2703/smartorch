"""SmartOrch — Configuración central"""
import json
import os

from smartorch.core import datadir, hardware

# ── Ollama ────────────────────────────────────────────
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")

# Ruta al ejecutable de Ollama (para pull/list desde código si es necesario)
def _find_ollama_exe() -> str:
    candidates = [
        os.path.join(os.environ.get("LOCALAPPDATA",""), "Programs","Ollama","ollama.exe"),
        r"D:\Ollama\ollama.exe",
        r"C:\Ollama\ollama.exe",
        "/usr/local/bin/ollama",
        "/usr/bin/ollama",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return "ollama"  # asumir en PATH

OLLAMA_EXE = os.environ.get("OLLAMA_EXE", _find_ollama_exe())

MODEL_FILE = os.path.join(datadir.DATA_DIR, "models.json")  # lo escribe install.py


def _installed_model() -> str:
    """Modelo que eligió el instalador ('' si no hay). MODEL_* en el entorno siempre manda."""
    try:
        with open(MODEL_FILE, encoding="utf-8") as f:
            return str(json.load(f).get("main") or "")
    except (OSError, ValueError, AttributeError):
        return ""


_RAM_MB = hardware.ram_total_mb()
_INSTALLED = _installed_model()
# Sin instalador ni MODEL_*: el mayor modelo que cabe en este equipo, con 14B como tope.
_MAIN = _INSTALLED or hardware.recommended_model(_RAM_MB, cap="qwen2.5-coder:14b")
# El instalador descarga UN modelo: usarlo en todos los roles evita pedir modelos ausentes
# y tener dos cargados a la vez.
_COMPRESS = _INSTALLED or ("qwen2.5-coder:7b" if _MAIN.endswith(":14b") else _MAIN)
_SMALL = _INSTALLED or "qwen2.5-coder:1.5b"

MODELS = {
    "code":      os.environ.get("MODEL_CODE",      _MAIN),
    "complete":  os.environ.get("MODEL_COMPLETE",  "qwen2.5-coder:1.5b"),  # autocompletado: rapido y ligero
    "agent":     os.environ.get("MODEL_AGENT",     _MAIN),
    "security":  os.environ.get("MODEL_SECURITY",  _MAIN),
    "chat":      os.environ.get("MODEL_CHAT",      _MAIN),
    "compress":  os.environ.get("MODEL_COMPRESS",  _COMPRESS),    # compresion: 7b es suficiente
    "draft":     os.environ.get("MODEL_DRAFT",     _SMALL),
}

# Context windows de modelos soportados
CONTEXT_WINDOWS_BY_MODEL: dict[str, int] = {
    "hermes3:8b":           8192,
    "qwen2.5-coder:7b":    32768,
    "qwen2.5-coder:14b":   32768,
    "qwen2.5-coder:32b":   32768,
    "qwen2.5-coder:1.5b":  32768,
    "phi4:14b":            16384,
    "deepseek-r1:14b":     32768,
    "qwen2.5:32b":         32768,
    "llama3.1:8b":          8192,
    "nomic-embed-text":     8192,
}

# Borrador + reescritura completa con el modelo grande. NO es speculative decoding: suma una
# generación entera en vez de ahorrarla, así que viene apagado. SPECULATIVE=true lo activa.
SPECULATIVE_ENABLED  = os.environ.get("SPECULATIVE", "false").lower() == "true"
SPECULATIVE_MIN_TOKENS = int(os.environ.get("SPECULATIVE_MIN_TOKENS", "300"))

# ── Offloading GPU + RAM ──────────────────────────────
# num_gpu = -1  → Ollama decide automáticamente (default: intenta todo en VRAM)
# num_gpu =  0  → CPU only (usa RAM, sin GPU)
# num_gpu = 25  → 25 capas en GPU, el resto en RAM (útil para 14B con 8GB VRAM)
# Recomendaciones por hardware:
#   8GB VRAM + 14B model  → NUM_GPU=25  (~6.5GB VRAM + ~4GB RAM)
#   8GB VRAM + 7B model   → NUM_GPU=-1  (entra completo)
#   sin GPU               → NUM_GPU=0
NUM_GPU = int(os.environ.get("OLLAMA_NUM_GPU", "-1"))

# Ventana de contexto local, la MISMA en chat, agente y crítico: Ollama recarga el modelo
# entero cada vez que cambia num_ctx, y sin enviarlo usa 4k en equipos con <24 GB de VRAM.
NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "0")) or hardware.recommended_num_ctx(_RAM_MB)

# Espera máxima de una respuesta local (segundos). En CPU un prompt largo tarda minutos.
OLLAMA_TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "600"))

# Tiempo que Ollama mantiene el modelo cargado en memoria (segundos, -1 = siempre)
# Útil cuando tienes varios modelos: aumenta latencia del primero, elimina recargas
KEEP_ALIVE = int(os.environ.get("OLLAMA_KEEP_ALIVE", "300"))  # 5 minutos por defecto

# ── Servidor ──────────────────────────────────────────
HOST       = os.environ.get("SMARTORCH_HOST", "127.0.0.1")  # solo local; Docker/remoto lo cambian con SMARTORCH_HOST
PORT       = int(os.environ.get("SMARTORCH_PORT", "8080"))
DEFAULT_API_KEY = "smartorch-local-key"  # está en el código: solo vale si nadie más llega al puerto
API_KEY    = os.environ.get("SMARTORCH_API_KEY", DEFAULT_API_KEY)
# En Docker se escucha en 0.0.0.0 dentro del contenedor; lo que cuenta es dónde se publica el puerto.
PUBLISHED_HOST = os.environ.get("SMARTORCH_PUBLISHED_HOST", "").strip() or HOST


def exposure_error(host: str | None = None, key: str | None = None) -> str:
    """Motivo para no arrancar si el servidor queda accesible en red con la clave pública o sin clave ('' = bien)."""
    host = (PUBLISHED_HOST if host is None else host).strip().strip("[]").lower()
    key = (API_KEY if key is None else key).strip()
    if host in ("localhost", "::1") or host.startswith("127."):
        return ""
    if key and key != DEFAULT_API_KEY:
        return ""
    problem = "la API key por defecto, que es pública" if key else "ninguna API key"
    return (f"No arranco: el servidor quedaría accesible en la red ({host or 'todas las interfaces'}) con {problem}. "
            "Quien llegue al puerto podría leer y modificar tus proyectos.\n"
            "Genera una clave:  python -c \"import secrets; print(secrets.token_urlsafe(32))\"\n"
            "y ponla en SMARTORCH_API_KEY (y en el ajuste smartorch.apiKey de VS Code), o usa SMARTORCH_HOST=127.0.0.1.")

DEBUG      = os.environ.get("SMARTORCH_DEBUG", "false").lower() == "true"

# ── Límites de contexto ───────────────────────────────
# qwen2.5-coder:7b tiene 32k tokens — usamos ~20k chars (~5k tokens) para
# dejar margen a la respuesta. hermes3:8b tiene 8k — límite más conservador.
MAX_CONTEXT_CHARS  = int(os.environ.get("MAX_CONTEXT_CHARS",  "20000"))
MAX_TOKENS_OUT     = int(os.environ.get("MAX_TOKENS_OUT",     "3072"))
COMPRESS_THRESHOLD = int(os.environ.get("COMPRESS_THRESHOLD", "22000"))

# Contexto por modelo — respeta el límite real de cada uno
MODEL_CONTEXT_CHARS: dict[str, int] = {
    "hermes3:8b":          6000,   # 8k tokens → ~6k chars seguros
    "qwen2.5-coder:7b":   20000,   # 32k tokens → usamos ~20k chars
    "qwen2.5-coder:14b":  28000,   # 32k tokens → 28k chars seguros con 8GB VRAM
    "qwen2.5-coder:1.5b": 16000,
    "phi4:14b":           10000,
    "deepseek-r1:14b":    20000,
}

# ── Agente ────────────────────────────────────────────
AGENT_MAX_STEPS    = int(os.environ.get("AGENT_MAX_STEPS", "0"))  # 0 = usar el max_steps del esfuerzo
AGENT_WORK_DIR     = os.environ.get("AGENT_WORK_DIR", os.path.expanduser("~"))

CONTEXT_WINDOW_DEFAULT = 8192

# ── Cloud providers ───────────────────────────────────
# DeepSeek: api.deepseek.com/v1 — compatible con OpenAI
DEEPSEEK_API_KEY  = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
DEEPSEEK_MODEL    = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")

# OpenAI o cualquier API compatible (OpenRouter, etc.)
OPENAI_API_KEY  = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
OPENAI_MODEL    = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

# OpenCode Go (https://opencode.ai/console/go) — suscripción de $10/mes con modelos de
# coding incluidos (p. ej. glm-5.3-flash, kimi-k2.7-code). OpenCode exige a los coding
# agents: User-Agent propio (smartorch/<versión>) y un header `x-opencode-session`
# estable por conversación. La key se crea en Console → Account → Personal API keys.
OPENCODE_GO_API_KEY  = os.environ.get("OPENCODE_GO_API_KEY", "")
OPENCODE_GO_BASE_URL = os.environ.get("OPENCODE_GO_BASE_URL", "https://opencode.ai/inference/go/openai/v1")
OPENCODE_GO_MODEL    = os.environ.get("OPENCODE_GO_MODEL", "glm-5.3-flash")

# CLOUD_PROVIDER = auto | ollama | "<provider_id>" (p. ej. opencode-go, openrouter, groq…)
#   auto    → cloud solo cuando la carga supera el umbral
#   ollama  → siempre local
#   <id>    → siempre ese proveedor (debe existir en cloud_config.json → providers; ver /smartorch/cloud-config)
# "opencode" se acepta como alias de "opencode-go". Con keys por defecto (DEEPSEEK_API_KEY,
# OPENAI_API_KEY, OPENCODE_GO_API_KEY) se siembran proveedores en la primera ejecución.
CLOUD_PROVIDER = os.environ.get("CLOUD_PROVIDER", "auto")

# Umbrales de carga para activar fallback a cloud (porcentaje).
# CPU = promedio de ~30 s; RAM = memoria del sistema. VRAM: 101 = desactivado (el propio modelo ya la llena).
OFFLOAD_VRAM_PCT = int(os.environ.get("OFFLOAD_VRAM_PCT", "101"))
OFFLOAD_CPU_PCT  = int(os.environ.get("OFFLOAD_CPU_PCT", "90"))
OFFLOAD_RAM_PCT  = int(os.environ.get("OFFLOAD_RAM_PCT", "90"))


def model_context_window(model_name: str) -> int:
    base = (model_name.split(":")[0] + ":" + model_name.split(":")[1]) if ":" in model_name else model_name
    # La ventana útil es la que se le pide a Ollama, no la máxima del modelo.
    return min(CONTEXT_WINDOWS_BY_MODEL.get(base, NUM_CTX), NUM_CTX)
