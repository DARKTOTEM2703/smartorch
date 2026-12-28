# SmartOrch — Roadmap

> Estado del proyecto y próximos pasos. El plan original de I+D (¿forkar Continue o construir propio?) quedó resuelto: **SmartOrch es propio**, con servidor FastAPI, CLI y extensión VS Code. Ese documento histórico está en el historial de git (`git log -- server/ROADMAP.md`), no se mantiene aquí.

**Versión actual**: servidor `3.1.1` · extensión VS Code `3.1.1`

---

## Estado actual (v3.1)

### Motor y agente
- [x] Servidor FastAPI + SSE; web UI en `/` y API OpenAI-compatible en `/v1`
- [x] Agente con tool calling nativo (editar archivos, shell, web, tests, pentest)
- [x] Loop del agente dividido en módulos (`loop.py`, `execute.py`, `parsing.py`, `quality.py`, `failure.py`, `snapshot.py`, `symbols_edit.py`, `testgen.py`)
- [x] Aprobación de ediciones y `--plan` (solo investigar, sin tocar archivos)
- [x] Subagentes en paralelo (`spawn_agents`): `explorer`, `reviewer`, `tester` con contexto aislado y roles propios en `.smartorch/agents/*.md`
- [x] Tope de pasos configurable (`AGENT_MAX_STEPS`, `--max-steps`, `max_steps` en la API)

### Calidad y aprendizaje
- [x] Self-critique con rúbricas por tipo de tarea (modelo draft 1.5b)
- [x] PRM: comparación de candidatos en bugfixes difíciles
- [x] Few-shot dinámico desde `learning.db` + export JSONL (Alpaca/LoRA)
- [x] Memoria de patrones de error y estrategias de fix que funcionaron
- [x] Anti-hallucination preflight (verifica que la función/clase exista antes de editar)
- [x] Ensemble voting, backtracking y escalado adaptativo de esfuerzo
- [x] Detección de complejidad y niveles `rapido` / `normal` / `maximo`

### Contexto
- [x] RAG de código (TF-IDF + ChromaDB con `all-MiniLM-L6-v2` en ONNX)
- [x] RAG de seguridad local (HackTricks + PayloadsAllTheThings, indexado por el usuario)
- [x] Project map incremental + code graph (llamadas/imports)
- [x] Compresor de contexto y barra de uso en CLI/web

### Modelos y proveedores
- [x] Multi-proveedor cloud (OpenCode Go/Console, OpenRouter, OpenAI, Groq, DeepSeek…)
- [x] Modos **Local / Híbrido / Proveedor** (web, CLI y VS Code) + status bar
- [x] Catálogo de proveedores y configuración cloud desde la UI
- [x] User-Agent propio y `x-opencode-session` para OpenCode
- [x] Resource monitor y degradación a cloud cuando la máquina se satura (modo híbrido)
- [x] Presupuesto de contexto según la ventana del proveedor cloud (no el `num_ctx` local)
- [x] Reintentos con backoff + jitter (`CLOUD_RETRIES`) y telemetría de prompt caching (`cached_tokens`)
- [x] Routing de modelo por esfuerzo: `rapido`/`normal` → Flash, `maximo` → Pro (`model_roles.py`)
- [x] Guardián de tokens por tarea/día y coste estimado en `/smartorch/usage`

### Seguridad
- [x] Módulos SAST, secretos, dependencias, YARA y análisis de binarios
- [x] Herramientas de pentest (nmap, gobuster, ffuf, sqlmap, nikto) solo con `--pentest` y autorización

### Experiencia
- [x] Web UI: chat, historial compartido (web · CLI · editor), métricas, configuración cloud
- [x] Extensión VS Code: chat en panel, autocompletado, diff nativo, árbol de proyecto, onboarding
- [x] CLI REPL + comandos directos (`smartorch refactor archivo.py`, `smartorch agent …`)
- [x] Bloque **"Pensando…"** plegable con el razonamiento del modelo
- [x] Instalador `python install.py` (venv, deps, modelo, extensión, servidor)

---

## Próximos pasos (propuestas, sin fecha)

- [ ] Publicar releases con tags semver (hoy no hay `git tag`) y unificar versión servidor/extensión
- [ ] CI: correr `pytest` + `tsc` en cada push (hoy es manual)
- [ ] Empaquetar el servidor (wheel) y la extensión en un release de GitHub
- [ ] Endurecer el rate-limit/telemetría de métricas si se expone en red (`SMARTORCH_HOST=0.0.0.0`)
- [ ] Más pruebas de integración de los modos cloud (híbrido/proveedor) con servidores simulados
- [ ] Documentar el formato de `learning.db` y migraciones
- [ ] Autocompletado inline con contexto del archivo completo (hoy ventana limitada)
- [ ] Streaming de las llamadas del agente cloud (hoy no-stream con timeout)
- [ ] Paralelizar también herramientas de lectura sueltas (los subagentes ya van en paralelo)

---

*SmartOrch — código libre para desarrolladores libres.*
