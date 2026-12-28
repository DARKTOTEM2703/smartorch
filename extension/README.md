# SmartOrch — Local AI Assistant

**Un asistente de programación que corre en tu equipo con [Ollama](https://ollama.com).** Chatea sobre tu proyecto, edita el código, ejecuta tus tests y autocompleta mientras escribes. Sin suscripción.

![El agente propone un cambio y pide permiso antes de escribirlo](https://raw.githubusercontent.com/DARKTOTEM2703/smartorch-vscode/main/media/aprobacion.png)

**Versión**: 3.1.1

## Empieza en tres pasos

1. Instala [Ollama](https://ollama.com) y descarga un modelo: `ollama pull qwen2.5-coder:7b`
2. Instala esta extensión y abre el chat con `Ctrl+Shift+L`
3. Pulsa **Iniciar servidor**. La primera vez pide permiso para instalarlo

Necesitas Python 3.10 o posterior y unos 700 MB de disco.

## Qué hace

- **Agente:** busca en tu proyecto, edita archivos y ejecuta comandos. Te enseña cada cambio y pide permiso antes de aplicarlo; si prefieres, puede editar sin preguntar.
- **Comprueba lo que hace:** corre tus tests después de editar e intenta corregir lo que falle. Si no pudo comprobarlo, te lo dice.
- **Chat con tu proyecto:** indexa la carpeta abierta y responde con archivos y líneas.
- **Autocompletado** mientras escribes.
- **Acciones sobre la selección:** clic derecho → **⚡ SmartOrch** para explicar, corregir, revisar, generar tests o documentar.
- **Aprende de tu proyecto:** guarda en tu equipo las soluciones que funcionaron y las reutiliza. También las exporta como datos para entrenar tu propio modelo.
- **Seguridad:** análisis de código, búsqueda de secretos, revisión de dependencias y reglas YARA y Sigma.

![El agente terminó el cambio y los tests pasan](https://raw.githubusercontent.com/DARKTOTEM2703/smartorch-vscode/main/media/tests.png)

## Privacidad

| Modo | Qué sale de tu equipo |
|---|---|
| **Local** (el que viene puesto) | Ningún mensaje ni código |
| **Híbrido** | Solo cuando el equipo se satura, al proveedor que tú configures |
| **Proveedor** | Todo va al proveedor que elijas |

El modo se cambia con **SmartOrch: Modo de proveedor**. Puedes usar OpenAI, DeepSeek, OpenRouter, Groq y cualquier API compatible con OpenAI. El chat avisa cuando una respuesta viene de la nube. La búsqueda web viene apagada.

La instalación descarga el servidor y sus dependencias de pypi.org, y la primera vez que indexa un proyecto baja un modelo de búsqueda de unos 80 MB.

## Qué modelo usar

| RAM | Modelos |
|---|---|
| 15 GB o más | `qwen2.5-coder:14b` y `qwen2.5-coder:1.5b` para autocompletar |
| 10 a 14 GB | `qwen2.5-coder:7b` y `qwen2.5-coder:1.5b` para autocompletar |
| Menos de 10 GB | `qwen2.5-coder:1.5b` |

Los modelos pequeños se equivocan más que los grandes de la nube: revisa los cambios antes de aceptarlos.

### Si programas por SSH y la GPU está en tu PC

Ejecuta **SmartOrch: Elegir equipo con Ollama** y elige **La PC desde la que te conectas**. Para usarla sin abrir Ollama a la red, agrega esto en ella a tu configuración SSH, dentro del `Host` con el que te conectas, y vuelve a conectarte:

```
RemoteForward 11435 localhost:11434
```

## Atajos

| Atajo | Acción |
|---|---|
| `Ctrl+Shift+L` | Abrir el chat |
| `Ctrl+Alt+E` | Explicar la selección |
| `Ctrl+Alt+R` | Revisar la selección |

En el chat, escribe `/` para ver todos los comandos.

## Problemas y desinstalación

- **El servidor no arranca:** ejecuta **SmartOrch: Instalar o reparar el servidor**.
- **Reporta un fallo o pide algo:** [github.com/DARKTOTEM2703/smartorch-vscode/issues](https://github.com/DARKTOTEM2703/smartorch-vscode/issues)
- **Desinstalar del todo:** quita la extensión y borra `~/.smartorch-server`. Tus conversaciones y ajustes están en `~/.smartorch`.

También está en [Open VSX](https://open-vsx.org/extension/smartorch/smartorch) para VSCodium, Cursor, Windsurf y Antigravity.

---

Desarrollado por [Jafeth Gamboa](https://github.com/DARKTOTEM2703). Licencia MIT.
