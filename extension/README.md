# SmartOrch — Local AI Assistant

> **IA local de alto rendimiento. Sin pagar. Sin enviar tu código a la nube — a menos que tú lo actives.**

SmartOrch convierte tu máquina en un asistente de IA completo usando modelos Ollama. Mismo pipeline que herramientas de pago (self-critique, PRM, RAG, agente con herramientas, structured reasoning) — corriendo en local.

**Versión**: 3.1.0

---

## ¿Qué incluye?

| Capacidad | Detalle |
|---|---|
| **Chat con streaming** | Respuestas en tiempo real con tarjetas colapsables para herramientas y aprobaciones |
| **Agente con herramientas** | Lee, edita, ejecuta comandos, corre tests y navega la web — con aprobación del usuario |
| **Subagentes** | Explorer, security auditor y más — se coordinan para tareas complejas |
| **Dashboard web** | Panel de métricas, historial y estado del agente en `http://localhost:8080` |
| **Autocompletado inline** | Sugerencias mientras escribes (como Copilot) |
| **RAG automático** | Indexa tu workspace y recupera contexto relevante |
| **Modos Local / Híbrido / Proveedor** | 100% local, cloud solo al saturarse, o siempre cloud |
| **Multi-proveedor cloud + fallback** | OpenRouter, OpenAI, Groq, DeepSeek… si el activo falla, prueba el siguiente |
| **Self-critique + PRM** | Un modelo draft critica el resultado; el mejor candidato gana |
| **Ensemble voting** | Dos modelos compiten — gana el mejor (esfuerzo máximo) |
| **Fine-tuning local** | Pipeline QLoRA para afinar modelos con tus propias trayectorias |
| **Seguridad integrada** | YARA, Sigma, SAST, secret scan, dep audit, perfiles red/blue/audit |

---

## Agente

SmartOrch incluye un agente que puede:

- **Leer y buscar** archivos, símbolos y texto en tu proyecto
- **Editar** archivos con diff preciso (edit_file, multi_replace, apply_patch)
- **Ejecutar** comandos y tests con sandbox y aprobación
- **Diagnosticar** errores de sintaxis y tipos
- **Navegar la web** (búsqueda y lectura de páginas)
- **Generar reportes** de seguridad con CWE/CVSS/MITRE ATT&CK

El agente pide aprobación antes de ejecutar acciones que modifiquen archivos o ejecuten comandos. En modo `readonly` solo investiga.

---

## Modos de proveedor

Desde la paleta de comandos (`Ctrl+Shift+P`): **SmartOrch: Modo de proveedor**

| Modo | Comportamiento |
|---|---|
| **Local** | Solo Ollama — nada sale de tu máquina (default) |
| **Híbrido** | Local; cloud solo cuando la carga local se satura |
| **Proveedor** | Siempre usa el proveedor cloud marcado como activo |

---

## Comandos slash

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
| `/pentest` | Guía de pentest autorizado |
| `/web` | Feature web React/FastAPI/Vue |
| `/mobile` | Feature mobile Flutter/React Native |

---

## Stack de modelos recomendado

SmartOrch elige el modelo según la RAM del equipo:

| RAM | Modelos |
|---|---|
| 15 GB o más | qwen2.5-coder:14b + qwen2.5-coder:1.5b (autocompletado) |
| 10–14 GB | qwen2.5-coder:7b + qwen2.5-coder:1.5b (autocompletado) |
| Menos de 10 GB | qwen2.5-coder:1.5b |

La búsqueda en el código no necesita otro modelo de Ollama: el servidor trae el suyo.

### ¿En qué equipo corre el modelo?

Útil si programas por SSH en una laptop o servidor y la GPU está en tu PC. Ejecuta **SmartOrch: Elegir equipo con Ollama** y elige:

- **Este equipo:** donde está abierta la carpeta
- **La PC desde la que te conectas:** se detecta sola
- **Otra dirección:** cualquier Ollama que alcance este equipo

Para usar tu PC sin abrir Ollama a la red (no pide contraseña), agrega esto en ella a tu configuración SSH, dentro del `Host` con el que te conectas, y vuelve a conectarte:

```
RemoteForward 11435 localhost:11434
```

Si prefieres conectarla directo por la red, permite el puerto 11434 en el firewall de tu PC solo para la IP de este equipo.

---

## Requisitos

- Python 3.10+
- [Ollama](https://ollama.com) instalado y corriendo, en este equipo o en otro
- Al menos un modelo: `ollama pull qwen2.5-coder:7b`
- Unos 700 MB de disco para el servidor

El servidor viene con la extensión. La primera vez que lo inicies, SmartOrch te pide permiso y lo instala en `~/.smartorch-server`, con su propio entorno de Python: no cambia el que ya tienes. Descarga sus dependencias de pypi.org y tarda unos minutos.

Si algo falla, ejecuta **SmartOrch: Instalar o reparar el servidor**. Para desinstalarlo, borra la carpeta `~/.smartorch-server`; tus conversaciones y ajustes están en `~/.smartorch`.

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
- **Agente real** — lee, edita, ejecuta y verifica con aprobación
- **Especializado** — SOLID/DRY, YARA, Sigma, pentest integrados
- **Fine-tuning** — afina el modelo con las trayectorias de tu proyecto
- **Escalable** — mismo pipeline que herramientas enterprise, en local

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
- **Manual**: descarga el `.vsix` y usa «Install from VSIX…».
- **Requisitos**: Python 3.10+ y Ollama; el servidor viene incluido y se instala desde la extensión.

---

## Publicar (Marketplace + Open VSX)

```bash
export VSCE_PAT="..."   # Azure DevOps PAT
export OVSX_PAT="..."   # https://open-vsx.org/user-settings/tokens

cd extension
npm run publish        # ambos registros
npm run publish:vsce   # solo VS Code Marketplace
npm run publish:ovsx   # solo Open VSX
```

- Sube `version` en `package.json` antes de una release nueva.
- En CI: `release.yml` publica al empujar un tag `v*`. Open VSX usa el secreto `OVSX_PAT`; el Marketplace no necesita token, sino una política de [Trusted Publishing](https://marketplace.visualstudio.com/manage) para `release.yml`.

### Open VSX: Publisher Agreement (obligatorio, una sola vez)

1. Crea cuenta en https://accounts.eclipse.org/user/register con tu GitHub Username.
2. Entra en https://open-vsx.org con GitHub.
3. En https://open-vsx.org/user-settings/profile → **Log in with Eclipse** → autoriza.
4. **Show Publisher Agreement** → lee → **Agree**.
5. Genera token en https://open-vsx.org/user-settings/tokens → actualiza `OVSX_PAT`.

---

## Créditos

Desarrollado por [Jafeth Gamboa](mailto:146054039+DARKTOTEM2703@users.noreply.github.com) — proyecto independiente
