/**
 * El servidor viaja dentro de la extensión (server/*.whl) y se instala en su propio entorno de Python,
 * sin tocar el del usuario. La carpeta va fuera de ~/.smartorch, que guarda los datos y se puede mover,
 * y con un nombre corto: en Windows una ruta larga rompe la instalación de algunas dependencias.
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";

import { runLines, runSync } from "./shell";

const MIN_PYTHON = 10; // 3.10, como en pyproject.toml
const WHEEL = /^smartorch-(\d+\.\d+\.\d+)-py3-none-any\.whl$/;

export function serverEnv(): string {
  return path.join(os.homedir(), ".smartorch-server");
}

/** Se escribe al final: sin él, la instalación quedó a medias y no se usa. */
const marker = () => path.join(serverEnv(), "smartorch-version");

const envPython = () =>
  path.join(serverEnv(), ...(process.platform === "win32" ? ["Scripts", "python.exe"] : ["bin", "python"]));

export function bundledServer(dir = path.join(__dirname, "..", "server")): { file: string; version: string } | undefined {
  try {
    const name = fs.readdirSync(dir).find((f) => WHEEL.test(f));
    return name ? { file: path.join(dir, name), version: WHEEL.exec(name)![1] } : undefined;
  } catch {
    return undefined; // extensión compilada sin empaquetar
  }
}

export function installedVersion(): string | undefined {
  try {
    return fs.existsSync(envPython()) ? fs.readFileSync(marker(), "utf8").trim() || undefined : undefined;
  } catch {
    return undefined;
  }
}

/** Python del servidor que instaló la extensión, si está completo. */
export function managedPython(): string | undefined {
  return installedVersion() ? envPython() : undefined;
}

export function isNewer(a: string, b: string): boolean {
  const [x, y] = [a, b].map((v) => v.split(".").map((n) => parseInt(n, 10) || 0));
  const i = x.findIndex((n, k) => n !== (y[k] ?? 0));
  return i >= 0 && x[i] > (y[i] ?? 0);
}

/** Primer Python que sirve. Se pide su ruta real: en Windows, `python` puede ser un .cmd o el lanzador de la tienda. */
export function findPython(): string | undefined {
  const candidates: [string, string[]][] =
    process.platform === "win32"
      ? [["py", ["-3"]], ["python", []], ["python3", []]]
      : ["python3", "python3.13", "python3.12", "python3.11", "python3.10", "python"].map((c) => [c, []]);
  for (const [cmd, args] of candidates) {
    const r = runSync(cmd, [...args, "-c", "import sys;print(sys.version_info[0],sys.version_info[1],sys.executable)"]);
    const found = r.status === 0 ? /^3 (\d+) (.+)$/m.exec(`${r.stdout}`.trim()) : null;
    if (found && Number(found[1]) >= MIN_PYTHON) return found[2].trim();
  }
  return undefined;
}

/** Variables del usuario que desvían pip o Python hacia otra carpeta. */
function cleanEnv(): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...process.env, PIP_USER: "0", PYTHONIOENCODING: "utf-8", PYTHONUNBUFFERED: "1" };
  for (const key of ["PYTHONHOME", "PYTHONPATH", "PIP_TARGET", "PIP_PREFIX"]) delete env[key];
  return env;
}

let _log: vscode.OutputChannel | undefined;
const log = () => (_log ??= vscode.window.createOutputChannel("SmartOrch: instalación"));

/** Lo que el usuario puede hacer según el fallo; el detalle completo queda en el panel de salida. */
export function explainFailure(output: string): string {
  if (/ensurepip is not available|python3[\w.]*-venv/.test(output)) {
    return "A tu Python le falta el módulo venv. En Debian o Ubuntu: sudo apt install python3-venv";
  }
  if (/No space left|ENOSPC|not enough space/i.test(output)) return "No hay espacio en el disco: hacen falta unos 700 MB.";
  if (/Temporary failure in name resolution|getaddrinfo|NewConnectionError|ConnectTimeout|ProxyError|SSLError|Read timed out/i.test(output)) {
    return "No se pudo descargar de pypi.org. Revisa tu conexión o el proxy.";
  }
  if (/No matching distribution found|Could not find a version|Failed building wheel|Microsoft Visual C\+\+/i.test(output)) {
    return "Una dependencia no está disponible para tu versión de Python o tu procesador. Prueba con Python 3.12 de 64 bits.";
  }
  return "La instalación no terminó.";
}

async function noPython(): Promise<false> {
  const linux = process.platform === "linux";
  const pick = await vscode.window.showErrorMessage(
    `SmartOrch necesita Python 3.${MIN_PYTHON} o posterior y no lo encontré.` +
      (linux ? " En Debian o Ubuntu: sudo apt install python3 python3-venv" : " Instálalo, reinicia VS Code y vuelve a intentarlo."),
    ...(linux ? [] : ["Descargar Python"]),
  );
  if (pick) await vscode.env.openExternal(vscode.Uri.parse("https://www.python.org/downloads/"));
  return false;
}

/** La carpeta solo se vacía si es un entorno de Python o si no hay nada que perder. */
function canReplaceEnv(): boolean {
  const dir = serverEnv();
  return !fs.existsSync(dir) || fs.existsSync(path.join(dir, "pyvenv.cfg")) || fs.readdirSync(dir).length === 0;
}

let running: Promise<boolean> | undefined;

/**
 * Instala el servidor incluido. `update` reutiliza el entorno; sin él se crea de nuevo.
 * Una sola a la vez: dos escribirían en la misma carpeta.
 */
export function installServer(update = false): Promise<boolean> {
  return (running ??= install(update).finally(() => (running = undefined)));
}

async function install(update: boolean): Promise<boolean> {
  const server = bundledServer();
  if (!server) {
    void vscode.window.showErrorMessage("SmartOrch: esta copia de la extensión no incluye el servidor.");
    return false;
  }
  const reuse = update && !!managedPython();
  const python = reuse ? envPython() : findPython();
  if (!python) return noPython();
  if (!reuse && !canReplaceEnv()) {
    void vscode.window.showErrorMessage(`SmartOrch: ${serverEnv()} ya existe y tiene otros archivos. Muévela o cámbiale el nombre.`);
    return false;
  }

  return vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: "SmartOrch: instalando el servidor", cancellable: true },
    async (progress, token) => {
      let output = "";
      const step = async (message: string, cmd: string, args: string[]) => {
        if (token.isCancellationRequested) return false;
        progress.report({ message });
        log().appendLine(`> ${message}`);
        const code = await runLines(cmd, args, cleanEnv(), token, (line) => {
          output = `${output}${line}\n`.slice(-20000);
          log().appendLine(line);
          const what = /^\s*(Collecting|Downloading|Installing collected packages)[: ]*([\w.-]*)/.exec(line);
          if (what) progress.report({ message: what[1].startsWith("Inst") ? "Instalando dependencias (lo más lento)…" : `Descargando ${what[2]}…` });
        });
        return code === 0;
      };

      const ok =
        (reuse || (await step("Creando el entorno de Python…", python, ["-m", "venv", "--clear", serverEnv()]))) &&
        (await step("Descargando dependencias…", envPython(), [
          "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--progress-bar", "off", "--prefer-binary", "--upgrade", server.file,
        ])) &&
        (await step("Comprobando…", envPython(), ["-c", "import smartorch.cli, smartorch.serve"]));
      if (ok) {
        fs.writeFileSync(marker(), server.version);
        return true;
      }
      if (token.isCancellationRequested) return false;
      void vscode.window.showErrorMessage(`SmartOrch: ${explainFailure(output)}`, "Ver detalle").then((pick) => {
        if (pick) log().show();
      });
      return false;
    },
  );
}

/** Tras actualizar la extensión, pone al día su servidor. Si no se puede (sin internet), se sigue con el que hay. */
export async function updateServer(): Promise<void> {
  const [current, bundled] = [installedVersion(), bundledServer()?.version];
  if (current && bundled && isNewer(bundled, current)) await installServer(true);
}

/** Primera vez: explica qué se instala y dónde, y pide permiso. */
export async function offerInstall(): Promise<boolean> {
  const pick = await vscode.window.showInformationMessage(
    "SmartOrch necesita instalar su servidor en este equipo",
    {
      modal: true,
      detail:
        `Se crea en ${serverEnv()} con su propio entorno de Python: no cambia el que ya tienes. ` +
        "Descarga sus dependencias de pypi.org y ocupa unos 700 MB. Tarda unos minutos y solo se hace una vez.",
    },
    "Instalar",
    "Otras opciones",
  );
  if (pick === "Otras opciones") await vscode.commands.executeCommand("smartorch.onboarding");
  return pick === "Instalar" && installServer();
}
