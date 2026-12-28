// Elegir en qué equipo corre el modelo: el remoto, la PC desde la que se entra por SSH u otro.
const { test, beforeEach, afterEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const dns = require("node:dns/promises");

// Antes de cargar el módulo: que no lea el smartorch.conf de quien ejecuta las pruebas.
process.env.HOME = process.env.USERPROFILE = fs.mkdtempSync(path.join(os.tmpdir(), "so-host-"));

const { state, vscodeMock } = require("./helpers/vscode-mock.js");
const OUT = path.join(__dirname, "..", "out");
const host = require(path.join(OUT, "ollama-host.js"));

const PC = "192.0.2.36";
const real = { fetch: globalThis.fetch, lookup: dns.lookup, env: { ...process.env } };
let up; // url -> modelos instalados

beforeEach(() => {
  up = {};
  Object.assign(state, { settings: {}, quickPicks: [], quickPick: undefined, infoMessages: [], infoChoice: undefined, warnMessages: [], warnChoice: undefined, clipboard: undefined });
  for (const k of ["OLLAMA_URL", "SSH_CLIENT", "SSH_CONNECTION"]) delete process.env[k];
  vscodeMock.env.remoteName = "ssh-remote";
  process.env.SSH_CONNECTION = `${PC} 51637 192.0.2.18 22`;
  globalThis.fetch = async (url) => {
    const models = up[String(url).replace("/api/tags", "")];
    if (!models) throw new Error("no responde");
    return { ok: true, json: async () => ({ models: models.map((name) => ({ name })) }) };
  };
  dns.lookup = async (name) => { if (name === "mi-pc.local") return [{ address: PC }]; throw new Error("ENOTFOUND"); };
});
afterEach(() => {
  globalThis.fetch = real.fetch;
  dns.lookup = real.lookup;
  vscodeMock.env.remoteName = undefined;
  for (const k of ["OLLAMA_URL", "SSH_CLIENT", "SSH_CONNECTION"]) { if (real.env[k] === undefined) delete process.env[k]; else process.env[k] = real.env[k]; }
});

const choose = (...texts) => { state.quickPick = (items) => { const t = texts.shift(); return items.find((i) => i.label.includes(t)); }; };

test("sshClient: solo por SSH y solo con una IP válida", () => {
  assert.equal(host.sshClient(), PC);
  for (const bad of ["", "127.0.0.1 1 x 22", "::1 1 x 22", "evil.com 1 x 22", "1.2.3.4;id 1"]) {
    process.env.SSH_CONNECTION = bad;
    assert.equal(host.sshClient(), undefined, bad);
  }
  process.env.SSH_CONNECTION = "fe80::1%eth0 51637 fe80::2 22";
  assert.equal(host.sshClient(), "fe80::1");
  vscodeMock.env.remoteName = undefined;
  assert.equal(host.sshClient(), undefined);
});

test("ofrece la PC desde la que te conectas y sus modelos, sin los de embeddings", async () => {
  up = { [`http://${PC}:11434`]: ["nomic-embed-text:latest", "hermes3:8b", "qwen2.5-coder:7b"] };
  choose("La PC desde la que te conectas", "qwen2.5-coder:7b");
  assert.deepEqual(await host.pickOllama(), { url: `http://${PC}:11434`, model: "qwen2.5-coder:7b" });
  const [machines, models] = state.quickPicks;
  assert.match(machines[0].label, /Este equipo/);
  assert.match(machines[0].description, /no responde/);
  assert.match(machines[1].detail, /directo por tu red$/, "no afirma quién más puede entrar");
  assert.deepEqual(models.map((m) => m.label), ["qwen2.5-coder:7b", "hermes3:8b"], "el recomendado va primero");
});

test("la misma PC con nombre y con IP aparece una sola vez", async () => {
  process.env.OLLAMA_URL = "http://mi-pc.local:11434";
  up = { "http://mi-pc.local:11434": ["qwen2.5-coder:7b"] };
  choose("La PC desde la que te conectas: mi-pc.local");
  assert.deepEqual(await host.pickOllama(), { url: "http://mi-pc.local:11434", model: "qwen2.5-coder:7b" });
  assert.equal(state.quickPicks[0].length, 3, "este equipo, tu PC y escribir otra");
});

test("el túnel SSH tiene prioridad y no se confunde con el Ollama de este equipo", async () => {
  up = { [`http://${PC}:11434`]: ["a:1"], "http://localhost:11435": ["qwen2.5-coder:7b"], "http://localhost:11434": ["b:1"] };
  choose("La PC desde la que te conectas");
  assert.deepEqual(await host.pickOllama(), { url: "http://localhost:11435", model: "qwen2.5-coder:7b" });
  assert.equal(host.isLocalUrl("http://localhost:11435"), false);
  state.settings.ollamaUrl = "http://localhost:11435";
  choose("Este equipo");
  assert.deepEqual(await host.pickOllama(), { url: "http://localhost:11434", model: "" });
});

test("si tu PC no responde, explica el túnel y no cambia nada", async () => {
  state.infoChoice = "Copiar la línea";
  choose("La PC desde la que te conectas");
  assert.equal(await host.pickOllama(), undefined);
  assert.match(state.infoMessages[0], /RemoteForward 11435 localhost:11434/);
  assert.equal(state.clipboard, "RemoteForward 11435 localhost:11434");
});

test("el modelo elegido llega al servidor en todos los roles y se quita al volver a este equipo", async () => {
  await host.saveOllama(`http://${PC}:11434`, "qwen2.5-coder:7b");
  const env = host.ollamaEnv();
  assert.equal(env.OLLAMA_URL, `http://${PC}:11434`);
  for (const role of ["CODE", "AGENT", "CHAT", "SECURITY", "COMPRESS", "DRAFT"]) assert.equal(env[`MODEL_${role}`], "qwen2.5-coder:7b");
  await host.saveOllama("http://localhost:11434", "");
  assert.equal(host.ollamaEnv().MODEL_AGENT, undefined);
  state.settings.ollamaModel = "x; rm -rf ~";
  assert.equal(host.ollamaModel(), "");
});

test("por SSH pregunta la primera vez; después de elegir, ya no", async () => {
  assert.equal(host.needsOllamaChoice(), true);
  await host.saveOllama("http://localhost:11434", "");
  assert.equal(host.needsOllamaChoice(), false);
  state.settings = {};
  vscodeMock.env.remoteName = undefined;
  assert.equal(host.needsOllamaChoice(), false, "sin SSH no molesta");
});
