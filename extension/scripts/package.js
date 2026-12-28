// Empaqueta el VSIX en dist/ con el nombre y version del package.json.
// Usa `vsce` si está instalado; si no, cae a `npx --yes @vscode/vsce`.
const { execFileSync, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "..");
const { version } = require(path.join(root, "package.json"));
const outDir = path.join(root, "dist");
const outFile = path.join(outDir, `smartorch-${version}.vsix`);

fs.mkdirSync(outDir, { recursive: true });
require("./bundle-server");

const vsceArgs = ["package", "--no-dependencies", "--out", outFile];
const hasVsce = spawnSync("vsce", ["--version"], {
  cwd: root,
  stdio: "ignore",
  shell: true,
}).status === 0;

const cmd = hasVsce ? "vsce" : "npx";
const args = hasVsce ? vsceArgs : ["--yes", "@vscode/vsce", ...vsceArgs];

execFileSync(cmd, args, {
  cwd: root,
  stdio: "inherit",
  shell: true,
});

console.log(`\nVSIX: ${outFile}`);
