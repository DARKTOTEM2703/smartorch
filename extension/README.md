# SmartOrch — Local AI

> **IA local de alto rendimiento. Sin pagar. Sin enviar tu código a la nube — a menos que tú lo actives.**

SmartOrch convierte tu máquina en un asistente de IA completo usando modelos Ollama. Mismo pipeline que herramientas de pago (self-critique, PRM, RAG, structured reasoning) — corriendo en local.

**Versión**: 3.0.2

---

## ¿Qué incluye?

| Capacidad | Detalle |
|---|---|
| **Chat con streaming** | Respuestas en tiempo real con estado del pipeline |
| **"Pensando…" plegable** | El razonamiento del modelo (p. ej. DeepSeek R1) se muestra en un bloque que puedes expandir/colapsar |
| **Autocompletado inline** | Sugerencias mientras escribes (como Copilot) |
| **RAG automático** | Indexa tu workspace y recupera contexto relevante |
| **Modos Local / Híbrido / Proveedor** | Elige si SmartOrch es 100% local, usa cloud solo al saturarse, o siempre usa tu proveedor cloud |
| **Multi-proveedor cloud + fallback** | OpenCode Go, OpenRouter, OpenAI, Groq, DeepSeek… configurables desde la web o la CLI; si el proveedor activo falla, se prueba el siguiente y, si no hay ninguno, se cae a Ollama local |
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

## Instalar en forks de VS Code (Open VSX)

SmartOrch también se publica en [Open VSX](https://open-vsx.org/extension/smartorch/smartorch), el registry que usan **VSCodium, Cursor, Windsurf y Antigravity**.

- **Galería**: abre Extensiones, busca «SmartOrch» e instala.
- **CLI**:
  ```bash
  codium --install-extension smartorch.smartorch
  cursor --install-extension smartorch.smartorch
  windsurf --install-extension smartorch.smartorch
  ```
- **Manual**: descarga `smartorch-<versión>.vsix` y usa «Install from VSIX…» (o `code --install-extension smartorch-<versión>.vsix`).
- Si tu fork apunta al Marketplace de Microsoft, instala el VSIX manualmente; el resto usa Open VSX por defecto.
- **Requisitos**: Python 3.10+, Ollama y el servidor SmartOrch; el onboarding de la extensión te guía paso a paso.

---

## Publicar (Marketplace + Open VSX)

Un solo comando publica en **ambos registros**; salta el registry sin token o donde esa versión ya exista.

```powershell
$env:VSCE_PAT = "..."   # Azure DevOps PAT (Marketplace → Manage)
$env:OVSX_PAT = "..."   # https://open-vsx.org/user-settings/tokens

cd extension
npm run publish        # ambos
npm run publish:vsce   # solo VS Code Marketplace
npm run publish:ovsx   # solo Open VSX (VSCodium, Cursor, Windsurf, Antigravity)
```

- `--no-build` usa el VSIX de `dist/`; `--dry-run` muestra el plan sin publicar; `--verify` comprueba token/namespace.
- Sube `version` en `package.json` antes de una release nueva: si ya existe en un registry, se salta.
- En CI: define `VSCE_PAT` y `OVSX_PAT` en GitHub → Settings → Secrets → Actions; `release.yml` publica al empujar un tag `v*` (o a mano con *Run workflow*).

### Open VSX: Publisher Agreement (obligatorio)

Si al publicar ves *“You must log in with an Eclipse Foundation account and sign a Publisher Agreement”*, falta un trámite legal de una sola vez:

1. Crea una cuenta en https://accounts.eclipse.org/user/register e indica tu **GitHub Username** (el mismo con el que entras a open-vsx.org).
2. Entra en https://open-vsx.org con GitHub.
3. En https://open-vsx.org/user-settings/profile pulsa **Log in with Eclipse** y autoriza.
4. En esa misma página pulsa **Show Publisher Agreement** → lee → **Agree**.
5. Genera un token nuevo en https://open-vsx.org/user-settings/tokens y actualiza `OVSX_PAT`.
6. El namespace se crea automáticamente con `ovsx create-namespace smartorch` (el script lo hace).

No confundir con el **Eclipse Contributor Agreement (ECA)**: ese es para contribuir código a Eclipse, no para publicar.

---

## Créditos

Desarrollado por [Jafeth Gamboa](mailto:146054039+DARKTOTEM2703@users.noreply.github.com) — proyecto independiente
