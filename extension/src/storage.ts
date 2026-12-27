import * as child_process from "child_process";
import * as fs from "fs";
import * as https from "https";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";

import { apiFetch } from "./bridge";
import {
  isLocalUrl,
  machineLabel,
  needsOllamaChoice,
  ollamaTarget,
  pickOllama,
  probeOllama,
  saveOllamaUrl,
} from "./ollama-host";
import {
  currentRuntime,
  isServerRunning,
  runSmartorchCli,
  startSmartOrchServer,
  stopSmartOrchServer,
} from "./runtime";

function cfg() {
  return vscode.workspace.getConfiguration("smartorch");
}

const GLOBAL = vscode.ConfigurationTarget.Global;

export function modelsPath(): string {
  return (
    cfg().get<string>("ollamaModelsPath", "") ||
    process.env.OLLAMA_MODELS ||
    path.join(os.homedir(), ".ollama", "models")
  );
}

export function isCustomModelsPath(): boolean {
  return !!cfg().get<string>("ollamaModelsPath", "");
}

/** Ejecutable de Ollama elegido por el usuario, o "ollama" si usa el del PATH. */
export function ollamaExe(): string {
  const p = cfg().get<string>("ollamaPath", "");
  return p && fs.existsSync(p) ? p : "ollama";
}

/** True si el ejecutable de Ollama existe de verdad (configurado o en el PATH). */
export function isOllamaInstalled(): boolean {
  const exe = ollamaExe();
  return exe !== "ollama" ? fs.existsSync(exe) : hasCommand("ollama");
}

export function freeGb(target: string): number | undefined {
  let dir = target;
  while (dir && !fs.existsSync(dir)) {
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  try {
    const s = (fs as any).statfsSync?.(dir);
    return s ? Math.round((s.bavail * s.bsize) / 1_073_741_824) : undefined;
  } catch {
    return undefined;
  }
}

function folderSizeGb(dir: string): number {
  let total = 0;
  const walk = (d: string) => {
    let entries: fs.Dirent[] = [];
    try {
      entries = fs.readdirSync(d, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      const full = path.join(d, e.name);
      if (e.isDirectory()) walk(full);
      else {
        try {
          total += fs.statSync(full).size;
        } catch {
          /* ignorar */
        }
      }
    }
  };
  walk(dir);
  return Math.round((total / 1_073_741_824) * 10) / 10;
}

function stopOllama() {
  try {
    if (process.platform === "win32") {
      child_process.spawnSync(
        "taskkill",
        ["/F", "/IM", "ollama.exe", "/IM", "ollama app.exe"],
        { stdio: "ignore" },
      );
    } else {
      child_process.spawnSync("pkill", ["-f", "ollama"], { stdio: "ignore" });
    }
  } catch {
    /* no estaba corriendo */
  }
}

/** Terminal integrada con OLLAMA_MODELS ya aplicado, sin sintaxis de shell. */
export function ollamaTerminal(name: string, extraEnv: Record<string, string> = {}): vscode.Terminal {
  const env: Record<string, string> = { ...extraEnv };
  if (isCustomModelsPath()) env.OLLAMA_MODELS = modelsPath();
  return vscode.window.createTerminal({
    name,
    env,
    iconPath: new vscode.ThemeIcon("cloud-download"),
  });
}

/** Sustituye el `ollama` inicial de un comando por el ejecutable elegido. */
export function withOllamaExe(cmd: string): string {
  const exe = ollamaExe();
  if (exe === "ollama") return cmd;
  const prefix = process.platform === "win32" ? `& "${exe}"` : `"${exe}"`;
  return cmd.replace(/^ollama\b/, prefix);
}

function hasCommand(cmd: string): boolean {
  const finder = process.platform === "win32" ? "where" : "which";
  try {
    return (
      child_process.spawnSync(finder, [cmd], { timeout: 5000, shell: true })
        .status === 0
    );
  } catch {
    return false;
  }
}

function downloadFile(url: string, dest: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const file = fs.createWriteStream(dest);
    https
      .get(url, (res) => {
        if (
          res.statusCode &&
          res.statusCode >= 300 &&
          res.statusCode < 400 &&
          res.headers.location
        ) {
          file.close();
          fs.unlink(dest, () => {});
          downloadFile(res.headers.location, dest).then(resolve, reject);
          return;
        }
        if (res.statusCode !== 200) {
          file.close();
          fs.unlink(dest, () => {});
          reject(new Error(`HTTP ${res.statusCode}`));
          return;
        }
        res.pipe(file);
        file.on("finish", () => file.close(() => resolve()));
      })
      .on("error", (err) => {
        fs.unlink(dest, () => {});
        reject(err);
      });
  });
}

/**
 * Instala Ollama con lo más directo que haya disponible: winget → Chocolatey (Windows),
 * Homebrew (macOS), el script oficial (Linux) y, si no hay nada de eso, baja el instalador
 * real de ollama.com y lo abre — el usuario sigue viendo y aceptando el instalador de Ollama,
 * solo se ahorra ir al navegador a buscarlo.
 */
export async function installOllama(): Promise<void> {
  const platform = process.platform;

  if (platform === "win32" && hasCommand("winget")) {
    const term = ollamaTerminal("SmartOrch — Instalando Ollama (winget)");
    term.sendText(
      "winget install --id Ollama.Ollama -e --accept-package-agreements --accept-source-agreements",
    );
    term.show(true);
    void vscode.window.showInformationMessage(
      "Instalando Ollama con winget — sigue el progreso en la terminal.",
    );
    return;
  }
  if (platform === "win32" && hasCommand("choco")) {
    const term = ollamaTerminal("SmartOrch — Instalando Ollama (Chocolatey)");
    term.sendText("choco install ollama -y");
    term.show(true);
    void vscode.window.showInformationMessage(
      "Instalando Ollama con Chocolatey — puede pedir permisos de administrador.",
    );
    return;
  }
  if (platform === "darwin" && hasCommand("brew")) {
    const term = ollamaTerminal("SmartOrch — Instalando Ollama (Homebrew)");
    term.sendText("brew install ollama");
    term.show(true);
    void vscode.window.showInformationMessage(
      "Instalando Ollama con Homebrew — sigue el progreso en la terminal.",
    );
    return;
  }
  if (platform === "linux") {
    const term = ollamaTerminal("SmartOrch — Instalando Ollama");
    term.sendText("curl -fsSL https://ollama.com/install.sh | sh");
    term.show(true);
    void vscode.window.showInformationMessage(
      "Instalando Ollama con el script oficial — sigue el progreso en la terminal.",
    );
    return;
  }
  if (platform !== "win32") {
    // macOS sin Homebrew: el .zip no es un instalador de un clic que valga la pena automatizar aquí.
    void vscode.env.openExternal(
      vscode.Uri.parse("https://ollama.com/download"),
    );
    return;
  }

  try {
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "Descargando el instalador de Ollama…",
        cancellable: false,
      },
      async () => {
        const dest = path.join(os.tmpdir(), "OllamaSetup.exe");
        await downloadFile("https://ollama.com/download/OllamaSetup.exe", dest);
        child_process.spawn(dest, [], { detached: true, stdio: "ignore" }).unref();
      },
    );
  } catch {
    void vscode.window
      .showWarningMessage(
        "No se pudo descargar el instalador de Ollama automáticamente.",
        "Abrir ollama.com/download",
      )
      .then((sel) => {
        if (sel) {
          void vscode.env.openExternal(
            vscode.Uri.parse("https://ollama.com/download"),
          );
        }
      });
  }
}

async function confirmInstallOllama(): Promise<boolean> {
  const ok = await vscode.window.showWarningMessage(
    `¿Instalar Ollama en ${machineLabel()}?`,
    { modal: true, detail: "Los modelos se descargarán y ejecutarán en esa máquina." },
    "Instalar",
  );
  if (!ok) return false;
  await installOllama();
  return true;
}

/** Botón "Instalar Ollama": siempre confirma en qué máquina se va a instalar. */
export async function installOllamaHere(): Promise<void> {
  await confirmInstallOllama();
}

/** Abre Ollama en esta máquina, o lo instala si el usuario acepta. */
async function startLocalOllama(): Promise<boolean> {
  if (!isOllamaInstalled()) return confirmInstallOllama();
  const term = ollamaTerminal("SmartOrch — Ollama");
  term.sendText(withOllamaExe("ollama serve"));
  term.show(true);
  return true;
}

async function serverOllamaUrl(): Promise<string | undefined> {
  try {
    return ((await (await apiFetch("/smartorch/ollama")).json()) as { url?: string }).url;
  } catch {
    return undefined;
  }
}

/** El servidor lee OLLAMA_URL solo al arrancar: se reinicia y se comprueba que tomó la nueva. */
async function applyToRunningServer(url: string): Promise<boolean> {
  if (!(await isServerRunning()) || (await serverOllamaUrl()) === url) return true;
  const applied = await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: `SmartOrch: conectando con ${url}…` },
    async () => {
      if (!(await stopSmartOrchServer())) return false;
      await startSmartOrchServer(undefined, true);
      for (let i = 0; i < 60; i++) {
        if (await isServerRunning()) return (await serverOllamaUrl()) === url;
        await new Promise((r) => setTimeout(r, 1000));
      }
      return false;
    },
  );
  if (!applied) {
    void vscode.window.showWarningMessage(
      `SmartOrch: guardé ${url}, pero el servidor todavía no lo usa. Si lo abriste en otra terminal, deténlo (Ctrl+C) e inícialo desde aquí.`,
    );
  }
  return applied;
}

/** Elegir Ollama, guardarlo para esta máquina y aplicarlo. False si se cancela o no se pudo aplicar. */
export async function connectOllama(): Promise<boolean> {
  const runtime = currentRuntime();
  if (runtime === "remote") {
    void vscode.window.showInformationMessage(
      "SmartOrch corre en otro servidor: Ollama se configura en ese equipo.",
    );
    return false;
  }
  if (runtime !== "native") return startLocalOllama();

  const url = await pickOllama();
  if (!url) return false;
  if (isLocalUrl(url) && !(await probeOllama(url)) && !(await startLocalOllama())) return false;
  await saveOllamaUrl(url);
  return applyToRunningServer(url);
}

/** Arranque pedido por el usuario: si hay otro equipo configurado y aún no eligió, pregunta antes. */
export async function startServerAskingOllama(): Promise<boolean> {
  const ask = currentRuntime() === "native" && needsOllamaChoice() && !(await isServerRunning());
  if (ask && !(await connectOllama())) return false;
  await startSmartOrchServer(undefined, true);
  return true;
}

/** Descarga modelos en el Ollama elegido, que puede estar en otro equipo. */
export function pullModels(name: string, cmds: string[]): void {
  const { url } = ollamaTarget();
  const remote = currentRuntime() === "native" && !isLocalUrl(url);
  if (remote && !isOllamaInstalled()) {
    void vscode.window.showInformationMessage("Descarga los modelos en el equipo que tiene Ollama", {
      modal: true,
      detail: `Ollama está en ${url}. Ejecuta allí:\n\n${cmds.join("\n")}`,
    });
    return;
  }
  const term = ollamaTerminal(name, remote ? { OLLAMA_HOST: url } : {});
  for (const cmd of cmds) term.sendText(withOllamaExe(cmd));
  term.show();
}

export async function pickModelsFolder(): Promise<boolean> {
  const picked = await vscode.window.showOpenDialog({
    canSelectFolders: true,
    canSelectFiles: false,
    canSelectMany: false,
    openLabel: "Guardar los modelos aquí",
    title: "Carpeta donde Ollama guardará los modelos",
  });
  if (!picked?.length) return false;

  const target = picked[0].fsPath;
  const current = modelsPath();
  if (path.resolve(target) === path.resolve(current)) return false;

  const free = freeGb(target);
  const existing = fs.existsSync(current) ? folderSizeGb(current) : 0;
  const canCopy = existing > 0;
  const info =
    `Nueva carpeta: ${target}` +
    (free !== undefined ? `\nEspacio libre: ${free} GB` : "") +
    (canCopy ? `\nModelos actuales: ${existing} GB en ${current}` : "");

  const actions = canCopy
    ? ["Copiar modelos y usar", "Solo usar (descargar de nuevo)"]
    : ["Usar esta carpeta"];
  const choice = await vscode.window.showInformationMessage(
    "SmartOrch reiniciará Ollama para aplicar el cambio.",
    { modal: true, detail: info },
    ...actions,
  );
  if (!choice) return false;

  await cfg().update("ollamaModelsPath", target, GLOBAL);
  fs.mkdirSync(target, { recursive: true });

  if (process.platform === "win32") {
    child_process.spawnSync("setx", ["OLLAMA_MODELS", target], {
      stdio: "ignore",
    });
  }

  stopOllama();
  const term = ollamaTerminal("SmartOrch — Ollama");
  if (choice === "Copiar modelos y usar") {
    term.sendText(
      process.platform === "win32"
        ? `robocopy "${current}" "${target}" /E /NFL /NDL /NJH`
        : `cp -a "${current}/." "${target}/"`,
    );
  }
  term.sendText(withOllamaExe("ollama serve"));
  term.show(true);
  void vscode.window.showInformationMessage(
    `SmartOrch: modelos de Ollama en ${target}`,
  );
  return true;
}

export async function pickOllamaExecutable(): Promise<boolean> {
  const picked = await vscode.window.showOpenDialog({
    canSelectFiles: true,
    canSelectFolders: false,
    canSelectMany: false,
    openLabel: "Usar este Ollama",
    title: "Selecciona el ejecutable de Ollama",
    filters: process.platform === "win32" ? { Ejecutable: ["exe"] } : undefined,
  });
  if (!picked?.length) return false;
  await cfg().update("ollamaPath", picked[0].fsPath, GLOBAL);
  void vscode.window.showInformationMessage(
    `SmartOrch: usando Ollama en ${picked[0].fsPath}`,
  );
  return true;
}

export async function resetStorage() {
  await cfg().update("ollamaModelsPath", undefined, GLOBAL);
  await cfg().update("ollamaPath", undefined, GLOBAL);
  await cfg().update("ollamaUrl", undefined, GLOBAL);
}

// ── Carpeta de datos de SmartOrch (historial, indice, RAG) ───────────────────

export interface DataInfo {
  data_dir: string;
  custom: boolean;
  free_gb: number | null;
  items: { name: string; label: string; exists: boolean; mb: number }[];
  total_mb: number;
}

export async function fetchDataInfo(): Promise<DataInfo | undefined> {
  try {
    return (await (await apiFetch("/smartorch/data-dir")).json()) as DataInfo;
  } catch {
    return undefined;
  }
}

async function applyDataChange(
  args: string[],
  detail: string,
): Promise<boolean> {
  if (currentRuntime() !== "native") {
    void vscode.window.showWarningMessage(
      "Cambiar la carpeta de datos desde aquí solo funciona con la ejecución nativa. En WSL usa `smartorch data <carpeta>` dentro de la distro; en Docker define SMARTORCH_DATA_DIR.",
    );
    return false;
  }
  const choice = await vscode.window.showInformationMessage(
    "SmartOrch detendrá y reiniciará el servidor para mover los datos.",
    { modal: true, detail },
    "Continuar",
  );
  if (choice !== "Continuar") return false;

  return vscode.window.withProgress(
    {
      location: vscode.ProgressLocation.Notification,
      title: "SmartOrch: moviendo datos…",
    },
    async () => {
      if (!(await stopSmartOrchServer())) {
        void vscode.window.showErrorMessage(
          "SmartOrch: no pude detener el servidor. Si lo abriste en tu propia terminal, deténlo (Ctrl+C) y vuelve a intentarlo.",
        );
        return false;
      }
      const result = runSmartorchCli(args);
      await startSmartOrchServer(undefined, true);
      if (!result.ok) {
        void vscode.window.showErrorMessage(
          `SmartOrch: ${result.output || "no se pudo cambiar la carpeta de datos"}`,
        );
        return false;
      }
      void vscode.window.showInformationMessage(
        `SmartOrch: ${result.output.split("\n").filter(Boolean).slice(0, 2).join(" · ")}`,
      );
      return true;
    },
  );
}

export async function pickDataFolder(): Promise<boolean> {
  const picked = await vscode.window.showOpenDialog({
    canSelectFolders: true,
    canSelectFiles: false,
    canSelectMany: false,
    openLabel: "Guardar los datos de SmartOrch aquí",
    title: "Carpeta para el historial, el índice y el RAG de SmartOrch",
  });
  if (!picked?.length) return false;
  const target = picked[0].fsPath;

  const info = await fetchDataInfo();
  const free = freeGb(target);
  const detail =
    `Nueva carpeta: ${target}` +
    (free !== undefined ? `\nEspacio libre: ${free} GB` : "") +
    (info ? `\nSe copiarán ${info.total_mb} MB desde ${info.data_dir}` : "") +
    "\nLo anterior no se borra: puedes eliminarlo cuando confirmes que todo funciona.";
  return applyDataChange(["data", target], detail);
}

export async function resetDataFolder(): Promise<boolean> {
  return applyDataChange(
    ["data", "--reset"],
    "Volverás a la carpeta por defecto (~/.smartorch). Tus datos en la carpeta actual no se borran ni se copian.",
  );
}
