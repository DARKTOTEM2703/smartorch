# SmartOrch — Local AI

> **IA local de alto rendimiento. Sin pagar. Sin enviar tu código a la nube — a menos que tú lo actives.**

SmartOrch convierte tu máquina en un asistente de IA completo usando modelos Ollama. Mismo pipeline que herramientas de pago (self-critique, PRM, RAG, structured reasoning) — corriendo en local.

**Versión**: 3.0.1

---

## ¿Qué incluye?

| Capacidad | Detalle |
|---|---|
| **Chat con streaming** | Respuestas en tiempo real con estado del pipeline |
| **"Pensando…" plegable** | El razonamiento del modelo se muestra en un bloque que puedes expandir/colapsar |
| **Autocompletado inline** | Sugerencias mientras escribes (como Copilot) |
| **RAG automático** | Indexa tu workspace y recupera contexto relevante |
| **Modos Local / Híbrido / Proveedor** | Elige si SmartOrch es 100% local, usa cloud solo al saturarse, o siempre usa tu proveedor cloud |
| **Multi-proveedor cloud** | OpenCode Go, OpenRouter, OpenAI, Groq, DeepSeek… configurables desde la web o la CLI |
| **Self-critique + PRM** | Un modelo draft (1.5b) critica el resultado; el mejor candidato gana |
| **Multi-pass refinement** | El código pasa por una segunda pasada de autocrítica antes de entregarse (esfuerzo máximo) |
| **Ensemble voting** | Dos modelos compiten — gana el mejor (esfuerzo máximo) |
| **Menú contextual ⚡ SmartOrch** | Selecciona código → click derecho → comandos por tipo de tarea |

---

## Modos de proveedor

Desde la paleta de comandos (`Ctrl+Shift+P`): **SmartOrch: Modo de proveedor** — o desde la CLI (`smartorch modo local|hibrido|proveedor`):

| Modo | Comportamiento |
|---|---|
| **Local** | Solo Ollama — nada sale de tu máquina (default) |
| **Híbrido** | Local; cloud solo cuando la carga local se satura |
| **Proveedor** | Siempre usa el proveedor cloud marcado como activo |

El status bar muestra el modo actual.

---

## Comandos slash disponibles

Selecciona código → click derecho → **⚡ SmartOrch**

| Comando | Descripción |
|---|---|
| `/solid` | Aplica principios SOLID y DRY |
| `/refactor` | Refactoriza con clean architecture |
| `/review` | Code review exhaustivo |
| `/test` | Genera tests unitarios |
| `/explain` | Explica el código |
| `/fix` | Corrige bugs |
| `/doc` | Genera documentación/JSDoc |
| `/optimize` | Optimiza rendimiento y complejidad |
| `/yara` | Genera regla YARA (ciberseguridad) |
| `/sigma` | Genera regla Sigma (MITRE ATT&CK) |
| `/c2` | Análisis C2/malware (educativo/defensivo) |
| `/pentest` | Guía de pentest |
| `/web` | Feature web React/FastAPI/Vue |
| `/mobile` | Feature mobile Flutter/React Native |

---

## Stack de modelos recomendado

SmartOrch detecta tu hardware y sugiere el stack óptimo:

| VRAM | Stack |
|---|---|
| 12+ GB | qwen2.5-coder:14b + deepseek-r1:14b + nomic-embed-text |
| 7–8 GB | qwen2.5-coder:7b + hermes3:8b + nomic-embed-text |
| 4–6 GB | qwen2.5-coder:7b + nomic-embed-text |
| < 4 GB | qwen2.5-coder:1.5b + nomic-embed-text |

---

## Requisitos

- [Ollama](https://ollama.com) instalado y corriendo
- Al menos un modelo descargado: `ollama pull qwen2.5-coder:7b`
- El servidor SmartOrch corriendo: `smartorch serve`
  (desde el repo: `cd server && pip install -e .` y luego `smartorch serve`, o simplemente `python run.py`)

---

## Atajos de teclado

| Atajo | Acción |
|---|---|
| `Ctrl+Shift+L` | Abrir chat SmartOrch |
| `Ctrl+Alt+E` | Explicar código seleccionado |
| `Ctrl+Alt+R` | Code review |

---

## ¿Por qué SmartOrch?

- **Privacidad total** — tu código nunca sale de tu máquina (modo `local`)
- **Sin suscripción** — modelos abiertos, corre offline
- **Especializado** — prompts SOLID/DRY, YARA, Sigma, C2 integrados
- **Escalable** — mismo pipeline que herramientas enterprise, en local — o híbrido cloud cuando tú lo decidas

---

## Créditos

Desarrollado por [Jafeth Gamboa](mailto:146054039+DARKTOTEM2703@users.noreply.github.com) — proyecto independiente
