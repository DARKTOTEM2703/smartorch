"use strict";
// La interfaz del chat (server/smartorch/ui/static) con su HTML y su script reales, en la web y dentro de VS Code.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const STATIC = path.join(__dirname, "..", "..", "server", "smartorch", "ui", "static");
const HTML = fs.readFileSync(path.join(STATIC, "index.html"), "utf8").replace('<script src="/static/app.js"></script>', "");
const APP = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");

const tick = (ms = 5) => new Promise((r) => setTimeout(r, ms));
async function until(ok, what) {
  for (let i = 0; i < 400; i++) {
    const value = ok();
    if (value) return value;
    await tick();
  }
  assert.fail(`no ocurrió: ${what}`);
}

/** Abre el chat. `routes["GET /ruta"]` contesta cada petición; `stream` recibe cada tarea del agente. */
async function openChat(t, { native = false, url = "http://localhost:8080/", routes = {}, storage = {} } = {}) {
  const calls = [];
  const posted = [];
  const streams = [];
  const all = {
    "GET /health": {}, "GET /smartorch/ui-config": { api_key: "k", workspace: "/tmp/proy" }, "GET /smartorch/capabilities": { web: true },
    "GET /smartorch/ollama": { running: true, url: "http://localhost:11434" }, "GET /smartorch/conversations": { conversations: [] },
    "GET /smartorch/metrics": { models: { chat: "m", agent: "m" }, tokens_total: 1500, tokens_in: 1000, tokens_out: 500 },
    "GET /smartorch/provider": { provider: "ollama" }, "GET /smartorch/cloud-config": { cloud_mode: "auto", providers: {} },
    "POST /smartorch/agent/approve": {}, "POST /smartorch/agent/cancel": {}, ...routes,
  };
  const request = async (target, opts = {}) => {
    const { pathname } = new URL(target, "http://localhost:8080"); // igual que el navegador: resuelve los ".."
    calls.push({ route: `${opts.method || "GET"} ${pathname}`, target, body: opts.body ? JSON.parse(opts.body) : undefined });
    const data = all[calls.at(-1).route];
    if (data === undefined || dom.down) throw new Error("404 no existe");
    return structuredClone(data);
  };
  const stream = (target, body, onEvent, signal) => new Promise((resolve, reject) => {
    signal?.addEventListener("abort", () => reject(Object.assign(new Error("abortado"), { name: "AbortError" })));
    streams.push({ target, body, emit: (...events) => events.forEach(onEvent), end: resolve, fail: (m) => reject(new Error(m)) });
  });

  const dom = new JSDOM(HTML, {
    url,
    runScripts: "outside-only",
    pretendToBeVisual: true,
    beforeParse(w) {
      for (const [k, v] of Object.entries(storage)) w.localStorage.setItem(`smartorch_${k}`, v);
      w.Element.prototype.scrollIntoView = () => {};
      w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
      w.HTMLDialogElement.prototype.close = function () { this.open = false; };
      w.matchMedia = () => ({ matches: false });
      w.TextDecoder = TextDecoder;
      w.AbortSignal.timeout ??= () => undefined;
      w.confirm = () => true;
      if (native) {
        w.SmartOrchNative = {
          workspace: "/tmp/proy", post: (m) => posted.push(m), store: { get: () => "", set() {} },
          transport: { request, stream, config: () => request("/smartorch/ui-config"), health: () => request("/health") },
        };
      } else {
        w.fetch = async (target, opts = {}) => {
          const json = (data) => ({ ok: true, status: 200, headers: new Map([["content-type", "application/json"]]), json: async () => data });
          if (!/agent\/run|chat\/completions/.test(target)) return json(await request(target, opts));
          const chunks = [];
          let wake = () => {};
          const push = (c) => { chunks.push(c); wake(); };
          const enc = new TextEncoder();
          stream(target, JSON.parse(opts.body), (ev) => push(enc.encode(`data: ${JSON.stringify(ev)}\n\n`)), opts.signal)
            .then(() => push(null), (e) => push(e));
          return { ok: true, status: 200, body: { getReader: () => ({ async read() {
            while (!chunks.length) await new Promise((r) => { wake = r; });
            const c = chunks.shift();
            if (c instanceof Error) throw c;
            return c ? { value: c, done: false } : { done: true };
          } }) } };
        };
      }
    },
  });
  t.after(() => dom.window.close());
  const failures = [];
  dom.window.addEventListener("error", (e) => failures.push(e.message));
  dom.window.eval(APP);

  const $ = (id) => dom.window.document.getElementById(id);
  const host = (data) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const chat = {
    dom, $, calls, posted, streams, host, failures,
    messages: () => $("messages"),
    called: (route) => calls.filter((c) => c.route === route),
    button: (text) => [...dom.window.document.querySelectorAll("button")].find((b) => b.textContent === text),
    write: (text) => { $("input").value = text; $("form").dispatchEvent(new dom.window.Event("submit", { cancelable: true })); },
    async task(text) {
      const n = streams.length;
      chat.write(text);
      return until(() => streams[n], "que salga la petición");
    },
  };
  if (native) {
    await until(() => posted.some((m) => m.type === "ready"), "el aviso de listo");
    host({ type: "server", alive: true, certain: true, url: "http://localhost:8080", remote: false });
  }
  await until(() => $("connText").textContent === "Conectado" && called(calls, "GET /smartorch/cloud-config"), "la conexión");
  await tick(20);
  return chat;
}
const called = (calls, route) => calls.some((c) => c.route === route);
const conversation = (...messages) => ({ id: "abc", updated_at: 1, messages });

test("markdown: lo que escribe el modelo nunca se vuelve HTML activo", async (t) => {
  const evil = [
    "<img src=x onerror=alert(1)> <script>alert(1)</script>", "# <svg onload=alert(1)>", "- <b onclick=x>li</b>", "> <iframe src=x>",
    "[clic](javascript:alert(1)) [ok](https://example.com/a\"onmouseover=\"x)", "**<i>n</i>** `<u>c</u>`", "\u000099\u0000",
    "```html\"><img src=y>", "</code></pre><img src=z onerror=alert(1)>", "```", "```js", "sin cerrar <img src=w>",
  ].join("\n");
  const chat = await openChat(t, { url: "http://localhost:8080/?c=abc", routes: {
    "GET /smartorch/conversations/abc": conversation({ role: "user", content: evil }, { role: "assistant", content: evil }) } });
  const box = await until(() => chat.messages().childElementCount === 2 && chat.messages(), "que abra la conversación");
  assert.equal(box.querySelectorAll("img, script, iframe, b, i, u").length, 0);
  assert.equal(box.querySelectorAll("svg[onload]").length, 0);
  const attrs = [...box.querySelectorAll("*")].flatMap((n) => n.getAttributeNames());
  assert.deepEqual(attrs.filter((a) => a.startsWith("on")), []);
  const links = [...box.querySelectorAll("a")];
  assert.equal(links.length, 2);
  assert.ok(links.every((a) => a.protocol === "https:" && a.rel === "noopener"));
  assert.ok(box.textContent.includes("<img src=x onerror=alert(1)>"), "se ve como texto");
  assert.ok(box.textContent.includes("sin cerrar <img src=w>"));
  assert.deepEqual(chat.failures, []);
});

test("un id de conversación con ../ no llega a otra ruta del servidor", async (t) => {
  const chat = await openChat(t, { url: `http://localhost:8080/?c=${encodeURIComponent("../providers/models?api_key=x")}` });
  await until(() => chat.$("toast").textContent === "No encontré esa conversación", "el aviso");
  const target = chat.calls.find((c) => c.target.includes("api_key")).target;
  assert.equal(target, "/smartorch/conversations/..%2Fproviders%2Fmodels%3Fapi_key%3Dx");
});

test("agente: aprobar un cambio, ver el diff, el resultado y deshacer", async (t) => {
  const chat = await openChat(t, { storage: { mode: "agent" }, routes: { "POST /smartorch/checkpoints/undo": {} } });
  const task = await chat.task("arregla calc.py");
  assert.equal(task.target, "/smartorch/agent/run");
  assert.deepEqual([task.body.mode, task.body.approval, task.body.workspace, task.body.source], ["agent", "ask", "/tmp/proy", "web"]);
  assert.equal(chat.$("stopBtn").hidden, false);

  task.emit(
    { type: "tool_call", id: "1", name: "edit_file", args: { path: "calc.py" }, needs_approval: true,
      preview: "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def f(a, b):\n-    return a * b\n+    return a / b",
      proposed: { path: "calc.py", content: "def f(a, b):\n    return a / b" } },
    { type: "approval_wait", id: "1", timeout: 90 });
  const card = await until(() => chat.dom.window.document.querySelector(".approval .timer") && chat.dom.window.document.querySelector(".approval"), "la aprobación");
  assert.match(card.textContent, /Necesita tu aprobación.*Editar calc\.py/s);
  assert.equal(card.querySelector(".add").textContent, "+    return a / b");
  assert.equal(chat.called("POST /smartorch/agent/approve").length, 0, "nada se aprueba solo");
  chat.button("Aprobar").click();
  await until(() => chat.called("POST /smartorch/agent/approve").length, "la decisión");
  assert.deepEqual(chat.called("POST /smartorch/agent/approve")[0].body, { call_id: "1", approve: true });

  task.emit({ type: "tool_result", id: "1", name: "edit_file", ok: true, output: "ok" }, { type: "final", content: "**Listo**" },
    { type: "done", checkpoint: "cp1", model: "m", elapsed: 2 });
  task.end();
  await until(() => chat.button("Deshacer"), "el resumen de archivos");
  assert.equal(chat.dom.window.document.querySelector(".msg.assistant .body strong").textContent, "Listo");
  assert.match(chat.dom.window.document.querySelector(".files").textContent, /1 archivo cambiado.*calc\.py\+1−1/s);
  chat.button("Deshacer").click();
  await until(() => chat.button("Deshecho"), "deshacer");
  assert.deepEqual(chat.called("POST /smartorch/checkpoints/undo")[0].body, { workspace: "/tmp/proy", id: "cp1" });
  assert.equal(chat.called("POST /smartorch/agent/approve").length, 1);
});

test("agente: detener rechaza lo pendiente, cancela y devuelve la cola a la caja", async (t) => {
  const chat = await openChat(t, { storage: { mode: "agent" } });
  const task = await chat.task("borra todo");
  task.emit({ type: "tool_call", id: "9", name: "run_command", args: { command: "rm -rf x" }, needs_approval: true, preview: "rm -rf x" });
  await until(() => chat.button("Rechazar"), "la aprobación");
  chat.write("y luego otra cosa");
  assert.match(chat.$("queue").textContent, /1 mensaje en cola/);
  assert.equal(chat.streams.length, 1, "espera su turno");
  chat.$("stopBtn").click();
  await until(() => chat.$("stopBtn").hidden, "que se detenga");
  assert.equal(chat.$("input").value, "y luego otra cosa");
  assert.deepEqual(chat.called("POST /smartorch/agent/approve").map((c) => c.body), [{ call_id: "9", approve: false }]);
  assert.equal(chat.called("POST /smartorch/agent/cancel").length, 1);
  assert.equal(chat.streams.length, 1);
});

test("agente: la cola se envía sola al terminar", async (t) => {
  const chat = await openChat(t, { storage: { mode: "agent" } });
  const first = await chat.task("uno");
  chat.write("dos");
  first.emit({ type: "final", content: "ok" });
  first.end();
  const second = await until(() => chat.streams[1], "el segundo envío");
  assert.deepEqual(second.body.messages.map((m) => m.content), ["uno", "ok", "dos"]);
  assert.equal(chat.$("queue").hidden, true);
});

test("si se corta la conexión se puede reintentar y la conversación sigue", async (t) => {
  const chat = await openChat(t, { storage: { mode: "agent" } });
  (await chat.task("hola")).fail("fetch failed");
  const again = await until(() => chat.messages().querySelector(".notice button"), "el aviso");
  assert.match(chat.messages().textContent, /hola[\s\S]*Se cortó la conexión con el servidor/);
  await until(() => chat.$("stopBtn").hidden, "que termine");
  again.click();
  const retry = await until(() => chat.streams[1], "el reintento");
  assert.equal(retry.body.messages.at(-1).content, "hola");
  retry.end();
  await until(() => chat.$("stopBtn").hidden, "que termine el reintento");
});

test("preguntar: el texto llega por partes y se avisa si responde la nube", async (t) => {
  const chat = await openChat(t, { storage: { mode: "ask" } });
  const task = await chat.task("¿qué hace?");
  assert.equal(task.target, "/v1/chat/completions");
  const part = (content) => ({ choices: [{ delta: { content } }] });
  task.emit({ type: "status", step: "llm", provider: "groq", remote: true }, part("ho"), part("la"));
  task.end();
  await until(() => chat.$("stopBtn").hidden, "que termine");
  assert.equal(chat.dom.window.document.querySelector(".msg.assistant > .body").textContent, "hola");
  assert.match(chat.messages().textContent, /Desde aquí responde groq, una API remota/);
});

test("comandos: /plan cambia de modo, /explain se expande y /rapido no envía nada", async (t) => {
  const chat = await openChat(t, { storage: { mode: "agent" } });
  chat.write("/rapido");
  await tick();
  assert.equal(chat.$("effort").value, "rapido");
  assert.equal(chat.streams.length, 0);
  const plan = await chat.task("/plan migrar a 3.12");
  assert.deepEqual([plan.body.mode, plan.body.effort, plan.body.messages[0].content], ["plan", "rapido", "migrar a 3.12"]);
  plan.emit({ type: "final", content: "1. paso", plan: true });
  plan.end();
  const go = await until(() => chat.button("Ejecutar este plan"), "el botón del plan");
  go.click();
  const run = await until(() => chat.streams[1], "la ejecución");
  assert.equal(run.body.mode, "agent");
  assert.match(run.body.messages.at(-1).content, /plan aprobado[\s\S]*1\. paso/);
  run.end();
  await until(() => chat.$("stopBtn").hidden, "que termine");
  const explain = await chat.task("/explain esto");
  assert.match(explain.body.messages.at(-1).content, /^Explícame este código paso a paso[\s\S]*esto$/);
});

test("VS Code: servidor apagado conserva el texto y ofrece iniciarlo", async (t) => {
  const chat = await openChat(t, { native: true });
  chat.host({ type: "server", alive: false, certain: true, url: "http://localhost:8080", remote: false });
  assert.equal(chat.$("connText").textContent, "Apagado");
  chat.write("mi mensaje");
  assert.equal(chat.$("input").value, "mi mensaje");
  assert.equal(chat.streams.length, 0);
  chat.$("startBtn").click();
  assert.ok(chat.posted.some((m) => m.type === "start" && m.smartorch === true));
});

test("VS Code: instalar el servidor no se confunde con un arranque que no responde", async (t) => {
  const chat = await openChat(t, { native: true });
  chat.host({ type: "server", alive: false, certain: true, url: "http://localhost:8080", remote: false });
  chat.$("startBtn").click();
  chat.host({ type: "installing" });
  assert.equal(chat.$("offlineTitle").textContent, "Instalando el servidor…");
  assert.ok(chat.$("startBtn").hidden);
  chat.host({ type: "installed" });
  assert.equal(chat.$("offlineTitle").textContent, "Iniciando el servidor…");
  chat.host({ type: "installing" });
  chat.host({ type: "startCancelled" });
  assert.equal(chat.$("offlineTitle").textContent, "El servidor está apagado");
  assert.ok(!chat.$("startBtn").hidden);
});

test("VS Code: adjunta el archivo del editor y abre el diff en el editor", async (t) => {
  const chat = await openChat(t, { native: true });
  chat.write("corrige");
  await until(() => chat.posted.some((m) => m.type === "getContext"), "pedir el contexto");
  chat.host({ type: "context", file: "calc.py", language: "python", selection: "", text: "x = 1" });
  const task = await until(() => chat.streams[0], "la petición");
  assert.equal(task.body.messages[0].content, "Archivo `calc.py` (python):\n```python\nx = 1\n```\n\ncorrige");
  task.emit({ type: "tool_call", id: "1", name: "edit_file", args: { path: "calc.py" }, preview: "--- a\n+++ b\n@@ -1 +1 @@\n-x = 1\n+x = 2",
    proposed: { path: "calc.py", content: "x = 2" } }, { type: "tool_result", id: "1", name: "edit_file", ok: true });
  task.end();
  const files = await until(() => chat.dom.window.document.querySelector(".files"), "los archivos");
  [...files.querySelectorAll("button")].find((b) => b.textContent === "Diff").click();
  const { smartorch, ...diff } = chat.posted.at(-1);
  assert.deepEqual({ ...diff }, { type: "diff", path: "calc.py", content: "x = 2", before: "x = 1" });
});

test("proveedores: la clave guardada se muestra solo como pista y los modelos se escapan", async (t) => {
  const chat = await openChat(t, { routes: {
    "GET /smartorch/providers/catalog": { catalog: [{ id: "groq", label: "<img src=x>" }] },
    "GET /smartorch/cloud-config": { cloud_mode: "auto", active_provider: "groq", providers: { groq: { label: '"><img src=x>', api_key: "sk-…1234", base_url: "https://x" } } },
    "GET /smartorch/providers/models": { models: [{ id: '"><img src=x>', free: true }] },
  } });
  chat.$("settingsBtn").click();
  const row = await until(() => chat.$("providers").open && chat.$("providerList").querySelector(".provider"), "el diálogo");
  assert.equal(row.querySelector(".prov-key-input").value, "");
  row.querySelector(".prov-load-models").click();
  await until(() => /1 modelos/.test(row.textContent), "los modelos");
  assert.equal(chat.$("providers").querySelectorAll("img").length, 0);
  assert.equal(row.querySelector(".prov-model-select").options[1].value, '"><img src=x>');
});
