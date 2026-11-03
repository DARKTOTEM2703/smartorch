// Empaqueta el VSIX en dist/ con el nombre y version del package.json.
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "..");
const { version } = require(path.join(root, "package.json"));
const outDir = path.join(root, "dist");
const outFile = path.join(outDir, `smartorch-${version}.vsix`);

fs.mkdirSync(outDir, { recursive: true });

execFileSync("vsce", ["package", "--no-dependencies", "--out", outFile], {
  cwd: root,
  stdio: "inherit",
  shell: true,
});

console.log(`\nVSIX: ${outFile}`);
