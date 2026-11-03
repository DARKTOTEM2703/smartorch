(() => {
"use strict";

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

const state = { key: "", convs: [], current: null, messages: [], streaming: false, abort: null, lastUpdated: 0, mode: "ask", effort: "normal", web: false, pentestAuthorized: false, caps: null, workspace: "", promptQueue: [] };

/* ── Modo nativo (webview de VS Code) o embebido (iframe) ───── */
const params = new URLSearchParams(location.search);
const NATIVE = !!window.SmartOrchNative;                 // lo define la extension de VS Code
const EMBED = NATIVE || params.get("embed") === "vscode";
const WORKSPACE = (NATIVE && window.SmartOrchNative.workspace) || params.get("workspace") || "";
const host = { pending: null };
function toHost(msg) {
  if (NATIVE) window.SmartOrchNative.post({ smartorch: true, ...msg });
  else if (EMBED && parent !== window) parent.postMessage({ smartorch: true, ...msg }, "*");
}
function hostContext() {
  return new Promise((resolve) => {
    host.pending = resolve;
    toHost({ type: "getContext" });
    setTimeout(() => { if (host.pending === resolve) { host.pending = null; resolve(null); } }, 1500);
  });
}

/* prompt()/confirm() no existen en los webviews de VS Code: se delegan a sus dialogos nativos */
const dialogs = new Map();
let dialogSeq = 0;
function askHost(kind, text, value) {
  return new Promise((resolve) => {
    const id = ++dialogSeq;
    dialogs.set(id, resolve);
    toHost({ type: "dialog", id, kind, text, value });
  });
}
const dialog = {
  prompt: (text, value) => (NATIVE ? askHost("prompt", text, value) : Promise.resolve(window.prompt(text, value))),
  confirm: (text) => (NATIVE ? askHost("confirm", text) : Promise.resolve(window.confirm(text))),
};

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
const STARTERS = [
  ["Analizar mi proyecto", "/analizar", "Estructura, módulos, dependencias y pendientes"],
  ["Planear un cambio", "/plan ", "Investigo y te propongo un plan, sin tocar nada"],
  ["Explicar código", "/explain ", "Pega código y te lo explico"],
  ["Habilidades del proyecto", "/skills", "Ver recetas y flujos de trabajo en .smartorch/skills/"],
  ["Generar tests", "/test ", "Casos normales, borde y de error"],
];
const CONTROL_MENU = {
  plan: ["Modo Plan", ""], agente: ["Modo Agente", ""], preguntar: ["Modo Preguntar", ""],
  rapido: ["Esfuerzo Rápido", ""], normal: ["Esfuerzo Normal", ""], maximo: ["Esfuerzo Máximo", ""],
  web: ["Activar o desactivar la búsqueda web", ""], init: ["Crear SMARTORCH.md con las reglas del proyecto", ""],
  analizar: ["Analizar el proyecto", ""],
};
const INIT_PROMPT = "Crea un archivo SMARTORCH.md en la raíz del proyecto con las instrucciones y convenciones para trabajar en él: estructura, cómo correr los tests, estilo de código y cosas a evitar. Primero lee el README y los archivos principales para basarte en lo que realmente hay.";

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
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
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

function providerNote(provider, remote) {
  return el("div", "agent-note" + (remote ? " remote" : ""), remote
    ? `☁ Desde aquí responde ${provider} (API remota): el contexto y tu código salen de tu máquina.`
    : "🏠 De vuelta en Ollama local: nada sale de tu máquina.");
}

function announceProvider(provider, remote) {
  const badge = $("providerBadge");
  if (badge) {
    badge.hidden = false;
    badge.textContent = `${remote ? "☁" : "⬤"} ${provider}`;
    badge.classList.toggle("cloud", !!remote);
  }
  const first = state.lastProvider === undefined;
  if (state.lastProvider === provider || (first && !remote)) { state.lastProvider = provider; return; }
  state.lastProvider = provider;
  toast(remote ? `☁ ${provider}: tus mensajes se envían a una API remota. Tu código sale de tu máquina.` : "🏠 De vuelta en Ollama local.");
}

function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 2200);
}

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
  let text = src.replace(/```([\w+-]*)\n([\s\S]*?)(?:```|$)/g, (_, lang, code) => {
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
    const editorBtns = EMBED ? '<button type="button" data-insert>Insertar</button><button type="button" data-newfile>Nuevo archivo</button>' : "";
    return `<div class="codeblock"><div class="code-head"><span>${esc(b.lang || "código")}</span><span class="code-btns">${editorBtns}<button type="button" data-copy>Copiar</button></span></div><pre><code>${esc(b.code)}</code></pre></div>`;
  });
}

/* ── Render de mensajes ─────────────────────────────────────── */
function messageNode(role, content, metaText, images) {
  const wrap = el("div", `msg ${role}`);
  wrap.append(el("div", "avatar", role === "user" ? "Tú" : "⚡"));
  const bubble = el("div", "bubble");
  if (images && images.length) {
    const imgContainer = el("div", "msg-images");
    images.forEach((data) => {
      const img = el("img", "msg-img");
      img.src = data.startsWith("data:") ? data : `data:image/png;base64,${data}`;
      img.title = "Clic para ver en tamaño completo";
      img.onclick = () => window.open(img.src, "_blank");
      imgContainer.append(img);
    });
    bubble.append(imgContainer);
  }
  const body = el("div", "msg-body");
  body.innerHTML = renderMarkdown(content);
  bubble.append(body);
  if (metaText) bubble.append(el("div", "msg-meta", metaText));
  wrap.append(bubble);
  return wrap;
}

let emptyNode = null;

/* El servidor guarda el prompt completo (contexto adjunto, plantilla del comando);
   al mostrarlo se compacta para que la burbuja del usuario siga siendo legible. */
function compactUser(content) {
  const attached = content.match(/^Archivo `([^`]+)` \(([^)]*)\):\n```[\s\S]*?```\n\n([\s\S]*)$/);
  if (attached) return `📎 ${attached[1]}\n\n${compactUser(attached[3])}`;
  for (const [cmd, [, prompt]] of Object.entries(SLASH)) {
    if (content.startsWith(prompt)) return `/${cmd}${content.slice(prompt.length).trim() ? "\n\n" + content.slice(prompt.length).trim() : ""}`;
  }
  return content;
}

function renderMessages() {
  const box = $("messages");
  emptyNode = emptyNode || $("empty");
  box.textContent = "";
  if (!state.messages.length) {
    emptyNode.hidden = false;
    box.append(emptyNode);
    return;
  }
  emptyNode.hidden = true;
  for (const m of state.messages) {
    box.append(messageNode(m.role, m.display ?? (m.role === "user" ? compactUser(m.content) : m.content), m.meta, m.images));
  }
  box.scrollTop = box.scrollHeight;
}

function addImage(dataUrl, name = "imagen") {
  if (!state.images) state.images = [];
  if (state.images.length >= 5) { toast("Máximo 5 imágenes por mensaje"); return; }
  state.images.push({ data: dataUrl, name });
  renderAttachments();
}

function renderAttachments() {
  const box = $("attachments");
  if (!box) return;
  box.textContent = "";
  if (!state.images || !state.images.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  state.images.forEach((img, idx) => {
    const pill = el("div", "attachment-pill");
    const thumb = el("img", "attachment-thumb");
    thumb.src = img.data;
    const name = el("span", "", img.name.length > 20 ? img.name.slice(0, 18) + "…" : img.name);
    const del = el("button", "attachment-del", "×");
    del.type = "button";
    del.title = "Quitar imagen";
    del.onclick = () => {
      state.images.splice(idx, 1);
      renderAttachments();
    };
    pill.append(thumb, name, del);
    box.append(pill);
  });
}

function handlePaste(e) {
  const items = (e.clipboardData || window.clipboardData)?.items;
  if (!items) return;
  for (const item of items) {
    if (item.type.indexOf("image") !== -1) {
      const file = item.getAsFile();
      if (!file) continue;
      const reader = new FileReader();
      reader.onload = (evt) => {
        addImage(evt.target.result, file.name || "captura.png");
      };
      reader.readAsDataURL(file);
      toast("Captura de pantalla adjuntada 📷");
    }
  }
}

/* ── Conversaciones ─────────────────────────────────────────── */
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString("es", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });

/* La conversación actual se guarda al cambiar: si el webview se recarga (cambiar de
   ventana, recargar VS Code, el servidor se apaga y vuelve) se retoma donde estaba. */
function saveConv(id) {
  try {
    if (NATIVE && window.SmartOrchNative.store) window.SmartOrchNative.store.set(id || "");
    else localStorage.setItem("smartorch_conv", id || "");
  } catch { /* sin almacenamiento: la próxima carga empieza en una conversación nueva */ }
}
function savedConv() {
  try {
    if (NATIVE && window.SmartOrchNative.store) return window.SmartOrchNative.store.get() || "";
    return localStorage.getItem("smartorch_conv") || "";
  } catch { return ""; }
}

async function loadConversations() {
  const q = $("search").value.trim();
  try {
    const data = await api(`/smartorch/conversations?limit=100${q ? `&q=${encodeURIComponent(q)}` : ""}`);
    state.convs = data.conversations;
    renderList();
    const cur = state.convs.find((c) => c.id === state.current);
    if (cur && !state.streaming && cur.updated_at > state.lastUpdated) await openConversation(cur.id, true);
  } catch (e) { /* se reintenta en el siguiente ciclo */ }
}

function renderList() {
  const list = $("convList");
  list.textContent = "";
  if (!state.convs.length) { list.append(el("div", "list-empty", $("search").value ? "Sin resultados" : "Aún no hay conversaciones")); return; }
  for (const c of state.convs) {
    const row = el("div", "conv" + (c.id === state.current ? " active" : ""));
    row.setAttribute("role", "listitem");
    const main = el("div", "conv-main");
    main.append(el("div", "conv-title", c.title));
    const meta = el("div", "conv-meta");
    meta.append(el("span", `badge ${c.source}`, c.source), el("span", "", `${c.message_count} msj · ${fmtDate(c.updated_at)}`));
    main.append(meta);
    const actions = el("div", "conv-actions");
    const ren = el("button", "icon-btn", "✎"); ren.title = "Renombrar";
    const del = el("button", "icon-btn", "🗑"); del.title = "Eliminar";
    ren.onclick = async (e) => { e.stopPropagation(); const t = await dialog.prompt("Nuevo título", c.title); if (t) { await api(`/smartorch/conversations/${c.id}`, { method: "PATCH", body: JSON.stringify({ title: t }) }); loadConversations(); } };
    del.onclick = async (e) => { e.stopPropagation(); if (await dialog.confirm("¿Eliminar esta conversación?")) { await api(`/smartorch/conversations/${c.id}`, { method: "DELETE" }); if (state.current === c.id) newChat(); loadConversations(); } };
    actions.append(ren, del);
    row.append(main, actions);
    row.onclick = () => { openConversation(c.id); $("sidebar").classList.remove("open"); };
    list.append(row);
  }
}

async function openConversation(id, silent) {
  const conv = await api(`/smartorch/conversations/${id}`);
  state.current = conv.id;
  saveConv(conv.id);
  state.lastUpdated = conv.updated_at;
  state.messages = conv.messages.map((m) => ({ role: m.role, content: m.content }));
  setHeader(conv.title, conv.source);
  renderMessages();
  renderList();
  history.replaceState(null, "", `/?c=${conv.id}`);
  if (!silent) $("input").focus();
}

function newChat() {
  if (state.streaming) return;
  state.current = null; state.messages = []; state.lastUpdated = 0;
  saveConv("");
  setHeader("Nueva conversación", null);
  renderMessages(); renderList();
  history.replaceState(null, "", "/");
  $("input").focus();
}

function setHeader(title, source) {
  $("topTitle").textContent = title;
  const chip = $("sourceChip");
  chip.hidden = !source; chip.textContent = source ? `iniciada en ${source}` : "";
  $("vscodeBtn").hidden = $("copyMdBtn").hidden = !state.current;
}

/* ── Agente: tarjetas de herramientas y aprobaciones ────────── */
const pendingApprovals = new Set();
const TOOL_ICONS = { list_files: "📂", glob: "📂", read_file: "📖", search_text: "🔎", write_file: "📝", edit_file: "✏️", run_command: "⚙️", run_tests: "🧪", explore: "🧭", web_search: "🌐", web_fetch: "🌐" };
const HIDDEN_TOOLS = new Set(["todo_write", "ask_user"]); // tienen su propia tarjeta

function renderDiff(text) {
  const pre = el("pre", "diff");
  for (const line of text.split("\n")) {
    const cls = line.startsWith("+++") || line.startsWith("---") ? "" : line.startsWith("+") ? "d-add" : line.startsWith("-") ? "d-del" : line.startsWith("@@") ? "d-hunk" : "";
    const span = el("span", cls, line); pre.append(span, "\n");
  }
  return pre;
}

async function decide(id, ok, card) {
  pendingApprovals.delete(id);
  card.querySelector(".tool-actions")?.remove();
  card.querySelector(".tool-state").textContent = ok ? "aprobado, ejecutando…" : "rechazado";
  try { await api("/smartorch/agent/approve", { method: "POST", body: JSON.stringify({ call_id: id, approve: ok }) }); }
  catch (e) { card.querySelector(".tool-state").textContent = "no se pudo enviar la decisión"; }
}

function toolCard(ev) {
  const card = el("div", "tool" + (ev.needs_approval ? " asks" : ""));
  const arg = ev.args.path || ev.args.pattern || ev.args.command || ev.args.query || ev.args.url || ev.args.question || "";
  const head = el("div", "tool-head");
  head.append(el("span", "", TOOL_ICONS[ev.name] || "🔧"), el("b", "", ev.name), el("span", "tool-arg", String(arg)),
              el("span", "tool-state", ev.needs_approval ? "espera tu aprobación" : "ejecutando…"));
  card.append(head);
  if (ev.preview) {
    const body = el("div", "tool-body");
    const DIFF_TOOLS = new Set(["write_file", "edit_file", "multi_replace", "append_file", "edit_function", "add_to_class", "add_test"]);
    body.append(DIFF_TOOLS.has(ev.name) ? renderDiff(ev.preview) : el("pre", "diff", ev.preview));
    card.append(body);
  }
  if (ev.needs_approval) {
    pendingApprovals.add(ev.id);
    const actions = el("div", "tool-actions");
    const label = ["run_command", "run_tests"].includes(ev.name) ? "Ejecutar" : ev.network ? "Permitir" : "Aprobar";
    const yes = el("button", "btn primary", label);
    const no = el("button", "btn", "Rechazar");
    yes.onclick = () => decide(ev.id, true, card);
    no.onclick = () => decide(ev.id, false, card);
    actions.append(yes, no);
    if (NATIVE && ev.proposed) {
      toHost({ type: "diff", path: ev.proposed.path, content: ev.proposed.content });
      const view = el("button", "btn", "↔ Diff VS Code");
      view.onclick = () => toHost({ type: "diff", path: ev.proposed.path, content: ev.proposed.content });
      actions.append(view);
    }
    card.append(actions);
  }
  return card;
}

function todoCard(todos) {
  const card = el("div", "todo");
  card.append(el("div", "todo-title", `🗒️ Tareas (${todos.filter((t) => t.done).length}/${todos.length})`));
  for (const t of todos) card.append(el("div", "todo-item" + (t.done ? " done" : ""), (t.done ? "☑ " : "☐ ") + t.text));
  return card;
}

function askCard(ev) {
  const card = el("div", "ask");
  card.append(el("div", "ask-q", "❓ " + ev.question));
  const opts = el("div", "ask-opts");
  const free = el("div", "ask-free");
  const reply = async (answer) => {
    if (!answer.trim()) return;
    pendingApprovals.delete(ev.id);
    opts.remove(); free.remove();
    card.append(el("div", "ask-a", "Tú: " + answer));
    try { await api("/smartorch/agent/answer", { method: "POST", body: JSON.stringify({ call_id: ev.id, answer }) }); } catch { /* sin respuesta */ }
  };
  for (const o of ev.options || []) { const b = el("button", "btn", o); b.onclick = () => reply(o); opts.append(b); }
  const input = el("input"); input.placeholder = "Escribe tu respuesta…";
  const go = el("button", "btn primary", "Responder");
  input.onkeydown = (e) => { if (e.key === "Enter") reply(input.value); };
  go.onclick = () => reply(input.value);
  free.append(input, go);
  card.append(opts, free);
  pendingApprovals.add(ev.id);
  return card;
}

function agentEvent(ev, ctx) {
  const cards = ctx.cards;
  const target = ev.agent && ctx.subBox ? ctx.subBox : ctx.logBox;
  if (ev.type === "text") target.append(el("div", "agent-note", ev.content));
  else if (ev.type === "todo") {
    const card = todoCard(ev.todos);
    if (ctx.todo) ctx.todo.replaceWith(card); else ctx.logBox.append(card);
    ctx.todo = card;
  }
  else if (ev.type === "ask") ctx.logBox.append(askCard(ev));
  else if (ev.type === "step" && ev.context_chars && ev.context_budget && ctx.ctxBar) {
    const pct = Math.min(100, Math.round(ev.context_chars / ev.context_budget * 100));
    ctx.ctxBar.style.display = "";
    ctx.ctxBar.querySelector(".ctx-fill").style.width = pct + "%";
    ctx.ctxBar.querySelector(".ctx-fill").className = "ctx-fill" + (pct > 85 ? " ctx-warn" : pct > 60 ? " ctx-mid" : "");
    ctx.ctxBar.querySelector(".ctx-label").textContent = `contexto ${pct}%`;
  }
  else if (ev.type === "provider") { announceProvider(ev.provider, ev.remote); target.append(providerNote(ev.provider, ev.remote)); }
  else if (ev.type === "compact") target.append(el("div", "agent-note", "Contexto compactado para ahorrar memoria."));
  else if (ev.type === "thinking") {
    const box = el("details", "thinking-box");
    box.append(el("summary", "", "💭 Razonamiento"), el("div", "thinking-body", ev.text));
    target.append(box);
  }
  else if (ev.type === "candidate") target.append(el("div", "agent-note", "↺ Los tests siguen fallando: deshice los cambios y pruebo otro enfoque (intento " + ev.attempt + " de " + ev.of + ")."));
  else if (ev.type === "tool_call") {
    if (HIDDEN_TOOLS.has(ev.name)) cards.set(ev.id, null);
    else {
      const c = toolCard(ev); cards.set(ev.id, c); target.append(c);
      if (ev.name === "explore") { const sub = el("div", "agent-sub"); c.append(sub); ctx.subBox = sub; }
    }
  }
  else if (ev.type === "tool_result") {
    const c = cards.get(ev.id); if (!c) return;
    c.classList.remove("asks"); c.classList.add(ev.ok ? "ok" : "bad");
    c.querySelector(".tool-state").textContent = ev.ok ? "listo" : "falló";
    if (ev.file) {
      const chip = el("button", "file-chip");
      chip.textContent = "📄 " + ev.file;
      chip.title = "Abrir " + ev.file;
      chip.addEventListener("click", () => {
        if (NATIVE) toHost({ type: "openFile", path: ev.file });
        else window.open("/static/../" + ev.file, "_blank");
      });
      c.append(chip);
    }
    if (ev.output) {
      const d = el("details", "tool-out"); d.append(el("summary", "", "Resultado"), el("pre", "", ev.output));
      c.append(d);
    }
    if (ev.name === "explore") ctx.subBox = null;
  }
  else if (ev.type === "final") { if (!ev.agent) { ctx.set(ev.content); if (ev.plan) ctx.plan = ev.content; ctx.paint(); } }
  else if (ev.type === "error") { ctx.set(ctx.get() + `**Error:** ${ev.message}`); ctx.paint(); }
  else if (ev.type === "done") ctx.stats(ev);
  $("messages").scrollTop = $("messages").scrollHeight;
}

function denyPending() {
  for (const id of [...pendingApprovals]) { pendingApprovals.delete(id); api("/smartorch/agent/approve", { method: "POST", body: JSON.stringify({ call_id: id, approve: false }) }).catch(() => {}); }
}

function addPlanActions(bubble, plan) {
  const bar = el("div", "plan-actions");
  const go = el("button", "btn primary", "▶ Ejecutar este plan");
  const edit = el("button", "btn", "✎ Ajustar el plan");
  go.onclick = () => { bar.remove(); setMode("agent"); send("Ejecuta el siguiente plan aprobado, paso a paso, y verifica al terminar:\n\n" + plan, { display: "▶ Ejecutar el plan" }); };
  edit.onclick = () => { bar.remove(); $("input").placeholder = "Dime qué quieres cambiar del plan…"; $("input").focus(); };
  bar.append(go, edit);
  bubble.append(bar);
}

/* ── Modo, esfuerzo y web ──────────────────────────────────── */
function savePref(k, v) { try { localStorage.setItem("smartorch_" + k, v); } catch { /* sin almacenamiento */ } }
function loadPref(k, d) { try { return localStorage.getItem("smartorch_" + k) ?? d; } catch { return d; } }

const PLACEHOLDERS = {
  ask: "Pregunta sobre tu proyecto o escribe / para comandos…  (Enter envía · Shift+Enter nueva línea)",
  plan: "Describe lo que quieres lograr; investigaré y te propondré un plan, sin modificar nada…",
  agent: "Pide un cambio o una tarea; leeré, editaré y verificaré con tu aprobación…",
};

function setMode(mode) {
  state.mode = mode; savePref("mode", mode);
  document.querySelectorAll("#modeSeg button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  const acting = mode !== "ask";
  $("approvalMode").hidden = mode !== "agent";
  $("webLabel").hidden = !acting || !state.caps?.web;
  $("wsChip").hidden = !acting || !state.workspace;
  $("input").placeholder = PLACEHOLDERS[mode];
}

function setEffort(effort) {
  state.effort = effort; savePref("effort", effort);
  document.querySelectorAll("#effortSeg button").forEach((b) => b.classList.toggle("on", b.dataset.effort === effort));
}

function setWeb(on) {
  state.web = on; savePref("web", on ? "1" : "0");
  $("webToggle").checked = on;
}

function setPentest(on) {
  if (on && !confirm("Modo pentest: solo para objetivos con autorización escrita (contrato/engagement).\n\n¿Confirmas que tienes permiso?")) {
    const el = $("pentestToggle"); if (el) el.checked = false;
    state.pentest = false; state.pentestAuthorized = false;
    savePref("pentest", "0");
    return;
  }
  state.pentest = on;
  state.pentestAuthorized = on ? true : false;
  savePref("pentest", on ? "1" : "0");
  const el = $("pentestToggle"); if (el) el.checked = on;
}

/* Comandos que cambian la configuracion en vez de ir al modelo */
function handleControl(text) {
  const m = text.match(/^\/(plan|agente|preguntar|rapido|normal|maximo|web|pentest|init)\b\s*([\s\S]*)$/i);
  if (!m) return false;
  const cmd = m[1].toLowerCase(), rest = m[2].trim();
  $("input").value = ""; autosize(); hideSlash();
  if (cmd === "plan" || cmd === "agente" || cmd === "preguntar") {
    setMode(cmd === "plan" ? "plan" : cmd === "agente" ? "agent" : "ask");
    if (rest) send(rest); else toast(`Modo ${cmd}`);
  } else if (cmd === "init") {
    setMode("agent"); send(INIT_PROMPT, { display: "/init" });
  } else if (cmd === "web") {
    if (!state.caps?.web) toast("La búsqueda web está desactivada en este servidor");
    else { setWeb(!state.web); toast(state.web ? "Búsqueda web activada: cada consulta te la mostraré" : "Búsqueda web desactivada"); }
  } else if (cmd === "pentest") {
    setPentest(!state.pentest);
    toast(state.pentest ? "Modo pentesting activado (nmap, gobuster, sqlmap, ffuf, nikto)" : "Modo pentesting desactivado");
  } else {
    setEffort(cmd); toast(`Esfuerzo ${cmd}`);
    if (rest) send(rest);
  }
  return true;
}

async function runAnalysis(text) {
  if (!state.current) state.current = (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : String(Date.now())).slice(0, 12);
  saveConv(state.current);
  $("input").value = ""; autosize(); hideSlash();
  state.messages.push({ role: "user", content: text });
  state.messages.push({ role: "assistant", content: "_Analizando el proyecto…_" });
  renderMessages();
  let report;
  try {
    const q = state.workspace ? `?root=${encodeURIComponent(state.workspace)}&refresh=true` : "?refresh=true";
    report = await api(`/smartorch/analysis/report${q}`);
  } catch (e) { report = `No pude analizar el proyecto: ${e.message}. Indexa un workspace primero.`; }
  state.messages[state.messages.length - 1].content = report;
  renderMessages();
  try {
    await api(`/smartorch/conversations/${state.current}/messages`, { method: "POST", body: JSON.stringify({ role: "user", content: text, source: EMBED ? "vscode" : "web" }) });
    await api(`/smartorch/conversations/${state.current}/messages`, { method: "POST", body: JSON.stringify({ role: "assistant", content: report, source: EMBED ? "vscode" : "web" }) });
    await loadConversations();
  } catch { /* el informe ya esta en pantalla */ }
}

/* ── Envío con streaming ────────────────────────────────────── */
function expandSlash(text) {
  const m = text.match(/^\/(\w+)\s*([\s\S]*)$/);
  if (!m || !SLASH[m[1]]) return text;
  return m[2].trim() ? `${SLASH[m[1]][1]}\n\n${m[2].trim()}` : SLASH[m[1]][1];
}

function setBusy(busy) {
  state.streaming = busy;
  $("sendBtn").hidden = busy; $("stopBtn").hidden = !busy;
  $("pipeline").hidden = !busy || state.mode !== "ask";
  if (!busy) document.querySelectorAll(".pipeline span").forEach((s) => (s.className = ""));
}

function markStep(step) {
  const order = ["router", "rag", "cot", "thinking", "llm"];
  const key = step === "llm_start" ? "llm" : step;
  const idx = order.indexOf(key);
  document.querySelectorAll(".pipeline span").forEach((s) => {
    const i = order.indexOf(s.dataset.step);
    s.className = i < idx ? "done" : i === idx ? "on" : s.className;
  });
}

async function send(raw, opts = {}) {
  const text = (raw ?? $("input").value).trim();
  const imgs = opts.__imgs || (state.images || []).map((img) => img.data.replace(/^data:image\/[a-z]+;base64,/, ""));
  if (!text && !imgs.length) return;
  if (state.streaming) {
    // El agente esta trabajando: el mensaje se encola y se envia al terminar.
    state.promptQueue.push({ text, imgs, opts: { ...opts, __imgs: undefined } });
    $("input").value = ""; autosize(); hideSlash();
    state.images = []; renderAttachments();
    renderQueue();
    return;
  }
  if (/^\/analizar\b/i.test(text)) return runAnalysis(text);
  if (handleControl(text)) return;
  $("input").value = ""; autosize(); hideSlash();
  if (!state.current) state.current = (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : String(Date.now())).slice(0, 12);
  saveConv(state.current);

  state.images = [];
  renderAttachments();

  let content = expandSlash(text || (imgs.length ? "Analiza esta imagen adjunta." : "")), display = opts.display ?? text;
  if (EMBED && $("ctxToggle")?.checked) {
    const ctx = await hostContext();
    const body = ctx && (ctx.selection || ctx.text);
    if (body) {
      content = `Archivo \`${ctx.file}\` (${ctx.language}):\n\`\`\`${ctx.language}\n${body}\n\`\`\`\n\n${content}`;
      display = `📎 ${ctx.file}${ctx.selection ? " (selección)" : ""}\n\n${text}`;
    }
  }
  state.messages.push({ role: "user", content, display, ...(imgs.length ? { images: imgs } : {}) });
  renderMessages();
  setHeader($("topTitle").textContent, null);

  const box = $("messages");
  const live = messageNode("assistant", "");
  const bubble = live.querySelector(".bubble");
  bubble.classList.add("typing");
  box.append(live); box.scrollTop = box.scrollHeight;

  let answer = "", stats = null, raf = 0;
  const useAgent = state.mode !== "ask";
  let logBox = null, answerBox = bubble, ctxBar = null;
  if (useAgent) {
    logBox = el("div", "agent-log"); answerBox = el("div", "agent-answer");
    ctxBar = el("div", "ctx-bar");
    ctxBar.style.display = "none";
    const fill = el("div", "ctx-fill"); const label = el("span", "ctx-label", "");
    ctxBar.append(fill, label);
    bubble.append(logBox, ctxBar, answerBox);
  } else {
    // contenedor propio para que el bloque "Pensando…" no sea pisado por paint()
    const body = el("div", "answer-body");
    bubble.append(body);
    answerBox = body;
  }
  const paint = () => { raf = 0; answerBox.innerHTML = renderMarkdown(answer); box.scrollTop = box.scrollHeight; };
  state.abort = new AbortController();
  setBusy(true);
  // un unico contexto por turno: las tarjetas de herramientas se actualizan entre eventos
  const agentCtx = { logBox, ctxBar, paint, cards: new Map(), set: (a) => { answer = a; }, get: () => answer, stats: (s) => { stats = s; } };
  try {
    const apiMessages = state.messages.map((m) => ({ role: m.role, content: m.content, ...(m.images && m.images.length ? { images: m.images } : {}) }));
    if (useAgent) {
      await transport.stream("/smartorch/agent/run", {
        mode: state.mode, approval: $("approvalMode").value, effort: state.effort, web: state.web, pentest: state.pentest || false,
        pentest_authorized: state.pentestAuthorized || false,
        conversation_id: state.current, source: EMBED ? "vscode" : "web",
        workspace: state.workspace || undefined, title: opts.display ?? text,
        messages: apiMessages,
      }, (ev) => agentEvent(ev, agentCtx), state.abort.signal);
    } else await transport.stream("/v1/chat/completions", {
      stream: true, max_tokens: 2048, effort: state.effort, conversation_id: state.current, source: EMBED ? "vscode" : "web",
      workspace: WORKSPACE || undefined, title: opts.display ?? text,
      messages: apiMessages,
    }, (ev) => {
      if (ev.type === "status") { markStep(ev.step); if (ev.provider) announceProvider(ev.provider, ev.remote); }
      else if (ev.type === "thinking") {
        let tb = bubble.querySelector(".thinking-box");
        if (!tb) {
          tb = el("details", "thinking-box");
          const body = el("div", "thinking-body", "");
          tb.append(el("summary", "", `💭 Pensando · ${ev.elapsed ?? "?"}s`), body);
          bubble.insertBefore(tb, answerBox);
        }
        tb.querySelector(".thinking-body").innerHTML = renderMarkdown(ev.text || "");
      }
      else if (ev.type === "done") stats = ev;
      else if (ev.choices?.[0]?.delta?.content) { answer += ev.choices[0].delta.content; if (!raf) raf = requestAnimationFrame(paint); }
    }, state.abort.signal);
  } catch (e) {
    if (e.name !== "AbortError") answer += `\n\n**Error:** ${e.message}`;
  } finally {
    if (/Ollama no disponible/.test(answer)) {
      ollama.failedText = text;
      showOffline(true, "Ollama no responde. Inícialo y pulsa Reintentar: reenviaré tu mensaje.");
    }
    bubble.classList.remove("typing");
    state.abort = null; setBusy(false); denyPending();
    if (raf) cancelAnimationFrame(raf);
    answerBox.innerHTML = renderMarkdown(answer || "_(sin respuesta)_");
    const meta = stats ? [stats.provider && stats.provider !== "ollama" ? `☁ ${stats.provider}` : stats.model, stats.steps ? `${stats.steps} pasos` : "", stats.tokens_per_sec ? `${stats.tokens_per_sec.toFixed(1)} tok/s` : "", `${stats.elapsed}s`].filter(Boolean).join(" · ") : "";
    if (meta) bubble.append(el("div", "msg-meta", meta));
    if (stats?.checkpoint && useAgent) {
      const undo = el("button", "file-chip");
      undo.textContent = "↺ Deshacer este turno";
      undo.title = "Restaura los archivos como estaban antes de esta tarea";
      undo.addEventListener("click", async () => {
        try {
          await api("/smartorch/checkpoints/undo", {
            method: "POST",
            body: JSON.stringify({ workspace: state.workspace || WORKSPACE || undefined, id: stats.checkpoint }),
          });
          undo.textContent = "↺ Deshecho";
          undo.disabled = true;
        } catch (e) {
          undo.textContent = "No se pudo deshacer";
        }
      });
      bubble.append(undo);
    }
    if (agentCtx.plan) addPlanActions(bubble, agentCtx.plan);
    state.messages.push({ role: "assistant", content: answer });
    state.lastUpdated = Infinity; // este turno ya esta en pantalla: evita recargarlo desde el servidor
    await loadConversations();
    const cur = state.convs.find((c) => c.id === state.current);
    if (cur) { state.lastUpdated = cur.updated_at; setHeader(cur.title, cur.source); }
    drainQueue();
  }
}

function renderQueue() {
  let badge = document.getElementById("queueBadge");
  if (!badge) {
    badge = el("div", "agent-note");
    badge.id = "queueBadge";
    badge.style.margin = "4px 0 0";
    badge.title = "Clic para vaciar la cola";
    badge.addEventListener("click", () => { state.promptQueue = []; renderQueue(); });
    ($("input").parentElement || $("messages")).appendChild(badge);
  }
  const n = state.promptQueue.length;
  badge.hidden = !n;
  badge.textContent = n ? `⏳ ${n} mensaje${n > 1 ? "s" : ""} en cola — se enviará al terminar` : "";
}

function drainQueue() {
  if (state.streaming || !state.promptQueue.length) return;
  const next = state.promptQueue.shift();
  renderQueue();
  void send(next.text, { ...next.opts, __imgs: next.imgs });
}

/* ── Compositor: autosize + menú de slash ───────────────────── */
function autosize() { const t = $("input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 200) + "px"; }
let slashSel = 0;
function slashMatches() { const v = $("input").value; if (!v.startsWith("/") || v.includes(" ")) return []; return Object.entries({ ...CONTROL_MENU, ...SLASH }).filter(([k]) => k.startsWith(v.slice(1).toLowerCase())); }
function hideSlash() { $("slashMenu").hidden = true; }
function showSlash() {
  const items = slashMatches(); const menu = $("slashMenu");
  if (!items.length) return hideSlash();
  slashSel = Math.min(slashSel, items.length - 1);
  menu.textContent = "";
  items.forEach(([k, [label]], i) => {
    const row = el("div", "slash-item" + (i === slashSel ? " sel" : ""));
    row.append(el("b", "", "/" + k), el("span", "", label));
    row.onmousedown = (e) => { e.preventDefault(); pickSlash(k); };
    menu.append(row);
  });
  menu.hidden = false;
}
function pickSlash(k) { $("input").value = `/${k} `; hideSlash(); $("input").focus(); autosize(); }

/* ── Estado del servidor, tema y config ─────────────────────── */
async function checkHealth() {
  const box = $("status");
  try {
    const h = await transport.health();
    box.className = "status ok";
    $("statusText").textContent = `Conectado · ${h.rag_mode === "semantic" ? "RAG semántico" : "RAG TF-IDF"}`;
  } catch { box.className = "status bad"; $("statusText").textContent = "Sin conexión con el servidor"; }
}

function applyTheme(t) { if (t) document.documentElement.dataset.theme = t; }

/* ── Estado de Ollama: aviso con botones cuando no responde ── */
const ollama = { down: false, failedText: null, timer: 0 };

function showOffline(down, text) {
  ollama.down = down;
  $("offlineBanner").hidden = !down;
  if (text) $("offlineText").textContent = text;
  $("offlineStart").hidden = !NATIVE;  // solo VS Code puede lanzar `ollama serve` por ti
}

async function probeOllama() {
  try { const r = await api("/smartorch/ollama"); showOffline(!r.running, `Ollama no está corriendo en ${r.url}.`); return !!r.running; }
  catch { return true; }  // si el propio servidor no responde, lo muestra el indicador de conexion
}

function resendFailed() {
  if (!ollama.failedText) return;
  const t = ollama.failedText; ollama.failedText = null; send(t);
}

async function reconnect() {
  const btn = $("offlineRetry"), label = btn.textContent;
  btn.disabled = true; btn.textContent = "Comprobando…";
  const ok = await probeOllama();
  btn.disabled = false; btn.textContent = label;
  if (!ok) { toast("Ollama sigue sin responder"); return; }
  toast("Ollama conectado");
  resendFailed();
}

function startOllama() {
  toHost({ type: "startOllama" });
  $("offlineText").textContent = "Iniciando Ollama…";
  let tries = 0;
  clearInterval(ollama.timer);
  ollama.timer = setInterval(async () => {
    const up = await probeOllama();
    if (up || ++tries > 20) {
      clearInterval(ollama.timer);
      if (up) { toast("Ollama listo"); resendFailed(); }
      else showOffline(true, "Ollama no arrancó. Revisa la terminal «SmartOrch — Ollama».");
    }
  }, 1500);
}

async function init() {
  try { applyTheme(localStorage.getItem("smartorch_theme")); } catch {}
  try {
    const cfg = await transport.config();
    state.key = cfg.api_key || "";
    state.auth = cfg.auth !== false;
    state.workspace = WORKSPACE || cfg.workspace || "";
    if (cfg.donate_url) { const d = $("donate"); d.href = cfg.donate_url; d.hidden = false; }
  } catch {}
  if (!state.key && state.auth !== false && !NATIVE) {
    try { state.key = localStorage.getItem("smartorch_key") || ""; } catch {}
    if (!state.key) {
      state.key = (prompt("Este servidor pide una API key (SMARTORCH_API_KEY):") || "").trim();
      try { localStorage.setItem("smartorch_key", state.key); } catch {}
    }
  }

  for (const [title, text, sub] of STARTERS) {
    const b = el("button", "starter"); b.type = "button";
    b.append(el("b", "", title), el("span", "", sub));
    b.onclick = () => { $("input").value = text; $("input").focus(); autosize(); showSlash(); };
    $("starters").append(b);
  }

  $("newChat").onclick = newChat;
  $("offlineRetry").onclick = reconnect;
  $("offlineStart").onclick = startOllama;
  probeOllama(); setInterval(() => { if (!state.abort) probeOllama(); }, 20000);
  if (!state.workspace) state.workspace = WORKSPACE;
  $("wsChip").textContent = "📁 " + (state.workspace.split(/[\\/]/).filter(Boolean).pop() || "");
  try { state.caps = await api("/smartorch/capabilities"); } catch { state.caps = { web: false }; }
  document.querySelectorAll("#modeSeg button").forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));
  document.querySelectorAll("#effortSeg button").forEach((b) => (b.onclick = () => setEffort(b.dataset.effort)));
  $("webToggle").onchange = (e) => setWeb(e.target.checked);
  setWeb(loadPref("web", "0") === "1");
  setEffort(loadPref("effort", "normal"));
  setMode(loadPref("mode", NATIVE ? "agent" : "ask"));
  $("menuBtn").onclick = () => $("sidebar").classList.toggle("open");
  // el panel de conversaciones (modo estrecho) se cierra con un clic fuera, con Escape o al empezar un chat
  document.addEventListener("click", (e) => {
    const sb = $("sidebar");
    if (!sb.classList.contains("open") || sb.contains(e.target) || $("menuBtn").contains(e.target)) return;
    sb.classList.remove("open");
    e.preventDefault(); e.stopPropagation();  // ese clic solo cierra el panel, no activa lo que hubiera debajo
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("sidebar").classList.remove("open"); });
  $("newChat").addEventListener("click", () => $("sidebar").classList.remove("open"));
  $("themeBtn").onclick = () => {
    const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    const next = cur === "dark" ? "light" : "dark"; applyTheme(next);
    try { localStorage.setItem("smartorch_theme", next); } catch {}
  };
  $("sendBtn").onclick = () => send();
  $("stopBtn").onclick = () => {
  state.promptQueue = []; renderQueue();
  state.abort?.abort();
  if (state.current) {
    api("/smartorch/agent/cancel", { method: "POST", body: JSON.stringify({ conversation_id: state.current }) }).catch(() => {});
  }
};
  $("vscodeBtn").onclick = () => { location.href = `vscode://smartorch.smartorch/open?conv=${state.current}`; };
  $("copyMdBtn").onclick = async () => { try { await navigator.clipboard.writeText(await api(`/smartorch/conversations/${state.current}/export`)); toast("Conversación copiada como Markdown"); } catch { toast("No se pudo copiar"); } };

  // Adjuntar imágenes y capturas (botón, paste, drag & drop)
  const attachBtn = $("attachBtn"), fileInput = $("fileInput");
  if (attachBtn && fileInput) {
    attachBtn.onclick = () => fileInput.click();
    fileInput.onchange = (e) => {
      Array.from(e.target.files || []).forEach((f) => {
        const r = new FileReader();
        r.onload = (ev) => addImage(ev.target.result, f.name);
        r.readAsDataURL(f);
      });
      fileInput.value = "";
    };
  }
  window.addEventListener("paste", handlePaste);
  const composerBox = document.querySelector(".composer");
  if (composerBox) {
    composerBox.addEventListener("dragover", (e) => { e.preventDefault(); composerBox.classList.add("drag-over"); });
    composerBox.addEventListener("dragleave", () => composerBox.classList.remove("drag-over"));
    composerBox.addEventListener("drop", (e) => {
      e.preventDefault(); composerBox.classList.remove("drag-over");
      if (e.dataTransfer?.files) {
        Array.from(e.dataTransfer.files).filter((f) => f.type.startsWith("image/")).forEach((f) => {
          const r = new FileReader();
          r.onload = (ev) => addImage(ev.target.result, f.name);
          r.readAsDataURL(f);
        });
      }
    });
  }

  $("messages").addEventListener("click", async (e) => {
    const block = e.target.closest(".codeblock");
    if (!block) return;
    const code = block.querySelector("code").textContent;
    const lang = block.querySelector(".code-head span").textContent;
    if (e.target.closest("[data-insert]")) return toHost({ type: "insert", text: code });
    if (e.target.closest("[data-newfile]")) return toHost({ type: "newFile", text: code, language: lang === "código" ? undefined : lang });
    const b = e.target.closest("[data-copy]"); if (!b) return;
    try { await navigator.clipboard.writeText(code); b.textContent = "Copiado ✓"; setTimeout(() => (b.textContent = "Copiar"), 1400); } catch {}
  });

  if (EMBED) {
    document.body.classList.add("embed");
    $("ctxLabel").hidden = false;
    $("vscodeBtn").style.display = "none";
    if (NATIVE) { $("themeBtn").style.display = "none"; document.body.classList.add("native"); }
    addEventListener("message", (e) => {
      if ((!NATIVE && e.source !== parent) || !e.data) return;
      const m = e.data;
      if (m.type === "dialogResult") { const r = dialogs.get(m.id); dialogs.delete(m.id); if (r) r(m.value); return; }
      if (m.type === "context" && host.pending) { const r = host.pending; host.pending = null; r(m); }
      else if (m.type === "prompt" && typeof m.text === "string") { newChat(); if (m.send) send(m.text); else { $("input").value = m.text; autosize(); $("input").focus(); } }
      else if (m.type === "newChat") newChat();
      else if (m.type === "open" && typeof m.conv === "string") openConversation(m.conv).catch(() => toast("No encontré esa conversación"));
    });
  }
  let st; $("search").addEventListener("input", () => { clearTimeout(st); st = setTimeout(loadConversations, 250); });

  const input = $("input");
  input.addEventListener("input", () => { autosize(); showSlash(); });
  input.addEventListener("keydown", (e) => {
    const items = slashMatches();
    if (items.length && !$("slashMenu").hidden) {
      if (e.key === "ArrowDown") { e.preventDefault(); slashSel = (slashSel + 1) % items.length; return showSlash(); }
      if (e.key === "ArrowUp") { e.preventDefault(); slashSel = (slashSel - 1 + items.length) % items.length; return showSlash(); }
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) { e.preventDefault(); return pickSlash(items[slashSel][0]); }
      if (e.key === "Escape") return hideSlash();
    }
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); newChat(); } });

  /* ── Monitor panel ──────────────────────────────────────────── */
  const providerBadge = $("providerBadge");
  const perfPanel     = $("perfPanel");
  const monOverlay    = $("monOverlay");
  let monOpen = false;
  let monInterval = null;
  const CIRC = 2 * Math.PI * 32; // circunferencia del gauge (r=32)

  function setGauge(arcId, wrapId, valId, pct, warn = 75, bad = 90) {
    const arc  = $(arcId);
    const wrap = $(wrapId);
    const val  = $(valId);
    if (!arc) return;
    const offset = CIRC * (1 - Math.min(pct, 100) / 100);
    arc.style.strokeDashoffset = offset;
    if (wrap) wrap.className = "gauge-wrap" + (pct >= bad ? " gauge-bad" : pct >= warn ? " gauge-warn" : "");
    if (val)  val.textContent = Math.round(pct) + "%";
  }

  function openMonPanel() {
    monOpen = true;
    perfPanel.hidden = false;
    monOverlay.hidden = false;
    providerBadge.classList.add("open");
    refreshMonitor(true);
    monInterval = setInterval(() => { if (monOpen && !document.hidden) refreshMonitor(true); }, 4000);
  }

  function closeMonPanel() {
    monOpen = false;
    perfPanel.hidden = true;
    monOverlay.hidden = true;
    providerBadge.classList.remove("open");
    clearInterval(monInterval);
  }

  async function refreshMonitor(full = false) {
    try {
      const r = await transport.request("/smartorch/provider" + (full ? "?watch=true" : ""));
      if (!r) return;

      const prov = r.provider || "ollama";
      providerBadge.hidden = false;
      $("cloudConfigBtn").hidden = false;
      providerBadge.textContent = `⬤ ${prov}`;
      providerBadge.className = "chip provider-badge" + (prov !== "ollama" ? " cloud" : "") + (monOpen ? " open" : "");

      $("monProvName").textContent = prov.toUpperCase();
      const modeEl = $("monProvMode");
      if (modeEl) {
        if (lastCfg) modeEl.textContent = modeLabel(lastCfg);
        else transport.request("/smartorch/cloud-config").then((c) => { lastCfg = c; modeEl.textContent = modeLabel(c); }).catch(() => {});
      }
      const L = r.load || {};

      // Gauges
      setGauge("gaugeCpuArc",  "gaugeWrapCpu",  "gaugeCpuVal",  L.cpu_pct       || 0, 70, 85);
      setGauge("gaugeRamArc",  "gaugeWrapRam",  "gaugeRamVal",  L.ram_pct       || 0, 80, 90);
      setGauge("gaugeVramArc", "gaugeWrapVram", "gaugeVramVal", L.vram_used_pct || 0, 70, 85);

      // VRAM detail
      if (L.vram_total_mb) {
        $("monVramDetail").textContent = `${L.vram_used_mb || 0} / ${L.vram_total_mb} MB`;
      }

      // Avg response
      if (L.avg_response_ms) {
        $("monRespAvg").textContent = `Promedio últimas 20 llamadas: ${Math.round(L.avg_response_ms)} ms`;
      }
    } catch {}

    if (!full) return;   // el historial solo se pide con el panel abierto
    try {
      const r = await transport.request("/smartorch/failures?n=40");
      if (!r) return;

      // Sparkline de tiempos de respuesta
      const entries = r.entries || [];
      const last20  = entries.slice(-20);
      const maxMs   = Math.max(...last20.map(e => e.duration_ms || 0), 1);
      const spark   = $("sparkline");
      spark.innerHTML = last20.map((e) => {
        const pct = Math.round((e.duration_ms || 0) / maxMs * 100);
        const cls = e.duration_ms > 10000 ? "bad" : e.duration_ms > 5000 ? "warn" : "";
        const ok  = e.ok !== false;
        return `<div class="spark-bar ${ok ? cls : "bad"}" style="height:${Math.max(pct, 4)}%" title="${e.duration_ms}ms${ok ? "" : " ERROR"}"></div>`;
      }).join("");

      // Por proveedor
      const by = r.stats?.by_provider || {};
      $("monByProv").innerHTML = Object.entries(by).map(([p, s]) => {
        const rate = s.success_rate || 0;
        const cls  = rate < 70 ? "bad" : rate < 90 ? "warn" : "";
        return `<div class="prov-row">
          <span class="prov-row-name">${p}</span>
          <div class="prov-bar-wrap"><div class="prov-bar ${cls}" style="width:${rate}%"></div></div>
          <span class="prov-meta">${rate.toFixed(0)}% ok · ${s.avg_ms}ms · ${s.total}x</span>
        </div>`;
      }).join("") || `<div style="color:var(--dim);font-size:13px">Sin datos aún</div>`;

      // Historial
      $("perfBody").innerHTML = [...entries].reverse().map((e) => {
        const t  = new Date(e.ts * 1000).toLocaleTimeString();
        const ok = e.ok !== false;
        const err = ok ? "✔" : `<span title="${e.error || ""}">✖</span>`;
        return `<tr>
          <td>${t}</td><td>${e.provider || "?"}</td>
          <td title="${e.model || ""}">${(e.model || "?").split(":")[0]}</td>
          <td>${e.duration_ms || 0}</td>
          <td>${e.completion_tokens || 0}</td>
          <td class="${ok ? "row-ok" : "row-bad"}">${err}</td>
        </tr>`;
      }).join("");
    } catch {}
  }

  // Tabs
  document.querySelectorAll(".mon-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mon-tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.tab;
      $("tabMonitor").hidden   = tab !== "monitor";
      $("tabHistorial").hidden = tab !== "historial";
    });
  });

  // Gauge wraps necesitan ids en el SVG
  document.querySelectorAll(".gauge-wrap").forEach((w, i) => {
    w.id = ["gaugeWrapCpu", "gaugeWrapRam", "gaugeWrapVram"][i] || "";
  });

  providerBadge.addEventListener("click", () => { monOpen ? closeMonPanel() : openMonPanel(); });
  monOverlay.addEventListener("click", closeMonPanel);
  $("perfClose").addEventListener("click", closeMonPanel);

  $("clearFailures")?.addEventListener("click", async () => {
    await transport.request("/smartorch/failures", { method: "DELETE" });
    refreshMonitor(true);
  });

  /* ── Modal configuración cloud: lista abierta de proveedores ──── */
  const cloudModal = $("cloudModal");
  const cloudConfigBtn = $("cloudConfigBtn");
  const providerListEl = $("providerList");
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
    s.style.color = ok ? "var(--ok)" : "var(--bad)";
  }

  async function patchCloudConfig(body) {
    return transport.request("/smartorch/cloud-config", { method: "POST", body: JSON.stringify(body) });
  }

  function renderProviderRow(id, data) {
    const row = $("providerRowTpl").content.firstElementChild.cloneNode(true);
    row.dataset.id = id;
    row.querySelector(".prov-label-input").value = data.label || id;
    row.querySelector(".prov-key-input").placeholder = data.api_key || "pega tu key — se queda en tu máquina";
    row.querySelector(".prov-url-input").value = data.base_url || "";
    row.querySelector(".prov-model-input").value = data.model || "";
    row.querySelector(".prov-free-badge").hidden = !data.free;
    row.querySelector(".prov-radio").value = id;
    row.querySelector(".prov-radio").checked = data._active;

    const status = row.querySelector(".prov-row-status");
    const setStatus = (msg, ok) => { status.textContent = msg; status.className = "prov-row-status" + (ok === undefined ? "" : ok ? " ok" : " bad"); };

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
          setStatus("✔ guardado", true);
          refreshMonitor(false);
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
        setStatus("✔ activo", true);
        refreshModelPicker();
        refreshMonitor(false);
      } catch (e) { setStatus(fail(e), false); }
    });

    row.querySelector(".prov-remove").addEventListener("click", async () => {
      const ok = await dialog.confirm(`¿Quitar "${data.label || id}"? Esto borra su API key guardada.`);
      if (!ok) return;
      await patchCloudConfig({ providers: { [id]: null } });
      row.remove();
      try { await syncModeFromServer(); } catch { /* el servidor viejo no tiene cloud-config */ }
      refreshMonitor(false);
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
        sel.innerHTML = '<option value="">(elige o escribe abajo)</option>' +
          (r.models || []).map((m) => `<option value="${m.id}">${m.id}${m.free ? " · gratis" : ""}</option>`).join("");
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
    const sep = $("offloadSep");
    const vramRow = $("cfgVram").closest(".thresholds-row");
    const offloadHidden = mode !== "auto";
    if (sep) sep.hidden = offloadHidden;
    if (vramRow) vramRow.hidden = offloadHidden;
    if (mode === "ollama") {
      $("cfgModeHint").textContent = "Todo se queda en tu máquina. Ningún mensaje sale de aquí.";
    } else if (mode === "cloud") {
      const act = activeInfo(lastCfg);
      $("cfgModeHint").textContent = act
        ? `Todas las peticiones van a ${act.label}, siempre. Nada pasa por Ollama hasta que vuelvas a cambiar el modo.`
        : "Agrega un proveedor abajo y márcalo como activo para poder forzarlo aquí.";
    } else {
      $("cfgModeHint").textContent = "Usa Ollama local normalmente; si la CPU o RAM se saturan, manda esa petición al proveedor marcado como activo abajo (se avisa en el chat cuando eso pasa).";
    }
  }

  async function openCloudModal() {
    try {
      if (!catalogCache.length) {
        const c = await transport.request("/smartorch/providers/catalog");
        catalogCache = c.catalog || [];
        $("cfgCatalog").innerHTML = '<option value="">— elegir de la lista o "custom" —</option>' +
          catalogCache.map((p) => `<option value="${p.id}">${p.label}</option>`).join("") +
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

      providerListEl.innerHTML = "";
      const entries = Object.entries(cfg.providers || {});
      if (!entries.length) {
        providerListEl.innerHTML = '<div class="provider-empty">Aún no agregas ningún proveedor cloud. Todo corre en Ollama local.</div>';
      } else {
        for (const [id, data] of entries) {
          providerListEl.append(renderProviderRow(id, { ...data, _active: id === cfg.active_provider }));
        }
      }
      cfgStatus("", true);
      refreshModelPicker();
    } catch (e) {
      cfgStatus(fail(e), false);
    }
    cloudModal.hidden = false;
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
  const AUTO_LABEL = "Auto · Flash normal / Pro máximo";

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
      if (!forced || !prov) { sel.hidden = true; return; }
      sel.hidden = false;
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
        models.map((m) => `<option value="${m}">${m}</option>`).join("");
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
        toast("Modelo: Auto (Flash normal · Pro máximo)");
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
        $("cfgModeHint").textContent = `Todas las peticiones van a ${act.label}, siempre. Nada pasa por Ollama hasta que vuelvas a cambiar el modo.`;
      } else {
        await patchCloudConfig({ cloud_mode: mode });
        if (lastCfg) lastCfg = { ...lastCfg, cloud_mode: mode };
      }
      cfgStatus("✔ modo guardado", true);
      refreshModelPicker();
      refreshMonitor(false);
    } catch (e) { cfgStatus(fail(e), false); }
  });

  for (const [id, field] of [["cfgVram", "offload_vram_pct"], ["cfgCpu", "offload_cpu_pct"], ["cfgRam", "offload_ram_pct"]]) {
    $(id).addEventListener("change", async () => {
      try { await patchCloudConfig({ [field]: parseInt($(id).value) || 0 }); cfgStatus("✔ guardado", true); }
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
    const empty = providerListEl.querySelector(".provider-empty");
    if (empty) empty.remove();
    if (providerListEl.querySelector(`[data-id="${id}"]`)) { cfgStatus("Ese proveedor ya está en la lista", false); return; }
    providerListEl.append(renderProviderRow(id, seed));
    $("cfgCatalog").value = "";
    cfgStatus("Pega tu API key en la fila nueva y guarda.", true);
  });

  cloudConfigBtn.addEventListener("click", openCloudModal);
  $("cloudModalClose").addEventListener("click",  () => { cloudModal.hidden = true; refreshMonitor(false); });
  $("cloudModalClose2").addEventListener("click", () => { cloudModal.hidden = true; refreshMonitor(false); });
  cloudModal.addEventListener("click", (e) => { if (e.target === cloudModal) { cloudModal.hidden = true; refreshMonitor(false); } });

  await checkHealth();
  refreshModelPicker();
  await loadConversations();
  const want = new URLSearchParams(location.search).get("c");
  const restore = want || savedConv();
  if (restore) {
    try { await openConversation(restore, true); }
    catch { saveConv(""); if (want) toast("No encontré esa conversación"); }
  }
  setInterval(checkHealth, 15000);
  setInterval(loadConversations, 10000);
  setInterval(() => { if (!document.hidden && !monOpen) refreshMonitor(false); }, 20000);
  refreshMonitor(false);
  input.focus();
  toHost({ type: "ready" }); // el editor ya puede enviarnos prompts y conversaciones
}

init();
})();
