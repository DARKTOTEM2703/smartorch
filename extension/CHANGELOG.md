# Changelog

## [3.1.3] — 2026-12-31
- Si detienes una respuesta, tu mensaje ya no desaparece del historial
- El contador de tokens incluye las tareas del agente
- En la web del servidor, dejar vacía una casilla de umbral ya no manda todo al proveedor externo
- La búsqueda del historial encuentra `%` y `_` como texto

## [3.1.2] — 2026-12-30
- **Seguridad:** en modo automático, un comando de varias líneas siempre pide aprobación después de leer archivos del proyecto
- Con la API key por defecto, el servidor incluido rechaza peticiones con otro Host o desde otra web. Si entras por un nombre distinto de `localhost`, define una key propia
- El agente pide aprobación antes de consultar un servidor local si ya leyó archivos o contenido externo

## [3.1.1] — 2026-12-28
- **Privacidad:** el modo que viene puesto es Local. Antes era Híbrido: si ya tenías `OPENAI_API_KEY`, `DEEPSEEK_API_KEY` u `OPENCODE_GO_API_KEY` en el sistema, una petición podía ir a ese proveedor cuando el equipo se saturaba, sin que lo activaras. Si quieres ese comportamiento, elige Híbrido en **SmartOrch: Modo de proveedor**
- Si quitas el proveedor que usabas siempre, SmartOrch vuelve a Local en vez de pasar a otro
- Los enlaces para reportar problemas y a la licencia ya funcionan
- Página de la extensión más corta

## [3.1.0] — 2026-12-28
- El servidor viene con la extensión: la primera vez pide permiso y lo instala en `~/.smartorch-server` con su propio entorno de Python (unos 700 MB). Ya no hace falta la terminal ni el repositorio
- Al actualizar la extensión se actualiza también ese servidor
- Comando nuevo **SmartOrch: Instalar o reparar el servidor**
- Elige en qué equipo corre el modelo: si te conectas por SSH, SmartOrch detecta la PC que tienes delante y la ofrece junto al equipo remoto, con los modelos que tenga instalados
- Si no llega a esa PC, explica cómo conectarla con un túnel SSH, sin abrir Ollama a la red
- Ajuste nuevo `smartorch.ollamaModel` para fijar el modelo de chat y agente
- Los modelos recomendados son los que el servidor va a pedir según la RAM de tu equipo; ya no se sugiere descargar `nomic-embed-text`, `hermes3` ni `deepseek-r1`
- La configuración inicial ya no da por instalado un modelo cuando solo tienes otro tamaño del mismo
- Seguridad: el panel de configuración usa CSP y escapa lo que responden Ollama y el servidor; las rutas con caracteres de shell ya no se ejecutan; el instalador de Ollama solo se descarga por https
- `smartorch.autoStart` se guarda por máquina: un proyecto ya no puede activarlo en su `.vscode/settings.json`. Si lo tenías por proyecto, actívalo en los ajustes de usuario
- Al cambiar de servidor, en la configuración de Continue solo se actualizan los modelos de SmartOrch: antes también se cambiaba la URL de otros proveedores
- Una URL remota inválida ya no deja la extensión en modo remoto, y `smartorch.apiUrl` acepta barra final
- El instalador de Ollama en Windows ya no puede borrarse mientras se descarga
- `smartorch.apiKey` se guarda por máquina, igual que la URL del servidor
- Chat rediseñado con los colores del tema de VS Code (oscuro, claro y alto contraste)
- Pasos del agente en una línea, archivos cambiados con diff disponible también después de aplicarlos, y aprobaciones con cuenta regresiva
- Si el servidor se apaga, la conversación se conserva y puedes iniciarlo desde el chat
- La detección del servidor respeta `smartorch.apiUrl` (otro puerto u otro equipo)
- `/pentest` se puede activar desde VS Code

## [3.0.3] — 2026-11-05
- Proveedores cloud configurables desde la UI (DeepSeek, OpenRouter, Groq, Cerebras, Gemini, OpenCode Console/Go y cualquier API compatible con OpenAI), con descubrimiento de modelos en vivo y aviso cuando una respuesta sale de tu máquina
- Panel de monitoreo: gauges de CPU/RAM/VRAM, historial de llamadas y auto-offload a cloud cuando la máquina se satura
- `smartorch serve` pregunta antes de arrancar (usa `-y` para saltarlo); la extensión ya pasa ese flag al lanzarlo por su cuenta
- Instalación de Ollama asistida: winget/Chocolatey/Homebrew/script oficial según el sistema, con descarga + apertura del instalador como respaldo — tanto en el wizard de bienvenida como en el banner "Ollama no responde" del chat
- Varios bugs de integridad del agente corregidos: pérdida de archivos al escalar a esfuerzo máximo sin snapshot previo, precarga de README en tareas de código, eventos de sub-flujos (TDD) sin marcar, verificación rápida de tests sin feedback visible, y el PRM descartando un arreglo bueno por un veredicto fallido

## [3.0.2] — 2026-11-03
- Rediseño visual de la web (marca navy + cyan/azul eléctrico)
- Icono del Marketplace actualizado al logo nuevo (`media/smartorch-logo.png`)
- Créditos corregidos: autor Jafeth Gamboa en README y LICENSE
- El VSIX se empaqueta en `dist/smartorch-<versión>.vsix` (`npm run package`)

## [3.0.1] — 2026-11-03
- Pensando visible: bloque plegable con el razonamiento del modelo antes de la respuesta (web y VS Code; misma fuente en `media/chat`)
- 3 modos de proveedor — Local / Híbrido / Proveedor — elegibles en el modal de la web, en CLI (`smartorch modo local|hibrido|proveedor`, `smartorch provider list`) y con el comando «SmartOrch: Modo de proveedor» (command palette, QuickPick); el status bar muestra el modo actual
- Proveedor OpenCode Go y catálogo cloud multi-API configurables desde la web
- 404 del servidor muestra mensaje claro pidiendo reiniciar el servidor (endpoints cloud-config/catálogo ausentes en el proceso viejo)

## [3.0.0] — 2026-10-21
- Alineación de versión con SmartOrch v3.0 (módulos de seguridad, ROM-as-RAM, optimizaciones demoscene, loop del agente dividido y métricas del servidor). Sin cambios propios de la extensión en esta versión.

## [2.1.0] — 2026-10-05
- Extensión propia ligera: chat webview nativo (no iframe) con transporte a través del host, autocompletado inline (FIM) y puente al editor
- Agente con sandbox, niveles de esfuerzo (rápido/normal/máximo), modo plan, `todo/ask_user` y búsqueda web opcional
- Árboles nativos de proyecto e historial, diff nativo, protección de tests y `SMARTORCH.md` como memoria del proyecto
- Panel de onboarding, detección de hardware/RAM y metadata completa para Marketplace
- Fix del endpoint de completions y de los IDs de comandos (`explain`/`fix`)
- Incluye los builds 0.1.2–0.1.5 de la misma semana

## [0.1.1] — 2026-10-05
- Fix: icono de barra de actividad apuntaba a archivo inexistente
- Mejora: ícono SVG monocromático compatible con temas claro/oscuro y accesible

## [0.1.0] — 2026-10-04
- Primera versión pública
- Chat con streaming SSE en panel lateral
- Autocompletado inline con qwen2.5-coder
- 14 comandos slash: /solid, /refactor, /review, /test, /explain, /fix, /doc, /optimize, /yara, /sigma, /c2, /pentest, /web, /mobile
- RAG automático del workspace con nomic-embed-text
- Ensemble voting entre hermes3:8b y qwen2.5-coder:7b
- Multi-pass refinement para código
- Menú contextual ⚡ SmartOrch en el editor
- Agente @smartorch en VS Code Chat
- Status bar con estado del servidor
