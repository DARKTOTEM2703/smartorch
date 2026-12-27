"use strict";
// Comandos y procesos: una ruta con caracteres raros nunca debe ejecutarse como código.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const childProcess = require("node:child_process");

const { state, vscodeMock, makeUri } = require("./helpers/vscode-mock.js");
const OUT = path.join(__dirname, "..", "out");
const shell = require(path.join(OUT, "shell.js"));
const runtime = require(path.join(OUT, "runtime.js"));
const storage = require(path.join(OUT, "storage.js"));

const POSIX = process.platform !== "win32";
const HOSTILE = ["$(touch PWNED)", "`touch PWNED`", "a; touch PWNED", "a && touch PWNED", "it's \"raro\"", "con espacio", "$HOME", "ñandú", "a\\b", "*"];

function tempDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "so-shell-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

/** Pone un ejecutable falso primero en el PATH; anota cada argumento en una línea de `args.log`. */
function fakeBin(t, name) {
  const dir = tempDir(t);
  const log = path.join(dir, "args.log");
  fs.writeFileSync(path.join(dir, name), `#!/bin/sh\nprintf '%s\\n' "$@" >> "${log}"\necho listo\n`, { mode: 0o755 });
  const before = process.env.PATH;
  process.env.PATH = `${dir}${path.delimiter}${before}`;
  t.after(() => { process.env.PATH = before; });
  return { dir, args: () => (fs.existsSync(log) ? fs.readFileSync(log, "utf8").trimEnd().split("\n") : []) };
}

test("commandLine: una shell real recibe cada argumento intacto y no ejecuta nada", { skip: !POSIX }, (t) => {
  const cwd = tempDir(t);
  const line = shell.commandLine("printf", ["%s\\n", ...HOSTILE], "posix");
  for (const sh of ["/bin/sh", "/bin/bash", "/bin/zsh"].filter((s) => fs.existsSync(s))) {
    const r = childProcess.spawnSync(sh, ["-c", line], { cwd, encoding: "utf8" });
    assert.deepEqual(r.stdout.trimEnd().split("\n"), HOSTILE, sh);
  }
  assert.deepEqual(fs.readdirSync(cwd), [], "no debe crearse PWNED");
});

test("quoteArg: reglas de PowerShell y cmd", () => {
  assert.equal(shell.quoteArg("qwen2.5-coder:7b", "powershell"), "qwen2.5-coder:7b");
  assert.equal(shell.quoteArg("C:\\a$(calc)\\it's", "powershell"), "'C:\\a$(calc)\\it''s'");
  assert.equal(shell.quoteArg("a\u2019; calc", "powershell"), "'a\u2019\u2019; calc'");
  assert.equal(shell.quoteArg("C:\\a&calc", "cmd"), '"C:\\a&calc"');
  assert.equal(shell.quoteArg("D:\\", "cmd"), '"D:\\\\"', "la barra final no debe comerse la comilla");
  assert.equal(shell.commandLine("C:\\Mis Apps\\ollama.exe", ["serve"], "powershell"), "& 'C:\\Mis Apps\\ollama.exe' serve");
  assert.equal(shell.commandLine("ollama", ["serve"], "powershell"), "ollama serve");
});

test("terminalShell: reconoce la shell de la terminal integrada", () => {
  const before = vscodeMock.env.shell;
  try {
    for (const [value, kind] of [
      ["C:\\Windows\\System32\\cmd.exe", "cmd"], ["C:\\Program Files\\PowerShell\\7\\pwsh.exe", "powershell"],
      ["C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "powershell"], ["C:\\Program Files\\Git\\bin\\bash.exe", "posix"],
      ["/usr/bin/fish", "posix"], ["", POSIX ? "posix" : "powershell"],
    ]) {
      vscodeMock.env.shell = value;
      assert.equal(shell.terminalShell(), kind, value);
    }
  } finally {
    vscodeMock.env.shell = before;
  }
});

test("runSmartorchCli: la carpeta elegida llega tal cual, sin pasar por la shell", { skip: !POSIX }, (t) => {
  const bin = fakeBin(t, "smartorch");
  const cwd = process.cwd();
  const work = tempDir(t);
  process.chdir(work);
  t.after(() => process.chdir(cwd));
  for (const folder of HOSTILE) assert.equal(runtime.runSmartorchCli(["data", folder]).ok, true);
  assert.deepEqual(bin.args(), HOSTILE.flatMap((f) => ["data", f]));
  assert.deepEqual(fs.readdirSync(work), []);
});

test("startSmartOrchServer: serverPath con caracteres de shell va citado", { skip: !POSIX }, async (t) => {
  const dir = path.join(tempDir(t), "$(touch PWNED) x");
  fs.mkdirSync(dir);
  const script = path.join(dir, "run.py");
  fs.writeFileSync(script, "");
  const clock = globalThis.setInterval;
  globalThis.setInterval = () => 0; // el sondeo de arranque no interesa aquí
  t.after(() => { globalThis.setInterval = clock; });
  state.settings = { serverPath: script, apiUrl: "http://127.0.0.1:9/v1", runtime: "native" };
  state.terminals = [];
  await runtime.startSmartOrchServer(undefined, true);
  assert.match(state.terminals[0].cmds[0], /^python3? '/);
  assert.ok(state.terminals[0].cmds[0].endsWith(`'${script}'`));
});

test("startSmartOrchServer: sin autoStart no arranca nada por su cuenta", async () => {
  state.settings = { apiUrl: "http://127.0.0.1:9/v1" };
  state.terminals = [];
  await runtime.startSmartOrchServer();
  assert.deepEqual(state.terminals, []);
});

test("selectRuntime: una URL inválida no cambia nada", async (t) => {
  const home = tempDir(t);
  t.mock.method(os, "homedir", () => home);
  state.settings = { runtime: "native", apiUrl: "http://localhost:8080/v1" };
  state.errorMessages = [];
  for (const bad of ["", "ftp://x", "javascript:alert(1)", undefined]) await runtime.selectRuntime("remote", bad);
  assert.deepEqual(state.settings, { runtime: "native", apiUrl: "http://localhost:8080/v1" });
  assert.equal(state.errorMessages.length, 4);
});

test("selectRuntime: en Continue solo cambia los modelos de SmartOrch, no los de otros proveedores", async (t) => {
  const home = tempDir(t);
  t.mock.method(os, "homedir", () => home);
  const file = path.join(home, ".continue", "config.yaml");
  fs.mkdirSync(path.dirname(file));
  fs.writeFileSync(file, [
    "models:", "  - name: SmartOrch", "    apiBase: http://localhost:8080/v1", "  - name: GPT",
    "    apiBase: https://api.openai.com/v1", "    apiKey: sk-ajena", '  - apiBase: "http://localhost:8080/v1"', "",
  ].join("\n"));
  state.settings = { apiUrl: "http://localhost:8080/v1" };
  await runtime.selectRuntime("remote", "https://ia.example.com/$&/");
  const text = fs.readFileSync(file, "utf8");
  assert.match(text, /apiBase: https:\/\/api\.openai\.com\/v1\n {4}apiKey: sk-ajena/);
  assert.ok(text.includes("    apiBase: https://ia.example.com/$&/v1\n"));
  assert.ok(text.includes('  - apiBase: "https://ia.example.com/$&/v1"'));
  await runtime.selectRuntime("native");
  assert.equal((fs.readFileSync(file, "utf8").match(/localhost:8080\/v1/g) || []).length, 2, "volver a local lo restaura");
});

test("pullModels: solo nombres de modelo llegan a la terminal", { skip: !POSIX }, (t) => {
  fakeBin(t, "ollama");
  state.settings = { runtime: "native", ollamaUrl: "http://localhost:11434" };
  state.terminals = [];
  storage.pullModels("x", ["qwen2.5-coder:7b", "a; rm -rf ~", "$(id)", "-rf", "hf.co/org/modelo:Q4_K_M", "a\nid"]);
  assert.deepEqual(state.terminals[0].cmds, ["ollama pull qwen2.5-coder:7b", "ollama pull hf.co/org/modelo:Q4_K_M"]);
  state.terminals = [];
  storage.pullModels("x", ["; id"]);
  assert.deepEqual(state.terminals, [], "sin modelos válidos no abre terminal");
});

test("downloadFile: exige https, también al redirigir, y corta los bucles", async (t) => {
  const https = require("node:https");
  const { PassThrough } = require("node:stream");
  const dest = path.join(tempDir(t), "archivo");
  let replies;
  t.mock.method(https, "get", (_url, cb) => {
    const [statusCode, headers, body] = replies.length > 1 ? replies.shift() : replies[0];
    const res = Object.assign(new PassThrough(), { statusCode, headers });
    res.end(body);
    setImmediate(() => cb(res));
    return { on() { return this; } };
  });

  replies = [[302, { location: "https://cdn.example.com/x" }], [200, {}, "contenido"]];
  await storage.downloadFile("https://example.com/x", dest);
  assert.equal(fs.readFileSync(dest, "utf8"), "contenido");

  replies = [[302, { location: "http://example.com/x" }]];
  await assert.rejects(storage.downloadFile("https://example.com/x", dest), /https/);
  replies = [[302, { location: "/otra" }]];
  await assert.rejects(storage.downloadFile("https://example.com/x", dest), /redirecciones/);
  replies = [[404, {}]];
  await assert.rejects(storage.downloadFile("https://example.com/x", dest), /404/);
});

test("pickModelsFolder: copiar modelos cita las dos rutas", { skip: !POSIX }, async (t) => {
  const base = tempDir(t);
  const current = path.join(base, "$(touch PWNED)");
  const target = path.join(base, "it's nuevo");
  fs.mkdirSync(current);
  t.mock.method(childProcess, "spawnSync", () => ({ status: 0, stdout: "", stderr: "" }));
  t.mock.method(fs, "statSync", () => ({ size: 1_073_741_824 }));
  fs.writeFileSync(path.join(current, "modelo"), "x");
  state.settings = { ollamaModelsPath: current };
  state.openDialogResult = [makeUri(target)];
  state.infoChoice = "Copiar modelos y usar";
  state.terminals = [];
  assert.equal(await storage.pickModelsFolder(), true);
  state.infoChoice = undefined;
  t.mock.restoreAll();
  const copy = state.terminals[0].cmds[0];
  assert.equal(childProcess.spawnSync("/bin/sh", ["-c", copy], { cwd: base }).status, 0, copy);
  assert.deepEqual(fs.readdirSync(target), ["modelo"]);
  assert.ok(!fs.existsSync(path.join(base, "PWNED")));
});
