# SmartOrch

Asistente de programación local con IA — corre en tu hardware, con opción de proveedor cloud si tú lo activas.

> **Objetivo**: que modelos pequeños (1.5B–14B) rindan como Opus/Sonnet mediante técnicas de software: self-critique, PRM, few-shot dinámico, structured reasoning y RAG de seguridad.
>
> **Versiones**: servidor `3.0.2` · extensión VS Code `3.0.2`

---

## Instalación rápida

```bash
python install.py
```

El wizard hace todo: crea el venv, instala dependencias, descarga el modelo, instala la extensión de VS Code y arranca el servidor en `http://localhost:8080`.

### Opciones

```bash
python install.py --model qwen2.5-coder:7b   # elige modelo según tu VRAM
python install.py --auto                      # sin preguntas (usa defaults)
python install.py --no-vscode                 # solo servidor, sin extensión
python install.py --no-server                 # instalar todo sin arrancar el servidor
```

---

## Requisitos

| Componente   | Versión mínima       |
|-------------|----------------------|
| Python       | 3.10+               |
| Ollama       | 0.3+                |
| VS Code      | 1.85+ (opcional)    |

---

## Modelos recomendados por hardware

| VRAM     | Modelo recomendado         | Notas                          |
|----------|----------------------------|--------------------------------|
| 4–6 GB   | `qwen2.5-coder:7b`         | Buen balance velocidad/calidad |
| 8 GB     | `qwen2.5-coder:14b`        | Calidad alta (RTX 2070/3070)   |
| 16+ GB   | `qwen2.5-coder:32b`        | Máxima calidad                 |
| CPU only | `qwen2.5-coder:1.5b`       | Lento pero funciona            |

El sistema usa automáticamente un modelo draft (1.5b) para self-critique y PRM, independiente del modelo principal.

---

## Uso

### CLI (terminal)

```bash
# Tras `pip install -e server/` el comando `smartorch` queda en el PATH:
smartorch                       # REPL interactivo
smartorch serve                 # inicia el servidor SmartOrch
smartorch modo                  # ver el modo: local | hibrido | proveedor
smartorch modo local            # solo Ollama — nada sale de tu máquina
smartorch modo hibrido          # local; cloud solo si tu máquina se satura
smartorch modo proveedor        # siempre usa el proveedor cloud activo
smartorch provider list         # proveedores configurados (keys enmascaradas) + modo
smartorch agent "tarea" --max-steps 30   # agente con tope de pasos explícito

# La app también funciona sin instalar el paquete:
cd server
.venv\Scripts\python -m smartorch.cli       # Windows
.venv/bin/python -m smartorch.cli           # Linux/macOS
```

### Extensión VS Code

1. Abre un proyecto en VS Code
2. `Ctrl+Shift+P` → **SmartOrch: Abrir chat** (también `Ctrl+Shift+L`)
3. Escribe tu tarea en lenguaje natural

Atajos: `Ctrl+Shift+L` abrir chat · `Ctrl+Alt+E` explicar código · `Ctrl+Alt+R` code review.
El comando **SmartOrch: Modo de proveedor** (palette) cambia entre Local / Híbrido / Proveedor, y el status bar muestra el modo actual.

### Servidor web

```
http://localhost:8080/          # chat web
http://localhost:8080/docs      # documentación interactiva de la API (Swagger)
```

---

## Modos de proveedor

SmartOrch puede trabajar en tres modos, visibles y elegibles desde la web (modal de Configuración cloud), la CLI (`smartorch modo`) y VS Code (comando «SmartOrch: Modo de proveedor»):

| Modo         | Comportamiento                                              |
|--------------|-------------------------------------------------------------|
| `local`      | Solo Ollama — nada sale de tu máquina (default)             |
| `hibrido`    | Local; usa cloud solo cuando la carga local se satura       |
| `proveedor`  | Siempre usa el proveedor cloud marcado como activo          |

Si el proveedor activo falla (key caída, límite, timeout), SmartOrch prueba el siguiente proveedor configurado y, si no queda ninguno, cae a Ollama local. Los proveedores sin key, base URL o modelo se omiten.

Con un proveedor cloud, el presupuesto de contexto y el `%` de contexto usan la ventana del proveedor (64k–128k tokens) en vez del `num_ctx` local. Se puede afinar por proveedor con `context_window` en `cloud_config.json`, o globalmente con `CLOUD_CONTEXT_TOKENS`.

---

## Multi-agente (subagentes)

El agente principal puede lanzar subagentes con **contexto propio y solo lectura** mediante la herramienta `spawn_agents`. Si pides varios a la vez, **corren en paralelo** (máximo 4) y solo devuelven un resumen al agente principal, sin llenar su contexto.

| Rol | Para qué |
|---|---|
| `explorer` | Investigar el código y devolver rutas/hallazgos |
| `reviewer` | Revisar bugs, riesgos y seguridad con prioridades |
| `tester` | Localizar tests y explicar qué cubren y qué falta |

Puedes definir tus propios roles en `.smartorch/agents/*.md` (o `.agents/agents/*.md`):

```markdown
---
name: security
description: Revisa riesgos de seguridad
tools: read_file, search_text, symbol_context
model: qwen2.5-coder:14b
max_steps: 8
---
Eres un revisor de seguridad de {name}. {overview}
Busca inyecciones, secretos expuestos y validación de entrada.
```

El agente principal los invoca solo (o tú puedes pedirlo: «investiga esto en paralelo con un explorer y un reviewer»). Los subagentes nunca editan archivos ni ejecutan comandos: el lock del workspace sigue garantizando un solo escritor.

---

## Comandos del REPL

```bash
smartorch          # o python -m smartorch.cli
```

Conversación y agente:

| Comando         | Descripción                                    |
|-----------------|------------------------------------------------|
| `/agent <t>`    | Agente con herramientas (pide aprobación para editar/ejecutar) |
| `/plan <t>`     | Investigar y proponer un plan, sin modificar nada |
| `/effort <n>`   | Esfuerzo: `rapido`, `normal` o `maximo`        |
| `/list`         | Conversaciones guardadas (web · CLI · editor)  |
| `/resume [id]`  | Retomar una conversación (la última si no hay id) |
| `/open`         | Abrir esta conversación en la web              |
| `/history`      | Mensajes de esta conversación                  |
| `/clear`        | Nueva conversación                             |
| `/exit`         | Salir                                          |

> Aprobaciones del agente (`smartorch agent "tarea" --approval …`): `ask` (default: pregunta), `auto_edits` (edita archivos sin preguntar), `auto` (edita, ejecuta comandos y consulta web sin preguntar; los comandos destructivos conocidos se bloquean) y `readonly` (solo lectura). El timeout de aprobación es de 90 s (`AGENT_APPROVAL_TIMEOUT`).

Utilidad:

| Comando         | Descripción                                    |
|-----------------|------------------------------------------------|
| `/status`       | Estado del servidor y métricas                 |
| `/learn`        | Estadísticas de aprendizaje acumulado          |
| `/export`       | Exportar dataset JSONL (Alpaca, para LoRA)     |
| `/rag-index`    | Indexar RAG de seguridad (HackTricks + PayloadsAllTheThings) |
| `/rag-status`   | Estado del RAG de seguridad                    |
| `/reconectar`   | Comprobar Ollama y, si está apagado, iniciarlo |
| `/help`         | Mostrar la ayuda                               |

Comandos de tarea — aceptan un archivo o texto pegado (termina con `EOF` en línea sola):

| Comando           | Descripción                       |
|-------------------|-----------------------------------|
| `/explain <f>`    | Explicar código                   |
| `/refactor <f>`   | Refactorizar (SOLID/DRY)          |
| `/solid <f>`      | Aplicar principios SOLID/DRY      |
| `/review <f>`     | Code review exhaustivo            |
| `/test <f>`       | Generar tests unitarios           |
| `/doc <f>`        | Generar documentación             |
| `/optimize <f>`   | Optimizar rendimiento             |
| `/yara <f>`       | Generar regla YARA                |
| `/sigma <f>`      | Generar regla Sigma               |
| `/c2 <f>`         | Analizar código C2/malware        |
| `/pentest <f>`    | Guía de pentest                   |
| `/web <f>`        | Feature web (React/FastAPI/Vue)   |
| `/mobile <f>`     | Feature mobile (Flutter/RN)       |

> Nota: no existe `/maximo` — el esfuerzo máximo se activa con `/effort maximo` (self-critique + PRM + reintentos).

---

## Arquitectura

```
smartorch-project/
├── install.py              ← wizard de instalación
├── server/
│   └── smartorch/
│       ├── api/server.py   ← FastAPI + SSE (web UI en /, API en /v1 y /smartorch)
│       ├── ui/static/      ← web UI (chat, métricas, configuración cloud)
│       ├── agent/
│       │   ├── loop.py     ← agente principal (tool calling nativo)
│       │   ├── tools.py    ← herramientas (edit, web, pentest...)
│       │   └── failure.py  ← memoria de errores y estrategias de fix
│       ├── core/
│       │   ├── critique.py ← self-critique + PRM (modelo draft)
│       │   ├── learning.py ← few-shot dinámico + export dataset
│       │   ├── router.py   ← clasificador de tareas
│       │   ├── effort.py   ← niveles de esfuerzo
│       │   ├── providers.py      ← routing multi-proveedor (local/cloud)
│       │   └── cloud_settings.py ← catálogo cloud + config desde la UI
│       ├── rag/            ← código (TF-IDF/ChromaDB) y seguridad (HackTricks)
│       └── security/       ← SAST, secretos, deps, YARA, binarios
└── extension/              ← extensión VS Code
```

### Técnicas de optimización activas

| Técnica                  | Descripción                                              |
|--------------------------|----------------------------------------------------------|
| **Self-critique**        | El modelo 1.5b evalúa la solución con rúbricas por tipo de tarea |
| **PRM**                  | En bugfixes difíciles compara candidatos y elige el mejor |
| **Structured reasoning** | Prompts estructurados fuerzan causa-raíz → cambio mínimo |
| **Few-shot dinámico**    | Inyecta ejemplos similares exitosos del historial         |
| **Esfuerzo adaptativo**  | Detecta complejidad y ajusta reintentos automáticamente  |
| **Context compressor**   | Comprime conversaciones largas sin perder contexto clave |
| **Router inteligente**   | Clasifica la tarea para usar el modo y herramientas correctas |
| **Thinking visible**     | El razonamiento del modelo (p. ej. DeepSeek R1) se muestra plegado en web y VS Code |
| **Fallback de proveedores** | Si el proveedor cloud activo falla, se prueba el siguiente configurado y, si no hay, Ollama local |
| **Cancelación inmediata** | El botón Detener interrumpe la tarea y las esperas de aprobación |
| **Lock por workspace**   | Una sola ejecución del agente por proyecto (evita carreras entre web/CLI/VS Code) |
| **Subagentes en paralelo** | `spawn_agents` lanza explorer/reviewer/tester (o roles propios) con contexto aislado |
| **Reintentos cloud**     | Backoff exponencial + jitter en 429/5xx/timeout, respetando `Retry-After` |
| **Anti-hallucination**   | Verifica que funciones/clases existan antes de editarlas  |
| **Error pattern memory** | Registra el tipo de error y la estrategia de fix que funcionó |

---

## Pentesting (modo `--pentest`)

SmartOrch incluye herramientas de pentesting. Requieren autorización explícita:

```bash
smartorch agent "escanear 192.168.1.10" --pentest
# o en el REPL:
/pentest notas.md
```

Herramientas disponibles: `nmap_scan`, `gobuster_scan`, `ffuf_scan`, `sqlmap_scan`, `nikto_scan`.

> **Uso ético**: estas herramientas son para entornos controlados, CTF, laboratorios propios o engagements autorizados. Nunca las uses contra sistemas sin permiso escrito del propietario.

---

## Machine learning

### Cómo aprende SmartOrch

Cada solución exitosa se guarda en `~/.smartorch/learning.db`. En sesiones futuras, el sistema inyecta automáticamente los 2 ejemplos más similares como few-shot.

### Exportar para fine-tuning

```bash
# En el REPL:
/export

# O via API:
curl -X POST http://localhost:8080/smartorch/learning/export \
  -H "Authorization: Bearer smartorch-local-key"
```

Genera un archivo `finetune_dataset.jsonl` en formato Alpaca, listo para usar con [unsloth](https://github.com/unslothai/unsloth) o cualquier framework de LoRA.

---

## OpenCode Go (opcional) — modelos de coding incluidos por $10/mes

SmartOrch puede usar [OpenCode Go](https://opencode.ai/console/go) como proveedor cloud: suscripción de **$10/mes** con modelos de coding incluidos (p. ej. `glm-5.3-flash`, `kimi-k2.7-code`, `deepseek-v4.1-flash`). OpenCode exige a los coding agents dos cosas, y SmartOrch las envía automáticamente:

- **User-Agent propio**: `smartorch/<versión>`
- **`x-opencode-session`**: ID estable por conversación (el `conversation_id` del historial; si no hay, uno por proceso con prefijo `ses_`)

### Configuración

1. Crea la key en la [Console](https://opencode.ai/console) → **Account → Personal API keys → Add API key** (formato `oc_sk_...`).
2. Suscríbete a Go (o usa saldo pay-as-you-go).
3. En SmartOrch:
   - **Web UI**: Configuración cloud (icono en la barra superior) → **Agregar proveedor → OpenCode Go** → pega la key (`oc_sk_...`), elige el modelo con **↻ Modelos** y marca ese proveedor como activo (el radio de la fila). Con `smartorch modo proveedor` SmartOrch lo usará siempre.
   - **Variables de entorno** (siembra el proveedor `opencode-go` en la primera ejecución):

```bash
CLOUD_PROVIDER=opencode-go        # o "auto": cloud solo cuando la carga local se satura
OPENCODE_GO_API_KEY=oc_sk_tu_key
OPENCODE_GO_BASE_URL=https://opencode.ai/inference/go/openai/v1
OPENCODE_GO_MODEL=glm-5.3-flash   # o kimi-k2.7-code, deepseek-v4.1-flash, ...
```

> **Nota**: los modelos free de Console (Pulse Alpha Free, Big Pickle…) solo funcionan dentro de OpenCode; desde otros clientes responden HTTP 403. Go y pay-as-you-go sí están pensados para coding agents externos.

> **Privacidad**: al activar Go/pay-as-you-go tu código sale de la máquina; el RAG local queda igual, pero los prompts del agente se envían a opencode.ai. El modo `local` desactiva por completo cualquier salida a la nube.

---

## API

El servidor expone una API REST + SSE (formato OpenAI en `/v1`). Todas las rutas (menos `/health`) requieren `Authorization: Bearer <SMARTORCH_API_KEY>`:

```
GET  /health                      # estado del servidor (sin auth)
GET  /v1/models                   # modelos (formato OpenAI)
POST /v1/chat/completions         # chat (SSE streaming opcional)
POST /v1/completions              # completions legacy
POST /smartorch/agent/run         # agente con herramientas (SSE)
GET  /smartorch/conversations     # historial de conversaciones (web · CLI · editor)
GET  /smartorch/learning          # estadísticas de aprendizaje
POST /smartorch/learning/export   # exportar dataset JSONL
GET  /smartorch/status            # estado interno + índice
GET  /smartorch/metrics           # métricas de uso del servidor
```

Ejemplo:

```bash
curl -X POST http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer smartorch-local-key" \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "hola"}]}'
```

Documentación interactiva completa: `http://localhost:8080/docs`

---

## Variables de entorno

| Variable              | Descripción                           | Default                        |
|-----------------------|---------------------------------------|--------------------------------|
| `SMARTORCH_DATA_DIR`  | Carpeta de datos (historial, RAG)     | `~/.smartorch`                 |
| `SMARTORCH_HOST`      | Host de escucha                       | `127.0.0.1`                    |
| `SMARTORCH_PORT`      | Puerto del servidor                   | `8080`                         |
| `SMARTORCH_API_KEY`   | Key de la API (Bearer)                | `smartorch-local-key`          |
| `OLLAMA_URL`          | URL de Ollama                         | `http://localhost:11434`       |
| `OLLAMA_NUM_GPU`      | Capas en GPU (-1 = auto, 0 = CPU)     | `-1`                           |
| `OLLAMA_KEEP_ALIVE`   | Segundos con el modelo cargado        | `300`                          |
| `CLOUD_PROVIDER`      | `auto` \| `ollama` \| `<provider_id>` | `auto`                         |
| `CLOUD_CONTEXT_TOKENS` | Contexto asumido para proveedores cloud sin `context_window` | `65536`        |
| `AGENT_MAX_STEPS`     | Tope de pasos del agente (`0` = el del esfuerzo) | `0`                 |
| `CLOUD_RETRIES`       | Reintentos ante 429/5xx/timeout de la API cloud | `3`               |
| `MODEL_CODE` / `MODEL_AGENT` / `MODEL_CHAT` | Modelos por rol | `qwen2.5-coder:14b` |
| `MODEL_COMPRESS` / `MODEL_DRAFT`            | Compresión / draft             | `qwen2.5-coder:7b` / `1.5b` |

---

## Desarrollo

```bash
# Instalar en modo desarrollo
pip install -e "server/[dev]"

# Correr tests
cd server && python -m pytest tests/ -v

# Correr el servidor con recarga automática
cd server && uvicorn smartorch.api.server:app --reload --port 8080

# Reiniciar el servidor (Windows): para el proceso viejo y arranca el nuevo
powershell -ExecutionPolicy Bypass -File scripts\restart-smartorch.ps1
```
