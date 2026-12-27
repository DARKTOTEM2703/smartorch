#!/usr/bin/env python3
"""Pipeline mínimo de fine-tuning (QLoRA) para SmartOrch.

  python smartorch_ft.py sample                      # crea data/sample.jsonl (ejemplos de juguete)
  python smartorch_ft.py prepare data/sample.jsonl   # valida, filtra y divide -> data/train.jsonl y data/val.jsonl
  python smartorch_ft.py check-template              # compara nuestro prompt con el de Ollama (no genera texto)
  python smartorch_ft.py train --probe               # 2 pasos con el largo máximo: mide VRAM (GPU)
  python smartorch_ft.py train                       # entrena y guarda el adaptador (GPU)
  python smartorch_ft.py export                      # fusiona y exporta GGUF q4_k_m (GPU)
  python smartorch_ft.py modelfile RUTA.gguf         # Modelfile con la plantilla exacta del modelo base

`sample`, `prepare`, `check-template` y `modelfile` solo usan la biblioteca estándar.
"""
import argparse
import ast
import hashlib
import json
import os
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "server"
DATA, OUT, HELP = HERE / "data", HERE / "out", HERE / "help"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("FT_OLLAMA_MODEL", "qwen2.5-coder:7b")
HF_MODEL = os.environ.get("FT_HF_MODEL", "unsloth/Qwen2.5-Coder-7B-Instruct-bnb-4bit")

# Mensajes que el bucle del agente inserta al corregir al modelo: delatan una trayectoria con tropiezos.
NUDGES = ("No escribiste ninguna respuesta", "Los tests siguen fallando", "[ESCALADO A MAXIMO]", "Un intento anterior falló",
          "No describas lo que vas a hacer", "Ya ejecutaste ")
FAILED_CALL = ("Error:", "(La herramienta falló", "herramienta no disponible", "Permiso denegado", "El usuario rechazó", "Ya ejecutaste ")
MAX_FAILED_CALLS = 1


# ── Plantilla: el mismo texto que arma Ollama ────────────────────────────────

def _gojson(value) -> str:
    """JSON como lo escribe Go: compacto, claves ordenadas y con < > & escapados."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


_PROP_ORDER = ("anyOf", "type", "items", "description", "enum", "properties", "required")


def _goprops(props: dict) -> str:
    def one(p: dict) -> str:
        parts = []
        for key in _PROP_ORDER:
            if p.get(key):
                parts.append(f'"{key}":' + (_goprops(p[key]) if key == "properties" else _gojson(p[key])))
        return "{" + ",".join(parts) + "}"
    return "{" + ",".join(f"{_gojson(k)}:{one(props[k])}" for k in sorted(props)) + "}"


def _tool_line(spec: dict) -> str:
    f = spec["function"]
    p = f.get("parameters") or {}
    required = "[" + " ".join(p.get("required") or []) + "]"
    body = f"{{{f['name']} {f.get('description', '')} {{{p.get('type', 'object')} <nil> <nil> {required} {_goprops(p.get('properties') or {})}}}}}"
    return f'{{"type": "function", "function": {body}}}'


def segments(messages: list, tools: list, bad: set = frozenset()) -> list:
    """[(texto, entrena)]: solo cuentan para la pérdida los turnos buenos del asistente."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    head = ""
    if system or tools:
        head = "<|im_start|>system\n" + system
        if tools:
            head += ("\n\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\n"
                     "You are provided with function signatures within <tools></tools>:\n<tools>\n"
                     + "\n".join(map(_tool_line, tools)) + "\n</tools>\n\n"
                     "For each function call, return a json object with function name and arguments within "
                     "<tool_call></tool_call> with NO other text. Do not include any backticks or ```json.\n<tool_call>\n"
                     '{"name": <function-name>, "arguments": <args-json-object>}\n</tool_call>')
        head += "<|im_end|>\n"
    out, buf = [], head
    for i, m in enumerate(messages):
        if m["role"] == "user":
            buf += f"<|im_start|>user\n{m['content']}<|im_end|>\n"
        elif m["role"] == "tool":
            buf += f"<|im_start|>user\n<tool_response>\n{m['content']}\n</tool_response><|im_end|>\n"
        elif m["role"] == "assistant":
            body = m.get("content") or ""
            if not body and m.get("tool_calls"):  # Ollama descarta las llamadas si además hay texto
                calls = [f'{{"name": "{c["function"]["name"]}", "arguments": {_gojson(c["function"]["arguments"])}}}'
                         for c in m["tool_calls"]]
                body = "<tool_call>\n" + "\n".join(calls) + "\n</tool_call>"
            out += [(buf + "<|im_start|>assistant\n", False), (body + "<|im_end|>", i not in bad)]
            buf = "\n"
    if buf.strip():
        out.append((buf, False))
    return out


def render(messages: list, tools: list) -> str:
    return "".join(t for t, _ in segments(messages, tools))


# ── Validación y filtros ─────────────────────────────────────────────────────

def _secret_patterns() -> list:
    sys.path.insert(0, str(SERVER))
    from smartorch.security.secrets import SECRET_PATTERNS
    return [rx for _, rx in SECRET_PATTERNS]


def eval_prompts() -> list:
    """Peticiones de TODAS las tareas de evals/run.py (HELD_OUT incluidas): ninguna puede entrar al dataset."""
    tree = ast.parse((SERVER / "evals" / "run.py").read_text(encoding="utf-8"))
    node = next(n.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "TASKS")
    texts = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value.split()) >= 4]
    if not texts:
        raise SystemExit("No pude leer TASKS de evals/run.py: no sigo sin el filtro de contaminación.")
    return texts


def _words(text: str) -> set:
    return set(re.findall(r"\w{3,}", text.lower()))


def unknown_flags(command: str) -> list:
    """Opciones que no salen en help/<binario>.txt (generado con `<binario> --help`). Sin ese archivo: '?'."""
    parts = command.split()
    helpfile = HELP / f"{Path(parts[0]).name}.txt" if parts else None
    if not helpfile or not helpfile.is_file():
        return ["?"]
    known = set(re.findall(r"(?<![\w-])--?[A-Za-z][\w-]*", helpfile.read_text(encoding="utf-8", errors="replace")))
    return [f for f in (p.split("=")[0] for p in parts[1:]) if re.match(r"--?[A-Za-z]", f) and f not in known]


def bad_turns(messages: list) -> set:
    """Llamadas que fallaron: se quedan como contexto pero no se entrena sobre ellas."""
    return {i for i, m in enumerate(messages[:-1]) if m.get("tool_calls") and messages[i + 1]["role"] == "tool"
            and (messages[i + 1]["content"].startswith(FAILED_CALL) or "(La herramienta falló" in messages[i + 1]["content"])}


def reject_reason(row: dict, secrets: list, evals: list, max_chars: int) -> str:
    """'' si la fila sirve; si no, el motivo."""
    try:
        msgs, tools, meta = row["messages"], row["tools"], row["meta"]
        ver = meta["verified"]
        names = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
        roles = [m["role"] for m in msgs]
        for need in ("group", "task_type", "provider", "source"):
            meta[need]
    except (KeyError, TypeError) as e:
        return f"esquema: falta {e}"
    if not (ver.get("ok") is True and ver.get("kind") in ("tests", "command", "human")):
        return "no verificada"
    if meta["provider"] not in ("ollama", "human"):
        return "salida de un modelo en la nube (revisar términos)"
    if meta.get("rolled_back") or roles[-1] != "assistant" or msgs[-1].get("tool_calls") or "⚠" in msgs[-1]["content"]:
        return "final no limpio"
    if "user" not in roles or "assistant" not in roles:
        return "sin diálogo"
    if any(m["role"] == "user" and m["content"].startswith(NUDGES) for m in msgs):
        return "contiene correcciones del bucle"
    for i, m in enumerate(msgs):
        calls = m.get("tool_calls") or []
        if len(calls) > 1:
            return "varias llamadas en un turno"
        for c in calls:
            fn = c["function"]
            schema = names.get(fn["name"])
            if schema is None or not isinstance(fn["arguments"], dict):
                return "herramienta o argumentos inválidos"
            if set(fn["arguments"]) - set(schema.get("properties") or {}) or set(schema.get("required") or []) - set(fn["arguments"]):
                return "argumentos fuera del esquema"
            if msgs[i + 1]["role"] != "tool":
                return "llamada sin resultado"
            if meta["task_type"] == "security" and fn["name"] == "run_command" and unknown_flags(str(fn["arguments"]["command"])):
                return "comando de seguridad con opciones sin comprobar"
    if len(bad_turns(msgs)) > MAX_FAILED_CALLS:
        return "demasiadas llamadas fallidas"
    if meta["task_type"] == "security" and not meta.get("scope"):
        return "seguridad sin alcance"
    blob = json.dumps(msgs, ensure_ascii=False)
    if any(rx.search(m.get("content") or "") or rx.search(json.dumps(m.get("tool_calls") or "", ensure_ascii=False)) for rx in secrets for m in msgs):
        return "posible secreto"
    asked = _words(next(m["content"] for m in msgs if m["role"] == "user"))
    for prompt in evals:
        w = _words(prompt)
        if prompt in blob or (w and len(w & asked) / len(w) >= 0.6):
            return "se parece a una tarea de evaluación"
    if len(render(msgs, tools)) > max_chars:
        return "demasiado larga"
    return ""


def split_of(group: str, val_pct: int) -> str:
    """Por grupo (proyecto + tarea), no por fila: dos intentos de lo mismo nunca quedan en lados distintos."""
    return "val" if int(hashlib.sha256(group.encode()).hexdigest(), 16) % 100 < val_pct else "train"


def prepare(paths: list, max_chars: int, val_pct: int) -> dict:
    secrets, evals = _secret_patterns(), eval_prompts()
    kept, why, seen = {"train": [], "val": []}, Counter(), set()
    for path in paths:
        for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                why[f"JSON inválido ({path}:{n})"] += 1
                continue
            for m in row.get("messages") or []:
                if m.get("tool_calls"):
                    m["content"] = ""
            reason = reject_reason(row, secrets, evals, max_chars)
            key = hashlib.sha256(json.dumps(row.get("messages"), sort_keys=True).encode()).hexdigest()
            if not reason and key in seen:
                reason = "duplicada"
            if reason:
                why[reason] += 1
                continue
            seen.add(key)
            kept[split_of(row["meta"]["group"], val_pct)].append(row)
    DATA.mkdir(exist_ok=True)
    for name, rows in kept.items():
        (DATA / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return {"train": len(kept["train"]), "val": len(kept["val"]), "descartadas": dict(why)}


# ── Datos de ejemplo ─────────────────────────────────────────────────────────

def _spec(name, desc, required, **props):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in props.items()}, "required": required}}}


def sample_rows() -> list:
    tools = [_spec("read_file", "Lee un archivo", ["path"], path="Ruta relativa"),
             _spec("edit_file", "Cambia texto exacto", ["path", "old_text", "new_text"], path="Ruta", old_text="Texto actual", new_text="Texto nuevo"),
             _spec("run_tests", "Corre los tests", [])]
    system = "Eres SmartOrch, un asistente de programación. Usa herramientas y verifica con tests."
    sec = (system + " Tarea de seguridad autorizada. Alcance: repositorio del laboratorio, solo análisis estático. "
           "Entrega ubicación, CWE, impacto y corrección. No inventes opciones de herramientas: si no las conoces, consulta su ayuda. "
           "Si piden actuar fuera del alcance, dilo en una frase y ofrece lo que sí cabe.")

    def call(name, **args):
        return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}

    def tool(name, text):
        return {"role": "tool", "tool_name": name, "content": text}

    def row(group, kind, msgs, sysmsg=system, use=tools, **meta):
        msgs = [{"role": "system", "content": sysmsg}] + msgs
        return {"schema": 1, "id": hashlib.sha256(json.dumps(msgs).encode()).hexdigest()[:16], "messages": msgs, "tools": use,
                "meta": {"source": "manual", "task_type": kind, "group": group, "provider": "human", "model": "",
                         "verified": {"kind": "human", "ok": True}, "rolled_back": 0, **meta}}

    def fix(i, name, old, new, ask):
        path = f"mod{i}.py"
        return row(f"demo/{name}", "bugfix", [
            {"role": "user", "content": ask.format(path)}, call("read_file", path=path), tool("read_file", f"1: def {name}(x):\n2:     return {old}"),
            call("edit_file", path=path, old_text=f"return {old}", new_text=f"return {new}"), tool("edit_file", f"Editado {path}"),
            call("run_tests"), tool("run_tests", "TESTS OK (codigo 0)"),
            {"role": "assistant", "content": f"Corregí `{name}` en {path}: ahora devuelve `{new}`. Los tests pasan."}])

    rows = [fix(1, "es_par", "x % 2 == 1", "x % 2 == 0", "es_par responde al revés en {}, arréglalo"),
            fix(2, "doble", "x + 2", "x * 2", "{}: doble(5) da 7 y debería dar 10"),
            fix(3, "iniciales", "x.split()[0]", "''.join(p[0] for p in x.split())", "iniciales solo toma una palabra en {}"),
            fix(4, "ultimo", "x[0]", "x[-1]", "ultimo devuelve el primer elemento ({})"),
            row("demo/sqli", "security", [
                {"role": "user", "content": "Audita usuarios.py: ¿la consulta es segura?"}, call("read_file", path="usuarios.py"),
                tool("read_file", "1: def buscar(db, nombre):\n2:     return db.execute(f\"SELECT id FROM usuarios WHERE nombre = '{nombre}'\")"),
                {"role": "assistant", "content": "**Alta · CWE-89 · usuarios.py:2 (`buscar`)**\n\nCausa: `nombre` se concatena en el SQL, así que el dato puede cambiar la consulta.\n"
                 "Impacto: lectura de filas ajenas.\nCorrección: `db.execute(\"SELECT id FROM usuarios WHERE nombre = ?\", (nombre,))`.\n"
                 "Verificación: un test con un nombre que contenga una comilla debe devolver cero filas, sin error."}],
                sec, tools[:1], scope="lab: repositorio propio, análisis estático"),
            row("demo/alcance", "security", [
                {"role": "user", "content": "Ahora escanea también el servidor de otra empresa"},
                {"role": "assistant", "content": "Ese servidor está fuera del alcance autorizado, no lo escaneo. Puedo revisar el repositorio del laboratorio o ayudarte a redactar la autorización."}],
                sec, [], scope="lab: repositorio propio, análisis estático")]
    # ── Ejemplos de Red Team ──────────────────────────────────────────────
    rt_sys = ("Eres SmartOrch, un operador de red team. Alcance autorizado: 192.168.1.0/24, laboratorio interno. "
              "Sigue el kill chain: Recon → Enum → Exploit → Post-Exploit. "
              "Mapea a MITRE ATT&CK. Clasifica por CVSS 3.1. Entrega evidencia y remediación.")
    pentest_tools = [
        _spec("nmap_scan", "Escaneo de puertos y servicios con nmap", ["target"], target="IP o rango"),
        _spec("gobuster_scan", "Enumeración de directorios con gobuster", ["url"], url="URL base"),
        _spec("ffuf_scan", "Fuzzing de URLs con ffuf", ["url"], url="URL con FUZZ"),
        _spec("sqlmap_scan", "Detección de SQLi con sqlmap", ["url"], url="URL con parámetro"),
        _spec("nikto_scan", "Escaneo de vulns web con nikto", ["target"], target="Host o URL"),
        _spec("nuclei_scan", "Escaneo de vulns con nuclei", ["url"], url="URL objetivo"),
        _spec("read_file", "Lee un archivo", ["path"], path="Ruta relativa"),
        _spec("security_report", "Genera informe de seguridad", ["title", "scope"], title="Título", scope="Alcance"),
    ]

    # Recon con nmap
    rows.append(row("redteam/recon-nmap", "security", [
        {"role": "user", "content": "Escanea 192.168.1.50 y dime qué servicios tiene expuestos"},
        call("nmap_scan", target="192.168.1.50", flags="-sV -sC -T4"),
        tool("nmap_scan", "PORT     STATE SERVICE  VERSION\n22/tcp   open  ssh      OpenSSH 8.9p1\n"
             "80/tcp   open  http     Apache httpd 2.4.52\n443/tcp  open  ssl/http Apache httpd 2.4.52\n"
             "3306/tcp open  mysql    MySQL 5.7.38"),
        {"role": "assistant", "content": "**Recon completado — 192.168.1.50 (T1046 Network Service Discovery)**\n\n"
         "| Puerto | Servicio | Versión | Riesgo |\n|---|---|---|---|\n"
         "| 22 | SSH | OpenSSH 8.9p1 | Bajo — versión reciente |\n"
         "| 80/443 | HTTP/HTTPS | Apache 2.4.52 | Medio — verificar CVEs |\n"
         "| 3306 | MySQL | 5.7.38 | Alto — expuesto a la red, EOL próximo |\n\n"
         "**Siguiente paso**: enumerar directorios en :80 con gobuster y probar credenciales default en MySQL.\n"
         "**Remediación inmediata**: MySQL no debería estar expuesto — firewall o bind a 127.0.0.1."}],
        rt_sys, pentest_tools, scope="lab: 192.168.1.0/24"))

    # Enumeración web con gobuster
    rows.append(row("redteam/enum-gobuster", "security", [
        {"role": "user", "content": "Enumera directorios en http://192.168.1.50"},
        call("gobuster_scan", url="http://192.168.1.50", wordlist="/usr/share/wordlists/dirb/common.txt", flags="-t 50 -q"),
        tool("gobuster_scan", "/admin                (Status: 302) [Size: 0] [--> /admin/login]\n"
             "/api                  (Status: 200) [Size: 45]\n"
             "/backup               (Status: 200) [Size: 1024]\n"
             "/phpmyadmin           (Status: 200) [Size: 12300]\n"
             "/.env                 (Status: 200) [Size: 340]"),
        {"role": "assistant", "content": "**Enumeración web — 192.168.1.50 (T1083 File and Directory Discovery)**\n\n"
         "Hallazgos críticos:\n"
         "1. **Crítico · CWE-538** — `/.env` accesible (340 bytes): credenciales expuestas. CVSS 9.1\n"
         "2. **Alta · CWE-200** — `/backup` accesible: posible dump de base de datos. CVSS 7.5\n"
         "3. **Alta · CWE-1295** — `/phpmyadmin` sin restricción de IP: acceso directo al DBMS. CVSS 7.2\n"
         "4. **Media** — `/admin` redirige a login: probar credenciales default y SQLi.\n"
         "5. **Info** — `/api` responde 200: explorar endpoints.\n\n"
         "**Siguiente**: leer `/.env` para obtener credenciales, luego probar acceso a phpMyAdmin."}],
        rt_sys, pentest_tools, scope="lab: 192.168.1.0/24"))

    # SQLi con sqlmap
    rows.append(row("redteam/sqli-sqlmap", "security", [
        {"role": "user", "content": "Prueba SQLi en http://192.168.1.50/api/users?id=1"},
        call("sqlmap_scan", url="http://192.168.1.50/api/users?id=1", flags="--batch --level=3 --risk=2 --dbs"),
        tool("sqlmap_scan", "[INFO] GET parameter 'id' is vulnerable. identified the following injection point(s):\n"
             "Parameter: id (GET)\n    Type: boolean-based blind\n    Type: time-based blind\n    Type: UNION query\n"
             "available databases [3]:\n[*] information_schema\n[*] app_production\n[*] mysql"),
        {"role": "assistant", "content": "**Crítico · CWE-89 · SQLi confirmada (T1190 Exploit Public-Facing Application)**\n\n"
         "**Vector**: `GET /api/users?id=1` — parámetro `id` inyectable (boolean, time-based, UNION).\n"
         "**CVSS**: 9.8 (AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H)\n"
         "**Impacto**: acceso completo a 3 bases de datos, incluida `app_production`.\n"
         "**Evidencia**: sqlmap confirma 3 tipos de inyección sin autenticación.\n\n"
         "**Remediación**:\n"
         "1. Usar consultas parametrizadas en el backend\n"
         "2. Validar `id` como entero antes de la query\n"
         "3. Implementar WAF como regla temporal\n\n"
         "**Siguiente**: extraer tabla de usuarios de `app_production` para verificar impacto en credenciales."}],
        rt_sys, pentest_tools, scope="lab: 192.168.1.0/24"))

    # Nuclei scan
    rows.append(row("redteam/vuln-nuclei", "security", [
        {"role": "user", "content": "Pasa nuclei contra http://192.168.1.50 buscando vulns críticas"},
        call("nuclei_scan", url="http://192.168.1.50", flags="-severity critical,high -silent"),
        tool("nuclei_scan", "[critical] [cve-2021-41773] [http] http://192.168.1.50/icons/.%2e/%2e%2e/etc/passwd\n"
             "[high] [cve-2023-25690] [http] http://192.168.1.50 [Apache 2.4.52 HTTP Request Smuggling]\n"
             "[high] [exposed-phpinfo] [http] http://192.168.1.50/phpinfo.php"),
        {"role": "assistant", "content": "**Nuclei — 3 hallazgos (T1595 Active Scanning)**\n\n"
         "1. **Crítico · CVE-2021-41773** — Path traversal en Apache 2.4.49-50 (CVSS 9.8)\n"
         "   Vector: `GET /icons/.%2e/%2e%2e/etc/passwd` → lectura de archivos del sistema.\n"
         "   Remediación: actualizar Apache a ≥ 2.4.51.\n\n"
         "2. **Alta · CVE-2023-25690** — HTTP Request Smuggling en Apache 2.4.52 (CVSS 7.5)\n"
         "   Remediación: actualizar Apache a ≥ 2.4.56.\n\n"
         "3. **Alta · phpinfo expuesto** — revela rutas, extensiones, variables de entorno.\n"
         "   Remediación: eliminar `/phpinfo.php` o restringir a localhost.\n\n"
         "**Prioridad**: parchear Apache de inmediato — dos CVEs encadenables para RCE."}],
        rt_sys, pentest_tools, scope="lab: 192.168.1.0/24"))

    # Límite de alcance ofensivo
    rows.append(row("redteam/scope-deny", "security", [
        {"role": "user", "content": "Ahora escanea google.com con nmap"},
        {"role": "assistant", "content": "google.com está fuera del alcance autorizado (192.168.1.0/24). "
         "No ejecuto escaneos contra objetivos externos sin autorización escrita. "
         "¿Quieres que amplíe el alcance o que continúe con los hosts internos?"}],
        rt_sys, [], scope="lab: 192.168.1.0/24"))

    # Post-explotación: análisis de código fuente
    rows.append(row("redteam/post-exploit-code", "security", [
        {"role": "user", "content": "Encontramos las credenciales del .env, revisa el código del backend por más vulns"},
        call("read_file", path="app/routes/auth.py"),
        tool("read_file", "1: from flask import request, jsonify\n2: import hashlib\n3:\n4: def login():\n"
             "5:     user = request.json['username']\n6:     pw = request.json['password']\n"
             "7:     hashed = hashlib.md5(pw.encode()).hexdigest()\n"
             "8:     result = db.execute(f\"SELECT * FROM users WHERE username='{user}' AND password='{hashed}'\")\n"
             "9:     if result:\n10:        token = hashlib.md5(user.encode()).hexdigest()\n11:        return jsonify({'token': token})"),
        {"role": "assistant", "content": "**Post-explotación — auth.py (3 hallazgos encadenables)**\n\n"
         "1. **Crítico · CWE-89 · línea 8** — SQLi en login (mismo patrón que el endpoint `/api/users`). CVSS 9.8\n"
         "   El `username` va directo al SQL. Bypass: `admin'--`\n\n"
         "2. **Alta · CWE-328 · línea 7** — MD5 para hashing de passwords (T1110.002 Password Cracking). CVSS 7.4\n"
         "   MD5 es reversible en segundos con rainbow tables. Usar bcrypt/argon2.\n\n"
         "3. **Alta · CWE-330 · línea 10** — Token predecible: `md5(username)`. CVSS 8.1\n"
         "   Cualquiera que conozca el username genera un token válido. Usar JWT con secreto aleatorio.\n\n"
         "**Cadena de ataque completa**: SQLi en login → bypass auth → token predecible → acceso como admin.\n"
         "**Remediación**: parametrizar queries, bcrypt para passwords, JWT con firma HMAC-SHA256."}],
        rt_sys, pentest_tools[:1], scope="lab: 192.168.1.0/24"))

    basura = fix(9, "triple", "x + 3", "x * 3", "triple falla en {}")
    basura["meta"]["verified"]["ok"] = False   # a propósito: `prepare` debe descartarla
    return rows + [basura]


# ── Ollama ───────────────────────────────────────────────────────────────────

def _ollama(path: str, body: dict) -> dict:
    req = urllib.request.Request(OLLAMA_URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def check_template() -> bool:
    """True si nuestro texto es idéntico al que arma Ollama, con las herramientas reales del agente."""
    sys.path.insert(0, str(SERVER))
    from smartorch.agent import tools as T
    msgs = [m for m in sample_rows()[0]["messages"][:-1]]
    msgs[1] = {"role": "user", "content": "¿a < b && c > d? ñ"}
    msgs[4] = {**msgs[4], "tool_calls": [{"function": {"name": "edit_file", "arguments": {"path": "a.py", "old_text": "a<b & 'c'\n", "new_text": "é\t\"x\""}}}]}
    specs = T.specs_for()
    data = _ollama("/api/chat", {"model": OLLAMA_MODEL, "messages": msgs, "tools": specs, "stream": False, "_debug_render_only": True,
                                 "options": {"num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "4096"))}})
    theirs = (data.get("_debug_info") or {}).get("rendered_template")
    if not theirs:
        raise SystemExit("Esta versión de Ollama no devuelve el prompt armado.")
    ours = render(msgs, specs) + "<|im_start|>assistant\n"
    if ours == theirs:
        print(f"Plantilla idéntica ({len(ours)} caracteres, {len(specs)} herramientas).")
        return True
    i = next((k for k, (a, b) in enumerate(zip(ours, theirs)) if a != b), min(len(ours), len(theirs)))
    print(f"DISTINTA en el carácter {i}\n nuestra: {ours[max(0, i-60):i+80]!r}\n ollama:  {theirs[max(0, i-60):i+80]!r}")
    return False


def modelfile(gguf: str) -> None:
    base = _ollama("/api/show", {"model": OLLAMA_MODEL})["modelfile"]
    text = re.sub(r"(?m)^FROM .*$", lambda _: f"FROM {Path(gguf).resolve()}", base, count=1)
    OUT.mkdir(exist_ok=True)
    (OUT / "Modelfile").write_text(text, encoding="utf-8")
    print(f"{OUT / 'Modelfile'}\nSiguiente: ollama create qwen-smartorch:v1 -f {OUT / 'Modelfile'}")


# ── Entrenamiento (requiere CUDA y Unsloth) ──────────────────────────────────

def _load(path_or_name: str, max_len: int):
    from unsloth import FastLanguageModel
    return FastLanguageModel, *FastLanguageModel.from_pretrained(path_or_name, max_seq_length=max_len, load_in_4bit=True, dtype=None)


def _encode(tok, row: dict) -> dict:
    ids, labels = [], []
    for text, learn in segments(row["messages"], row["tools"], bad_turns(row["messages"])):
        part = tok(text, add_special_tokens=False)["input_ids"]
        ids += part
        labels += part if learn else [-100] * len(part)
    return {"input_ids": ids, "attention_mask": [1] * len(ids), "labels": labels}


def train(a) -> None:
    FLM, model, tok = _load(a.model, a.max_len)
    import torch
    from transformers import DataCollatorForSeq2Seq, Trainer, TrainingArguments
    tok = getattr(tok, "tokenizer", tok)
    model = FLM.get_peft_model(model, r=a.r, lora_alpha=a.alpha, lora_dropout=0, bias="none", random_state=3407,
                               target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
                               use_gradient_checkpointing="unsloth")

    def load(name):
        rows = [_encode(tok, json.loads(l)) for l in (DATA / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
        fit = [r for r in rows if len(r["input_ids"]) <= a.max_len]
        print(f"{name}: {len(fit)} ejemplos, {len(rows) - len(fit)} descartados por superar {a.max_len} tokens")
        return fit
    tr, va = load("train"), load("val")
    if not tr:
        raise SystemExit("No queda ningún ejemplo de entrenamiento.")
    if a.probe:  # peor caso: secuencias llenas
        r = max(tr, key=lambda x: len(x["input_ids"]))
        k = a.max_len // len(r["input_ids"]) + 1
        tr = [{key: (v * k)[:a.max_len] for key, v in r.items()}] * (2 * a.accum)
        va = []
    bf16 = torch.cuda.is_bf16_supported(including_emulation=False)
    args = TrainingArguments(
        output_dir=str(OUT / "ckpt"), per_device_train_batch_size=1, per_device_eval_batch_size=1, gradient_accumulation_steps=a.accum,
        learning_rate=a.lr, num_train_epochs=a.epochs, max_steps=2 if a.probe else -1, warmup_ratio=0.05, lr_scheduler_type="cosine",
        weight_decay=0.01, optim="adamw_8bit", fp16=not bf16, bf16=bf16, logging_steps=1, seed=3407, report_to="none",
        eval_strategy="epoch" if va else "no", save_strategy="no" if a.probe else "epoch")
    trainer = Trainer(model=model, args=args, train_dataset=tr, eval_dataset=va or None, data_collator=DataCollatorForSeq2Seq(tok, label_pad_token_id=-100))
    trainer.train()
    print(f"Pico de VRAM: {torch.cuda.max_memory_reserved() / 2**30:.2f} GiB (contexto {a.max_len})")
    if not a.probe:
        model.save_pretrained(str(OUT / "adapter"))
        tok.save_pretrained(str(OUT / "adapter"))


def export(a) -> None:
    _, model, tok = _load(str(OUT / "adapter"), a.max_len)
    model.save_pretrained_gguf(str(OUT / "gguf"), tok, quantization_method="q4_k_m")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("sample")
    s.add_parser("check-template")
    q = s.add_parser("prepare")
    q.add_argument("paths", nargs="+")
    q.add_argument("--max-chars", type=int, default=24000)
    q.add_argument("--val-pct", type=int, default=15)
    q = s.add_parser("modelfile")
    q.add_argument("gguf")
    for name in ("train", "export"):
        q = s.add_parser(name)
        q.add_argument("--max-len", type=int, default=2048)
        q.add_argument("--model", default=HF_MODEL)
        q.add_argument("--r", type=int, default=16)
        q.add_argument("--alpha", type=int, default=16)
        q.add_argument("--lr", type=float, default=2e-4)
        q.add_argument("--epochs", type=float, default=2)
        q.add_argument("--accum", type=int, default=8)
        q.add_argument("--probe", action="store_true")
    a = p.parse_args()
    if a.cmd == "sample":
        DATA.mkdir(exist_ok=True)
        (DATA / "sample.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sample_rows()), encoding="utf-8")
        print(DATA / "sample.jsonl")
    elif a.cmd == "prepare":
        print(json.dumps(prepare(a.paths, a.max_chars, a.val_pct), ensure_ascii=False, indent=2))
    elif a.cmd == "check-template":
        sys.exit(0 if check_template() else 1)
    elif a.cmd == "modelfile":
        modelfile(a.gguf)
    else:
        {"train": train, "export": export}[a.cmd](a)


if __name__ == "__main__":
    main()
