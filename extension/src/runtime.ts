import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";

import { ollamaEnv } from "./ollama-host";
import { bundledServer, managedPython, updateServer } from "./server-install";
import { commandLine, hasCommand, runSync } from "./shell";

export type RuntimeId = "native" | "wsl" | "docker" | "remote";

export interface RuntimeOption {
  id: RuntimeId;
  label: string;
  description: string;
  available: boolean;
  detail: string;
}

interface ServerLaunch {
  cmd: string;
  args: string[];
  shell: boolean;
  cwd?: string;
}

const SMARTORCH_PORT = 8080;
const LOCAL_API = `http://localhost:${SMARTORCH_PORT}/v1`;

function pythonCmd(): string {
  for (const cmd of ["python3", "python"]) {
    if (runSync(cmd, ["--version"], { timeout: 5000 }).status === 0) return cmd;
  }
  return "python3";
}

let _pythonCmd: string | undefined;
function py(): string {
  if (!_pythonCmd) _pythonCmd = pythonCmd();
  return _pythonCmd;
}

function cfg() {
  return vscode.workspace.getConfiguration("smartorch");
}

function run(cmd: string, args: string[]): string | undefined {
  const r = runSync(cmd, args);
  return r.status === 0 ? `${r.stdout ?? ""}`.trim() : undefined;
}

/** Ejecuta la CLI de SmartOrch (comando `smartorch` o `python -m smartorch.cli`). */
export function runSmartorchCli(args: string[]): {
  ok: boolean;
  output: string;
} {
  const managed = managedPython();
  const hasCli = !managed && hasCommand("smartorch");
  const r = runSync(
    hasCli ? "smartorch" : (managed ?? py()),
    hasCli ? args : ["-m", "smartorch.cli", ...args],
    { timeout: 15 * 60 * 1000, env: { ...process.env, PYTHONIOENCODING: "utf-8" } },
  );
  // eslint-disable-next-line no-control-regex
  const clean = `${r.stdout ?? ""}${r.stderr ?? ""}`.replace(/\x1b\[[0-9;]*m/g, "").trim();
  return { ok: r.status === 0, output: clean || (r.error?.message ?? "") };
}

/** Detiene el servidor que SmartOrch abrio en su terminal integrada. */
export async function stopSmartOrchServer(): Promise<boolean> {
  vscode.window.terminals
    .filter((t) => t.name === "SmartOrch Server")
    .forEach((t) => t.dispose());
  for (let i = 0; i < 10; i++) {
    if (!(await isServerRunning())) return true;
    await new Promise((r) => setTimeout(r, 700));
  }
  return !(await isServerRunning());
}

function fileExists(p: string): boolean {
  try {
    fs.accessSync(p);
    return true;
  } catch {
    return false;
  }
}

/** Pregunta al servidor configurado en smartorch.apiUrl: puede ser otro puerto u otro equipo. */
export async function isServerRunning(): Promise<boolean> {
  const root = cfg()
    .get<string>("apiUrl", `http://localhost:${SMARTORCH_PORT}/v1`)
    .replace(/\/v\d+\/?$/, "")
    .replace(/\/+$/, "");
  try {
    return (
      await fetch(`${root}/health`, { signal: AbortSignal.timeout(2500) })
    ).ok;
  } catch {
    return false;
  }
}

/** Carpeta con run.py + paquete smartorch: workspace o paquete python instalado. */
export function findServerDir(): string | undefined {
  for (const folder of vscode.workspace.workspaceFolders ?? []) {
    for (const rel of ["server", "."]) {
      const dir = path.join(folder.uri.fsPath, rel);
      if (
        fileExists(path.join(dir, "run.py")) &&
        fileExists(path.join(dir, "smartorch"))
      ) {
        return dir;
      }
    }
  }
  const pkg = run(py(), [
    "-c",
    "import smartorch,os;print(os.path.dirname(os.path.dirname(smartorch.__file__)))",
  ]);
  if (pkg && fileExists(path.join(pkg, "run.py"))) return pkg;
  return undefined;
}

function nativeLaunch(): ServerLaunch | undefined {
  const configured = cfg().get<string>("serverPath", "");
  if (configured && fileExists(configured)) {
    return { cmd: py(), args: [configured], shell: false };
  }
  const managed = managedPython();
  if (managed) {
    return { cmd: managed, args: ["-m", "smartorch.cli", "serve", "-y"], shell: false };
  }
  if (hasCommand("smartorch")) {
    // -y: ver nota en la rama "wsl" de abajo — sin esto, la terminal se queda esperando
    // un [S/n] que la extensión nunca puede responder, y el arranque "falla" por timeout.
    return { cmd: "smartorch", args: ["serve", "-y"], shell: true };
  }
  const dir = findServerDir();
  if (dir) {
    return { cmd: py(), args: [path.join(dir, "run.py")], shell: false };
  }
  if (run(py(), ["-c", "import smartorch"]) !== undefined) {
    return {
      cmd: py(),
      args: ["-m", "smartorch.cli", "serve", "-y"],
      shell: false,
    };
  }
  return undefined;
}

/** False si en este equipo no hay ningún servidor que arrancar. */
export function hasNativeServer(): boolean {
  return nativeLaunch() !== undefined;
}

function launchFor(id: RuntimeId): ServerLaunch | undefined {
  if (id === "native") return nativeLaunch();
  if (id === "wsl") {
    return {
      // -y: la extensión ya tiene el consentimiento del usuario (autoStart o un clic explícito);
      // sin esto, "smartorch serve" espera un [S/n] que nunca llega en esta terminal sin supervisar.
      cmd: "wsl",
      args: ["-e", "bash", "-lc", "smartorch serve -y"],
      shell: false,
    };
  }
  if (id === "docker") {
    const dir = findServerDir();
    return dir
      ? {
          cmd: "docker",
          args: ["compose", "up", "-d"],
          shell: false,
          cwd: dir,
        }
      : undefined;
  }
  return undefined;
}

export function currentRuntime(): RuntimeId {
  const v = cfg().get<string>("runtime", "auto");
  return v === "wsl" || v === "docker" || v === "remote" ? v : "native";
}

export function detectRuntimes(): RuntimeOption[] {
  const plat = process.platform;
  const osName =
    plat === "win32" ? "Windows" : plat === "darwin" ? "macOS" : "Linux";

  const pyVer = run("python3", ["--version"]) ?? run("python", ["--version"]);
  const cli = managedPython() ?? run(plat === "win32" ? "where" : "which", ["smartorch"]);
  const options: RuntimeOption[] = [
    {
      id: "native",
      label: `${osName} (nativo)`,
      description: "Corre directo en tu sistema con Python. Lo más simple.",
      available: !!(pyVer || cli),
      detail: cli
        ? "Servidor instalado"
        : pyVer
          ? `${pyVer} — ${bundledServer() ? "el servidor se instala la primera vez que lo inicies" : "falta instalar: pip install -e <carpeta server>"}`
          : "Python no detectado",
    },
  ];

  if (plat === "win32") {
    const distros = run("wsl", ["-l", "-q"]);
    options.push({
      id: "wsl",
      label: "Linux (WSL)",
      description:
        "Corre dentro de WSL. Mejor rendimiento de Python y herramientas Linux.",
      available: !!distros && distros.replace(/\0/g, "").trim().length > 0,
      detail: distros
        ? "WSL detectado. Abre la carpeta con «WSL: Connect to WSL» y SmartOrch instala ahí su servidor"
        : "WSL no detectado (wsl --install)",
    });
  }

  const docker = run("docker", ["compose", "version"]);
  const compose = findServerDir(); // docker-compose.yml no viaja en la extensión
  options.push({
    id: "docker",
    label: "Docker",
    description:
      "Levanta Ollama + SmartOrch con un comando. Sin instalar Python.",
    available: !!docker && !!compose,
    detail: !docker ? "Docker no detectado" : compose ? docker.split("\n")[0] : "Necesita la carpeta server del proyecto SmartOrch",
  });

  options.push({
    id: "remote",
    label: "Servidor remoto",
    description: "Conéctate a un SmartOrch que corre en otra máquina o VPS.",
    available: true,
    detail: "Indica la URL del servidor",
  });

  return options;
}

/**
 * Apunta los modelos de SmartOrch en ~/.continue/config.yaml a otra URL. Solo los que usaban la
 * anterior: los de otros proveedores (api.openai.com/v1…) llevan su propia clave y no se tocan.
 */
function patchContinueApiBase(previous: string, apiUrl: string) {
  const file = path.join(os.homedir(), ".continue", "config.yaml");
  if (!fileExists(file)) return;
  const text = fs.readFileSync(file, "utf8");
  const ours = new Set([previous.replace(/\/+$/, ""), LOCAL_API, LOCAL_API.replace("localhost", "127.0.0.1")]);
  const next = text.replace(
    /^([ \t]*(?:-[ \t]+)?apiBase:[ \t]*)(["']?)([^\s"']+)\2[ \t]*$/gm,
    (line, key: string, quote: string, url: string) =>
      ours.has(url.replace(/\/+$/, "")) ? `${key}${quote}${apiUrl}${quote}` : line,
  );
  if (next !== text) fs.writeFileSync(file, next, "utf8");
}

export async function selectRuntime(id: RuntimeId, remoteUrl?: string) {
  const target = vscode.ConfigurationTarget.Global;
  const previous = cfg().get<string>("apiUrl", LOCAL_API);
  if (id === "remote") {
    const url = (remoteUrl ?? "").trim().replace(/\/+$/, "");
    if (!/^https?:\/\//.test(url)) {
      vscode.window.showErrorMessage(
        "SmartOrch: la URL debe empezar con http:// o https://",
      );
      return;
    }
    const apiUrl = url.endsWith("/v1") ? url : `${url}/v1`;
    await cfg().update("runtime", id, target);
    await cfg().update("apiUrl", apiUrl, target);
    patchContinueApiBase(previous, apiUrl);
    vscode.window.showInformationMessage(
      `SmartOrch: usando servidor remoto ${apiUrl}`,
    );
    return;
  }
  await cfg().update("runtime", id, target);
  await cfg().update("apiUrl", LOCAL_API, target);
  patchContinueApiBase(previous, LOCAL_API);
}

export async function startSmartOrchServer(
  context?: vscode.ExtensionContext,
  force = false,
) {
  if (!force && !cfg().get<boolean>("autoStart", false)) return;
  const runtime = currentRuntime();
  if (runtime === "remote") return;

  if (await isServerRunning()) {
    void vscode.window.setStatusBarMessage(
      "⚡ SmartOrch server ya esta activo",
      3000,
    );
    return;
  }

  if (runtime === "native") await updateServer();
  const launch = launchFor(runtime);
  if (!launch) {
    void vscode.window
      .showWarningMessage(
        "SmartOrch: no se pudo iniciar el servidor. Elige dónde correrlo en la configuración inicial.",
        "Abrir configuración",
      )
      .then((sel) => {
        if (sel === "Abrir configuración") {
          void vscode.commands.executeCommand("smartorch.onboarding");
        }
      });
    return;
  }

  void vscode.window.setStatusBarMessage(
    "⚡ Iniciando SmartOrch server...",
    5000,
  );
  // Terminal integrada: se ven los logs sin salir de VS Code
  const existing = vscode.window.terminals.find(
    (t) => t.name === "SmartOrch Server",
  );
  existing?.dispose();
  const term = vscode.window.createTerminal({
    name: "SmartOrch Server",
    cwd: launch.cwd,
    env: runtime === "native" ? ollamaEnv() : undefined,
    iconPath: new vscode.ThemeIcon("server"),
  });
  term.sendText(commandLine(launch.cmd, launch.args));
  // En arranque automático no robamos foco ni abrimos el panel de terminal;
  // solo lo mostramos cuando el usuario lo pidió explícitamente (force).
  if (force) term.show(true);

  let attempts = 0;
  const check = setInterval(async () => {
    if (await isServerRunning()) {
      clearInterval(check);
      void vscode.window.setStatusBarMessage(
        "⚡ SmartOrch listo en :8080",
        5000,
      );
    } else if (++attempts > 60) {
      clearInterval(check);
      void vscode.window
        .showWarningMessage(
          "SmartOrch: el servidor no respondio a tiempo. Revisa la opción elegida en la configuración inicial.",
          "Abrir configuración",
        )
        .then((sel) => {
          if (sel) void vscode.commands.executeCommand("smartorch.onboarding");
        });
    }
  }, 1000);
}
