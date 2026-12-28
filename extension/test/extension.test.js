"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const childProcess = require("node:child_process");

const OUT = path.join(__dirname, "..", "out");

const { state, vscodeMock, makeUri } = require("./helpers/vscode-mock.js");

const { ChatPanel } = require(path.join(OUT, "panel.js"));
const ollamaHost = require(path.join(OUT, "ollama-host.js"));
const storage = require(path.join(OUT, "storage.js"));

// ── Helper para montar un ChatSurface sobre un webview simulado ──────────────

function mountPanel() {
  let onMsg;
  const posted = [];
  const webview = {
    options: {},
    cspSource: "vscode-webview://test",
    html: "",
    asWebviewUri: (u) => u.toString(),
    postMessage: (m) => {
      posted.push(m);
      return Promise.resolve(true);
    },
    onDidReceiveMessage: (fn) => {
      onMsg = fn;
      return { dispose() {} };
    },
  };
  const view = {
    webview,
    visible: false, // evita render/setInterval innecesarios
    onDidChangeVisibility: () => ({ dispose() {} }),
    onDidDispose: (fn) => {
      view._dispose = fn;
      return { dispose() {} };
    },
  };
  const context = { extensionUri: makeUri(path.join(__dirname, "..")), subscriptions: [] };
  const panel = new ChatPanel(context);
  panel.resolveWebviewView(view);

  const send = async (msg) => {
    const before = posted.length;
    await onMsg({ smartorch: true, ...msg });
    // Esperar a que las promesas internas resuelvan si postMessage es async
    for (let i = 0; i < 40 && posted.length === before; i++) {
      await new Promise((r) => setTimeout(r, 10));
    }
    return posted.slice(before);
  };
  const sendNoReply = async (msg) => {
    await onMsg({ smartorch: true, ...msg });
    await new Promise((r) => setTimeout(r, 20));
  };
  return { send, sendNoReply, posted, dispose: () => view._dispose?.() };
}

function startMockServer() {
  return new Promise((resolve) => {
    const srv = http.createServer((req, res) => {
      if (req.url === "/health") {
        res.writeHead(200, { "content-type": "application/json" });
        return res.end(JSON.stringify({ status: "ok" }));
      }
      if (req.url.startsWith("/smartorch/ui-config") || req.url.includes("ui-config")) {
        res.writeHead(200, { "content-type": "application/json" });
        return res.end(JSON.stringify({ api_key: "super-secret-key", auth: true, version: "3.0.3" }));
      }
      if (req.url === "/smartorch/agent/run") {
        res.writeHead(200, { "content-type": "text/event-stream" });
        res.write('data: {"type":"token","text":"hola"}\n\n');
        res.write("data: [DONE]\n\n");
        return res.end();
      }
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ path: req.url }));
    });
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      resolve({ server: srv, port });
    });
  });
}

// ── Tests ────────────────────────────────────────────────────────────────────

test("panel.ts: allowedPath permite rutas válidas, bloquea traversal y redacta api_key en rutas no canónicas", async () => {
  const { server, port } = await startMockServer();
  const mounted = mountPanel();
  try {
    state.settings = { apiUrl: `http://127.0.0.1:${port}/v1`, apiKey: "super-secret-key" };

    // Ruta permitida
    const [okHealth] = await mounted.send({ type: "http", id: 1, path: "/health" });
    assert.equal(okHealth.ok, true);
    assert.equal(okHealth.data.status, "ok");

    // Traversal bloqueado
    for (const bad of ["/v1/../admin", "/smartorch/../../etc/passwd", "http://evil.com/health", "//evil.com/health"]) {
      const [res] = await mounted.send({ type: "http", id: 2, path: bad });
      assert.equal(res.ok, false, `debe bloquear ${bad}`);
      assert.equal(res.status, 403, `status 403 para ${bad}`);
    }

    // api_key redactada en /smartorch/ui-config y en variantes no canónicas
    for (const cfgPath of ["/smartorch/ui-config", "/smartorch/./ui-config", "/smartorch/x/../ui-config?a=1"]) {
      const [res] = await mounted.send({ type: "http", id: 3, path: cfgPath });
      assert.equal(res.ok, true, `debe permitir ${cfgPath}`);
      assert.equal(res.data.api_key, "", `api_key debe quedar vacía para ${cfgPath}`);
      assert.equal(res.data.auth, false, `auth debe ser false para ${cfgPath}`);
    }

    // Funciona también si apiUrl no tiene /v1 y termina en "/"
    state.settings.apiUrl = `http://127.0.0.1:${port}/`;
    const [okSlash] = await mounted.send({ type: "http", id: 4, path: "/health" });
    assert.equal(okSlash.ok, true);

    // Stream bloquea traversal y permite SSE en /smartorch/agent/run
    const [badStream] = await mounted.send({ type: "stream", id: 5, path: "/v1/../secret" });
    assert.equal(badStream.type, "stream-error");

    const beforeStream = mounted.posted.length;
    await mounted.send({ type: "stream", id: 6, path: "/smartorch/agent/run", body: {} });
    await new Promise((r) => setTimeout(r, 50));
    const events = mounted.posted.slice(beforeStream);
    assert.ok(events.some((e) => e.type === "stream-event" && e.event.text === "hola"));
    assert.ok(events.some((e) => e.type === "stream-end"));
  } finally {
    mounted.dispose();
    server.close();
  }
});

test("panel.ts: openFile y showDiff bloquean traversal y carpetas hermanas con prefijo común", async () => {
  const mounted = mountPanel();
  try {
    state.workspaceRoot = "/tmp/proy";
    state.openedDocs = [];
    state.executedCommands = [];

    // Permitido dentro del workspace
    await mounted.sendNoReply({ type: "openFile", path: "src/app.ts" });
    assert.deepEqual(state.openedDocs, [path.resolve("/tmp/proy/src/app.ts")]);

    // Bloqueados: carpeta hermana con prefijo común, traversal y ruta absoluta
    state.openedDocs = [];
    for (const bad of ["../proy-otro/secreto.ts", "../fuera.ts", "/etc/passwd", "."]) {
      await mounted.sendNoReply({ type: "openFile", path: bad });
    }
    assert.deepEqual(state.openedDocs, []);

    // Diff permitido dentro del workspace
    await mounted.sendNoReply({ type: "diff", path: "src/app.ts", content: "nuevo", before: "viejo" });
    assert.equal(state.executedCommands.length, 1);
    assert.equal(state.executedCommands[0].cmd, "vscode.diff");

    // Diff bloqueado fuera del workspace o en carpeta hermana
    state.executedCommands = [];
    for (const bad of ["../proy-otro/a.ts", "../fuera.ts", "/etc/passwd"]) {
      await mounted.sendNoReply({ type: "diff", path: bad, content: "x", before: "y" });
    }
    assert.deepEqual(state.executedCommands, []);
  } finally {
    mounted.dispose();
  }
});

test("storage.ts: stopOllama usa pkill -x (nunca pkill -f) en Unix", async () => {
  if (process.platform === "win32") return;

  const tmpBase = fs.mkdtempSync(path.join(os.tmpdir(), "so-ext-test-"));
  const currentDir = path.join(tmpBase, "cur");
  const targetDir = path.join(tmpBase, "new");
  fs.mkdirSync(currentDir, { recursive: true });

  const calls = [];
  const origSpawnSync = childProcess.spawnSync;
  childProcess.spawnSync = (cmd, args, opts) => {
    calls.push({ cmd, args });
    return { status: 0, stdout: "", stderr: "" };
  };

  try {
    state.settings = { ollamaModelsPath: currentDir };
    state.openDialogResult = [makeUri(targetDir)];
    state.infoChoice = "Usar esta carpeta";
    state.terminals = [];

    const changed = await storage.pickModelsFolder();
    assert.equal(changed, true);

    const pkillCalls = calls.filter((c) => c.cmd === "pkill");
    assert.ok(pkillCalls.length >= 1, "debe invocar pkill");
    assert.ok(
      pkillCalls.every((c) => c.args[0] === "-x"),
      `pkill debe usar -x, recibido: ${JSON.stringify(pkillCalls)}`,
    );
    assert.ok(
      pkillCalls.every((c) => !c.args.includes("-f")),
      "pkill nunca debe usar -f",
    );
  } finally {
    childProcess.spawnSync = origSpawnSync;
    fs.rmSync(tmpBase, { recursive: true, force: true });
  }
});

test("ollama-host.ts: normalizeUrl, isLocalUrl, parseConf y machineLabel", () => {
  for (const bad of ["", "   ", "ftp://host:11434", "http://user:pass@host:11434", "http://"]) {
    assert.equal(ollamaHost.normalizeUrl(bad), undefined, `debe rechazar ${JSON.stringify(bad)}`);
  }
  assert.equal(ollamaHost.normalizeUrl("pc.local:11434/"), "http://pc.local:11434");
  assert.equal(ollamaHost.normalizeUrl("https://ollama.example.com/base///"), "https://ollama.example.com/base");

  assert.equal(ollamaHost.isLocalUrl("http://localhost:11434"), true);
  assert.equal(ollamaHost.isLocalUrl("http://127.0.0.1:11434"), true);
  assert.equal(ollamaHost.isLocalUrl("http://[::1]:11434"), true);
  assert.equal(ollamaHost.isLocalUrl("http://192.168.1.50:11434"), false);

  const parsed = ollamaHost.parseConf(
    '# comentario\nOLLAMA_URL="http://10.0.0.2:11434"\nMODEL_AGENT=qwen2.5:7b\nIGNORED=1\n',
  );
  assert.deepEqual(parsed, {
    OLLAMA_URL: "http://10.0.0.2:11434",
    MODEL_AGENT: "qwen2.5:7b",
  });

  vscodeMock.env.remoteName = "ssh-remote";
  assert.match(ollamaHost.machineLabel(), /conectado por SSH/);
  vscodeMock.env.remoteName = undefined;
  assert.match(ollamaHost.machineLabel(), /este equipo/);
});
