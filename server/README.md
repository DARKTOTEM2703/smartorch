# SmartOrch — Local AI Orchestrator (servidor)

> Modelos pequeños. Contexto inteligente. Sin pagar. Sin corporaciones.

Servidor FastAPI de SmartOrch: convierte modelos locales pequeños (1.5B–14B) en un asistente de programación completo usando orquestación inteligente — RAG sobre tu código, self-critique, PRM, routing por tipo de tarea y agente con herramientas. Opcionalmente puede usar un proveedor cloud en modo híbrido o forzado.

**100% local por defecto. Sin telemetría.**

**Versión del servidor**: 3.1.2

---

## ¿Qué hace SmartOrch diferente?

| Herramienta | Modelo | Costo | Privacidad | RAG código |
|-------------|--------|-------|------------|------------|
| Claude / GPT | Grande (remoto) | $$$ | ❌ tu código sale | ❌ |
| Ollama solo | Pequeño (local) | Gratis | ✅ | ❌ manual |
| **SmartOrch** | Pequeño (local) | **Gratis** | **✅ local por defecto** | **✅ automático** |

### Técnicas aplicadas automáticamente

- **RAG (Retrieval-Augmented Generation)** — indexa tu proyecto e inyecta código relevante en cada pregunta
- **Self-critique + PRM** — un modelo draft (1.5b) revisa el resultado con rúbricas por tipo de tarea
- **Task Router** — código → modelo code-specialist, análisis → modelo agent
- **Context Compressor** — gestiona la ventana de contexto inteligentemente
- **File Watcher** — reindexa automáticamente cuando guardas cambios
- **Agente con herramientas** — edición de archivos, shell, web, tests y pentest, con niveles de aprobación (`ask`, `auto_edits`, `auto`, `readonly`)
- **Subagentes en paralelo** — `spawn_agents` lanza explorer/reviewer/tester (o roles propios en `.smartorch/agents/*.md`) con contexto aislado y solo lectura
- **Auditoría de seguridad** — SAST/secretos/dependencias/YARA/binarios y `platform_audit` (HTTP/TLS/DNS) siempre disponibles; nmap/gobuster/ffuf/sqlmap/nikto/nuclei solo con autorización

---

## Instalación rápida

### Requisitos
- Python 3.10+
- [Ollama](https://ollama.com) instalado con al menos un modelo

### Modelos recomendados
```bash
ollama pull qwen2.5-coder:14b    # 15 GB de RAM o más; con 10–14 GB usa :7b, con menos :1.5b
ollama pull qwen2.5-coder:1.5b   # autocompletado
```

### Instalar SmartOrch
```bash
cd server
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # Linux/macOS

pip install -e .                  # instala smartorch + dependencias
# o: pip install -r requirements.txt
```

> El servidor **sí tiene dependencias** (FastAPI, Uvicorn, ChromaDB, ONNX Runtime, scikit-learn, numpy). No usa PyTorch. La primera vez que indexa descarga el modelo de embeddings (~80 MB). El CLI es ligero (solo stdlib), pero el servidor no.

---

## Uso

### Inicio automático (recomendado)
```bash
python run.py                         # auto-detecta workspace abierto en VS Code
python run.py Z:\mi_proyecto          # workspace explícito
python run.py --reindex Z:\proyecto   # fuerza reindexado
python run.py --no-watch              # sin monitoreo de cambios
python run.py --no-rag                # solo TF-IDF, sin embeddings
```

También:
```bash
smartorch serve            # tras `pip install -e .`
uvicorn smartorch.api.server:app --port 8080   # servidor directo
```

### Indexar un proyecto manualmente
```bash
python index_project.py Z:\CYBERRANGE_V2
python index_project.py ~/mis_proyectos/webapp
```

### Web UI
Abre `http://localhost:8080/` en tu browser — chat, historial, métricas y configuración cloud.
La documentación interactiva de la API está en `http://localhost:8080/docs`.

### Modos de proveedor
```bash
smartorch modo                 # ver modo actual
smartorch modo local           # solo Ollama (default)
smartorch modo hibrido         # local; cloud solo si la máquina se satura
smartorch modo proveedor       # siempre el proveedor cloud activo
smartorch provider list        # proveedores configurados (keys enmascaradas)
```

Si el proveedor activo falla (key caída, límite, timeout), el servidor prueba el siguiente proveedor configurado y, si no queda ninguno, cae a Ollama local. Los proveedores sin key, base URL o modelo se omiten.

---

## Integrar con VS Code (Continue extension)

En `~/.continue/config.yaml`:
```yaml
name: SmartOrch Config
version: 1.0.0

models:
  - name: SmartOrch (Auto-Router)
    provider: openai
    model: qwen2.5-coder:14b
    apiBase: http://localhost:8080/v1
    apiKey: smartorch-local-key
    roles:
      - chat
      - agent

  - name: SmartOrch Code
    provider: openai
    model: qwen2.5-coder:14b
    apiBase: http://localhost:8080/v1
    apiKey: smartorch-local-key
    roles:
      - autocomplete
```

La extensión propia de SmartOrch (`extension/`) ya viene incluida en el repo y es la forma recomendada.

---

## Conectar desde otra máquina (red local / Tailscale)

```bash
# En la máquina con GPU (servidor). Con la key por defecto no arranca fuera de localhost
export SMARTORCH_API_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
SMARTORCH_HOST=0.0.0.0 python run.py Z:\mi_proyecto

# Desde laptop u otra máquina
curl http://192.168.1.14:8080/health
# o via Tailscale:
curl http://100.x.x.x:8080/health
```

Cualquier herramienta compatible con OpenAI API funciona apuntando a:
- **URL:** `http://<IP>:8080/v1`
- **API Key:** la que definiste en `SMARTORCH_API_KEY`

> El host por defecto es `127.0.0.1` (solo local). Para exponerlo en la red, define `SMARTORCH_HOST=0.0.0.0` y una `SMARTORCH_API_KEY` propia. En Docker, el puerto se publica solo en este equipo; para la red, `SMARTORCH_BIND=0.0.0.0`. Si arrancas con `uvicorn --host` directamente, esta comprobación no se aplica.
>
> Con la key por defecto, además, solo se aceptan peticiones con Host `localhost`, `127.0.0.1`, `[::1]` o los de `SMARTORCH_TRUSTED_HOSTS`, y desde un navegador solo las de la propia web del servidor.

## Avisos de dependencias sin versión corregida

Revisado con `pip-audit` el 2026-12-30; al no haber versión corregida reportada, no se fijan versiones:

| Paquete | Avisos | Nota |
|---|---|---|
| `chromadb` 1.5.9 | PYSEC-2026-311, 3813, 3814, 3815 | Afectan al servidor HTTP de Chroma; SmartOrch usa `PersistentClient` embebido |
| `orjson` 3.13.0 (transitiva) | PYSEC-2026-4403, 4404, 4405, 4406 | SmartOrch no la importa directamente; no se ha demostrado si el fallo es alcanzable |

---

## API endpoints

| Método | Endpoint | Descripción |
|--------|----------|-------------|
| GET | `/health` | Estado del servidor (sin auth) |
| GET | `/v1/models` | Lista de modelos (formato OpenAI) |
| POST | `/v1/chat/completions` | Chat principal (SSE opcional) |
| POST | `/v1/completions` | Completions legacy |
| POST | `/smartorch/agent/run` | Agente con herramientas (SSE) |
| GET | `/smartorch/conversations` | Historial de conversaciones |
| GET | `/smartorch/learning` | Estadísticas de aprendizaje |
| POST | `/smartorch/learning/export` | Exportar dataset JSONL |
| GET | `/smartorch/status` | Estado interno + índice |
| GET | `/smartorch/metrics` | Métricas de uso |
| GET | `/smartorch/providers/catalog` | Catálogo de proveedores cloud |
| GET/POST | `/smartorch/cloud-config` | Configuración cloud (UI) |

Autenticación: `Authorization: Bearer <SMARTORCH_API_KEY>` (default `smartorch-local-key`).

---

## Variables de entorno

```env
OLLAMA_URL=http://localhost:11434
MODEL_CODE=qwen2.5-coder:14b
MODEL_AGENT=qwen2.5-coder:14b
MODEL_CHAT=qwen2.5-coder:14b
MODEL_DRAFT=qwen2.5-coder:1.5b
MODEL_COMPRESS=qwen2.5-coder:7b
SMARTORCH_HOST=127.0.0.1
SMARTORCH_PORT=8080
SMARTORCH_API_KEY=smartorch-local-key
SMARTORCH_DATA_DIR=~/.smartorch
MAX_CONTEXT_CHARS=20000
CLOUD_PROVIDER=ollama
CLOUD_CONTEXT_TOKENS=65536
AGENT_MAX_STEPS=0
CLOUD_RETRIES=3
SMARTORCH_MAX_TOKENS_PER_TASK=2000000
SMARTORCH_MAX_TOKENS_PER_DAY=0
SMARTORCH_BUDGET_WARN_PCT=80
SMARTORCH_PENTEST_AUTHORIZED=0
```

Otras variables útiles: `OLLAMA_NUM_GPU` (-1 auto, 0 CPU), `OLLAMA_KEEP_ALIVE` (segundos), `OPENCODE_GO_API_KEY` / `OPENCODE_GO_BASE_URL` / `OPENCODE_GO_MODEL`, y las keys de los demás proveedores cloud (`OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY`…).

---

## Lenguajes soportados

Python, JavaScript, TypeScript, Go, Rust, Java, Kotlin, Scala, C/C++, C#, Ruby, PHP,
Swift, Dart, Lua, R, Elixir, Haskell, Shell/Bash, PowerShell, SQL, HTML, CSS/SCSS/Sass/Less,
Vue, Svelte, Astro, Markdown, YAML, JSON, TOML, XML, Terraform y más.

---

## Tests

```bash
python -m pytest tests/ -v                    # suite completa
python -m pytest tests/test_agent_loop.py -v  # un módulo
cd tests/benchmark && python runner.py        # benchmark de 10 tareas reales
```

---

## Filosofía

El desarrollo de software es arte y debe ser libre. Las herramientas de IA
no deberían estar monopolizadas por corporaciones ni costar suscripciones
mensuales. SmartOrch demuestra que modelos pequeños con orquestación
inteligente pueden rivalizar con modelos gigantes.

**Hecho por desarrolladores, para desarrolladores.**

---

## Contribuir

PR bienvenido. Issues bienvenidos. Forks bienvenidos.
Este proyecto es para la comunidad.

Licencia: MIT
