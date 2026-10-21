# SmartOrch

Asistente de programación local con IA — corre 100% en tu hardware, sin enviar código a la nube.

> **Objetivo**: que modelos pequeños (1.5B–14B) rindan como Opus/Sonnet mediante técnicas de software: self-critique, PRM, few-shot dinámico, structured reasoning y RAG de seguridad.

---

## Instalación rápida

```bash
python install.py
```

El wizard hace todo: crea el venv, instala dependencias, descarga el modelo, instala la extensión de VS Code y arranca el servidor.

### Opciones

```bash
python install.py --model qwen2.5-coder:7b   # elige modelo según tu VRAM
python install.py --auto                      # sin preguntas (usa defaults)
python install.py --no-vscode                 # solo servidor, sin extensión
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
cd server
.venv\Scripts\python -m smartorch.cli       # Windows
.venv/bin/python -m smartorch.cli           # Linux/macOS
```

### Extensión VS Code

1. Abre un proyecto en VS Code
2. `Ctrl+Shift+P` → **SmartOrch: Open Chat**
3. Escribe tu tarea en lenguaje natural

### Servidor web

```
http://localhost:8700/smartorch/ui
```

---

## Comandos del REPL

| Comando         | Descripción                                    |
|----------------|------------------------------------------------|
| `/bugfix`       | Modo arregla bugs (causa raíz → cambio mínimo) |
| `/feature`      | Modo nueva funcionalidad con tests             |
| `/refactor`     | Modo refactorización controlada                |
| `/explain`      | Modo explicación de código                     |
| `/test`         | Modo generación de tests                       |
| `/pentest`      | Modo pentesting (nmap, gobuster, sqlmap, etc.) |
| `/web`          | Activar búsqueda web en la respuesta           |
| `/plan`         | Solo planning, sin editar archivos             |
| `/maximo`       | Esfuerzo máximo: self-critique + PRM + reintentos |
| `/learn`        | Estadísticas de aprendizaje acumulado          |
| `/export`       | Exportar dataset JSONL para fine-tuning (LoRA) |
| `/status`       | Estado del servidor y modelos                  |
| `/help`         | Mostrar esta ayuda                             |

---

## Arquitectura

```
smartorch-project/
├── install.py              ← wizard de instalación
├── server/
│   └── smartorch/
│       ├── api/            ← FastAPI + SSE endpoints
│       ├── agent/
│       │   ├── loop.py     ← agente principal
│       │   └── tools.py    ← herramientas (edit, web, pentest...)
│       └── core/
│           ├── critique.py ← self-critique + PRM (modelo draft)
│           ├── learning.py ← few-shot dinámico + export dataset
│           ├── router.py   ← clasificador de tareas
│           └── effort.py   ← niveles de esfuerzo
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

---

## Pentesting (modo `--pentest`)

SmartOrch incluye herramientas de pentesting. Requieren autorización explícita:

```bash
python -m smartorch.cli --pentest
# o en el REPL:
/pentest on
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
curl -X POST http://localhost:8700/smartorch/learning/export
```

Genera un archivo `finetune_dataset.jsonl` en formato Alpaca, listo para usar con [unsloth](https://github.com/unslothai/unsloth) o cualquier framework de LoRA.

---

## API

El servidor expone una API REST + SSE:

```
POST /smartorch/run          # ejecutar agente (SSE streaming)
GET  /smartorch/health       # estado del servidor
GET  /smartorch/history      # historial de conversaciones
GET  /smartorch/learning     # estadísticas de aprendizaje
POST /smartorch/learning/export  # exportar dataset
```

---

## Variables de entorno

| Variable              | Descripción                           | Default          |
|-----------------------|---------------------------------------|------------------|
| `SMARTORCH_DATA_DIR`  | Carpeta de datos (historial, RAG)     | `~/.smartorch`   |
| `SMARTORCH_PORT`      | Puerto del servidor                   | `8700`           |
| `OLLAMA_HOST`         | URL de Ollama                         | `localhost:11434` |

---

## Desarrollo

```bash
# Instalar en modo desarrollo
pip install -e server/[dev]

# Correr tests
cd server && python -m pytest tests/ -v

# Correr el servidor con recarga automática
cd server && uvicorn smartorch.api.server:app --reload --port 8700
```
