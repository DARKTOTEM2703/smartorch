# Changelog

All notable changes to SmartOrch are documented here.

## [3.1.3] — 2026-12-31

### Al actualizar
- `POST /smartorch/cloud-config` rechaza (422) los umbrales `offload_*_pct` fuera de 1–101

### Fixed
- El mensaje se guarda al empezar la respuesta, en el chat en streaming y en el agente: detenerla y recargar ya no lo borra, y reintentar no lo duplica
- El contador de tokens incluye las tareas del agente
- En la interfaz web, una casilla de umbral vacía guardaba 0 % y desviaba todo al proveedor externo
- La búsqueda del historial trata `%` y `_` como texto, no como comodines

## [3.1.2] — 2026-12-30

### Al actualizar
- Con la API key por defecto, el servidor solo acepta peticiones con Host `localhost`, `127.0.0.1` o `[::1]` y, desde un navegador, solo de su propia web. Si entras con otro nombre (contenedor, proxy, reenvío de puertos), define `SMARTORCH_API_KEY` o añádelo a `SMARTORCH_TRUSTED_HOSTS`
- El agente pide aprobación para `web_inspect` después de leer archivos del proyecto o contenido externo

### Security
- Un comando de varias líneas ya no cuenta como comando de verificación, ni tampoco `git show/diff/log/blame` sobre un archivo sensible
- Validación de Host y Origin con la API key por defecto, y CORS ya no admite `vscode-webview://`
- En `auto_edits`, tras leer contenido no confiable, se pide aprobación para escribir en lo que el editor, git o la CI ejecutan solos; en `auto` se suman las configuraciones de ESLint y Prettier
- `web_inspect` ya no puede leer el propio servidor de SmartOrch (incluida la API key de `/smartorch/ui-config`), y esa ruta no entrega la key a otro origen de localhost
- `apply_patch`, `security_report` y `replace_in_files` respetan la protección de `.smartorch/`
- La salida de comandos y tests oculta los valores de variables de entorno con nombre de secreto
- `yara_scan` sobre una carpeta omite archivos sensibles y enlaces; `trivy_scan` solo acepta URLs para imagen o repositorio
- El contenido web ya no puede cerrar su propio bloque de "no confiable"
- El modo `auto` vuelve a pedir aprobación después de leer contenido no confiable: tras contenido externo, para comandos, escrituras y salida a internet; tras archivos del proyecto, para salida a internet y comandos que no sean de verificación
- `web_fetch` y `web_inspect` se conectan a la IP que validaron (DNS rebinding)
- Los escáneres de pentest solo aceptan una lista cerrada de opciones: ninguna escribe fuera del proyecto
- `is_safe_command` ahora se aplica (antes no se usaba) y ya no da por seguros `cat`, `npx`, variables de entorno ni rutas fuera del proyecto

### Fixed
- El RAG de seguridad usaba una ruta fija de Windows (`E:\\`); ahora usa `~/.smartorch/rag-security` o `SMARTORCH_SECURITY_RAG_DIR`

## [3.1.1] — 2026-12-28

### Al actualizar
- El modo por defecto pasa de Híbrido a Local. Si usabas la nube solo con una key en el entorno, elige el modo en la configuración o define `CLOUD_PROVIDER=auto`. Los modos ya guardados no cambian

### Security
- Una key de proveedor que ya estaba en el sistema (`OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENCODE_GO_API_KEY`) ya no basta para enviar código a la nube cuando el equipo se satura: hay que elegir el modo Híbrido o Proveedor
- Al quitar el proveedor forzado, o si `CLOUD_PROVIDER` pide uno sin key, SmartOrch se queda en Local en vez de usar otro proveedor

### Changed
- Los enlaces públicos (problemas, licencia, página) van a `smartorch-vscode`: el repositorio del código es privado y daban 404
- Página de la extensión más corta y sin anunciar entrenamiento de modelos: SmartOrch exporta los datos, no entrena

## [3.1.0] — 2026-12-28

### Al actualizar
- `smartorch.autoStart` se guarda por máquina: si lo tenías en el `.vscode/settings.json` de un proyecto, actívalo en tus ajustes de usuario
- Para abrir el servidor fuera de localhost hay que definir `SMARTORCH_API_KEY`: con la clave por defecto ya no arranca
- Las integraciones que leen `/smartorch/metrics`, `/smartorch/usage` o `/smartorch/cache` deben enviar la API key

### Security
- El servidor ya no imprime la API key propia al arrancar
- El agente tampoco puede escribir en `.git` ni `.smartorch` con otras grafías (`.GIT`, `.git.`), que en Windows y macOS abren la misma carpeta
- Extensión: el panel de configuración usa CSP, escapa lo que responden Ollama y el servidor, y solo puede descargar los modelos que muestra. Antes, un Ollama remoto malicioso podía ejecutar comandos en la terminal
- Extensión: las rutas con caracteres de shell (`$(...)`, comillas, `&`) se citan según la terminal en uso y ya no se ejecutan
- Los identificadores de conversación se codifican: un enlace con `../` ya no consulta otra ruta de la API
- Los archivos sensibles (`.env`, `credentials*`, llaves) y los enlaces simbólicos quedan fuera de las búsquedas, los análisis y los índices. `secret_scan` indica dónde está el secreto, sin mostrarlo (SO-06)
- La API key de un proveedor solo se envía al servidor para el que se guardó; al cambiar de servidor hay que volver a escribirla (SO-07)
- `cloud_config.json` solo lo puede leer su dueño (SO-08)
- La web y el panel de métricas usan CSP y no se pueden incrustar en otra página (SO-11)
- Los escaneos activos piden aprobación siempre, también en modo `auto` o con `bash: allow`
- El servidor no arranca fuera de localhost con la API key por defecto o vacía. `docker compose` publica el puerto solo en este equipo (`SMARTORCH_BIND` para cambiarlo)
- `docker compose` publica Ollama (11434) solo en este equipo: antes quedaba abierto a la red y Ollama no pide contraseña
- `/smartorch/metrics`, `/smartorch/usage` y `/smartorch/cache` piden la API key; el panel de métricas la envía
- Un `mcp.json` incluido en un proyecto ya no ejecuta su comando sin aprobación (antes bastaba con listar los servidores)
- El cliente MCP tiene tiempo máximo (`SMARTORCH_MCP_TIMEOUT`): un servidor mudo ya no cuelga el agente

### Added
- VS Code: la extensión trae el servidor y lo instala, con permiso, en `~/.smartorch-server`; al actualizar la extensión se actualiza también. Comando **Instalar o reparar el servidor**
- VS Code: al trabajar por SSH se puede elegir si el modelo corre en el equipo remoto o en la PC desde la que te conectas, y cuál de sus modelos usar
- Tests de la interfaz web y de los módulos de la extensión (`npm test` en `extension/`), y `scripts/check_versions.py`: el CI falla si la documentación y el código dicen versiones distintas
- **Aprovecha lo que el modelo ya acertó** (`agent/repair.py`): corrige rutas inexactas, módulos sin `.py` y comprobaciones mal citadas cuando solo hay un candidato posible; «editar» una función nueva que el usuario pidió la crea
- En preguntas, si el modelo repite búsquedas, se queda en blanco o agota los pasos, responde con lo que ya encontró
- Tras editar con tests en rojo, los tests se ejecutan de inmediato
- **Escalado a la nube por tests en rojo** (`SMARTORCH_CLOUD_ON_FAIL=1`, apagado): en modo híbrido, solo si el agente local agota sus intentos. Avisa antes de enviar código y nunca actúa en modo `local`
- **Herramientas MCP en el agente**: estaban configurables pero el bucle no se las daba al modelo. Cada llamada pide aprobación
- `evals/run.py`: 4 tareas de contraste (`HELD_OUT`) para comprobar si una mejora generaliza

### Changed
- El servidor ya no usa PyTorch: los embeddings corren en ONNX Runtime con el mismo modelo y los índices existentes siguen sirviendo. Una instalación limpia en Linux ocupa unos 700 MB y, con un proyecto indexado, el servidor usa unos 290 MB de RAM (antes unos 830). La primera vez que indexa descarga el modelo (~80 MB)
- Resumir una conversación larga usa el modelo ya cargado, en lugar de cargar además el 7B
- La extensión recomienda los modelos que el servidor va a pedir según la RAM del equipo, y ya no sugiere `nomic-embed-text`, `hermes3` ni `deepseek-r1`
- **Chat rediseñado** (web y VS Code, mismo código): cabecera de una línea con conexión, modelo y tokens; pasos del agente en una línea que se despliega; lista de archivos cambiados con su diff; controles en una sola fila
- En VS Code el chat usa los colores del tema activo (oscuro, claro y alto contraste); la web conserva su paleta
- Si el servidor se apaga, el chat lo dice, ofrece iniciarlo y conserva la conversación
- Las aprobaciones muestran cuánto tiempo queda y avisan si vencen; el diff ya no se abre solo
- Panel de métricas rediseñado: seis tarjetas en 3×2, un solo color de acento y aviso cuando no hay conexión
- Las llamadas que el modelo escribe como JSON en el texto se guardan como llamadas y no se muestran al usuario
- El agente local ofrece solo las herramientas que la petición necesita (12 en vez de 27 para un bugfix simple)
- Scratchpad, ensemble y borrador previos pasan a ser opcionales (`SMARTORCH_EXTRA_PASSES=1`); no se escribe un test TDD si ya hay uno que falla, ni se pide autocrítica con los tests en verde
- El borrador + reescritura del chat (`SPECULATIVE`) viene apagado: no era speculative decoding y costaba más
- `install.py` recomienda modelos más conservadores según la RAM
- `pytest` se instala con el servidor: el agente verifica sus cambios con los tests del proyecto

### Fixed
- El agente podía decir que los tests pasaron cuando no se habían ejecutado (por ejemplo, sin `pytest`), o que corrigió un archivo que no tocó. Ahora lo avisa al principio de la respuesta
- Si el proyecto no tiene entorno virtual, sus tests corren con el Python del sistema cuando tiene `pytest`: con el del servidor faltaban las librerías del proyecto
- El agente a veces terminaba con «voy a buscar…» sin hacerlo. Ahora da el paso anunciado; si el modelo insiste en solo anunciarlo, contesta con lo que ya encontró o avisa de que se quedó a medias
- El agente decía que algo no existe en el proyecto, o te pedía buscarlo, sin haber buscado. Ahora busca primero, y si aun así contesta sin buscar, lo avisa
- El resultado crudo de una herramienta (`<tool_response>…`) ya no aparece como respuesta
- Una pregunta como «¿dónde se configura el correo?» o «¿quién edita los precios?» se trataba como tarea de edición, y en modo automático el agente podía modificar archivos. Ahora solo busca y contesta; puede ejecutar comandos con tu aprobación si los necesita para responder
- `psutil` no se instalaba: sin él, el monitor de carga leía siempre 0 % y el modo híbrido nunca detectaba un equipo saturado
- `--no-rag` seguía generando embeddings al abrir un proyecto nuevo
- La configuración inicial daba por instalado un modelo si había otro del mismo nombre con distinta etiqueta
- El instalador decía «El servidor no respondió» aunque hubiera arrancado bien, y fallaba si aún no tenías Ollama. Ahora también respeta `OLLAMA_URL`
- En Docker faltaba `pytest`, con el que el agente verifica sus cambios
- Un historial o un índice dañados (por ejemplo, tras un apagón) ya no dejan el servidor a medias: se apartan con el sufijo `.dañado` y se empieza de nuevo
- Si el indexado de un proyecto falla o se interrumpe, se completa más tarde; antes el proyecto se quedaba sin búsqueda semántica
- Con Ollama apagado, el autocompletado responde 503 con el motivo, en lugar de un error 500 por cada tecla
- El mapa del proyecto no se actualizaba si la carpeta se abría por un enlace simbólico
- Extensión: al cambiar de servidor, en la configuración de Continue solo se actualizan los modelos de SmartOrch. Antes se reescribía la URL de todos los proveedores, incluido OpenAI
- `platform_audit`, `trivy_scan` y los escáneres de pentest se ejecutan de verdad, y la aprobación muestra qué se va a correr (SO-10)
- El servidor usa el modelo que eligió `install.py` (antes pedía siempre el 14B) y, sin instalador, uno que cabe en la RAM
- Mismo `num_ctx` en chat, agente y crítico: Ollama ya no recarga el modelo entre ellos ni recorta el chat a su contexto por defecto
- La caché de respuestas distingue proyecto, esfuerzo e historial, y caduca (`CACHE_TTL`)
- El timeout de lectura del agente se maneja como error, con mensaje claro; también el modelo no instalado (`OLLAMA_TIMEOUT`)
- El agente detecta cuando el modelo repite pasos sin avanzar: tras 3 pasos lo reorienta con el error y el archivo real, y si sigue igual 2 más, se detiene y lo dice. Si los tests que fallaban ya pasan, termina
- Al agotar los pasos se comprueban los tests antes de escalar: el escalado ya no deshace un arreglo correcto
- Repetir `run_tests` o una lectura después de editar ya no se bloquea como llamada repetida
- `edit_file` y `multi_replace` corrigen la sangría del reemplazo cuando el modelo la escribe mal en archivos Python
- `add_test` encuentra el módulo que define la función cuando el modelo indica uno equivocado
- `pip install server/` (también `-e`) vuelve a funcionar: el paquete apuntaba a un README y una licencia fuera de su carpeta y setuptools lo rechaza
- `smartorch serve` funciona instalado con pip: el arranque vive en `smartorch/serve.py` y `run.py` solo lo llama
- `smartorch status` muestra uptime, modelos, tokens y caché reales (leía campos que la API no devuelve) y sale con código 1 si el servidor no responde
- Los tests de flujo completo arrancan el servidor también con dependencias instaladas con `pip install --user`
- CI: el VSIX no se empaquetaba porque `dist/` no existe en una copia limpia

## [3.0.2] — 2026-11-03

### Added
- **Modo de aprobación `auto`**: el agente edita archivos y ejecuta comandos sin pedir confirmación (`--approval auto`, selector «Auto — edita y ejecuta comandos» en la web); los comandos destructivos conocidos (`rm`, `git clean`, `git reset --hard`, `del /s`…) se bloquean antes de ejecutarse
- **Tope de pasos configurable**: `AGENT_MAX_STEPS` (0 = el del esfuerzo) y `smartorch agent --max-steps N`; la API acepta `max_steps` en `/smartorch/agent/run`
- **Multi-agente**: herramienta `spawn_agents` con subagentes de solo lectura y contexto aislado (`explorer`, `reviewer`, `tester`), ejecución en paralelo (hasta 4) y roles personalizados en `.smartorch/agents/*.md`
- **Presupuesto de tokens**: `SMARTORCH_MAX_TOKENS_PER_TASK` (default 2M, aviso al 80 % y parada), `SMARTORCH_MAX_TOKENS_PER_DAY` (cloud) y coste estimado en `/smartorch/usage` leyendo `~/.smartorch/pricing.json`
- **Telemetría de uso fiable**: los tests usan un `SMARTORCH_DATA_DIR` temporal y ya no contaminan `failures.jsonl`; `/smartorch/usage` muestra `cached_tokens`, `cache_hit_pct` y llamadas por proveedor
- **Autorización de pentest**: `--pentest` pide confirmación (o `--pentest-authorized` / `SMARTORCH_PENTEST_AUTHORIZED=1`); la API responde 403 sin autorización y la web pide confirmar; las llamadas quedan en `agent-audit.log`
- **Herramientas de seguridad defensiva siempre disponibles**: `sast_scan`, `secret_scan`, `dep_audit`, `yara_scan`, `binary_info` y `binary_strings` ya no dependen de `--pentest`; las ofensivas siguen requiriendo autorización
- **Subagente `security`** para auditorías defensivas en paralelo y `pentest_binaries` en `/smartorch/security/status` con el estado/instalación de nmap, gobuster, ffuf, sqlmap, nikto y nuclei
- **Auditoría de plataformas**: `platform_audit` revisa HTTP, cabeceras de seguridad, cookies, TLS y DNS sin explotar nada (bloquea metadata cloud); `trivy_scan` audita filesystem/contenedores/IaC y `nuclei_scan` queda para pentest autorizado
- **Consumo visible**: comando `/usage` (o `/cost`) en el REPL, y `/smartorch/usage` incluye `context.effective_tokens`/`cap_tokens` para ver que no se usa el 1M por defecto
- **Fallback entre proveedores cloud**: si el proveedor activo falla (key caída, límite, timeout), se prueba el siguiente proveedor configurado y, si no queda ninguno, se cae a Ollama local (`_configured_targets` en `providers.py`)
- **Thinking de DeepSeek R1**: `reasoning_content`/`reasoning` del proveedor se emite como evento `thinking` y la UI lo muestra plegado
- **Cancelación real**: el botón Detener interrumpe la tarea y las esperas de aprobación (`RunState.cancelled`)
- **Lock por workspace**: solo una ejecución del agente a la vez por proyecto (`_claim_root`/`_release_root`), para que web, CLI y VS Code no se pisen edits ni rollbacks
- Tests de fallback de proveedores y de lock por workspace

### Changed
- Aprobaciones: timeout por defecto 300 s → 90 s (`AGENT_APPROVAL_TIMEOUT`)
- Snapshots del agente: registra los archivos creados y omite los que superan el tamaño máximo, para poder deshacer/restaurar correctamente
- **Contexto cloud**: el presupuesto del agente (`context_chars`/`context_budget`) y el `%` de contexto se calculan con la ventana del proveedor activo (DeepSeek V4 declara 1M, con tope de coste de 65 536 por defecto; OpenAI/Groq/OpenCode 128k) en vez del `num_ctx` local; override por proveedor con `context_window` o global con `CLOUD_CONTEXT_TOKENS`
- **Resiliencia cloud**: reintentos con backoff exponencial + jitter ante 429/5xx/timeout (respeta `Retry-After`), configurable con `CLOUD_RETRIES`; telemetría de `cached_tokens` (prompt caching de DeepSeek/OpenAI) en `failures.jsonl`
- Rediseño visual de la web: marca SmartOrch navy + cyan/azul eléctrico
- Icono del Marketplace actualizado al logo nuevo (`extension/media/smartorch-logo.png`)
- Créditos corregidos: autor Jafeth Gamboa en README y LICENSE
- El VSIX se empaqueta en `extension/dist/smartorch-<versión>.vsix` (`npm run package`); `install.py` ya busca ahí (con fallback a la ubicación antigua)
- Versión del servidor alineada a 3.0.2 (`pyproject.toml` y `__version__`)

---

## [3.0.1] — 2026-11-03

### Added
- **Modos Local / Híbrido / Proveedor** visibles y elegibles en web (modal de configuración cloud), CLI (`smartorch modo local|hibrido|proveedor`) y VS Code (comando «SmartOrch: Modo de proveedor», QuickPick); el status bar muestra el modo actual
- **OpenCode Go provider**: `OPENCODE_GO_API_KEY` / `OPENCODE_GO_BASE_URL` / `OPENCODE_GO_MODEL` en `config.py`; se siembra como proveedor `opencode-go` en la primera ejecución (el legacy `CLOUD_PROVIDER=opencode` se normaliza a `opencode-go`); seleccionable desde la web (catálogo → «OpenCode Go») o `cloud_config.json`
- **OpenCode client headers**: todas las peticiones a `opencode.ai` envían `User-Agent: smartorch/<versión>` y un `x-opencode-session` estable por conversación (desde el `conversation_id` del agente); el resto de proveedores también recibe UA identificable
- **Catálogo de proveedores**: entrada `opencode-go` en `PROVIDER_CATALOG` (alta de un clic en la UI) y configuración cloud multi-API
- **Multi-provider routing + resource monitor + configuración cloud en la web**
- **"Pensando…" colapsable en el chat**: en modos con thinking, el servidor emite el razonamiento como evento `thinking` (`_thought_chunks` ya no lo descarta) y la UI lo muestra como un bloque plegable `💭 Pensando · Xs` (markdown) encima de la respuesta; igual en la web y en el panel de VS Code (misma fuente en `media/chat`)
- **Unit tests** para normalización de session id, headers de OpenCode, siembra por env, migración legacy y selección forzada de proveedor (`test_providers.py`)

### Changed
- `CLOUD_PROVIDER` acepta `auto | ollama | "<provider_id>"` (p. ej. `opencode-go`); los ids sin sembrar degradan a `auto`
- `providers.chat/chat_stream/cloud_agent_chat/cloud_agent_json` aceptan un `session_id` opcional
- El 404 del servidor muestra un mensaje claro pidiendo reiniciar (endpoints `cloud-config`/catálogo ausentes en el proceso viejo)

### Fixed
- Hardening del agente tras auditoría completa; suite de tests reparada

---

## [3.0.0] — 2026-10-21

### Added
- **Módulos de seguridad**: SAST, detección de secretos, análisis de dependencias, reglas YARA y análisis de binarios (`smartorch/security/`)
- **ROM as RAM + optimizaciones demoscene** para reducir el uso de contexto y memoria en modelos pequeños
- **Loop del agente dividido en módulos** (`loop.py`, `execute.py`, `parsing.py`, `quality.py`, `failure.py`, `snapshot.py`, `symbols_edit.py`, `testgen.py`)
- **Métricas del servidor** (`/smartorch/metrics`, `/smartorch/usage`, `/smartorch/cache`)

### Fixed
- `PENTEST_SPECS`: se agregaron los specs JSON que faltaban para las 5 herramientas de pentest

---

## [2.2.0] — 2026-10-21

### Added
- **Anti-hallucination preflight**: antes de `edit_function`/`add_to_class`, verifica que la función/clase exista en el archivo; muestra sugerencias con fuzzy matching si no la encuentra (evita llamadas al vacío con nombres inventados)
- **Memoria de patrones de error**: `learning.db` gana una tabla `error_patterns`; en cada reintento fallido se registra el tipo de error y, al acertar, la estrategia de fix ganadora; `_retry_hint()` inyecta estrategias conocidas para ese tipo de error
- **Speculative drafting**: en esfuerzo máximo, el draft 1.5b genera un parche concreto antes de que actúe el 14b — reduce la exploración en frío
- **Ensemble voting + backtracking inteligente**
- **TDD automático, RAG por call-graph, confidence scoring y scratchpad pass**
- **5 tests unitarios** para la memoria de patrones de error (33/33 pasan)

---

## [2.1.0] — 2026-10-20

### Added
- **Self-critique**: el modelo draft (1.5b) revisa las soluciones con rúbricas por tipo de tarea antes de entregarlas
- **PRM (Process Reward Model)**: en bugfixes de esfuerzo máximo compara candidatos y elige el mejor
- **Structured reasoning**: prompts por tipo de tarea que fuerzan causa-raíz → cambio mínimo → verificación
- **Few-shot dinámico**: inyecta ejemplos exitosos similares desde el historial SQLite local
- **Export de dataset ML**: formato JSONL Alpaca para fine-tuning LoRA con unsloth
- **RAG de seguridad**: HackTricks + PayloadsAllTheThings indexados localmente en ChromaDB (los datos se indexan en la máquina del usuario; no están en el repo)
- **Modo pentest**: herramientas nmap, gobuster, ffuf, sqlmap y nikto vía `--pentest`
- **Barra de contexto**: indicador de uso en vivo en la CLI y en la web
- **Diff nativo en VS Code**: abre la vista diff cuando el agente propone cambios
- **Herramientas web**: `web_search` y `web_fetch` disponibles en el loop del agente
- **Wizard de instalación**: `python install.py` configura todo con un comando y detecta la RAM
- **Comandos CLI**: `/learn`, `/export`, `/rag-index`, `/rag-status` en el REPL
- **Tests unitarios**: 28 tests para `learning.py` y `critique.py` (28/28 pasan)

### Changed
- Modelo por defecto a `qwen2.5-coder:14b` (optimizado para RTX 2070 8GB)
- `install.py` auto-detecta la RAM y recomienda el mejor modelo
- `pyproject.toml` con metadata completa para publicación
- Descripción de la extensión actualizada para VS Code Marketplace

### Fixed
- La etiqueta `[llm_start]` muestra `[generando]` en la CLI en vez de la clave cruda
- Orden de detección de tipo de tarea: seguridad y tests ahora tienen prioridad sobre feature

---

## [2.0.0] — 2026-10-06

### Added
- Agent loop con tool calling nativo de Ollama
- FastAPI + SSE streaming
- Context compressor (modelo 7b)
- Niveles de esfuerzo: rápido / normal / máximo
- RAG sobre el codebase (ChromaDB + sentence-transformers)
- Extensión VS Code: chat webview, árbol de proyecto, vista diff
- REPL de CLI con slash commands
- Historial de conversaciones (SQLite)
- Memoria de experiencia por proyecto
- Project map (resúmenes de archivo generados por IA)
- Code graph (análisis de llamadas/imports)

---

## [1.0.0] — 2026-09-01

### Added
- Release inicial: integración básica de chat con Ollama
- Servidor FastAPI
- Webview simple para VS Code
