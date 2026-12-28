"use strict";
// El servidor viaja dentro de la extensión: instalarlo, reconocerlo y actualizarlo.

const { test, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { state } = require("./helpers/vscode-mock");
const install = require("../out/server-install");
const runtime = require("../out/runtime");
const storage = require("../out/storage");

const POSIX = process.platform !== "win32";
const bundle = path.join(__dirname, "..", "server");
const hadBundle = fs.existsSync(bundle);
const saved = { HOME: process.env.HOME, USERPROFILE: process.env.USERPROFILE, PATH: process.env.PATH };
let home, bin;

/** Un python de mentira: crea el entorno y «descarga» sin red. FAIL_PIP simula un fallo de pip. */
const FAKE_PYTHON = `#!/bin/sh
case "$*" in
  *version_info*) echo "3 12 $0";;
  *"import smartorch.cli"*) exit 0;;
  *"import smartorch"*) exit 1;;
  "--version") echo "Python 3.12.0";;
  "-m venv --clear "*) mkdir -p "$4/bin" && cp "$0" "$4/bin/python" && touch "$4/pyvenv.cfg";;
  "-m pip install "*) echo "PIP_USER=$PIP_USER PYTHONPATH=$PYTHONPATH"; if [ -f "$HOME/FAIL_PIP" ]; then cat "$HOME/FAIL_PIP" >&2; exit 1; fi; echo "Collecting fastapi>=0.111";;
esac
`;

globalThis.setInterval = () => 0; // el sondeo de arranque no interesa aquí

beforeEach(() => {
  home = fs.mkdtempSync(path.join(os.tmpdir(), "so-inst-"));
  bin = path.join(home, "bin");
  fs.mkdirSync(bin);
  fs.writeFileSync(path.join(bin, "python3"), FAKE_PYTHON, { mode: 0o755 });
  Object.assign(process.env, { HOME: home, USERPROFILE: home });
  Object.assign(state, {
    settings: { apiUrl: "http://127.0.0.1:9/v1", ollamaUrl: "http://localhost:11434" }, workspaceRoot: home, terminals: [], infoMessages: [], errorMessages: [],
    progress: [], log: [], infoChoice: undefined,
  });
});

test.afterEach(() => Object.assign(process.env, saved));

/** PATH sin `smartorch`: un equipo donde nunca se instaló. */
function cleanMachine() {
  process.env.PATH = `${bin}:/usr/bin:/bin`;
}
function withBundle(t, version = "9.9.9") {
  const previous = hadBundle ? fs.readdirSync(bundle) : [];
  const parked = fs.mkdtempSync(path.join(os.tmpdir(), "so-parked-"));
  fs.mkdirSync(bundle, { recursive: true });
  previous.forEach((f) => fs.renameSync(path.join(bundle, f), path.join(parked, f)));
  fs.writeFileSync(path.join(bundle, `smartorch-${version}-py3-none-any.whl`), "");
  t.after(() => {
    fs.rmSync(bundle, { recursive: true, force: true });
    if (hadBundle) {
      fs.mkdirSync(bundle);
      previous.forEach((f) => fs.copyFileSync(path.join(parked, f), path.join(bundle, f)));
    }
  });
}

test("isNewer compara versiones por número, no por texto", () => {
  assert.ok(install.isNewer("3.10.0", "3.9.9"));
  assert.ok(!install.isNewer("3.1.0", "3.1.0"));
  assert.ok(!install.isNewer("3.1.0", "3.2.0"));
});

test("explainFailure dice qué hacer", () => {
  assert.match(install.explainFailure("ensurepip is not available"), /python3-venv/);
  assert.match(install.explainFailure("OSError: [Errno 28] No space left on device"), /700 MB/);
  assert.match(install.explainFailure("NewConnectionError: Temporary failure in name resolution"), /pypi\.org/);
  assert.match(install.explainFailure("ERROR: No matching distribution found for chromadb"), /3\.12/);
  assert.equal(install.explainFailure("otra cosa"), "La instalación no terminó.");
});

test("equipo nuevo: pide permiso, instala y arranca con el Python del servidor", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t);
  process.env.PYTHONPATH = "/otro";
  t.after(() => delete process.env.PYTHONPATH);
  state.infoChoice = "Instalar";
  const seen = [];
  assert.equal(await storage.startServerAskingOllama((s) => seen.push(s)), true);
  assert.deepEqual(seen, ["installing", "installed"]);
  assert.match(state.infoMessages[0], /700 MB/);
  assert.ok(state.log.includes("PIP_USER=0 PYTHONPATH="), "la configuración del usuario no desvía la instalación");
  assert.ok(state.progress.includes("Descargando fastapi…"));
  const python = path.join(home, ".smartorch-server", "bin", "python");
  assert.equal(install.managedPython(), python);
  assert.equal(state.terminals[0].cmds[0], `${python} -m smartorch.cli serve -y`);
});

test("sin permiso no instala ni abre nada", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t);
  assert.equal(await storage.startServerAskingOllama(), false);
  assert.ok(!fs.existsSync(path.join(home, ".smartorch-server")));
  assert.deepEqual(state.terminals, []);
});

test("pedirlo dos veces a la vez instala una sola vez", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t);
  assert.deepEqual(await Promise.all([install.installServer(), install.installServer()]), [true, true]);
  assert.equal(state.progress.filter((m) => /Creando el entorno/.test(m)).length, 1);
  assert.equal(await install.installServer(), true); // y después se puede volver a pedir
});

test("si pip falla lo explica y no da el servidor por instalado", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t);
  fs.writeFileSync(path.join(home, "FAIL_PIP"), "No space left on device\n");
  assert.equal(await install.installServer(), false);
  assert.match(state.errorMessages[0], /espacio en el disco/);
  assert.equal(install.managedPython(), undefined);
  fs.rmSync(path.join(home, "FAIL_PIP"));
  assert.equal(await install.installServer(), true, "un intento a medias no impide el siguiente");
});

test("actualiza el servidor al actualizar la extensión, y sin internet sigue con el que hay", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t, "9.9.9");
  await install.installServer();
  const marker = path.join(home, ".smartorch-server", "smartorch-version");
  fs.writeFileSync(marker, "9.9.8");
  fs.writeFileSync(path.join(home, "FAIL_PIP"), "Temporary failure in name resolution\n");
  await runtime.startSmartOrchServer(undefined, true);
  assert.equal(install.installedVersion(), "9.9.8");
  assert.equal(state.terminals.length, 1, "arranca igual");
  fs.rmSync(path.join(home, "FAIL_PIP"));
  await install.updateServer();
  assert.equal(install.installedVersion(), "9.9.9");
  fs.writeFileSync(marker, "10.0.0"); // otro editor con una extensión más nueva
  await install.updateServer();
  assert.equal(install.installedVersion(), "10.0.0");
});

test("no vacía una carpeta que no creó", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t);
  const dir = path.join(home, ".smartorch-server");
  fs.mkdirSync(dir);
  fs.writeFileSync(path.join(dir, "notas.txt"), "mías");
  assert.equal(await install.installServer(), false);
  assert.equal(fs.readFileSync(path.join(dir, "notas.txt"), "utf8"), "mías");
});

test("sin Python lo dice", { skip: !POSIX }, async (t) => {
  withBundle(t);
  fs.rmSync(path.join(bin, "python3"));
  const only = path.join(home, "solo");
  fs.mkdirSync(only);
  process.env.PATH = only;
  assert.equal(await install.installServer(), false);
  assert.match(state.errorMessages[0], /necesita Python 3\.10/);
});

test("quien ya tiene un servidor no ve la instalación", { skip: !POSIX }, async (t) => {
  cleanMachine();
  withBundle(t);
  fs.writeFileSync(path.join(bin, "smartorch"), "#!/bin/sh\n", { mode: 0o755 });
  assert.equal(await storage.startServerAskingOllama(), true);
  assert.deepEqual(state.infoMessages, []);
  assert.equal(state.terminals[0].cmds[0], "smartorch serve -y");
});
