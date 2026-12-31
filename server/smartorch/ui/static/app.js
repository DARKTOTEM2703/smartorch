/* Chat de SmartOrch: el mismo archivo para la web y para el panel de VS Code (que lo copia con sync-ui). */
(() => {
"use strict";

const NATIVE = !!window.SmartOrchNative; // lo define la extensión de VS Code; sin él, es la web
const WORKSPACE = (NATIVE && window.SmartOrchNative.workspace) || new URLSearchParams(location.search).get("workspace") || "";
const toHost = (msg) => { if (NATIVE) window.SmartOrchNative.post({ smartorch: true, ...msg }); };

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const button = (cls, text, onclick) => { const b = el("button", cls, text); b.type = "button"; b.onclick = onclick; return b; };

/* ── Iconos (trazo, 16 px, heredan el color del texto) ──────── */
const PATHS = {
  gear: '<path d="M2.5 5h6M12 5h1.5M2.5 11h1.5M7.5 11h6"/><circle cx="10.25" cy="5" r="1.75"/><circle cx="5.75" cy="11" r="1.75"/>',
  close: '<path d="M4 4l8 8M12 4l-8 8"/>',
  check: '<path d="M3 8.5l3.2 3.2L13 5"/>',
  chev: '<path d="M6 4l4 4-4 4"/>',
  down: '<path d="M8 3v10M4 9l4 4 4-4"/>',
  copy: '<rect x="5.5" y="5.5" width="8" height="8" rx="1"/><path d="M10.5 5.500v-3h-8v8h3"/>',
  insert: '<path d="M2.5 3h11M2.5 13h11M8 5.500v5M5.8 8.500L8 10.700l2.2-2.2"/>',
  newfile: '<path d="M9 1.500H3.500v13h9V5L9 1.500zM8 7v5M5.5 9.500h5"/>',
  file: '<path d="M9 1.500H3.500v13h9V5L9 1.500zM9 1.500V5h3.5"/>',
  search: '<circle cx="7" cy="7" r="4"/><path d="M10 10l3.5 3.5"/>',
  edit: '<path d="M10.5 2.500l3 3-8 8H2.500v-3l8-8z"/>',
  terminal: '<rect x="1.5" y="2.5" width="13" height="11" rx="1"/><path d="M4 6l2.2 2L4 10M8 10.500h3.5"/>',
  test: '<path d="M6 1.500h4M6.8 1.500v4.200L3 12.500c-.5 1 .1 2 1.2 2h7.600c1.1 0 1.7-1 1.2-2L9.2 5.700V1.500M5 10h6"/>',
  globe: '<circle cx="8" cy="8" r="6"/><path d="M2 8h12M8 2c4 4 4 8 0 12M8 2c-4 4-4 8 0 12"/>',
  plug: '<path d="M5.5 1.500v3.500M10.5 1.500v3.500M3.5 5h9v2.500a4.5 4.5 0 0 1-9 0V5zM8 12v2.5"/>',
  tool: '<path d="M10 2a3.8 3.8 0 0 0-3.3 5.400L2 12.1 3.9 14l4.7-4.700A3.8 3.8 0 0 0 13.8 5L11.5 7 9 4.5 11.2 2.2 10 2z"/>',
  bulb: '<path d="M5.5 10.500a4.5 4.5 0 1 1 5 0v1.500h-5v-1.500zM6.5 14.500h3"/>',
  shield: '<path d="M8 1.500l5.5 2V8c0 3.2-2.3 5.4-5.5 6.500C4.8 13.4 2.5 11.2 2.5 8V3.500L8 1.500zM8 5v3.500M8 10.800v.2"/>',
  question: '<circle cx="8" cy="8" r="6"/><path d="M6.2 6.200a1.8 1.8 0 1 1 2.6 1.700c-.6.3-.8.6-.8 1.300M8 11.300v.2"/>',
  spin: '<path d="M8 2a6 6 0 1 1-6 6"/>',
  dash: '<path d="M4 8h8"/>',
  box: '<rect x="3" y="3" width="10" height="10" rx="1"/>',
  send: '<path d="M8 13V3M4 7l4-4 4 4"/>',
  stop: '<rect x="4" y="4" width="8" height="8" rx="1" fill="currentColor"/>',
  attach: '<path d="M13 7.500l-5.3 5.300a3.2 3.2 0 0 1-4.5-4.500l5.5-5.500a2.1 2.1 0 0 1 3 3l-5.4 5.400a1 1 0 0 1-1.5-1.500l4.8-4.8"/>',
  cloud: '<path d="M4.5 12.500a3 3 0 0 1 0-6 4 4 0 0 1 7.6 1 2.5 2.5 0 0 1-.6 5h-7z"/>',
  menu: '<path d="M2.5 4.500h11M2.5 8h11M2.5 11.500h11"/>',
  theme: '<circle cx="8" cy="8" r="5.5"/><path d="M8 2.500v11a5.5 5.5 0 0 0 0-11z" fill="currentColor"/>',
  external: '<path d="M9 2.500h4.500V7M13.5 2.500L7.5 8.500M11.5 9.500v4h-9v-9h4"/>',
  trash: '<path d="M2.5 4h11M6 4V2.500h4V4M4 4l.7 9.500h6.600L12 4M6.7 6.500v4.500M9.3 6.500v4.5"/>',
};
const svg = (name) => `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${PATHS[name]}</svg>`;
function icon(name, cls) { const s = el("span", cls); s.innerHTML = svg(name); return s; }
function paintIcons(root) { root.querySelectorAll("[data-icon]").forEach((n) => { n.innerHTML = svg(n.dataset.icon); }); }

const state = {
  convs: [], current: null, messages: [], images: [], queue: [], streaming: false, abort: null, lastUpdated: 0,
  key: "", workspace: "", ollamaUrl: "", mode: "agent", effort: "normal", web: false, ctx: true, pentest: false, caps: { web: false },
  alive: null, server: { url: "", remote: false }, booted: false, starting: 0, installing: false, ollamaDown: false, failedText: null,
  provider: { name: "ollama", remote: false }, metrics: null, pendingHost: [],
};

function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false; announce(msg);
  clearTimeout(toast._t); toast._t = setTimeout(() => { t.hidden = true; }, 2600);
}
// Un solo canal para lectores de pantalla: anunciar cada token o cada paso sería ruido.
function announce(msg, urgent) { const n = $(urgent ? "alerter" : "announcer"); n.textContent = ""; setTimeout(() => { n.textContent = msg; }, 60); }
async function copyText(text, btn) {
  try { await navigator.clipboard.writeText(text); } catch { toast("No se pudo copiar"); return; }
  if (!btn) return;
  btn.innerHTML = svg("check"); setTimeout(() => { btn.innerHTML = svg("copy"); }, 1400);
}

/* confirm() y prompt() no existen en los webviews: los muestra VS Code */
const dialogs = new Map();
let dialogSeq = 0;
const askHost = (kind, text, value) => new Promise((resolve) => { const id = ++dialogSeq; dialogs.set(id, resolve); toHost({ type: "dialog", id, kind, text, value }); });
const dialog = {
  prompt: (text, value) => (NATIVE ? askHost("prompt", text, value) : Promise.resolve(window.prompt(text, value))),
  confirm: (text) => (NATIVE ? askHost("confirm", text) : Promise.resolve(window.confirm(text))),
};

let contextWaiter = null;
const editorContext = () => new Promise((resolve) => {
  contextWaiter = resolve; toHost({ type: "getContext" });
  setTimeout(() => { if (contextWaiter === resolve) { contextWaiter = null; resolve(null); } }, 1500);
});

/* ── Slash commands ─────────────────────────────────────────── */
const SLASH = {
  explain:  ["Explicar código", "Explícame este código paso a paso. ¿Qué hace, cómo funciona internamente y hay algo no obvio?"],
  fix:      ["Corregir bugs", "Encuentra todos los bugs y corrígelos. Muestra el código corregido completo y explica cada cambio:"],
  refactor: ["Refactorizar", "Refactoriza este código aplicando SOLID, DRY y clean architecture. Devuelve el resultado completo:"],
  solid:    ["SOLID / DRY", "Aplica los principios SOLID y DRY a este código. Para cada violación: qué viola → por qué → cómo lo arreglas. Devuelve el código refactorizado completo:"],
  review:   ["Code review", "Haz un code review exhaustivo. Identifica bugs, violaciones de SOLID/DRY, problemas de seguridad y rendimiento:"],
  test:     ["Generar tests", "Escribe tests unitarios completos. Cubre happy path, casos borde y casos de error:"],
  doc:      ["Documentar", "Genera documentación completa (docstrings/JSDoc) con descripción, parámetros, retorno, excepciones y ejemplo:"],
  optimize: ["Optimizar", "Analiza la complejidad actual O(?) e identifica cuellos de botella. Devuelve la versión optimizada con la nueva complejidad:"],
  yara:     ["Regla YARA", "Analiza este código/muestra y genera una regla YARA precisa con strings únicos, condición robusta y metadata completa:"],
  sigma:    ["Regla Sigma", "Genera una regla Sigma para detectar este comportamiento/IOC con logsource correcto y filtros de falsos positivos:"],
  c2:       ["Analizar C2", "Analiza este código/tráfico C2 (contexto educativo/defensivo). Mapea a MITRE ATT&CK, extrae IoCs y documenta mecanismos:"],
  pentest:  ["Guía de pentest", "Analiza este objetivo desde perspectiva de pentest (entorno controlado/educativo). Superficie de ataque, vectores y mitigaciones:"],
  web:      ["Feature web", "Implementa el siguiente requerimiento web aplicando arquitectura limpia, SOLID/DRY y separación de capas:"],
  mobile:   ["Feature mobile", "Implementa el siguiente requerimiento para aplicación móvil (Flutter/React Native) aplicando SOLID y buenas prácticas:"],
  skills:   ["Ver habilidades", "Enumera y explica las habilidades (skills) disponibles en este proyecto (.smartorch/skills/):"],
  mcp:      ["Servidores MCP", "Muestra los servidores MCP y herramientas externas configuradas en el proyecto:"],
  inspect:  ["Inspeccionar Web", "Usa web_inspect para verificar el estado de la aplicación web local en http://127.0.0.1:8080:"],
};
const CONTROL_MENU = {
  agente: ["Modo Agente"], plan: ["Modo Plan"], preguntar: ["Modo Preguntar"],
  rapido: ["Esfuerzo Rápido"], normal: ["Esfuerzo Normal"], maximo: ["Esfuerzo Máximo"],
  web: ["Activar o desactivar la búsqueda web"], init: ["Crear SMARTORCH.md con las reglas del proyecto"],
  analizar: ["Analizar el proyecto"],
};
const STARTERS = [
  ["Analizar el proyecto", "/analizar", "Estructura, módulos, dependencias y pendientes"],
  ["Planear un cambio", "/plan ", "Investiga y propone un plan sin modificar nada"],
  ["Explicar código", "/explain ", "Usa el archivo o la selección del editor"],
  ["Generar tests", "/test ", "Casos normales, de borde y de error"],
];
const INIT_PROMPT = "Crea un archivo SMARTORCH.md en la raíz del proyecto con las instrucciones y convenciones para trabajar en él: estructura, cómo correr los tests, estilo de código y cosas a evitar. Primero lee el README y los archivos principales para basarte en lo que realmente hay.";

/* ── Markdown seguro ────────────────────────────────────────── */
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function inline(s) {
  s = esc(s);
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s;
}

function renderMarkdown(src) {
  const blocks = [];
  // Bloques de código (incluye uno abierto durante el streaming)
  let text = src.replace(/\u0000/g, "").replace(/```([\w+-]*)\n([\s\S]*?)(?:```|$)/g, (_, lang, code) => {
    blocks.push({ lang, code: code.replace(/\n$/, "") });
    return `\u0000${blocks.length - 1}\u0000`;
  });
  const out = [];
  let list = null;
  const flush = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of text.split("\n")) {
    const code = line.match(/^\u0000(\d+)\u0000$/);
    if (code) { flush(); out.push(`\u0000${code[1]}\u0000`); continue; }
    let m;
    if ((m = line.match(/^(#{1,3})\s+(.*)/))) { flush(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); continue; }
    if ((m = line.match(/^\s*[-*]\s+(.*)/))) { if (list !== "ul") { flush(); out.push("<ul>"); list = "ul"; } out.push(`<li>${inline(m[1])}</li>`); continue; }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { flush(); out.push("<ol>"); list = "ol"; } out.push(`<li>${inline(m[1])}</li>`); continue; }
    if ((m = line.match(/^>\s?(.*)/))) { flush(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); continue; }
    flush();
    if (line.trim() === "") { out.push(""); continue; }
    out.push(`<p>${inline(line)}</p>`);
  }
  flush();
  return out.join("\n").replace(/\u0000(\d+)\u0000/g, (_, i) => {
    const b = blocks[+i];
    const act = (name, title, attr) => `<button type="button" class="icon-btn" ${attr} title="${title}" aria-label="${title}">${svg(name)}</button>`;
    const editor = NATIVE ? act("insert", "Insertar en el editor", "data-insert") + act("newfile", "Abrir en un archivo nuevo", "data-newfile") : "";
    return `<div class="codeblock"><div class="code-head"><span>${esc(b.lang || "código")}</span>${editor}${act("copy", "Copiar código", "data-copy")}</div><pre><code>${esc(b.code)}</code></pre></div>`;
  });
}

/* ── Transporte ─────────────────────────────────────────────── */
function parseSse(onEvent) {
  let buf = "";
  const dec = new TextDecoder();
  return (chunk) => {
    buf += dec.decode(chunk, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 2);
      if (!line.startsWith("data:")) continue;
      const payload = line.slice(5).trim();
      if (payload === "[DONE]") continue;
      try { onEvent(JSON.parse(payload)); } catch { /* evento incompleto */ }
    }
  };
}

const webTransport = {
  async request(path, opts = {}) {
    const r = await fetch(path, { ...opts, headers: { "Authorization": `Bearer ${state.key}`, "Content-Type": "application/json", ...(opts.headers || {}) } });
    if (!r.ok) {
      const detail = await r.json().then((d) => d.detail, () => null);
      throw new Error(`${r.status} ${typeof detail === "string" ? detail : r.statusText}`);
    }
    return (r.headers.get("content-type") || "").includes("json") ? r.json() : r.text();
  },
  async stream(path, body, onEvent, signal) {
    const r = await fetch(path, { method: "POST", signal, headers: { "Authorization": `Bearer ${state.key}`, "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    const reader = r.body.getReader();
    const feed = parseSse(onEvent);
    for (;;) { const { value, done } = await reader.read(); if (done) break; feed(value); }
  },
  async config() { return (await fetch("/smartorch/ui-config")).json(); },
  async health() { const r = await fetch("/health", { signal: AbortSignal.timeout(6000) }); return r.json(); },
};

// La extension de VS Code define window.SmartOrchNative.transport (hace las peticiones por nosotros)
const transport = (NATIVE && window.SmartOrchNative.transport) || webTransport;
const api = (path, opts) => transport.request(path, opts);

/* ── Desplazamiento: solo sigue al agente si ya estabas al final ── */
let stick = true;
function follow(force) {
  const box = $("scroller");
  if (force) stick = true;
  if (stick) box.scrollTop = box.scrollHeight;
  updateJump();
}
function updateJump() {
  const jump = $("jump"), card = document.querySelector(".approval");
  const box = $("scroller").getBoundingClientRect(), rect = card?.getBoundingClientRect();
  const waiting = !!rect && (rect.top > box.bottom - 40 || rect.bottom < box.top + 40);
  jump.hidden = !waiting && (stick || !state.streaming);
  jump.classList.toggle("alert", waiting);
  const label = waiting ? "Necesita tu aprobación" : "Ir al final";
  if (jump.textContent !== label) jump.replaceChildren(icon(waiting ? "shield" : "down"), label);
  jump.onclick = () => { if (waiting) card.scrollIntoView({ block: "center" }); else follow(true); };
}

/* ── Mensajes ───────────────────────────────────────────────── */
/* El servidor guarda el prompt completo (archivo adjunto, plantilla del comando): al mostrarlo se resume. */
function compactUser(content) {
  const attached = content.match(/^Archivo `([^`]+)` \(([^)]*)\):\n```[\s\S]*?```\n\n([\s\S]*)$/);
  if (attached) return `\`${attached[1]}\`\n${compactUser(attached[3])}`;
  for (const [cmd, [, prompt]] of Object.entries(SLASH)) {
    if (content.startsWith(prompt)) { const rest = content.slice(prompt.length).trim(); return `/${cmd}${rest ? "\n" + rest : ""}`; }
  }
  return content;
}

function userNode(text, images) {
  const node = el("article", "msg user");
  node.setAttribute("aria-label", "Tú");
  if (images?.length) {
    const box = el("div", "msg-images");
    for (const data of images) { const img = el("img"); img.alt = "Imagen adjunta"; img.src = data.startsWith("data:") ? data : `data:image/png;base64,${data}`; box.append(img); }
    node.append(box);
  }
  const body = el("div", "body"); body.innerHTML = renderMarkdown(text);
  node.append(body);
  return node;
}

function assistantNode(text) {
  const node = el("article", "msg assistant");
  node.setAttribute("aria-label", "SmartOrch");
  const body = el("div", "body"); body.innerHTML = renderMarkdown(text || "");
  node.append(body);
  return node;
}

function renderMessages() {
  $("messages").replaceChildren(...state.messages.map((m) => (m.role === "user"
    ? userNode(m.display ?? compactUser(m.content), m.images) : assistantNode(m.content))));
  updateView();
  follow(true);
}

/** Decide qué se ve según el servidor y la conversación. La conversación nunca se borra por una caída. */
function updateView() {
  const down = state.alive === false, blank = !$("messages").childElementCount;
  $("offline").hidden = !(down && blank);
  $("empty").hidden = !(state.alive && blank);
  const banner = $("banner");
  const ollama = !down && state.alive && state.ollamaDown;
  banner.hidden = !((down && !blank) || ollama);
  const canStart = NATIVE && (ollama || !state.server.remote);
  $("bannerStart").hidden = !canStart || !!state.starting;
  if (down) {
    const title = state.installing ? "Instalando el servidor…" : state.starting ? "Iniciando el servidor…" : "El servidor está apagado";
    const text = state.installing ? "Solo la primera vez. Tarda unos minutos; el avance sale en la notificación de VS Code."
      : state.starting ? "Puede tardar unos segundos. El avance sale en la terminal «SmartOrch Server»."
      : state.server.failed ? "No respondió a tiempo. Revisa la terminal «SmartOrch Server» y vuelve a intentarlo."
      : state.server.remote ? `No hay respuesta de ${state.server.url}. Revisa que esté encendido en el otro equipo.`
      : NATIVE ? "Inícialo para chatear con tus modelos locales." : "Ejecuta «smartorch serve» en una terminal y vuelve a intentarlo.";
    $("offlineTitle").textContent = title; $("offlineText").textContent = text;
    $("bannerText").textContent = state.starting ? title : `${title}. Tu conversación sigue aquí.`;
    $("bannerStart").textContent = "Iniciar servidor";
    $("startBtn").hidden = !canStart || !!state.starting;
    $("setupBtn").hidden = !NATIVE;
  } else if (ollama) {
    $("bannerText").textContent = state.starting ? "Conectando con Ollama…" : `Ollama no responde en ${state.ollamaUrl || "este equipo"}.`;
    $("bannerStart").textContent = "Conectar Ollama";
  }
  const conn = $("conn");
  conn.dataset.state = state.alive === null ? "wait" : down ? "off" : ollama ? "warn" : "ok";
  $("connText").textContent = state.alive === null ? "Conectando…" : down ? "Apagado" : ollama ? "Sin Ollama" : "Conectado";
  renderHeader();
  $("sendBtn").disabled = down;
  $("copyMdBtn").hidden = $("vscodeBtn").hidden = blank || !state.current || !state.alive;
}

const compactNumber = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n));
function activeModel() {
  const models = state.metrics?.models || {};
  return models[state.mode === "ask" ? "chat" : "agent"] || models.chat || "";
}
function renderHeader() {
  const { name, remote } = state.provider, model = $("modelBtn"), usage = $("usage"), up = !!state.alive;
  const label = remote ? name : activeModel();
  model.hidden = !up || !label || !$("modelPicker").hidden;
  model.replaceChildren(...(remote ? [icon("cloud")] : []), label);
  model.classList.toggle("cloud", remote);
  model.title = remote ? `Responde ${name}: tus mensajes y tu código salen de este equipo` : `Modelo local: ${label}. Ver rendimiento`;
  const total = state.metrics?.tokens_total;
  usage.hidden = !up || total == null;
  if (total != null) {
    usage.textContent = `${compactNumber(total)} tokens`;
    usage.title = `Desde que arrancó el servidor: ${state.metrics.tokens_in} de entrada y ${state.metrics.tokens_out} de salida`;
  }
}

function setProvider(name, remote) {
  const changed = state.provider.name !== name;
  state.provider = { name, remote: !!remote };
  renderHeader();
  return changed;
}

/* ── Conexión ───────────────────────────────────────────────── */
let misses = 0;
function setAlive(alive, info, certain) {
  if (info) Object.assign(state.server, info);
  if (alive) misses = 0;
  // Un servidor ocupado puede tardar en contestar: se da por caído al segundo fallo y nunca con una respuesta en curso.
  else if (state.alive && !certain && (state.streaming || ++misses < 2)) return;
  const before = state.alive;
  state.alive = alive;
  if (alive) { if (!state.ollamaDown || before === false) state.starting = 0; state.server.failed = state.installing = false; }
  else flushHost();
  if (alive && !before) void (state.booted ? refreshAll() : boot());
  if (before && !alive) announce("Se perdió la conexión con el servidor", true);
  if (alive !== before || !alive) updateView();
}

async function checkHealth(certain) {
  if (NATIVE) return toHost({ type: "check" });
  try { await transport.health(); setAlive(true); } catch { setAlive(false, null, certain); }
}

function startServer() {
  toHost({ type: "start" });
  waitForServer();
}
/** Instalar tarda minutos: mientras dure no corre el límite de un minuto para arrancar. */
function setInstalling(on) {
  state.installing = on;
  if (!on) return waitForServer();
  state.starting = Date.now() + 1; updateView(); // +1: distinto del arranque que ya tiene su límite corriendo
}
function waitForServer() {
  state.starting = Date.now(); state.server.failed = false; updateView();
  const mine = state.starting;
  setTimeout(() => { if (state.starting === mine && state.alive === false) { state.starting = 0; state.server.failed = true; updateView(); } }, 60000);
}

async function retry(btn) {
  btn.disabled = true;
  if (state.alive) { if (await probeOllama()) resendFailed(); else toast("Ollama sigue sin responder"); }
  else { await checkHealth(true); await new Promise((r) => setTimeout(r, NATIVE ? 1500 : 0)); if (!state.alive) toast("El servidor sigue sin responder"); }
  btn.disabled = false;
}

async function probeOllama() {
  try {
    const r = await api("/smartorch/ollama");
    state.ollamaDown = !r.running; state.ollamaUrl = r.url;
    if (r.running) state.starting = 0;
    updateView();
    return !!r.running;
  } catch { return true; } // si falla el propio servidor lo dice el indicador de conexión
}

function startOllama() { toHost({ type: "startOllama" }); }
/** La extensión avisa cuando el usuario ya eligió y el servidor quedó listo. */
function watchOllama() {
  state.starting = Date.now(); updateView();
  let tries = 0;
  const timer = setInterval(async () => {
    const up = await probeOllama();
    if (!up && ++tries <= 20) return;
    clearInterval(timer); state.starting = 0; updateView();
    if (up) resendFailed(); else toast("Ollama sigue sin responder. Revisa que esté abierto en el equipo elegido.");
  }, 1500);
}
function resendFailed() { const t = state.failedText; state.failedText = null; if (t) void send(t); }

async function refreshMetrics() {
  if (!state.alive || document.hidden) return;
  try { state.metrics = await api("/smartorch/metrics"); } catch { /* servidor antiguo o sin permiso: se oculta el dato */ }
  if (!state.streaming) try { const r = await api("/smartorch/provider"); if (r?.provider) setProvider(r.provider, r.provider !== "ollama"); } catch { /* sin datos */ }
  renderHeader();
}
async function refreshAll() { await Promise.all([refreshMetrics(), probeOllama(), loadConversations()]); refreshModelPicker(); }

/* ── Conversaciones ─────────────────────────────────────────── */
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString("es", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
/* La conversación abierta se guarda: si el panel se recarga se retoma donde estaba. */
function saveConv(id) { try { if (NATIVE) window.SmartOrchNative.store.set(id || ""); else localStorage.setItem("smartorch_conv", id || ""); } catch { /* sin almacenamiento */ } }
function savedConv() { try { return (NATIVE ? window.SmartOrchNative.store.get() : localStorage.getItem("smartorch_conv")) || ""; } catch { return ""; } }
function setUrl(id) { if (!NATIVE) history.replaceState(null, "", id ? `/?c=${id}` : "/"); }

async function loadConversations() {
  if (!state.alive) return;
  const q = $("search").value.trim();
  try {
    const data = await api(`/smartorch/conversations?limit=100${q ? `&q=${encodeURIComponent(q)}` : ""}`);
    state.convs = data.conversations;
    renderList();
    const cur = state.convs.find((c) => c.id === state.current);
    if (cur && !state.streaming && cur.updated_at > state.lastUpdated) await openConversation(cur.id, true);
  } catch { /* se reintenta en el siguiente ciclo */ }
}

function renderList() {
  if (NATIVE) return;
  const list = $("convList");
  if (!state.convs.length) return list.replaceChildren(el("div", "list-empty", $("search").value ? "Sin resultados" : "Aún no hay conversaciones"));
  list.replaceChildren(...state.convs.map((c) => {
    const row = el("div", "conv" + (c.id === state.current ? " active" : ""));
    row.setAttribute("role", "listitem"); row.tabIndex = 0;
    const main = el("div", "conv-main");
    main.append(el("div", "conv-title", c.title), el("div", "conv-meta", `${c.source} · ${c.message_count} mensajes · ${fmtDate(c.updated_at)}`));
    const act = (name, title, fn) => { const b = button("icon-btn", "", (e) => { e.stopPropagation(); void fn(); }); b.append(icon(name)); b.title = title; b.setAttribute("aria-label", title); return b; };
    const actions = el("div", "conv-actions");
    actions.append(
      act("edit", "Renombrar", async () => { const t = await dialog.prompt("Nuevo título", c.title); if (t) { await api(`/smartorch/conversations/${encodeURIComponent(c.id)}`, { method: "PATCH", body: JSON.stringify({ title: t }) }); void loadConversations(); } }),
      act("trash", "Eliminar", async () => { if (await dialog.confirm("¿Eliminar esta conversación?")) { await api(`/smartorch/conversations/${encodeURIComponent(c.id)}`, { method: "DELETE" }); if (state.current === c.id) newChat(); void loadConversations(); } }));
    row.append(main, actions);
    row.onclick = () => { openConversation(c.id).catch(() => toast("No pude abrir la conversación")); $("sidebar").classList.remove("open"); };
    row.onkeydown = (e) => { if (e.key === "Enter" && e.target === row) row.click(); };
    return row;
  }));
}

async function openConversation(id, silent) {
  if (state.streaming) { toast("Espera a que termine la tarea, o detenla"); return; }
  const conv = await api(`/smartorch/conversations/${encodeURIComponent(id)}`);
  state.current = conv.id; state.lastUpdated = conv.updated_at;
  state.messages = conv.messages.map((m) => ({ role: m.role, content: m.content }));
  saveConv(conv.id); setUrl(conv.id); setContextUse(null);
  renderMessages(); renderList();
  if (!silent) $("input").focus();
}

function newChat() {
  if (state.streaming) { toast("Espera a que termine la tarea, o detenla"); return; }
  state.current = null; state.messages = []; state.lastUpdated = 0;
  saveConv(""); setUrl(""); setContextUse(null);
  renderMessages(); renderList(); $("input").focus();
}
const newId = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : String(Date.now())).slice(0, 12);

/* ── Diffs ──────────────────────────────────────────────────── */
/** Sin las dos líneas de cabecera de cada archivo. Van juntas: un «--- x» suelto es un comentario borrado. */
const diffLines = (text) => text.replace(/^--- .*\n\+\+\+ .*\n(?=@@ )/gm, "").split("\n");
function diffNode(text) {
  const pre = el("pre", "diff");
  for (const line of diffLines(text)) {
    pre.append(el("span", line.startsWith("@@") ? "hunk" : line[0] === "+" ? "add" : line[0] === "-" ? "del" : "", line || " "));
  }
  return pre;
}
const isDiff = (text) => /^@@ /m.test(text || "");
const isCut = (text) => text.includes("\n[... recortado");
function diffStat(text) {
  if (!isDiff(text) || isCut(text)) return null;
  const lines = diffLines(text);
  return { add: lines.filter((l) => l[0] === "+").length, del: lines.filter((l) => l[0] === "-").length };
}
function statNode(s) { const n = el("span", "stat"); n.append(el("b", "", `+${s.add}`), el("i", "", `−${s.del}`)); return n; }

/** Contenido anterior a partir del nuevo y del diff. Así el diff se puede abrir aunque el cambio ya se aplicó. null si no se puede. */
function contentBefore(after, diff) {
  if (diff.startsWith("Archivo nuevo:")) return "";
  if (!isDiff(diff) || isCut(diff)) return null;
  const src = after.replace(/\r\n/g, "\n").split("\n"), out = [];
  let at = 0, inside = false, oldLeft = 0, newLeft = 0; // líneas que faltan del bloque, según su cabecera
  for (const line of diff.replace(/\r\n/g, "\n").split("\n")) {
    const hunk = line.match(/^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/);
    if (hunk) {
      if (oldLeft || newLeft) return null;
      oldLeft = +(hunk[1] ?? 1); newLeft = +(hunk[3] ?? 1);
      const start = newLeft ? +hunk[2] - 1 : +hunk[2];
      while (at < start) out.push(src[at++]);
      inside = true; continue;
    }
    if (!inside || line === "") continue;
    const text = line.slice(1);
    if (line[0] !== "+") { oldLeft--; out.push(text); }
    if (line[0] !== "-") { newLeft--; if (src[at++] !== text) return null; }
  }
  if (oldLeft || newLeft) return null; // el diff no cuadra (p. ej. archivo sin salto de línea final)
  return out.concat(src.slice(at)).join("\n");
}

/* ── Pasos del agente ───────────────────────────────────────── */
const EDIT_LABEL = ["Editando", "Editó", "Editar", "edit"];
const TOOLS = {
  list_files: ["Listando", "Listó", "Listar", "search"], glob: ["Buscando archivos", "Buscó archivos", "Buscar archivos", "search"],
  read_file: ["Leyendo", "Leyó", "Leer", "file"], search_text: ["Buscando", "Buscó", "Buscar", "search"], symbol_context: ["Buscando", "Buscó", "Buscar", "search"],
  write_file: ["Escribiendo", "Escribió", "Escribir", "newfile"], edit_file: EDIT_LABEL, multi_replace: EDIT_LABEL, edit_function: EDIT_LABEL, append_file: EDIT_LABEL,
  add_to_class: EDIT_LABEL, apply_patch: ["Aplicando parche", "Aplicó parche", "Aplicar parche", "edit"], replace_in_files: ["Reemplazando", "Reemplazó", "Reemplazar en el proyecto", "edit"],
  add_test: ["Escribiendo test", "Escribió test", "Agregar test", "test"], run_tests: ["Corriendo tests", "Corrió tests", "Correr los tests", "test"],
  run_command: ["Ejecutando", "Ejecutó", "Ejecutar comando", "terminal"], explore: ["Explorando", "Exploró", "Explorar", "search"],
  spawn_agents: ["Lanzando subagentes", "Terminaron los subagentes", "Lanzar subagentes", "search"],
  web_search: ["Buscando en internet", "Buscó en internet", "Buscar en internet", "globe"], web_fetch: ["Leyendo página", "Leyó página", "Leer una página", "globe"],
  mcp_start: ["Arrancando servidor MCP", "Servidor MCP", "Arrancar un servidor MCP", "plug"],
};
const HIDDEN_TOOLS = new Set(["todo_write", "ask_user"]); // tienen su propia tarjeta
function describe(name) {
  if (TOOLS[name]) return TOOLS[name];
  const mcp = name.match(/^mcp__(.+?)__(.+)$/);
  const label = mcp ? `${mcp[1]}: ${mcp[2]}` : name;
  return [label, label, mcp ? `Usar ${mcp[2]} de ${mcp[1]} (MCP)` : `Usar ${name}`, mcp ? "plug" : "tool"];
}

const pending = new Map(); // id → { card, timer }: lo que espera al usuario

/** Fila de una línea que se despliega. */
function stepNode(iconName, verb, arg) {
  const root = el("div", "step"), row = el("div", "step-row"), head = button("step-head", "", () => toggle());
  const ico = icon(iconName, "step-icon"), verbNode = el("span", "step-verb", verb), argNode = el("span", "step-arg", arg || ""), stateNode = el("span", "step-state");
  const chev = icon("chev", "chev"), body = el("div", "step-body");
  if (arg) argNode.title = arg;
  chev.hidden = body.hidden = true; head.disabled = true;
  head.append(ico, verbNode, argNode, stateNode, chev); row.append(head); root.append(row, body);
  const toggle = (open = body.hidden) => { body.hidden = !open; head.setAttribute("aria-expanded", String(open)); };
  return {
    root, row, head, body, toggle,
    icon: (n, spin) => { ico.innerHTML = svg(n); ico.classList.toggle("spin", !!spin); },
    verb: (t) => { verbNode.textContent = t; }, state: (t) => { stateNode.textContent = t; },
    add: (node) => { body.append(node); if (head.disabled) { head.disabled = false; chev.hidden = false; toggle(false); } },
    stat: (s) => stateNode.before(statNode(s)),
  };
}

function toolStep(ev, turn) {
  const [doing, , , ico] = describe(ev.name), a = ev.args || {};
  const arg = String(a.path || a.module || a.pattern || a.command || a.query || a.url || a.question || a.target || "");
  const step = stepNode(ico, doing, arg);
  Object.assign(step, { name: ev.name, arg, asks: !!ev.needs_approval, preview: ev.preview || "" });
  if (ev.proposed) step.change = { path: ev.proposed.path, after: ev.proposed.content, before: contentBefore(ev.proposed.content, step.preview) };
  const stat = diffStat(step.preview);
  if (stat) { step.stat(stat); step.stats = stat; }
  if (step.preview && step.preview !== arg) step.add(isDiff(step.preview) ? diffNode(step.preview) : el("pre", "", step.preview));
  if (step.change || stat) {
    const b = button("link", "Diff", () => showDiff(step)); b.title = NATIVE && step.change ? "Abrir el diff en el editor" : "Ver el diff";
    step.row.append(b);
  }
  if (step.asks) askApproval(ev, step, turn); else step.icon("spin", true);
  return step;
}

function showDiff(step) {
  // Sin el contenido anterior, el editor compararía con el archivo ya cambiado: entonces se muestra aquí.
  if (NATIVE && step.change && (step.change.before !== null || !step.done)) return toHost({ type: "diff", path: step.change.path, content: step.change.after, before: step.change.before });
  step.turn?.open(true); step.toggle(true); step.root.scrollIntoView({ block: "nearest" });
}

/* ── Aprobaciones y preguntas ───────────────────────────────── */
function countdown(id, seconds) {
  const p = pending.get(id); if (!p || p.timer) return;
  const end = Date.now() + seconds * 1000, node = el("span", "timer");
  node.title = "Si no respondes a tiempo, la acción se cancela";
  p.card.querySelector(".approval-head").append(node);
  const tick = () => {
    const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
    node.textContent = `${left} s`; node.classList.toggle("low", left <= 15);
    if (!left) { p.expire?.(seconds); settle(id); }
  };
  p.timer = setInterval(tick, 500); tick();
}
function settle(id) { const p = pending.get(id); if (!p) return; clearInterval(p.timer); pending.delete(id); p.card.remove(); updateJump(); }

function approvalCard(iconName, title) {
  const card = el("section", "approval"), head = el("div", "approval-head");
  card.setAttribute("aria-label", title);
  head.append(icon(iconName), el("span", "", title)); card.append(head);
  return card;
}

function askApproval(ev, step, turn) {
  const [, , action] = describe(ev.name);
  const card = approvalCard("shield", "Necesita tu aprobación");
  card.append(el("div", "approval-what", isDiff(step.preview) && step.arg ? `${action} ${step.arg}` : action));
  if (step.preview) card.append(isDiff(step.preview) ? diffNode(step.preview) : el("pre", "", step.preview));
  const decide = async (ok) => {
    settle(ev.id); step.root.hidden = false; step.decision = ok ? "yes" : "no";
    step.icon(ok ? "spin" : "dash", ok); step.state(ok ? "" : "Rechazado");
    try { await api("/smartorch/agent/approve", { method: "POST", body: JSON.stringify({ call_id: ev.id, approve: ok }) }); }
    catch { step.state("No se pudo enviar tu decisión"); toast("No se pudo enviar tu decisión"); }
  };
  const actions = el("div", "actions");
  actions.append(button("btn", "Aprobar", () => decide(true)), button("btn reject", "Rechazar", () => decide(false)));
  if (NATIVE && step.change) actions.append(button("link", "Ver diff en el editor", () => showDiff(step)));
  card.append(actions);
  step.root.hidden = true;
  pending.set(ev.id, { card, deny: () => decide(false), expire: (s) => {
    step.root.hidden = false; step.decision = "late"; step.icon("dash"); step.state("Venció");
    turn.note(`Pasaron ${s} s sin respuesta y la acción no se hizo. Si la quieres, vuelve a pedirla.`, true);
    announce("La aprobación venció y la acción se canceló", true);
  } });
  announce(`Necesita tu aprobación: ${action} ${step.arg}`, true);
  return card;
}

function askQuestion(ev) {
  const card = approvalCard("question", ev.question);
  const reply = async (answer) => {
    if (!answer.trim()) return;
    const done = stepNode("question", ev.question, answer); done.state("Respondido"); card.after(done.root); settle(ev.id);
    try { await api("/smartorch/agent/answer", { method: "POST", body: JSON.stringify({ call_id: ev.id, answer }) }); } catch { toast("No se pudo enviar tu respuesta"); }
  };
  if (ev.options?.length) { const opts = el("div", "actions"); ev.options.forEach((o) => opts.append(button("btn secondary", o, () => reply(o)))); card.append(opts); }
  const form = el("form", "answer"), input = el("input"), go = el("button", "btn", "Responder");
  input.placeholder = "Escribe tu respuesta"; input.setAttribute("aria-label", ev.question);
  form.onsubmit = (e) => { e.preventDefault(); void reply(input.value); };
  form.append(input, go); card.append(form);
  pending.set(ev.id, { card, expire: () => { const late = stepNode("question", ev.question, ""); late.state("Venció sin respuesta"); card.after(late.root); } });
  announce(`Pregunta: ${ev.question}`, true);
  return card;
}

function denyPending() {
  for (const [id, p] of [...pending]) {
    if (p.deny) void p.deny();
    else { settle(id); api("/smartorch/agent/approve", { method: "POST", body: JSON.stringify({ call_id: id, approve: false }) }).catch(() => {}); }
  }
}

function todoNode(todos) {
  const card = el("div", "todo");
  card.append(el("div", "todo-title", `Tareas: ${todos.filter((t) => t.done).length} de ${todos.length}`));
  for (const t of todos) { const row = el("div", "todo-item" + (t.done ? " done" : "")); row.append(icon(t.done ? "check" : "box"), el("span", "", t.text)); card.append(row); }
  return card;
}

/* ── Un turno del asistente ─────────────────────────────────── */
function createTurn() {
  const root = el("article", "msg assistant"); root.setAttribute("aria-label", "SmartOrch");
  const work = el("div", "work"), head = button("work-head", "", () => turn.open(log.hidden)), title = el("span", "", "Trabajando"), log = el("div", "log");
  const live = el("div", "live"), liveText = el("span"), body = el("div", "body");
  head.append(icon("chev", "chev"), title); head.hidden = true; head.setAttribute("aria-expanded", "true");
  live.append(icon("spin", "spin"), liveText);
  work.append(head, log, live); root.append(work, body);
  const started = Date.now(); let doing = "Pensando", raf = 0;
  const seconds = () => Math.round((Date.now() - started) / 1000);
  const tick = () => { const s = seconds(); liveText.textContent = s > 2 ? `${doing}… ${s} s` : `${doing}…`; };
  const clock = setInterval(tick, 1000); tick();

  const turn = {
    root, steps: 0, errors: 0, answer: "", cards: new Map(), files: new Map(), sub: null, stats: null, plan: "", error: "", todo: null, think: null,
    open: (yes) => { log.hidden = !yes; head.setAttribute("aria-expanded", String(yes)); },
    doing: (text) => { doing = text; tick(); },
    append: (node, agent) => { head.hidden = false; (agent && turn.sub ? turn.sub : log).append(node); },
    note: (text, warn, agent) => turn.append(el("div", "note" + (warn ? " warn" : ""), text), agent),
    paint: () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; body.innerHTML = renderMarkdown(turn.answer); follow(); }); },
    thinking: (text, secs) => {
      if (!turn.think || state.mode !== "ask") { turn.think = stepNode("bulb", "Razonamiento", ""); turn.think.text = el("div", "body thought"); turn.think.add(turn.think.text); turn.append(turn.think.root); }
      if (secs) turn.think.state(`${secs} s`);
      turn.think.text.innerHTML = renderMarkdown(text || "");
    },
    finish: (stopped) => {
      clearInterval(clock); cancelAnimationFrame(raf); live.remove();
      for (const s of turn.cards.values()) if (s && !s.done) { s.icon("dash"); s.verb(describe(s.name)[1]); s.state(s.decision === "no" ? "Rechazado" : "Detenido"); }
      body.innerHTML = renderMarkdown(turn.answer);
      if (head.hidden) work.remove();
      else {
        title.textContent = [`${stopped ? "Detenido a los" : "Trabajó"} ${seconds()} s`, turn.steps ? `${turn.steps} ${turn.steps === 1 ? "paso" : "pasos"}` : "", turn.errors ? `${turn.errors} con error` : ""].filter(Boolean).join(" · ");
        turn.open(turn.errors > 0 || !!log.querySelector(".note.warn"));
      }
    },
  };
  return turn;
}

function agentEvent(ev, turn) {
  switch (ev.type) {
    case "text": turn.note(ev.content, /^⚠/.test(ev.content), ev.agent); break;
    case "todo": { const node = todoNode(ev.todos); if (turn.todo) turn.todo.replaceWith(node); else turn.append(node); turn.todo = node; break; }
    case "ask": turn.append(askQuestion(ev)); countdown(ev.id, ev.timeout || 90); break;
    case "approval_wait": countdown(ev.id, ev.timeout || 90); break;
    case "step": if (ev.context_chars && ev.context_budget && !ev.agent) setContextUse(ev.context_chars / ev.context_budget); turn.doing("Pensando"); break;
    case "provider": providerNote(ev.provider, ev.remote, turn); break;
    case "compact": turn.note("Contexto compactado para ahorrar memoria.", false, ev.agent); break;
    case "thinking": turn.thinking(ev.text); break;
    case "candidate":
      turn.files.clear();
      turn.note(`Los tests siguen fallando: deshice los cambios y pruebo otro enfoque (intento ${ev.attempt} de ${ev.of}).`); break;
    case "tool_call": {
      if (HIDDEN_TOOLS.has(ev.name)) { turn.cards.set(ev.id, null); break; }
      const step = toolStep(ev, turn);
      step.turn = turn; turn.cards.set(ev.id, step); turn.steps++;
      turn.append(step.root, ev.agent);
      if (step.asks) { step.root.after(pending.get(ev.id).card); turn.doing("Esperando tu respuesta"); } else turn.doing(describe(ev.name)[0]);
      if (ev.name === "explore" || ev.name === "spawn_agents") { turn.sub = el("div", "sub"); step.root.after(turn.sub); }
      break;
    }
    case "tool_result": toolResult(ev, turn); break;
    case "final": if (!ev.agent) { turn.answer = ev.content; if (ev.plan) turn.plan = ev.content; turn.paint(); } break;
    case "error": turn.error = ev.message; break;
    case "done": turn.stats = ev; break;
  }
  follow();
}

function toolResult(ev, turn) {
  const step = turn.cards.get(ev.id);
  if (ev.name === "explore" || ev.name === "spawn_agents") turn.sub = null;
  turn.doing("Pensando");
  if (!step) { settle(ev.id); return; }
  // El servidor también vigila el plazo: su aviso puede llegar antes que nuestro contador.
  if (pending.has(ev.id)) { if (/Sin respuesta del usuario/.test(ev.output || "")) pending.get(ev.id).expire(90); settle(ev.id); step.root.hidden = false; }
  step.done = true;
  step.verb(describe(ev.name)[1]);
  if (step.decision === "no" || step.decision === "late") return;
  step.root.classList.add(ev.ok ? "ok" : "bad");
  step.icon(ev.ok ? "check" : "close"); step.state(ev.ok ? "" : "Falló");
  if (ev.output) step.add(el("pre", "", ev.output));
  if (!ev.ok) { turn.errors++; step.toggle(true); return; }
  if (step.change) {
    const first = turn.files.get(step.change.path);
    turn.files.set(step.change.path, { step, path: step.change.path, after: step.change.after, before: first ? first.before : step.change.before, stats: first ? null : step.stats });
  }
}

function filesNode(turn, checkpoint) {
  const box = el("div", "files"), head = el("div", "files-head"), n = turn.files.size;
  head.append(el("span", "", n === 1 ? "1 archivo cambiado" : `${n} archivos cambiados`));
  if (checkpoint) {
    const undo = button("link", "Deshacer", async () => {
      undo.disabled = true;
      try { await api("/smartorch/checkpoints/undo", { method: "POST", body: JSON.stringify({ workspace: state.workspace || undefined, id: checkpoint }) }); undo.textContent = "Deshecho"; }
      catch { undo.disabled = false; toast("No se pudo deshacer"); }
    });
    undo.title = "Restaura los archivos como estaban antes de esta tarea"; head.append(undo);
  }
  box.append(head);
  for (const f of turn.files.values()) {
    const row = el("div", "file-row");
    const name = NATIVE ? button("link", f.path, () => toHost({ type: "openFile", path: f.path })) : el("span", "step-arg", f.path);
    row.append(name); if (f.stats) row.append(statNode(f.stats));
    row.append(button("btn secondary", "Diff", () => (NATIVE && f.before !== null ? toHost({ type: "diff", path: f.path, content: f.after, before: f.before }) : showDiff(f.step))));
    box.append(row);
  }
  return box;
}

function providerNote(name, remote, turn) {
  if (!setProvider(name, remote)) return;
  turn.note(remote ? `Desde aquí responde ${name}, una API remota: tus mensajes y tu código salen de este equipo.` : "De vuelta en Ollama local: nada sale de este equipo.", remote);
}

function setContextUse(ratio) {
  const node = $("ctxUse"); node.hidden = ratio == null; if (ratio == null) return renderChips();
  const pct = Math.min(100, Math.round(ratio * 100));
  node.textContent = `Contexto ${pct}%`; node.classList.toggle("high", pct > 80); renderChips();
}

/* ── Preferencias y comandos de control ─────────────────────── */
function savePref(k, v) { try { localStorage.setItem("smartorch_" + k, v); } catch { /* sin almacenamiento */ } }
function loadPref(k, d) { try { return localStorage.getItem("smartorch_" + k) ?? d; } catch { return d; } }
const PLACEHOLDERS = { ask: "Pregunta sobre tu proyecto (/ para comandos)", plan: "Describe qué quieres lograr y preparo un plan", agent: "Pide un cambio o una tarea (/ para comandos)" };

function setMode(mode) {
  if (!PLACEHOLDERS[mode]) mode = "agent";
  state.mode = mode; savePref("mode", mode); $("mode").value = mode;
  $("approval").hidden = mode !== "agent"; $("webToggle").hidden = mode === "ask" || !state.caps.web;
  $("input").placeholder = PLACEHOLDERS[mode]; renderChips(); renderHeader();
}
function setEffort(effort) { state.effort = effort; savePref("effort", effort); $("effort").value = effort; if (!$("effort").value) setEffort("normal"); }
function setApproval(value) { const s = $("approval"); s.value = value; s.dataset.value = value; }
function setWeb(on) { state.web = on; savePref("web", on ? "1" : "0"); $("webToggle").setAttribute("aria-pressed", String(on)); }
function setCtx(on) { state.ctx = on; savePref("ctx", on ? "1" : "0"); $("ctxToggle").setAttribute("aria-pressed", String(on)); }
function renderChips() { $("chips").hidden = ![...$("chips").children].some((n) => (n.id === "attachments" ? n.childElementCount : !n.hidden)); }
async function setPentest(on) {
  if (on && !(await dialog.confirm("Modo pentest: solo para objetivos con autorización escrita (contrato o acuerdo). ¿Confirmas que tienes permiso?"))) on = false;
  state.pentest = on; $("pentestChip").hidden = !on; renderChips();
  toast(on ? "Modo pentest activado" : "Modo pentest desactivado");
}

function handleControl(text) {
  const m = text.match(/^\/(plan|agente|preguntar|rapido|normal|maximo|web|pentest|init)\b\s*([\s\S]*)$/i);
  if (!m) return false;
  const cmd = m[1].toLowerCase(), rest = m[2].trim();
  clearInput();
  if (cmd === "init") { setMode("agent"); void send(INIT_PROMPT, { display: "/init" }); }
  else if (cmd === "web") { if (state.caps.web) setWeb(!state.web); toast(!state.caps.web ? "La búsqueda web está desactivada en este servidor" : state.web ? "Búsqueda web activada: apruebas cada consulta" : "Búsqueda web desactivada"); }
  else if (cmd === "pentest") void setPentest(!state.pentest);
  else {
    if (["plan", "agente", "preguntar"].includes(cmd)) setMode(cmd === "agente" ? "agent" : cmd === "preguntar" ? "ask" : "plan"); else setEffort(cmd);
    if (rest) void send(rest);
  }
  return true;
}

function expandSlash(text) {
  const m = text.match(/^\/(\w+)\s*([\s\S]*)$/);
  if (!m || !SLASH[m[1]]) return text;
  return m[2].trim() ? `${SLASH[m[1]][1]}\n\n${m[2].trim()}` : SLASH[m[1]][1];
}

/* ── Envío ──────────────────────────────────────────────────── */
function clearInput() { $("input").value = ""; hideSlash(); }
function setBusy(busy) { state.streaming = busy; $("sendBtn").hidden = busy; $("stopBtn").hidden = !busy; updateJump(); }
const SOURCE = NATIVE ? "vscode" : "web";
const STEPS = { router: "Eligiendo cómo responder", rag: "Buscando en el proyecto", cot: "Planeando la respuesta", thinking: "Razonando", llm_start: "Escribiendo", llm: "Escribiendo" };

async function send(raw, opts = {}) {
  const text = (raw ?? $("input").value).trim();
  const images = opts.images || state.images.map((i) => i.data.replace(/^data:image\/[\w+.-]+;base64,/, ""));
  if (!text && !images.length) return;
  if (state.alive === false) { $("input").value = text; toast("El servidor está apagado: tu mensaje sigue en la caja"); return; }
  if (state.streaming) { // se envía al terminar la tarea en curso
    state.queue.push({ text, opts: { ...opts, images } });
    clearInput(); state.images = []; renderAttachments(); renderQueue(); return;
  }
  if (/^\/analizar\b/i.test(text)) return runAnalysis(text);
  if (handleControl(text)) return;
  if (raw == null || !opts.keepInput) clearInput();
  state.current ||= newId(); saveConv(state.current); setUrl(state.current);
  state.images = []; renderAttachments();
  setBusy(true); // desde ya: esperar el contexto del editor no debe permitir un segundo envío

  let content = expandSlash(text || "Analiza esta imagen adjunta."), display = opts.display ?? text;
  if (NATIVE && state.ctx && !opts.noContext) {
    const ctx = await editorContext(), code = ctx && (ctx.selection || ctx.text);
    if (code) { content = `Archivo \`${ctx.file}\` (${ctx.language}):\n\`\`\`${ctx.language}\n${code}\n\`\`\`\n\n${content}`; display = `\`${ctx.file}\`${ctx.selection ? " (selección)" : ""}\n${display}`; }
  }
  state.messages.push({ role: "user", content, display, ...(images.length ? { images } : {}) });
  const turn = createTurn();
  $("messages").append(userNode(display, images), turn.root);
  updateView(); follow(true);

  const controller = state.abort = new AbortController();
  const messages = state.messages.map((m) => ({ role: m.role, content: m.content, ...(m.images?.length ? { images: m.images } : {}) }));
  const common = { effort: state.effort, conversation_id: state.current, source: SOURCE, title: opts.display ?? text, messages };
  let stopped = false;
  try {
    if (state.mode !== "ask") {
      await transport.stream("/smartorch/agent/run", { ...common, mode: state.mode, approval: $("approval").value, web: state.web, pentest: state.pentest, pentest_authorized: state.pentest,
        workspace: state.workspace || undefined }, (ev) => agentEvent(ev, turn), controller.signal);
    } else {
      await transport.stream("/v1/chat/completions", { ...common, stream: true, max_tokens: 2048, workspace: WORKSPACE || undefined }, (ev) => {
        if (ev.type === "status") { if (STEPS[ev.step]) turn.doing(STEPS[ev.step]); if (ev.provider) providerNote(ev.provider, ev.remote, turn); }
        else if (ev.type === "thinking") turn.thinking(ev.text, ev.elapsed);
        else if (ev.type === "done") turn.stats = ev;
        else if (ev.choices?.[0]?.delta?.content) { turn.answer += ev.choices[0].delta.content; turn.paint(); }
      }, controller.signal);
    }
  } catch (e) {
    if (e.name === "AbortError") stopped = true; else turn.error = e.message;
  }
  state.abort = null; setBusy(false); denyPending();
  turn.finish(stopped);
  finishTurn(turn, text, { ...opts, images }, stopped);
  state.messages.push({ role: "assistant", content: turn.answer || (stopped ? "(detenido por el usuario)" : "(sin respuesta)") });
  state.lastUpdated = Infinity; // este turno ya está en pantalla: que no lo recargue del servidor
  follow();
  if (turn.error) void checkHealth(true);
  await loadConversations();
  const cur = state.convs.find((c) => c.id === state.current);
  if (cur) state.lastUpdated = cur.updated_at;
  void refreshMetrics();
  drainQueue();
}

function finishTurn(turn, text, opts, stopped) {
  const { root, stats } = turn;
  if (turn.files.size) root.append(filesNode(turn, stats?.checkpoint));
  if (/Ollama no disponible/.test(turn.answer + turn.error)) { state.failedText = text; state.ollamaDown = true; updateView(); }
  if (turn.error || (!turn.answer && !stopped)) {
    const box = el("div", "notice"), network = /fetch failed|terminated|network|ECONN/i.test(turn.error);
    box.append(el("span", "", network ? "Se cortó la conexión con el servidor." : turn.error || "El modelo terminó sin responder."));
    box.append(button("btn secondary", "Reintentar", () => { if (state.streaming || !state.alive) return toast(state.streaming ? "Hay una tarea en curso" : "El servidor está apagado"); box.remove(); void send(text, { ...opts, keepInput: true }); }));
    root.append(box);
    announce(box.firstChild.textContent, true);
  } else if (!stopped) announce("Respuesta lista");
  if (turn.plan) {
    const bar = el("div", "actions plan");
    bar.append(button("btn", "Ejecutar este plan", () => { bar.remove(); setMode("agent"); void send("Ejecuta el siguiente plan aprobado, paso a paso, y verifica al terminar:\n\n" + turn.plan, { display: "Ejecutar el plan", noContext: true, keepInput: true }); }),
      button("btn secondary", "Ajustar el plan", () => { bar.remove(); $("input").placeholder = "Dime qué quieres cambiar del plan"; $("input").focus(); }));
    root.append(bar);
  }
  if (stats) {
    const remote = stats.provider && stats.provider !== "ollama";
    const meta = [remote ? stats.provider : stats.model, stats.tokens_per_sec ? `${stats.tokens_per_sec.toFixed(1)} tok/s` : "", stats.elapsed ? `${stats.elapsed} s` : ""].filter(Boolean).join(" · ");
    if (meta) root.append(el("div", "meta", meta));
  }
}

async function runAnalysis(text) {
  state.current ||= newId(); saveConv(state.current);
  clearInput(); setBusy(true); $("stopBtn").hidden = true;
  const turn = createTurn(); turn.doing("Analizando el proyecto");
  $("messages").append(userNode(text), turn.root); updateView(); follow(true);
  let ok = true;
  try { turn.answer = await api(`/smartorch/analysis/report?${state.workspace ? `root=${encodeURIComponent(state.workspace)}&` : ""}refresh=true`); }
  catch (e) { ok = false; turn.answer = `No pude analizar el proyecto: ${e.message}. Indexa la carpeta primero.`; }
  turn.finish(); setBusy(false); follow();
  state.messages.push({ role: "user", content: text }, { role: "assistant", content: turn.answer });
  if (ok) try {
    state.lastUpdated = Infinity;
    for (const m of state.messages.slice(-2)) await api(`/smartorch/conversations/${encodeURIComponent(state.current)}/messages`, { method: "POST", body: JSON.stringify({ role: m.role, content: m.content, source: SOURCE }) });
    await loadConversations();
    state.lastUpdated = state.convs.find((c) => c.id === state.current)?.updated_at ?? state.lastUpdated;
  } catch { /* el informe ya está en pantalla */ }
  drainQueue();
}

function stop() {
  // Lo que estaba en cola vuelve a la caja: detener no debe borrar lo que escribiste.
  const waiting = state.queue.splice(0).map((q) => q.text).filter(Boolean);
  if (waiting.length) $("input").value = [...waiting, $("input").value].filter(Boolean).join("\n\n");
  renderQueue();
  denyPending();
  state.abort?.abort();
  if (state.current) api("/smartorch/agent/cancel", { method: "POST", body: JSON.stringify({ conversation_id: state.current }) }).catch(() => {});
}

function renderQueue() {
  const box = $("queue"), n = state.queue.length; box.hidden = !n;
  if (n) box.replaceChildren(n === 1 ? "1 mensaje en cola: se envía al terminar." : `${n} mensajes en cola: se envían al terminar.`, button("link", "Quitar", () => { state.queue = []; renderQueue(); }));
}
function drainQueue() { if (state.streaming || !state.queue.length) return; const next = state.queue.shift(); renderQueue(); void send(next.text, { ...next.opts, keepInput: true }); }

/* ── Adjuntos ───────────────────────────────────────────────── */
function addImage(file) {
  if (!file?.type.startsWith("image/")) return;
  const reader = new FileReader();
  reader.onload = () => { if (state.images.length >= 5) return toast("Máximo 5 imágenes por mensaje"); state.images.push({ data: reader.result, name: file.name || "captura.png" }); renderAttachments(); };
  reader.readAsDataURL(file);
}
function renderAttachments() {
  $("attachments").replaceChildren(...state.images.map((img, i) => {
    const chip = button("chip", "", () => { state.images.splice(i, 1); renderAttachments(); }), thumb = el("img");
    thumb.src = img.data; thumb.alt = ""; chip.title = `Quitar ${img.name}`; chip.setAttribute("aria-label", chip.title);
    chip.append(thumb, img.name.length > 20 ? img.name.slice(0, 18) + "…" : img.name, icon("close"));
    return chip;
  }));
  renderChips();
}

/* ── Menú de comandos ───────────────────────────────────────── */
let slashSel = 0;
function slashMatches() { const v = $("input").value; return !/^\/\w*$/.test(v) ? [] : Object.entries({ ...CONTROL_MENU, ...SLASH, ...CONTROL_MENU }).filter(([k]) => k.startsWith(v.slice(1).toLowerCase())); }
function hideSlash() { $("slashMenu").hidden = true; slashSel = 0; }
function showSlash() {
  const items = slashMatches(), menu = $("slashMenu");
  if (!items.length) return hideSlash();
  slashSel = Math.min(slashSel, items.length - 1);
  menu.replaceChildren(...items.map(([k, [label]], i) => {
    const row = el("div", "slash-item"); row.setAttribute("role", "option"); row.setAttribute("aria-selected", String(i === slashSel));
    row.append(el("b", "", "/" + k), el("span", "", label));
    row.onmousedown = (e) => { e.preventDefault(); pickSlash(k); };
    return row;
  }));
  menu.hidden = false; menu.children[slashSel].scrollIntoView({ block: "nearest" });
}
function pickSlash(k) { $("input").value = `/${k} `; hideSlash(); $("input").focus(); }

/* ── Mensajes de la extensión ───────────────────────────────── */
function onHost(m) {
  if (m.type === "dialogResult") { dialogs.get(m.id)?.(m.value); dialogs.delete(m.id); }
  else if (m.type === "context") { contextWaiter?.(m); contextWaiter = null; }
  else if (m.type === "server") setAlive(!!m.alive, { url: m.url, remote: !!m.remote }, m.certain);
  else if (m.type === "ollamaStarting") watchOllama();
  else if (m.type === "startCancelled") { state.starting = 0; state.installing = false; updateView(); }
  else if (m.type === "installing" || m.type === "installed") setInstalling(m.type === "installing");
  else if (["prompt", "newChat", "open"].includes(m.type)) { state.pendingHost.push(m); flushHost(); }
}
function flushHost() {
  if (state.alive === false) { // sin servidor no se envía nada, pero el texto no se pierde
    for (const m of state.pendingHost.splice(0)) if (m.type === "prompt" && typeof m.text === "string") $("input").value = m.text;
    return;
  }
  if (!state.booted) return;
  for (const m of state.pendingHost.splice(0)) {
    if (m.type === "newChat") newChat();
    else if (m.type === "open" && typeof m.conv === "string") openConversation(m.conv).catch(() => toast("No encontré esa conversación"));
    else if (m.type === "prompt" && typeof m.text === "string") {
      if (!state.streaming) newChat();
      if (m.send) void send(m.text, { noContext: true, keepInput: true }); else { $("input").value = m.text; $("input").focus(); }
    }
  }
}

/* ── Proveedores de IA ──────────────────────────────────────── */
let catalogCache = [];
let lastCfg = null; // última config leída (para saber qué proveedor está activo en modo "Proveedor")

/** Mensaje de error legible: el 404 típico es un servidor desactualizado. */
function fail(e) {
  const msg = String(e && e.message || e);
  return /\b404\b/.test(msg)
    ? "404: el servidor no tiene estos endpoints — reinícialo (smartorch serve) y vuelve a intentar."
    : "Error: " + msg;
}

/** Id y etiqueta del proveedor activo (el que se usa en modo Híbrido y como forzado en modo Proveedor). */
function activeInfo(cfg) {
  if (!cfg || !cfg.providers) return null;
  const id = cfg.active_provider || Object.keys(cfg.providers)[0] || "";
  if (!id || !cfg.providers[id]) return null;
  return { id, label: (cfg.providers[id].label || id) };
}

function modeLabel(cfg) {
  if (!cfg) return "";
  const m = cfg.cloud_mode || "auto";
  if (m === "ollama") return "Local";
  if (m === "auto") return "Híbrido";
  const p = (cfg.providers || {})[m];
  return "Proveedor: " + ((p && p.label) || m);
}

function cfgStatus(msg, ok) {
  const s = $("cfgStatus");
  s.textContent = msg;
  s.classList.toggle("error", !ok);
}

async function patchCloudConfig(body) {
  return transport.request("/smartorch/cloud-config", { method: "POST", body: JSON.stringify(body) });
}

function renderProviderRow(id, data) {
  const row = $("providerRowTpl").content.firstElementChild.cloneNode(true);
  row.dataset.id = id;
  paintIcons(row);
  row.querySelector(".prov-label-input").value = data.label || id;
  row.querySelector(".prov-key-input").placeholder = data.api_key || "Pégala aquí: se guarda en el equipo del servidor";
  row.querySelector(".prov-url-input").value = data.base_url || "";
  row.querySelector(".prov-model-input").value = data.model || "";
  row.querySelector(".prov-free-badge").hidden = !data.free;
  row.querySelector(".prov-radio").value = id;
  row.querySelector(".prov-radio").checked = data._active;

  const status = row.querySelector(".prov-row-status");
  const setStatus = (msg, ok) => { status.textContent = msg; status.className = "prov-row-status" + (ok === undefined ? "" : ok ? " good" : " error"); };

  let saveTimer = null;
  const scheduleSave = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      const patch = {
        label: row.querySelector(".prov-label-input").value.trim() || id,
        base_url: row.querySelector(".prov-url-input").value.trim(),
        model: row.querySelector(".prov-model-input").value.trim(),
      };
      const key = row.querySelector(".prov-key-input").value.trim();
      if (key) patch.api_key = key;
      try {
        await patchCloudConfig({ providers: { [id]: patch } });
        if (key) row.querySelector(".prov-key-input").value = "";
        setStatus("Guardado", true);
        void refreshMetrics();
      } catch (e) { setStatus(fail(e), false); }
    }, 500);
  };
  row.querySelectorAll(".prov-label-input,.prov-url-input,.prov-model-input,.prov-key-input")
    .forEach((inp) => inp.addEventListener("input", scheduleSave));

  row.querySelector(".prov-radio").addEventListener("change", async () => {
    try {
      await patchCloudConfig({ active_provider: id });
      lastCfg = lastCfg ? { ...lastCfg, active_provider: id } : lastCfg;
      if ($("cfgMode").value === "cloud") {
        await patchCloudConfig({ cloud_mode: id }); // el modo "proveedor" fuerza el activo: que siga a la selección
        lastCfg = lastCfg ? { ...lastCfg, cloud_mode: id } : lastCfg;
        updateModeHint();
      }
      setStatus("Activo", true);
      refreshModelPicker();
      void refreshMetrics();
    } catch (e) { setStatus(fail(e), false); }
  });

  row.querySelector(".prov-remove").addEventListener("click", async () => {
    const ok = await dialog.confirm(`¿Quitar "${data.label || id}"? Esto borra su API key guardada.`);
    if (!ok) return;
    await patchCloudConfig({ providers: { [id]: null } });
    row.remove();
    try { await syncModeFromServer(); } catch { /* el servidor viejo no tiene cloud-config */ }
    void refreshMetrics();
  });

  row.querySelector(".prov-load-models").addEventListener("click", async () => {
    const base_url = row.querySelector(".prov-url-input").value.trim();
    const key = row.querySelector(".prov-key-input").value.trim();
    setStatus("Buscando modelos…");
    try {
      const q = new URLSearchParams({ provider_id: id });
      if (base_url) q.set("base_url", base_url);
      if (key) q.set("api_key", key);
      const r = await transport.request(`/smartorch/providers/models?${q}`);
      const sel = row.querySelector(".prov-model-select");
      sel.innerHTML = '<option value="">Modelos disponibles</option>' +
        (r.models || []).map((m) => `<option value="${esc(m.id)}">${esc(m.id)}${m.free ? " · gratis" : ""}</option>`).join("");
      setStatus(`${(r.models || []).length} modelos encontrados`, true);
    } catch (e) { setStatus(fail(e), false); }
  });
  row.querySelector(".prov-model-select").addEventListener("change", (e) => {
    if (e.target.value) { row.querySelector(".prov-model-input").value = e.target.value; scheduleSave(); }
  });

  return row;
}

function updateModeHint() {
  const mode = $("cfgMode").value;
  $("thresholds").hidden = mode !== "auto";
  if (mode === "ollama") {
    $("cfgModeHint").textContent = "Ningún mensaje sale de este equipo. Los proveedores de abajo solo se usan si eliges otro modo.";
  } else if (mode === "cloud") {
    const act = activeInfo(lastCfg);
    $("cfgModeHint").textContent = act
      ? `Todos tus mensajes van a ${act.label}, fuera de este equipo, hasta que cambies el modo.`
      : "Agrega un proveedor abajo y márcalo como activo para poder forzarlo aquí.";
  } else {
    $("cfgModeHint").textContent = "Usa Ollama. Si el equipo se satura, esa petición va al proveedor activo y el chat te avisa.";
  }
}

async function openCloudModal() {
  try {
    if (!catalogCache.length) {
      const c = await transport.request("/smartorch/providers/catalog");
      catalogCache = c.catalog || [];
      $("cfgCatalog").innerHTML = '<option value="">Elige un proveedor</option>' +
        catalogCache.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("") +
        '<option value="custom">Personalizado (otra API compatible con OpenAI)</option>';
    }
    const cfg = await transport.request("/smartorch/cloud-config");
    lastCfg = cfg;
    const forced = cfg.cloud_mode && cfg.cloud_mode !== "auto" && cfg.cloud_mode !== "ollama";
    $("cfgMode").value = cfg.cloud_mode === "ollama" ? "ollama" : forced ? "cloud" : "auto";
    $("cfgVram").value = cfg.offload_vram_pct ?? 101;
    $("cfgCpu").value  = cfg.offload_cpu_pct  ?? 90;
    $("cfgRam").value  = cfg.offload_ram_pct  ?? 90;
    updateModeHint();

    $("providerList").innerHTML = "";
    const entries = Object.entries(cfg.providers || {});
    if (!entries.length) {
      $("providerList").innerHTML = '<div class="provider-empty">Aún no agregas ningún proveedor cloud. Todo corre en Ollama local.</div>';
    } else {
      for (const [id, data] of entries) {
        $("providerList").append(renderProviderRow(id, { ...data, _active: id === cfg.active_provider }));
      }
    }
    cfgStatus("", true);
    refreshModelPicker();
  } catch (e) {
    cfgStatus(fail(e), false);
  }
  if (!$("providers").open) $("providers").showModal();
}

/** Relee la config del servidor y realinea `lastCfg` y el select de modo (tras borrar/agregar/cambiar proveedor). */
async function syncModeFromServer() {
  const cfg = await transport.request("/smartorch/cloud-config");
  lastCfg = cfg;
  const forcedValid = cfg.cloud_mode !== "auto" && cfg.cloud_mode !== "ollama"
    && cfg.providers && cfg.providers[cfg.cloud_mode];
  $("cfgMode").value = cfg.cloud_mode === "ollama" ? "ollama" : (forcedValid ? "cloud" : "auto");
  updateModeHint();
  refreshModelPicker();
}

/* ── Selector rápido de modelo (DeepSeek V4 Pro ↔ V4 Flash) ───────────────
   "Auto" deja que el esfuerzo decida (Flash en rápido/normal, Pro en máximo).
   Elegir un modelo concreto lo fija para todo (model_roles fast=deep). */
const AUTO_LABEL = "Automático, según el esfuerzo";

function pinnedModel(prov) {
  const roles = prov && prov.model_roles;
  if (!roles || !roles.fast || !roles.deep) return "";
  return roles.fast === roles.deep ? roles.fast : "";
}

async function refreshModelPicker() {
  const sel = $("modelPicker");
  if (!sel) return;
  try {
    const cfg = lastCfg || await transport.request("/smartorch/cloud-config");
    lastCfg = cfg;
    const forced = cfg.cloud_mode && cfg.cloud_mode !== "auto" && cfg.cloud_mode !== "ollama";
    const pid = forced ? cfg.cloud_mode : "";
    const prov = pid && cfg.providers ? cfg.providers[pid] : null;
    sel.hidden = !forced || !prov;
    renderHeader();
    if (sel.hidden) return;
    sel.dataset.pid = pid;
    const pinned = pinnedModel(prov);
    const current = pinned || prov.model || "";
    if (sel.dataset.pid === pid && sel.dataset.built === pid) {
      sel.value = pinned || "";
      return;
    }
    let models = [];
    try {
      const r = await transport.request(`/smartorch/providers/models?provider_id=${encodeURIComponent(pid)}`);
      models = (r.models || []).map((m) => m.id || m).filter(Boolean);
    } catch { /* sin lista en vivo */ }
    if (current && !models.includes(current)) models.unshift(current);
    sel.innerHTML = `<option value="">${AUTO_LABEL}</option>` +
      models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    sel.value = pinned || "";
    sel.dataset.built = pid;
    sel.title = pinned ? `Modelo fijo: ${pinned}` : AUTO_LABEL;
  } catch { sel.hidden = true; }
}

$("modelPicker").addEventListener("change", async () => {
  const sel = $("modelPicker");
  const pid = sel.dataset.pid, model = sel.value;
  if (!pid) return;
  try {
    if (!model) {
      // Auto: quita el pin (model) y el override de roles → vuelve a Flash (normal) / Pro (máximo)
      const fast = lastCfg?.model_roles_default?.[pid]?.fast || "";
      await patchCloudConfig({ providers: { [pid]: fast ? { model: fast, model_roles: {} } : { model_roles: {} } } });
      if (lastCfg?.providers?.[pid]) {
        lastCfg.providers[pid] = { ...lastCfg.providers[pid], ...(fast ? { model: fast } : {}), model_roles: {} };
      }
      toast("Modelo automático, según el esfuerzo");
    } else {
      await patchCloudConfig({ providers: { [pid]: { model, model_roles: { fast: model, deep: model } } } });
      if (lastCfg?.providers?.[pid]) lastCfg.providers[pid] = { ...lastCfg.providers[pid], model, model_roles: { fast: model, deep: model } };
      toast(`Modelo fijo: ${model}`);
    }
    sel.title = model ? `Modelo fijo: ${model}` : AUTO_LABEL;
  } catch (e) { toast(fail(e)); }
});

$("cfgMode").addEventListener("change", async () => {
  updateModeHint();
  const mode = $("cfgMode").value;
  try {
    if (mode === "cloud") {
      const cfg = await transport.request("/smartorch/cloud-config");
      lastCfg = cfg;
      const act = activeInfo(cfg);
      if (!act) {
        cfgStatus("Aún no hay proveedores configurados — agrega uno abajo y márcalo como activo.", false);
        $("cfgMode").value = cfg.cloud_mode === "ollama" ? "ollama" : "auto";
        updateModeHint();
        return;
      }
      await patchCloudConfig({ cloud_mode: act.id });
      lastCfg = { ...cfg, cloud_mode: act.id };
      $("cfgModeHint").textContent = `Todos tus mensajes van a ${act.label}, fuera de este equipo, hasta que cambies el modo.`;
    } else {
      await patchCloudConfig({ cloud_mode: mode });
      if (lastCfg) lastCfg = { ...lastCfg, cloud_mode: mode };
    }
    cfgStatus("Modo guardado", true);
    refreshModelPicker();
    void refreshMetrics();
  } catch (e) { cfgStatus(fail(e), false); }
});

for (const [id, field] of [["cfgVram", "offload_vram_pct"], ["cfgCpu", "offload_cpu_pct"], ["cfgRam", "offload_ram_pct"]]) {
  $(id).addEventListener("change", async () => {
    const input = $(id), value = Number(input.value);
    // Una casilla vacía no es 0 %: guardaría que todo vaya al proveedor externo
    if (!Number.isInteger(value) || value < Number(input.min) || value > Number(input.max)) {
      cfgStatus(`Escribe un número entre ${input.min} y ${input.max}; no se guardó.`, false);
      return;
    }
    try { await patchCloudConfig({ [field]: value }); cfgStatus("Guardado", true); }
    catch (e) { cfgStatus(fail(e), false); }
  });
}

$("cfgAddProvider").addEventListener("click", async () => {
  const pick = $("cfgCatalog").value;
  if (!pick) return;
  let id, seed;
  if (pick === "custom") {
    const label = await dialog.prompt("Nombre del proveedor (solo para identificarlo):", "Mi proveedor");
    if (!label) return;
    id = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "") || ("custom-" + Date.now());
    seed = { label, base_url: "", model: "", free: false };
  } else {
    const entry = catalogCache.find((p) => p.id === pick);
    if (!entry) return;
    id = entry.id;
    seed = { label: entry.label, base_url: entry.base_url, model: entry.model, free: entry.free };
  }
  const empty = $("providerList").querySelector(".provider-empty");
  if (empty) empty.remove();
  if ($("providerList").querySelector(`[data-id="${id}"]`)) { cfgStatus("Ese proveedor ya está en la lista", false); return; }
  $("providerList").append(renderProviderRow(id, seed));
  $("cfgCatalog").value = "";
  cfgStatus("Pega tu API key en la fila nueva y guarda.", true);
});


/* ── Rendimiento ────────────────────────────────────────────── */
async function openMonitor() {
  const dlg = $("monitor"); if (!dlg.open) dlg.showModal();
  const facts = (rows) => $("monFacts").replaceChildren(...rows.filter(([, v]) => v != null && v !== "").flatMap(([k, v]) => [el("dt", "", k), el("dd", "", String(v))]));
  try {
    const [r, f, cfg] = await Promise.all([api("/smartorch/provider?watch=true"), api("/smartorch/failures?n=20"), api("/smartorch/cloud-config").catch(() => null)]);
    const m = state.metrics || {}, L = r.load || {};
    facts([["Responde", r.provider || "ollama"], ["Modo", modeLabel(cfg)], ["Modelo", activeModel()], ["Peticiones", m.requests], ["Tokens de entrada", m.tokens_in], ["Tokens de salida", m.tokens_out],
      ["Tiempo medio", L.avg_response_ms ? `${(L.avg_response_ms / 1000).toFixed(1)} s` : ""]]);
    $("monLoad").replaceChildren(...[["CPU", L.cpu_pct, ""], ["RAM", L.ram_pct, ""], ["VRAM", L.vram_used_pct, L.vram_total_mb ? `${L.vram_used_mb || 0} de ${L.vram_total_mb} MB` : ""]]
      .filter(([, v]) => v != null).map(([name, v, extra]) => {
        const row = el("div", "load" + (v >= 90 ? " high" : "")), bar = el("i"); bar.style.setProperty("--v", `${Math.min(100, v)}%`);
        row.append(el("span", "", name), bar, el("span", "", `${Math.round(v)}%${extra ? ` · ${extra}` : ""}`)); return row;
      }));
    const calls = [...(f.entries || [])].reverse();
    $("monCalls").replaceChildren(...calls.map((e) => {
      const tr = el("tr"), ok = e.ok !== false, last = el("td", ok ? "good" : "error", ok ? "Bien" : "Falló"); if (e.error) last.title = e.error;
      tr.append(el("td", "", new Date(e.ts * 1000).toLocaleTimeString()), el("td", "", e.model || "?"), el("td", "", `${((e.duration_ms || 0) / 1000).toFixed(1)} s`), el("td", "", String(e.completion_tokens || 0)), last);
      return tr;
    }));
    $("clearFailures").hidden = !calls.length;
  } catch { facts([["Estado", "No pude leer los datos del servidor"]]); }
}

/* ── Arranque ───────────────────────────────────────────────── */
async function boot() {
  if (state.booting) return; state.booting = true;
  try {
    const cfg = await transport.config();
    state.key = cfg.api_key || ""; state.workspace = WORKSPACE || cfg.workspace || "";
    if (cfg.donate_url) { $("donate").href = cfg.donate_url; $("donate").hidden = false; }
    if (!NATIVE && !state.key && cfg.auth !== false) {
      state.key = loadPref("key", "");
      if (!state.key) { state.key = (window.prompt("Este servidor pide una API key (SMARTORCH_API_KEY):") || "").trim(); savePref("key", state.key); }
    }
  } catch { /* se sigue con los valores por defecto */ }
  try { state.caps = await api("/smartorch/capabilities"); } catch { /* sin búsqueda web */ }
  setMode(state.mode);
  await refreshAll();
  const want = NATIVE ? "" : new URLSearchParams(location.search).get("c"), restore = want || savedConv();
  if (restore && !state.current) try { await openConversation(restore, true); } catch { saveConv(""); if (want) toast("No encontré esa conversación"); }
  state.booted = true; state.booting = false;
  flushHost();
}

function wire() {
  paintIcons(document);
  if (NATIVE) document.body.classList.add("native");
  $("ctxToggle").hidden = !NATIVE;
  for (const [title, text, sub] of STARTERS) {
    const b = button("starter", "", () => { $("input").value = text; $("input").focus(); showSlash(); });
    b.append(title, el("span", "", sub)); $("starters").append(b);
  }
  setCtx(loadPref("ctx", "1") === "1"); setWeb(loadPref("web", "0") === "1"); setApproval("ask");
  setEffort(loadPref("effort", "normal")); setMode(loadPref("mode", NATIVE ? "agent" : "ask"));

  $("mode").onchange = (e) => setMode(e.target.value);
  $("effort").onchange = (e) => setEffort(e.target.value);
  $("approval").onchange = (e) => setApproval(e.target.value);
  $("ctxToggle").onclick = () => setCtx(!state.ctx);
  $("webToggle").onclick = () => setWeb(!state.web);
  $("pentestChip").onclick = () => void setPentest(false);
  $("startBtn").onclick = startServer;
  $("bannerStart").onclick = () => (state.alive ? startOllama() : startServer());
  $("retryBtn").onclick = $("bannerRetry").onclick = (e) => void retry(e.currentTarget);
  $("setupBtn").onclick = () => toHost({ type: "setup" });
  $("modelBtn").onclick = $("usage").onclick = () => void openMonitor();
  $("settingsBtn").onclick = () => void openCloudModal();
  $("clearFailures").onclick = async () => { await api("/smartorch/failures", { method: "DELETE" }).catch(() => {}); void openMonitor(); };
  for (const dlg of document.querySelectorAll("dialog")) {
    dlg.querySelector("[data-close]").onclick = () => dlg.close();
    dlg.addEventListener("mousedown", (e) => { if (e.target === dlg) dlg.close(); });
  }
  $("copyMdBtn").onclick = async (e) => { const b = e.currentTarget; try { await copyText(await api(`/smartorch/conversations/${encodeURIComponent(state.current)}/export`), b); } catch { toast("No se pudo copiar"); } };

  $("newChat").onclick = () => { newChat(); $("sidebar").classList.remove("open"); };
  $("menuBtn").onclick = () => $("sidebar").classList.toggle("open");
  $("vscodeBtn").onclick = () => { location.href = `vscode://smartorch.smartorch/open?conv=${encodeURIComponent(state.current)}`; };
  if (!NATIVE) {
    const theme = loadPref("theme", ""); if (theme) document.documentElement.dataset.theme = theme;
    $("themeBtn").onclick = () => {
      const now = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
      document.documentElement.dataset.theme = now === "dark" ? "light" : "dark"; savePref("theme", document.documentElement.dataset.theme);
    };
    let wait; $("search").oninput = () => { clearTimeout(wait); wait = setTimeout(loadConversations, 250); };
    document.addEventListener("click", (e) => { // con el historial abierto, un clic fuera solo lo cierra
      const sb = $("sidebar"); if (!sb.classList.contains("open") || sb.contains(e.target) || $("menuBtn").contains(e.target)) return;
      sb.classList.remove("open"); e.preventDefault(); e.stopPropagation();
    }, true);
  }

  const input = $("input");
  $("form").onsubmit = (e) => { e.preventDefault(); void send(); };
  $("stopBtn").onclick = stop;
  input.oninput = showSlash;
  input.onblur = hideSlash;
  input.onkeydown = (e) => {
    // Enter también confirma acentos y caracteres compuestos: en ese caso no se envía.
    if (e.isComposing || e.keyCode === 229) return;
    const items = $("slashMenu").hidden ? [] : slashMatches();
    if (items.length) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); slashSel = (slashSel + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length; return showSlash(); }
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) { e.preventDefault(); return pickSlash(items[slashSel][0]); }
      if (e.key === "Escape") return hideSlash();
    }
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(); }
  };
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); newChat(); }
    if (e.key === "Escape") $("sidebar").classList.remove("open");
  });
  $("scroller").addEventListener("scroll", () => { const b = $("scroller"); stick = b.scrollHeight - b.scrollTop - b.clientHeight < 48; updateJump(); }, { passive: true });

  $("attachBtn").onclick = () => $("fileInput").click();
  $("fileInput").onchange = (e) => { [...e.target.files].forEach(addImage); e.target.value = ""; };
  addEventListener("paste", (e) => [...(e.clipboardData?.items || [])].forEach((i) => { if (i.type.startsWith("image/")) addImage(i.getAsFile()); }));
  const box = $("form");
  box.ondragover = (e) => { e.preventDefault(); box.classList.add("drag"); };
  box.ondragleave = () => box.classList.remove("drag");
  box.ondrop = (e) => { e.preventDefault(); box.classList.remove("drag"); [...(e.dataTransfer?.files || [])].forEach(addImage); };

  $("messages").addEventListener("click", (e) => {
    const block = e.target.closest(".codeblock"), b = e.target.closest("button"); if (!block || !b) return;
    const code = block.querySelector("code").textContent, lang = block.querySelector(".code-head span").textContent;
    if (b.hasAttribute("data-insert")) toHost({ type: "insert", text: code });
    else if (b.hasAttribute("data-newfile")) toHost({ type: "newFile", text: code, language: lang === "código" ? undefined : lang });
    else void copyText(code, b);
  });
}

wire();
updateView();
if (NATIVE) { addEventListener("message", (e) => { if (e.data) onHost(e.data); }); toHost({ type: "ready" }); }
else { void checkHealth(true); setInterval(checkHealth, 5000); }
setInterval(loadConversations, 10000);
setInterval(refreshMetrics, 15000);
setInterval(() => { if (state.alive && !state.streaming && !state.starting) void probeOllama(); }, 20000);
$("input").focus();
})();
