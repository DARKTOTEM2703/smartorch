# Changelog

## [3.0.1] — 2026-11-03
- Pensando visible: bloque plegable con el razonamiento del modelo antes de la respuesta (web y VS Code; misma fuente en media/chat)
- 3 modos de proveedor — Local / Híbrido / Proveedor — elegibles en el modal de la web, en CLI (smartorch modo local|hibrido|proveedor, smartorch provider list) y con el comando «SmartOrch: Modo de proveedor» (command palette, QuickPick); el status bar muestra el modo actual
- 404 del servidor muestra mensaje claro pidiendo reiniciar el servidor (endpoints cloud-config/catálogo ausentes en el proceso viejo)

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
