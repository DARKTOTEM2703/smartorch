// Construye el servidor como wheel y lo deja en extension/server/: viaja dentro del VSIX y la extensión lo
// instala sin necesitar el repositorio. Se construye desde una copia limpia: con build/ de por medio,
// setuptools metería en el paquete módulos que ya se borraron.
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const root = path.join(__dirname, "..");
const src = path.join(root, "..", "server");
const out = path.join(root, "server");
const { version } = require(path.join(root, "package.json"));
const wheel = path.join(out, `smartorch-${version}-py3-none-any.whl`);

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "smartorch-wheel-"));
try {
  for (const name of ["pyproject.toml", "README.md", "smartorch"]) {
    fs.cpSync(path.join(src, name), path.join(tmp, name), {
      recursive: true,
      filter: (p) => !/__pycache__|\.pyc$/.test(p),
    });
  }
  fs.rmSync(out, { recursive: true, force: true });
  fs.mkdirSync(out);
  const python = process.platform === "win32" ? "python" : "python3";
  const built = spawnSync(python, ["-m", "pip", "wheel", "--quiet", "--no-deps", "--wheel-dir", out, tmp], {
    stdio: "inherit",
  });
  if (built.status !== 0 || !fs.existsSync(wheel)) {
    console.error(`No se pudo construir ${path.basename(wheel)} (hace falta Python 3 con pip).`);
    process.exit(1);
  }
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
console.log(`Servidor empaquetado: server/${path.basename(wheel)} (${Math.round(fs.statSync(wheel).size / 1024)} KB)`);
