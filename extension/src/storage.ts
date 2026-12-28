import * as child_process from "child_process";
import * as fs from "fs";
import type { IncomingMessage } from "http";
import * as https from "https";
import * as os from "os";
import * as path from "path";
import { pipeline } from "stream/promises";
import * as vscode from "vscode";

import { apiFetch } from "./bridge";
import {
  isLocalUrl,
  machineLabel,
  needsOllamaChoice,
  ollamaModel,
  ollamaTarget,
  pickOllama,
  probeOllama,
  saveOllama,
} from "./ollama-host";
import {
  currentRuntime,
  isServerRunning,
  hasNativeServer,
  runSmartorchCli,
  startSmartOrchServer,
  stopSmartOrchServer,
} from "./runtime";
import { bundledServer, offerInstall } from "./server-install";
import { commandLine, hasCommand, quoteArg, terminalShell } from "./shell";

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
      // -x: solo el proceso llamado así. Con -f caería cualquiera que lleve "ollama" en su línea de comando.
      for (const name of ["ollama", "Ollama"]) {
        child_process.spawnSync("pkill", ["-x", name], { stdio: "ignore" });
      }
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

/** Comando para la terminal con el Ollama elegido por el usuario. */
const ollamaCommand = (...args: string[]) => commandLine(ollamaExe(), args);

/** Solo https, también en las redirecciones: lo que se descarga se ejecuta. */
export async function downloadFile(url: string, dest: string, redirects = 5): Promise<void> {
  if (new URL(url).protocol !== "https:") throw new Error("La descarga no usa https");
  const res = await new Promise<IncomingMessage>((resolve, reject) => {
    https.get(url, resolve).on("error", reject);
  });
  const status = res.statusCode ?? 0;
  if (status >= 300 && status < 400 && res.headers.location) {
    res.resume();
    if (!redirects) throw new Error("Demasiadas redirecciones");
    return downloadFile(new URL(res.headers.location, url).href, dest, redirects - 1);
  }
  if (status !== 200) {
    res.resume();
    throw new Error(`HTTP ${status}`);
  }
  await pipeline(res, fs.createWriteStream(dest));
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
        // Carpeta propia: en %TEMP% el instalador podría cargar una DLL que otro programa dejó ahí.
        const dest = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "smartorch-")), "OllamaSetup.exe");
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
  term.sendText(ollamaCommand("serve"));
  term.show(true);
  return true;
}

/** El servidor en marcha ya usa ese Ollama y el modelo elegido. */
async function serverUses(url: string): Promise<boolean> {
  try {
    const now = (await (await apiFetch("/smartorch/ollama")).json()) as { url?: string; model?: string };
    const model = ollamaModel();
    return now.url === url && (!model || now.model === undefined || now.model === model);
  } catch {
    return false;
  }
}

/** El servidor lee OLLAMA_URL solo al arrancar: se reinicia y se comprueba que tomó la nueva. */
async function applyToRunningServer(url: string): Promise<boolean> {
  if (!(await isServerRunning()) || (await serverUses(url))) return true;
  const applied = await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: `SmartOrch: conectando con ${url}…` },
    async () => {
      if (!(await stopSmartOrchServer())) return false;
      await startSmartOrchServer(undefined, true);
      for (let i = 0; i < 60; i++) {
        if (await isServerRunning()) return serverUses(url);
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

  const picked = await pickOllama();
  if (!picked) return false;
  const { url, model } = picked;
  if (isLocalUrl(url) && !(await probeOllama(url)) && !(await startLocalOllama())) return false;
  await saveOllama(url, model);
  return applyToRunningServer(url);
}

/** Arranque pedido por el usuario: si hay otro equipo configurado y aún no eligió, pregunta antes. */
export async function startServerAskingOllama(notify: (state: "installing" | "installed") => void = () => {}): Promise<boolean> {
  const fresh = currentRuntime() === "native" && !(await isServerRunning());
  if (fresh && needsOllamaChoice() && !(await connectOllama())) return false;
  if (fresh && bundledServer() && !hasNativeServer()) {
    notify("installing");
    if (!(await offerInstall())) return false;
    notify("installed");
  }
  await startSmartOrchServer(undefined, true);
  return true;
}

const MODEL_NAME = /^\w[\w.:/-]*$/;

/** Descarga modelos en el Ollama elegido, que puede estar en otro equipo. */
export function pullModels(name: string, models: string[]): void {
  const valid = models.filter((m) => MODEL_NAME.test(m));
  if (!valid.length) return;
  const { url } = ollamaTarget();
  const remote = currentRuntime() === "native" && !isLocalUrl(url);
  if (remote && !isOllamaInstalled()) {
    void vscode.window.showInformationMessage("Descarga los modelos en el equipo que tiene Ollama", {
      modal: true,
      detail: `Ollama está en ${url}. Ejecuta allí:\n\n${valid.map((m) => `ollama pull ${m}`).join("\n")}`,
    });
    return;
  }
  const term = ollamaTerminal(name, remote ? { OLLAMA_HOST: url } : {});
  for (const model of valid) term.sendText(ollamaCommand("pull", model));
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
    const kind = terminalShell();
    term.sendText(
      process.platform === "win32"
        ? `robocopy ${quoteArg(current, kind)} ${quoteArg(target, kind)} /E /NFL /NDL /NJH`
        : `cp -a ${quoteArg(`${current}/.`, kind)} ${quoteArg(`${target}/`, kind)}`,
    );
  }
  term.sendText(ollamaCommand("serve"));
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
