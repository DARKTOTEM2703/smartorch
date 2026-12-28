#!/usr/bin/env node
/**
 * Publica SmartOrch en el VS Code Marketplace y/o Open VSX con un solo comando.
 *
 * Uso:
 *   npm run publish                 # ambos registros (si hay token)
 *   npm run publish:vsce            # solo VS Code Marketplace
 *   npm run publish:ovsx            # solo Open VSX (VSCodium, Cursor, Windsurf, Antigravity)
 *
 * Opciones:
 *   --target both|vsce|ovsx   registry(s) destino (default: both)
 *   --no-build                usa el VSIX ya compilado en dist/
 *   --dry-run                 muestra lo que haria sin publicar
 *   --verify                  verifica token/namespace al terminar
 *   --allow-missing           no falla si falta un token
 *   --oidc                    Marketplace sin token (Trusted Publishing, solo en GitHub Actions)
 *   --help
 *
 * Tokens (nunca se imprimen):
 *   VSCE_PAT   Personal Access Token de Azure DevOps (Marketplace -> Manage)
 *   OVSX_PAT   token de https://open-vsx.org/user-settings/tokens
 */
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const https = require("node:https");
const path = require("node:path");

const root = path.join(__dirname, "..");
const pkg = require(path.join(root, "package.json"));
const extensionId = `${pkg.publisher}.${pkg.name}`;
const version = pkg.version;
const vsix = path.join(root, "dist", `smartorch-${version}.vsix`);

const opts = { target: "both", build: true, dryRun: false, verify: false, allowMissing: false, oidc: false };

const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  const arg = argv[i];
  if (arg === "--help" || arg === "-h") {
    usage();
    process.exit(0);
  } else if (arg === "--no-build") {
    opts.build = false;
  } else if (arg === "--dry-run") {
    opts.dryRun = true;
  } else if (arg === "--verify") {
    opts.verify = true;
  } else if (arg === "--allow-missing") {
    opts.allowMissing = true;
  } else if (arg === "--oidc") {
    opts.oidc = true;
  } else if (arg === "--target") {
    opts.target = (argv[++i] || "").toLowerCase();
  } else if (arg.startsWith("--target=")) {
    opts.target = arg.slice("--target=".length).toLowerCase();
  } else {
    console.error(`[ERROR] Opcion desconocida: ${arg}\n`);
    usage();
    process.exit(2);
  }
}

if (!["both", "vsce", "ovsx"].includes(opts.target)) {
  console.error(`[ERROR] --target debe ser both, vsce u ovsx (recibi "${opts.target}").`);
  process.exit(2);
}

const targets = opts.target === "both" ? ["vsce", "ovsx"] : [opts.target];
const tokens = {
  vsce: (process.env.VSCE_PAT || "").trim(),
  ovsx: (process.env.OVSX_PAT || "").trim(),
};

function usage() {
  console.log(`
Publica SmartOrch ${version} (${extensionId}) en:
  - VS Code Marketplace (VSCE_PAT)
  - Open VSX (OVSX_PAT)  <- VSCodium, Cursor, Windsurf, Antigravity

Comandos:
  npm run publish                 ambos registros
  npm run publish:vsce            solo Marketplace
  npm run publish:ovsx            solo Open VSX

Opciones:
  --target both|vsce|ovsx
  --no-build        usa dist/smartorch-${version}.vsix
  --dry-run         no publica, solo muestra el plan
  --verify          verifica token/namespace al final
  --allow-missing   no falla si falta un token
  --oidc            Marketplace sin token (Trusted Publishing, solo en GitHub Actions)

Tokens:
  $env:VSCE_PAT = "..."     # Azure DevOps PAT (Marketplace -> Manage)
  $env:OVSX_PAT = "..."     # https://open-vsx.org/user-settings/tokens

El token nunca se imprime. La version ${version} se salta en el registry donde ya exista.
`);
}

function run(cmd, args, extraEnv = {}) {
  const line = [cmd, ...args].join(" ");
  const res = spawnSync(cmd, args, {
    cwd: root,
    stdio: "inherit",
    shell: true,
    env: { ...process.env, ...extraEnv },
  });
  if (res.error) {
    console.error(`\n[ERROR] No se pudo ejecutar: ${line}\n${res.error.message}`);
    return false;
  }
  if (res.status !== 0) {
    console.error(`\n[ERROR] Fallo: ${line}`);
    return false;
  }
  return true;
}

function capture(cmd, args) {
  const res = spawnSync(cmd, args, {
    cwd: root,
    encoding: "utf8",
    shell: true,
    env: process.env,
    timeout: 60000,
  });
  if (res.status !== 0) return "";
  return `${res.stdout || ""}`;
}

function localBin(name) {
  const file = path.join(root, "node_modules", ".bin", process.platform === "win32" ? `${name}.cmd` : name);
  return fs.existsSync(file) ? file : "";
}

function vsce() {
  const local = localBin("vsce");
  return local ? [local] : ["npx", "--yes", "@vscode/vsce"];
}

function ovsx() {
  const local = localBin("ovsx");
  return local ? [local] : ["npx", "--yes", "ovsx"];
}

function exists(url) {
  return new Promise((resolve) => {
    const req = https.get(url, { timeout: 10000 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("timeout", () => { req.destroy(); resolve(false); });
    req.on("error", () => resolve(false));
  });
}

async function alreadyPublished(target) {
  if (target === "ovsx") {
    return exists(`https://open-vsx.org/api/${pkg.publisher}/${pkg.name}/${version}`);
  }
  const [cmd, ...base] = vsce();
  const raw = capture(cmd, [...base, "show", extensionId, "--json"]);
  if (!raw.trim()) return false;
  try {
    const data = JSON.parse(raw);
    const versions = Array.isArray(data.versions) ? data.versions : [];
    return versions.some((v) => (typeof v === "string" ? v : v.version) === version) || data.version === version;
  } catch {
    return false;
  }
}

function publish(target) {
  if (target === "ovsx") {
    const [cmd, ...base] = ovsx();
    return run(cmd, [...base, "publish", vsix], { OVSX_PAT: tokens.ovsx });
  }
  const [cmd, ...base] = vsce();
  return run(cmd, [...base, "publish", "--packagePath", vsix, ...(opts.oidc ? ["--oidc"] : ["-p", tokens.vsce])]);
}

function verify(target) {
  if (target === "ovsx") {
    const [cmd, ...base] = ovsx();
    return run(cmd, [...base, "verify-pat", pkg.publisher], { OVSX_PAT: tokens.ovsx });
  }
  const [cmd, ...base] = vsce();
  return run(cmd, [...base, "verify-pat", pkg.publisher, "-p", tokens.vsce]);
}

const AGREEMENT_HELP = `
[ERROR] Open VSX exige firmar el Eclipse Foundation Open VSX Publisher Agreement.
Es un tramite legal de una sola vez (el token no lo sustituye):

  1) Crea una cuenta en https://accounts.eclipse.org/user/register
     IMPORTANTE: rellena el campo "GitHub Username" con el MISMO usuario de GitHub
     con el que entras a open-vsx.org.
  2) Entra en https://open-vsx.org con GitHub.
  3) Ve a https://open-vsx.org/user-settings/profile y pulsa "Log in with Eclipse";
     autoriza la conexion.
  4) En esa misma pagina pulsa "Show Publisher Agreement", lee y pulsa "Agree".
  5) Vuelve a https://open-vsx.org/user-settings/tokens y genera un token nuevo.
  6) Relanza la publicacion con OVSX_PAT actualizado.

No hace falta firmar el Eclipse Contributor Agreement (ECA); ese es para contribuir
codigo a proyectos de Eclipse, no para publicar extensiones.`;

function ensureNamespace() {
  const [cmd, ...base] = ovsx();
  const res = spawnSync(cmd, [...base, "create-namespace", pkg.publisher], {
    cwd: root,
    env: { ...process.env, OVSX_PAT: tokens.ovsx },
    encoding: "utf8",
    shell: true,
    timeout: 60000,
  });
  const out = `${res.stdout || ""}${res.stderr || ""}`;
  if (res.status === 0) return true;
  if (/already exists|already created|already registered/i.test(out)) return true;
  if (/Publisher Agreement|Eclipse Foundation account/i.test(out)) {
    console.error(AGREEMENT_HELP);
    return false;
  }
  console.error(`\n[ERROR] No se pudo crear/verificar el namespace '${pkg.publisher}':\n${out.trim().slice(0, 600)}`);
  return false;
}

(async () => {
  console.log(`\nSmartOrch ${version} - ${extensionId} - target=${opts.target}`);
  if (opts.dryRun) console.log("[dry-run] no se publicara nada.\n");

  if (opts.build && !opts.dryRun) {
    console.log("[1/3] Empaquetando en dist/...");
    if (!run("npm", ["run", "package"])) process.exit(1);
  } else {
    console.log("[1/3] Build omitido.");
  }

  if (!fs.existsSync(vsix)) {
    console.error(`\n[ERROR] No existe ${vsix}. Ejecuta sin --no-build.`);
    process.exit(1);
  }

  let published = 0;
  let skipped = 0;
  let missing = 0;
  let failed = 0;

  for (const target of targets) {
    const label = target === "vsce" ? "VS Code Marketplace" : "Open VSX";
    const tokenless = target === "vsce" && opts.oidc;
    if (!tokens[target] && !tokenless) {
      console.log(`\n[SKIP] ${label}: falta ${target === "vsce" ? "VSCE_PAT" : "OVSX_PAT"}.`);
      missing++;
      continue;
    }
    if (await alreadyPublished(target)) {
      console.log(`\n[SKIP] ${label}: la version ${version} ya existe.`);
      skipped++;
      continue;
    }
    if (opts.dryRun) {
      console.log(`\n[dry-run] publicaria ${vsix} en ${label}.`);
      continue;
    }
    if (target === "ovsx" && !ensureNamespace()) {
      failed++;
      continue;
    }
    console.log(`\n[2/3] Publicando en ${label}...`);
    if (!publish(target)) {
      failed++;
      continue;
    }
    published++;
    console.log(`[OK] ${label}`);
    if (opts.verify && !tokenless && !verify(target)) {
      console.warn(`[WARN] no se pudo verificar el token de ${label}.`);
    }
  }

  console.log(`\n[3/3] Resultado: ${published} publicado(s), ${skipped} ya existente(s), ${missing} sin token, ${failed} fallido(s).`);
  if (opts.dryRun) return;
  if (failed) process.exit(1);
  if (!published && missing && !opts.allowMissing) {
    console.log("[WARN] no se publico nada: faltan tokens (usa --allow-missing para ignorarlo).");
    process.exit(1);
  }
})();
