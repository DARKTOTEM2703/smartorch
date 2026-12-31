# SmartOrch

Asistente de programación local con IA — corre en tu hardware, con opción de proveedor cloud si tú lo activas.

> **Objetivo**: sacar más de modelos pequeños (1.5B–14B) con técnicas de software: self-critique, PRM, few-shot dinámico, structured reasoning y RAG de seguridad. No hay mediciones publicadas que los comparen con modelos grandes de la nube; para medir los tuyos usa `server/evals/run.py`.
>
> **Versiones**: servidor `3.1.2` · extensión VS Code `3.1.2`

---

## El problema

Usar un asistente de programación sin enviar el código a terceros, en el equipo que ya se tiene, y comprobando sus cambios con las pruebas del proyecto en lugar de confiar en la respuesta del modelo.

```mermaid
flowchart LR
  VS[Extensión VS Code] --> API
  CLI[CLI] --> AG
  WEB[Web] --> API[FastAPI + SSE]
  API --> AG[Agente]
  AG --> P{Permisos y aprobación}
  P --> T[Herramientas: archivos, shell, pruebas, web, MCP]
  AG --> R[(RAG de código y seguridad)]
  AG --> M[Ollama local]
  AG -. solo si se elige .-> C[Proveedor en la nube]
```

## Estado

| Área | Estado |
|---|---|
| Servidor, CLI, agente, extensión | Implementado y con pruebas automáticas (modelo simulado) |
| Extensión publicada | Página de soporte: [smartorch-vscode](https://github.com/DARKTOTEM2703/smartorch-vscode) |
| Calidad de las respuestas con modelos reales | Depende del modelo y del equipo; no verificada en esta revisión |
| Modo `auto` | Vuelve a pedir aprobación después de leer contenido no confiable (web, MCP, RAG o archivos), con los límites descritos en la sección del agente |

**Pruebas (30-dic-2026, Linux, Python 3.12):** servidor 755 pasan (CI); extensión 58/58; versiones sincronizadas. CI en GitHub Actions para Linux y Windows. No se ejecutó `install.py` completo (descarga modelos).

## Decisiones técnicas y seguridad

- **Local por defecto:** una clave de proveedor en el entorno no basta para enviar código a la nube.
- **La configuración del repositorio solo puede restringir:** un `allow` en `.smartorch/permissions.json` del proyecto se ignora.
- **Los servidores MCP de un proyecto piden aprobación** antes de ejecutar su comando.
- **Sin PyTorch:** embeddings con ONNX para reducir instalación y memoria.
- **Límite:** el agente ejecuta comandos en el equipo anfitrión; la aprobación y los permisos no son un aislamiento.

El desarrollo usó agentes de IA: 39 de los 137 commits previos a esta documentación llevan marca de coautoría.

## English summary

A local-first coding assistant (CLI, web and VS Code) on Ollama, with a tool-using agent that verifies edits against project tests, permission controls and optional cloud providers.

---

## Instalación rápida

```bash
python install.py
```

El wizard hace todo: crea el venv, instala dependencias, descarga el modelo, instala la extensión de VS Code y arranca el servidor en `http://localhost:8080`.

La extensión publicada no necesita este repositorio: trae el servidor y lo instala, con tu permiso, en `~/.smartorch-server`.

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

`install.py` elige por RAM total (≥46 GB → 32B · ≥15 → 14B · ≥10 → 7B · menos → 1.5B) y guarda la elección en `~/.smartorch/models.json`, que el servidor lee al arrancar. Las variables `MODEL_*` tienen prioridad.

El modelo instalado se usa en todos los roles (incluida la autocrítica): así solo hay uno en memoria.

Para gastar menos memoria con contextos largos, arranca Ollama con `OLLAMA_FLASH_ATTENTION=1` y `OLLAMA_KV_CACHE_TYPE=q8_0`. Comprueba la calidad con tu modelo: Ollama advierte que la familia Qwen2 puede ser más sensible.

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
| `hibrido`    | Local; usa cloud cuando la carga local se satura. Con `SMARTORCH_CLOUD_ON_FAIL=1`, también si el agente agota sus intentos con tests en rojo |
| `proveedor`  | Siempre usa el proveedor cloud marcado como activo          |

Si el proveedor activo falla (key caída, límite, timeout), SmartOrch prueba el siguiente proveedor configurado y, si no queda ninguno, cae a Ollama local. Los proveedores sin key, base URL o modelo se omiten.

Con un proveedor cloud, el presupuesto de contexto y el `%` de contexto usan la ventana del proveedor (DeepSeek V4 declara 1M; por defecto se limita a 65 536 tokens por coste) en vez del `num_ctx` local. Se puede afinar por proveedor con `context_window` en `cloud_config.json`, o globalmente con `CLOUD_CONTEXT_TOKENS`.

### Presupuesto y coste

- **Por tarea**: `SMARTORCH_MAX_TOKENS_PER_TASK` (default 2 000 000; `0` = sin límite). Al 80 % avisa en el chat y al 100 % se detiene con un mensaje claro.
- **Por día**: `SMARTORCH_MAX_TOKENS_PER_DAY` (default `0` = sin límite). Si se agota, SmartOrch deja de llamar al cloud.
- **Verlo en vivo**:
  - REPL: `/usage` (o `/cost`) imprime tokens de entrada/salida, llamadas, cache hits, coste estimado y límites.
  - API: `GET /smartorch/usage` incluye `budget` (límites y consumo de hoy), `providers` (tokens/cache por proveedor) y `context` (ventana efectiva y tope real; p. ej. DeepSeek declara 1M pero se usa 65 536).
- **Coste estimado**: se calcula si existe `~/.smartorch/pricing.json` (precios por 1M de tokens):

```json
{
  "deepseek-flash":  {"input": 0.28, "cached_input": 0.028, "output": 0.42},
  "deepseek-v4-pro": {"input": 0.55, "cached_input": 0.055, "output": 2.19}
}
```

Si no existe, el coste se muestra como `null` (no se inventan precios). El contexto **no** se dispara a 1M: `CLOUD_CONTEXT_TOKENS` (default 65 536) es el tope de coste; `context_window` en `cloud_config.json` lo puede subir explícitamente.

---

## Multi-agente (subagentes)

El agente principal puede lanzar subagentes con **contexto propio y solo lectura** mediante la herramienta `spawn_agents`. Si pides varios a la vez, **corren en paralelo** (máximo 4) y solo devuelven un resumen al agente principal, sin llenar su contexto.

| Rol | Para qué |
|---|---|
| `explorer` | Investigar el código y devolver rutas/hallazgos |
| `reviewer` | Revisar bugs, riesgos y seguridad con prioridades |
| `tester` | Localizar tests y explicar qué cubren y qué falta |
| `security` | Auditoría defensiva: SAST, secretos, dependencias, YARA y binarios |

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

> Aprobaciones del agente (`smartorch agent "tarea" --approval …`): `ask` (default: pregunta), `auto_edits` (edita archivos sin preguntar), `auto` (edita, ejecuta comandos y consulta web sin preguntar mientras no lea contenido no confiable; ver abajo. Los comandos destructivos conocidos se bloquean) y `readonly` (solo lectura). El timeout de aprobación es de 90 s (`AGENT_APPROVAL_TIMEOUT`).

**Modo `auto` y contenido no confiable.** Una página, un archivo o un documento pueden traer instrucciones escritas para el modelo. El agente marca ese contenido como no confiable y, en `auto`, vuelve a pedir aprobación según lo que haya leído en la tarea:

| Leyó | Pide aprobación para | Sigue sin preguntar |
|---|---|---|
| Nada | — | Ediciones, comandos, tests, consultas web |
| Archivos del proyecto (incluye `AGENTS.md`/`CLAUDE.md`/`SMARTORCH.md`, skills, adjuntos y salida de comandos) | Salida a internet, MCP, `web_inspect`, comandos que no sean de verificación y escrituras en lo que se ejecuta solo (`.vscode/`, `.github/`, `.husky/`, `.githooks/`, `.devcontainer/`, `.envrc`, `conftest.py`, `package.json`, `Makefile`, `setup.py`, `build.rs` y configuraciones `.js` de ESLint y Prettier) | Las demás ediciones, `run_tests`, `diagnostics_exec` y comandos de verificación (`pytest`, `npm test`, `ruff`, `git status/diff/log`…, sin rutas fuera del proyecto ni redirecciones) |
| Web, `web_inspect`, MCP, escaneos de red, comandos que salen a internet o RAG de seguridad | Comandos, tests, escrituras, salida a internet y MCP | Lectura |

`web_inspect` pide aprobación en cualquier modo una vez leído algo de lo anterior. En `auto_edits`, además, se pregunta antes de escribir en `.vscode/`, `.github/`, `.husky/`, `.githooks/`, `.devcontainer/` o `.envrc`. En un proyecto con archivo de instrucciones esto aplica desde el primer paso. Para autorizar un grupo sin preguntas, usa un `allow` propio (no del repositorio), p. ej. `SMARTORCH_PERMISSIONS='{"bash":"allow"}'`; vale en todos los modos. Límites: tras leer solo archivos del proyecto, los tests se ejecutan sin preguntar y corren el código que el agente acaba de editar; en un repositorio ajeno usa `ask`. La marca no pasa a la siguiente petición de la conversación.

`web_fetch` y `web_inspect` resuelven el nombre una sola vez y se conectan a la IP validada (contra DNS rebinding). Si hay un proxy HTTP/HTTPS configurado, `web_fetch` depende de la resolución del proxy.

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
| **Self-critique**        | Evalúa la solución con rúbricas por tipo de tarea, solo si los tests no la han demostrado ya |
| **Herramientas bajo demanda** | El agente local recibe solo las herramientas que la petición necesita; si pide otra permitida, se le entrega |
| **Contexto único**       | Todas las llamadas locales usan el mismo `num_ctx`: Ollama no recarga el modelo |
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

## Ciberseguridad

**Defensivas — siempre disponibles** (no requieren `--pentest` ni autorización):

| Herramienta | Qué hace |
|---|---|
| `sast_scan` | Análisis estático Python (bandit) |
| `secret_scan` | Busca API keys, tokens y contraseñas hardcodeadas |
| `dep_audit` | Vulnerabilidades en dependencias Python/npm |
| `yara_scan` | Escanea archivos con una regla YARA |
| `binary_info` / `binary_strings` | Tipo, entropía, magic bytes y strings de un binario |
| `platform_audit` | Auditoría pasiva de plataformas: HTTP, cabeceras, cookies, TLS (certificado/protocolo) y DNS (A/AAAA/PTR) |
| `trivy_scan` | Vulnerabilidades en filesystem, imágenes de contenedor o IaC (necesita `trivy`) |

**Ofensivas — requieren autorización explícita** (ver sección de pentesting): `nmap_scan`, `gobuster_scan`, `ffuf_scan`, `sqlmap_scan`, `nikto_scan`, `nuclei_scan`.

Ejemplos:

```text
audita la plataforma https://midominio.com
haz un SAST y audita las dependencias
escanea la imagen alpine:latest con trivy
lanza un subagente security y otro reviewer en paralelo
```

`platform_audit` no explota nada: solo consulta lo que el servidor publica. Bloquea destinos link-local (`169.254.0.0/16`) para que no se puedan leer metadatos cloud.

Instalación de las herramientas externas:

```powershell
pip install bandit pip-audit sqlmap
winget install aquasecurity.trivy
# nuclei (Go):
go install github.com/projectdiscovery/nuclei/v3/cmd/nuclei@latest
```

`GET /smartorch/security/status` muestra el estado del RAG de seguridad y **qué binarios están instalados** (`pentest_binaries`). Si falta uno, la herramienta devuelve el comando de instalación sugerido.

> `dep_audit` usa `pip-audit` y `npm audit`, que consultan bases públicas de vulnerabilidades enviando **solo nombres de dependencias**, no tu código. `sast_scan` requiere `bandit`, `secret_scan` es 100 % local.

---

## Pentesting (modo `--pentest`)

SmartOrch incluye herramientas de pentesting. **Requieren autorización explícita y verificable**:

```bash
# CLI: pregunta una vez y confirma que tienes autorización escrita
smartorch agent "escanear 192.168.1.10" --pentest

# Automatización/CI: confirma sin prompt
smartorch agent "escanear 192.168.1.10" --pentest --pentest-authorized
# o exporta SMARTORCH_PENTEST_AUTHORIZED=1

# El comando /pentest del REPL es una guía (no ejecuta herramientas)
/pentest notas.md
```

En la web, activar el toggle de pentest pide confirmación. La API rechaza la petición con **403** si `pentest=true` y no hay confirmación ni `SMARTORCH_PENTEST_AUTHORIZED=1`.

Herramientas disponibles: `nmap_scan`, `gobuster_scan`, `ffuf_scan`, `sqlmap_scan`, `nikto_scan`.

El parámetro `flags` solo admite una lista cerrada de opciones por herramienta (`_SCAN_FLAGS` en `server/smartorch/agent/tools.py`): nada que escriba archivos, cargue configuración o scripts por ruta. Para un informe en disco, pide `security_report`. `sqlmap` sigue guardando sus sesiones en su carpeta propia (`~/.local/share/sqlmap`).

> **Uso ético**: solo para entornos controlados, CTF, laboratorios propios o engagements con permiso escrito. SmartOrch registra las llamadas de herramientas en `~/.smartorch/agent-audit.log`; no incluye exploits ni payloads destructivos por defecto. Nunca las uses contra sistemas sin autorización del propietario.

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

## Servidores MCP

El agente usa las herramientas de los servidores MCP (stdio) definidos en `.smartorch/mcp.json` del proyecto:

```json
{"mcpServers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]}}}
```

- **Permiso para arrancar:** si `mcp.json` ya venía en el proyecto, el agente pregunta antes de ejecutar su comando. La aprobación se guarda en `~/.smartorch/mcp_trust.json` y se vuelve a pedir si el comando cambia. Los que añades tú desde VS Code ya cuentan como aprobados.
- **Permiso para usar:** cada llamada pide aprobación, salvo en modo `auto` (antes de leer contenido no confiable) o con `"mcp": "allow"` en `.smartorch/permissions.json`. En modo plan y solo lectura no se ofrecen.
- **Límites:** con un modelo local se ofrecen como máximo 8 herramientas, las más parecidas a la petición. Lo que cambie una herramienta MCP no se puede deshacer con `smartorch undo`. Los subagentes no las usan.

---

## Variables de entorno

| Variable              | Descripción                           | Default                        |
|-----------------------|---------------------------------------|--------------------------------|
| `SMARTORCH_DATA_DIR`  | Carpeta de datos (historial, RAG)     | `~/.smartorch`                 |
| `SMARTORCH_TRUSTED_HOSTS` | Nombres de Host extra (separados por coma) que se aceptan con la key por defecto | — |
| `SMARTORCH_HOST`      | Host de escucha                       | `127.0.0.1`                    |
| `SMARTORCH_PORT`      | Puerto del servidor                   | `8080`                         |
| `SMARTORCH_API_KEY`   | Key de la API (Bearer). Obligatorio cambiarla si `SMARTORCH_HOST` no es local: con la de por defecto el servidor no arranca | `smartorch-local-key` |
| `SMARTORCH_CLOUD_ON_FAIL` | `1` = en modo híbrido, usar la nube si el agente local agota sus intentos y los tests siguen fallando | `0` |
| `SMARTORCH_MCP_TIMEOUT` | Espera máxima de un servidor MCP (s) | `60` |
| `OLLAMA_URL`          | URL de Ollama                         | `http://localhost:11434`       |
| `OLLAMA_NUM_GPU`      | Capas en GPU (-1 = auto, 0 = CPU)     | `-1`                           |
| `OLLAMA_KEEP_ALIVE`   | Segundos con el modelo cargado        | `300`                          |
| `OLLAMA_NUM_CTX`      | Contexto de todas las llamadas locales | `8192` con <12 GB de RAM, si no `12288` |
| `OLLAMA_TIMEOUT`      | Espera máxima de una respuesta local (s) | `600`                       |
| `CACHE_TTL`           | Validez de la caché de respuestas (s) | `900`                          |
| `SMARTORCH_EXTRA_PASSES` | `1` = pasadas previas (scratchpad, ensemble, borrador) | `0`        |
| `SPECULATIVE`         | `true` = borrador + reescritura en el chat | `false`                   |
| `CLOUD_PROVIDER`      | `ollama` \| `auto` \| `<provider_id>`. Una key de proveedor en el entorno no activa la nube por sí sola | `ollama` |
| `CLOUD_CONTEXT_TOKENS` | Contexto asumido para proveedores cloud sin `context_window` | `65536`        |
| `AGENT_MAX_STEPS`     | Tope de pasos del agente (`0` = el del esfuerzo) | `0`                 |
| `CLOUD_RETRIES`       | Reintentos ante 429/5xx/timeout de la API cloud | `3`               |
| `SMARTORCH_MAX_TOKENS_PER_TASK` | Tope de tokens por ejecución del agente (`0` = sin límite) | `2000000` |
| `SMARTORCH_MAX_TOKENS_PER_DAY`  | Tope de tokens cloud por día (`0` = sin límite) | `0`       |
| `SMARTORCH_BUDGET_WARN_PCT`     | Aviso al alcanzar este % del presupuesto de tarea | `80`  |
| `MODEL_CODE` / `MODEL_AGENT` / `MODEL_CHAT` | Modelos por rol | el de `models.json`, o según la RAM (máx. 14B) |
| `MODEL_COMPRESS` / `MODEL_DRAFT`            | Compresión / draft             | el de `models.json`, o `7b` / `1.5b` |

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

### Publicar la extensión

1. Sube la versión en `extension/package.json` y donde pida `python scripts/check_versions.py`, y fusiona a `main` con el CI en verde.
2. Empuja el tag: `git tag -a v3.1.2 origin/main -m "SmartOrch 3.1.2" && git push origin v3.1.2`. `release.yml` corre las pruebas y empaqueta en un job sin secretos, y publica en los dos registros desde otro. Una versión publicada no se puede reemplazar.

| Registro | Qué necesita |
|---|---|
| VS Code Marketplace | Política de [Trusted Publishing](https://marketplace.visualstudio.com/manage) para `release.yml`, sin token |
| Open VSX | Secreto `OVSX_PAT` ([crear token](https://open-vsx.org/user-settings/tokens)): `gh secret set OVSX_PAT` |

Para publicar a mano, con `VSCE_PAT` y `OVSX_PAT` en el entorno: `cd extension && npm run publish` (o `publish:vsce` / `publish:ovsx`).

Open VSX pide firmar una sola vez el Publisher Agreement: crea una cuenta en https://accounts.eclipse.org/user/register con tu usuario de GitHub, conéctala en https://open-vsx.org/user-settings/profile con **Log in with Eclipse** y pulsa **Show Publisher Agreement → Agree**.
