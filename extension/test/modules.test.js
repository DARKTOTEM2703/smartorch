"use strict";
// trees, core, bridge y completion contra un servidor HTTP de mentira.

const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");

const { state, vscodeMock, makeUri, Position } = require("./helpers/vscode-mock.js");
const OUT = path.join(__dirname, "..", "out");
const { ProjectProvider, registerTrees } = require(path.join(OUT, "trees.js"));
const { activateSmartOrch } = require(path.join(OUT, "core.js"));
const { serverRoot } = require(path.join(OUT, "bridge.js"));
const { CompletionProvider } = require(path.join(OUT, "completion.js"));
const { recommendStack } = require(path.join(OUT, "system-detector.js"));

let server;
let routes = {};
let seen = [];

test.before(async () => {
  server = http.createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    const route = `${req.method} ${req.url.split("?")[0]}`;
    seen.push({ route, url: req.url, body: body ? JSON.parse(body) : undefined, auth: req.headers.authorization });
    const [status, data] = routes[route] ?? [404, {}];
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify(data));
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
});
test.after(() => { server.closeAllConnections(); server.close(); });
test.beforeEach(() => {
  seen = [];
  routes = { "GET /health": [200, {}] };
  Object.assign(state, {
    workspaceRoot: "/tmp/proy", quickPick: undefined, quickPicks: [], inputs: [], infoMessages: [], warnMessages: [], errorMessages: [],
    executedCommands: [], external: [], warnChoice: undefined, terminals: [],
    settings: { apiUrl: `http://127.0.0.1:${server.address().port}/v1`, apiKey: "k" },
  });
});

const ANALYSIS = {
  name: "proy", files: 2, loc: 30, languages: [{ name: "Python", files: 2, loc: 30 }], entry_points: ["run.py"],
  dirs: [{ path: "src", files: 1, loc: 10 }, { path: "a/b/c", files: 1, loc: 1 }],
  modules: [{ path: "src/a.py", loc: 10, symbols: [{ name: "f", kind: "function", line: 7 }] }],
  dependencies: { "requirements.txt": ["fastapi"] }, todos: [{ tag: "TODO", text: "", path: "src/a.py", line: 3 }],
};
const HEALTH = {
  graph: { symbols: 5 }, experiences: 2, map: {},
  smells: { long_functions: [{ qual: "f", lines: 90, complexity: 12, file: "src/a.py", line: 7 }], duplicates: [[["a.py", "g", 1], ["b.py", "g", 2]]], cycles: [["a.py", "b.py"]] },
};

test("trees: arma el árbol del proyecto y abre cada símbolo en su línea", async () => {
  routes["GET /smartorch/analysis"] = [200, ANALYSIS];
  routes["GET /smartorch/health"] = [200, HEALTH];
  const provider = new ProjectProvider();
  const roots = await provider.getChildren();
  const root = (label) => roots.find((r) => r.label === label);
  assert.deepEqual(roots.map((r) => r.label),
    ["2 archivos · 30 líneas", "Lenguajes", "Puntos de entrada", "Carpetas", "Módulos", "Dependencias", "Pendientes", "Salud del proyecto"]);
  assert.equal((await provider.getChildren(root("Carpetas"))).length, 1, "solo dos niveles");

  const [mod] = await provider.getChildren(root("Módulos"));
  const [symbol] = await provider.getChildren(mod);
  assert.equal(symbol.command.command, "vscode.open");
  assert.equal(symbol.command.arguments[0].fsPath, path.resolve("/tmp/proy/src/a.py"));
  assert.equal(symbol.command.arguments[1].selection.start.line, 6);
  const [todo] = await provider.getChildren(root("Pendientes"));
  assert.equal(todo.label, "TODO: (sin texto)");
  assert.equal(root("Salud del proyecto").description, "5 símbolos · 3 avisos");
  assert.ok(seen.every((s) => s.auth === "Bearer k"));
});

test("trees: sin salud, sin índice, sin servidor o sin carpeta", async () => {
  const labels = async () => (await new ProjectProvider().getChildren()).map((r) => r.label);
  routes["GET /smartorch/analysis"] = [200, ANALYSIS];
  assert.ok(!(await labels()).includes("Salud del proyecto"), "el resto de la vista sigue");
  routes["GET /smartorch/analysis"] = [403, {}];
  assert.deepEqual(await labels(), ["Indexar este workspace"]);
  state.settings.apiUrl = "http://127.0.0.1:9/v1";
  assert.deepEqual(await labels(), []);
  state.workspaceRoot = undefined;
  assert.deepEqual(await labels(), []);
});

test("trees: olvidar una experiencia pide confirmación y borra solo esa", async () => {
  registerTrees({ subscriptions: [] });
  const forget = state.registered.get("smartorch.forgetExperiences");
  routes["GET /smartorch/experiences"] = [200, { experiences: [{ id: 7, task: "t", kind: "lesson", uses: 1, files: "a.py" }] }];
  routes["DELETE /smartorch/experiences"] = [200, {}];
  state.quickPick = (items) => items[0];
  await forget();
  assert.ok(!seen.some((s) => s.route.startsWith("DELETE")), "sin confirmar no se borra");
  state.warnChoice = "Olvidar";
  await forget();
  assert.match(seen.find((s) => s.route.startsWith("DELETE")).url, /&id=7$/);
});

test("serverRoot: con o sin /v1 y con barras al final", () => {
  for (const url of ["http://x:1/v1", "http://x:1/v1/", "http://x:1", "http://x:1/", "http://x:1//"]) {
    state.settings.apiUrl = url;
    assert.equal(serverRoot(), "http://x:1", url);
  }
  state.settings.apiUrl = "https://x/ia/v1/";
  assert.equal(serverRoot(), "https://x/ia");
});

test("core: estado, modo de proveedor, MCP y enlaces externos", async (t) => {
  const subscriptions = [];
  t.after(() => subscriptions.forEach((s) => s.dispose()));
  routes["GET /smartorch/cloud-config"] = [200, { cloud_mode: "auto", active_provider: "groq", providers: { groq: { label: "Groq" } } }];
  routes["POST /smartorch/cloud-config"] = [200, {}];
  routes["POST /smartorch/index"] = [200, { chunks: 1 }];
  activateSmartOrch({ subscriptions, globalState: { get: () => true, update: async () => {} } });
  const run = (id) => state.registered.get(`smartorch.${id}`)();

  await run("status");
  assert.equal(state.statusBar.text, "$(server) Orch · Híbrido");

  state.quickPick = (items) => items.find((i) => i.label.includes("Groq"));
  await run("providerMode");
  assert.deepEqual(seen.find((s) => s.route === "POST /smartorch/cloud-config").body, { cloud_mode: "groq", active_provider: "groq" });

  routes["GET /smartorch/mcp"] = [200, { servers: [{ name: "a/b", command: "npx", args: [] }] }];
  routes["POST /smartorch/mcp/servers"] = [200, {}];
  state.quickPick = (items) => items.find((i) => i.label.startsWith("$(add)"));
  state.inputs = ["fs", "npx", "-y  paquete ."];
  await run("mcp");
  assert.deepEqual(seen.find((s) => s.route === "POST /smartorch/mcp/servers").body, { name: "fs", command: "npx", args: ["-y", "paquete", "."] });
  state.quickPick = (items) => items.find((i) => i.label.startsWith("$(trash)")) ?? items[0];
  await run("mcp");
  assert.ok(seen.some((s) => s.route === "DELETE /smartorch/mcp/servers/a%2Fb"), "el nombre va codificado");

  // vscode://…/open?conv=… lo puede abrir cualquier página
  await state.uriHandler.handleUri({ path: "/open", query: "conv=abc" });
  assert.deepEqual(state.executedCommands.at(-1), { cmd: "smartorch.openConversation", args: ["abc"] });
  const before = state.executedCommands.length;
  await state.uriHandler.handleUri({ path: "/otra", query: "conv=abc" });
  await state.uriHandler.handleUri({ path: "/open", query: "" });
  assert.equal(state.executedCommands.length, before);

  state.settings.apiUrl = "http://127.0.0.1:9/v1";
  await run("status");
  assert.equal(state.statusBar.text, "$(circle-slash) Orch (offline)");
  assert.match(state.warnMessages.at(-1), /no responde/);
});

test("completion: pide el relleno, respeta la cancelación y el ajuste", async () => {
  routes["POST /v1/completions"] = [200, { choices: [{ text: "return a + b" }] }];
  state.settings.autocompleteDelay = 0;
  const doc = { uri: makeUri("/tmp/proy/a.py"), lineCount: 3, getText: (r) => (r.start.line === 0 ? "def suma(a, b):\n    " : "\n") };
  const ask = (token = {}) => new CompletionProvider().provideInlineCompletionItems(doc, new Position(1, 4), {}, { isCancellationRequested: false, onCancellationRequested() {}, ...token });
  assert.equal((await ask()).items[0].insertText, "return a + b");
  seen = [];
  assert.equal(await ask({ isCancellationRequested: true }), undefined);
  state.settings.autocomplete = false;
  assert.equal(await ask(), undefined);
  assert.deepEqual(seen, [], "cancelado o apagado no llega al servidor");
});

test("recommendStack: recomienda los modelos que el servidor va a pedir", () => {
  const py = fs.readFileSync(path.join(__dirname, "../../server/smartorch/core/hardware.py"), "utf8");
  const tiers = [...py.match(/^MODEL_TIERS = (.*)$/m)[1].matchAll(/\((\d+), "([^"]+)"\)/g)]
    .map((m) => [Number(m[1]), m[2]])
    .filter(([, name]) => !name.endsWith(":32b")); // el servidor lo limita a 14B
  assert.equal(tiers.length, 3);
  for (const ramGb of [4, 7, 9.9, 10, 14.9, 15, 32, 64]) {
    const names = recommendStack({ ramGb }).models.map((m) => m.name);
    assert.equal(names[0], tiers.find(([gb]) => ramGb >= gb)[1], `${ramGb} GB`);
    assert.ok(names.includes("qwen2.5-coder:1.5b"), "autocompletado");
    assert.equal(new Set(names).size, names.length);
  }
});
