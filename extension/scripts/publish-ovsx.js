#!/usr/bin/env node
/**
 * Empaqueta y publica la extensión en Open VSX (el registry que usa Antigravity,
 * Cursor, VSCodium, etc.).
 *
 * Uso:
 *   $env:OVSX_PAT = "tu-token"     # PowerShell
 *   npm run publish:ovsx
 *
 * Opciones:
 *   --no-build   Publica el VSIX ya compilado en dist/ (no recompila)
 *   --verify     Verifica el token y el namespace después de publicar
 *   --help       Muestra esta ayuda
 */
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const https = require("node:https");
const path = require("node:path");

const root = path.join(__dirname, "..");
const pkg = require(path.join(root, "package.json"));
const args = new Set(process.argv.slice(2));

const namespace = pkg.publisher;
const name = pkg.name;
const version = pkg.version;
const vsix = path.join(root, "dist", `smartorch-${version}.vsix`);
const token = (process.env.OVSX_PAT || "").trim();

function usage() {
  console.log(`
Publica SmartOrch ${version} en Open VSX.

  1) Crea el namespace "${namespace}" en https://open-vsx.org/user-settings/namespaces
  2) Genera un token en https://open-vsx.org/user-settings/tokens
  3) Exporta el token y ejecuta:

     PowerShell:  $env:OVSX_PAT = "tu-token"; npm run publish:ovsx
     bash/zsh:    OVSX_PAT=tu-token npm run publish:ovsx

  Opciones:
     --no-build   publica el VSIX ya compilado en dist/
     --verify     verifica token/namespace al terminar
     --help       esta ayuda

  El token no se imprime ni se pasa por línea de comandos (se lee de OVSX_PAT).
`);
}

function quote(arg) {
  return /[\s"]/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg;
}

function run(cmd, cmdArgs) {
  const line = [cmd, ...cmdArgs].map(quote).join(" ");
  const res = spawnSync(line, { cwd: root, stdio: "inherit", shell: true });
  if (res.error) {
    console.error(`\n[ERROR] No se pudo ejecutar: ${line}\n${res.error.message}`);
    process.exit(1);
  }
  if (res.status !== 0) {
    console.error(`\n[ERROR] Falló: ${line}`);
    process.exit(res.status || 1);
  }
}

function ovsxCommand() {
  const local = path.join(
    root, "node_modules", ".bin",
    process.platform === "win32" ? "ovsx.cmd" : "ovsx"
  );
  if (fs.existsSync(local)) return [local];
  return ["npx", "--yes", "ovsx"];
}

function versionExists() {
  return new Promise((resolve) => {
    const url = `https://open-vsx.org/api/${namespace}/${name}/${version}`;
    const req = https.get(url, { timeout: 10000 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("timeout", () => { req.destroy(); resolve(false); });
    req.on("error", () => resolve(false));
  });
}

(async () => {
  if (args.has("--help") || args.has("-h")) {
    usage();
    return;
  }

  if (!token) {
    console.error(
      "\n[ERROR] Falta OVSX_PAT.\n" +
      '  PowerShell:  $env:OVSX_PAT = "tu-token"\n' +
      "  Genera el token en https://open-vsx.org/user-settings/tokens\n" +
      "  (usa --help para más detalle)"
    );
    process.exit(1);
  }

  if (!args.has("--no-build")) {
    console.log(`\n[1/2] Empaquetando SmartOrch ${version} en dist/...`);
    run("npm", ["run", "package"]);
  } else {
    console.log("\n[1/2] Omitiendo build (--no-build).");
  }

  if (!fs.existsSync(vsix)) {
    console.error(`\n[ERROR] No existe ${vsix}. Ejecuta sin --no-build para generarlo.`);
    process.exit(1);
  }

  if (await versionExists()) {
    console.error(
      `\n[ERROR] ${namespace}.${name} ${version} ya existe en Open VSX.\n` +
      "        Sube \"version\" en extension/package.json y vuelve a publicar."
    );
    process.exit(1);
  }

  console.log(`\n[2/2] Publicando ${path.basename(vsix)} (namespace: ${namespace})...`);
  run(...ovsxCommand(), "publish", vsix);

  if (args.has("--verify")) {
    console.log("\nVerificando token y namespace...");
    run(...ovsxCommand(), "verify-pat", namespace);
  }

  console.log(`\nOK: https://open-vsx.org/extension/${namespace}/${name}`);
})();
