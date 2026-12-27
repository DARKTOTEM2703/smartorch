/**
 * Decide qué Ollama usa SmartOrch. La extensión corre en la máquina donde está abierta la
 * carpeta (por SSH, la remota), así que "localhost" siempre es esa máquina, no la de la pantalla.
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";

const DEFAULT_URL = "http://localhost:11434";
const CONF_PATH = path.join(os.homedir(), ".config", "environment.d", "smartorch.conf");

type OllamaSource = "setting" | "env" | "conf" | "default";

const cfg = () => vscode.workspace.getConfiguration("smartorch");

/** URL http(s) sin barra final, o undefined si no es válida. */
export function normalizeUrl(raw: string | undefined): string | undefined {
  const text = (raw ?? "").trim();
  if (!text) return undefined;
  try {
    const url = new URL(/^[a-z]+:\/\//i.test(text) ? text : `http://${text}`);
    if (url.protocol !== "http:" && url.protocol !== "https:") return undefined;
    if (url.username || url.password) return undefined;
    return `${url.protocol}//${url.host}${url.pathname.replace(/\/+$/, "")}`;
  } catch {
    return undefined;
  }
}

export function isLocalUrl(url: string): boolean {
  return ["localhost", "127.0.0.1", "[::1]", "0.0.0.0"].includes(new URL(url).hostname);
}

export function parseConf(text: string): Record<string, string> {
  const vars: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const m = line.match(/^\s*((?:OLLAMA|MODEL)_\w+)\s*=\s*(.*?)\s*$/);
    if (m) vars[m[1]] = m[2].replace(/^(["'])(.*)\1$/, "$2");
  }
  return vars;
}

function readConf(): Record<string, string> {
  try {
    return parseConf(fs.readFileSync(CONF_PATH, "utf8"));
  } catch {
    return {};
  }
}

const savedUrl = () => normalizeUrl(cfg().get<string>("ollamaUrl", ""));

export function ollamaTarget(): { url: string; source: OllamaSource } {
  const saved = savedUrl();
  if (saved) return { url: saved, source: "setting" };
  const env = normalizeUrl(process.env.OLLAMA_URL);
  if (env) return { url: env, source: "env" };
  const conf = normalizeUrl(readConf().OLLAMA_URL);
  if (conf) return { url: conf, source: "conf" };
  return { url: DEFAULT_URL, source: "default" };
}

/**
 * Entorno para el servidor. Las sesiones SSH no cargan environment.d, por eso se pasa aquí;
 * los demás ajustes del archivo solo aplican al Ollama que ese archivo describe.
 */
export function ollamaEnv(): Record<string, string> {
  const { url } = ollamaTarget();
  const conf = readConf();
  const extras = normalizeUrl(conf.OLLAMA_URL) === url ? conf : {};
  const missing = Object.entries(extras).filter(([k]) => process.env[k] === undefined);
  return { ...Object.fromEntries(missing), OLLAMA_URL: url };
}

/** Hay un Ollama de otro equipo configurado y el usuario todavía no ha elegido. */
export function needsOllamaChoice(): boolean {
  const { url, source } = ollamaTarget();
  return source !== "setting" && !isLocalUrl(url);
}

export function machineLabel(): string {
  const remote = vscode.env.remoteName;
  if (!remote) return `${os.hostname()} (este equipo)`;
  return `${os.hostname()} (${remote === "ssh-remote" ? "conectado por SSH" : `remoto: ${remote}`})`;
}

/** Versión de Ollama si responde en esa URL. */
export async function probeOllama(url: string): Promise<string | undefined> {
  try {
    const res = await fetch(`${url}/api/version`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) return undefined;
    const version = ((await res.json()) as { version?: unknown }).version;
    return typeof version === "string" ? version : undefined;
  } catch {
    return undefined;
  }
}

export async function saveOllamaUrl(url: string): Promise<void> {
  await cfg().update("ollamaUrl", url, vscode.ConfigurationTarget.Global);
}

async function askUrl(): Promise<string | undefined> {
  const value = await vscode.window.showInputBox({
    title: "Dirección de Ollama en el otro equipo",
    prompt: `Debe ser accesible desde ${os.hostname()}.`,
    placeHolder: "http://192.168.1.50:11434",
    validateInput: (v) => (normalizeUrl(v) ? undefined : "Escribe una URL http:// o https:// sin usuario ni contraseña"),
  });
  return normalizeUrl(value);
}

/** Muestra las opciones con su estado real. Devuelve la URL elegida o undefined si se cancela. */
export async function pickOllama(): Promise<string | undefined> {
  const known = [savedUrl(), normalizeUrl(process.env.OLLAMA_URL), normalizeUrl(readConf().OLLAMA_URL)].filter(
    (u): u is string => !!u,
  );
  const local = known.find(isLocalUrl) ?? DEFAULT_URL;
  const urls = [...new Set([local, ...known.filter((u) => !isLocalUrl(u))])];
  const versions = await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: "SmartOrch: buscando Ollama…" },
    () => Promise.all(urls.map(probeOllama)),
  );

  const items: (vscode.QuickPickItem & { url?: string; up: boolean })[] = urls.map((url, i) => ({
    label: url === local ? `$(device-desktop) Esta máquina: ${os.hostname()}` : `$(remote) Otro equipo: ${new URL(url).hostname}`,
    description: versions[i] ? `$(check) responde (v${versions[i]})` : "$(warning) no responde",
    detail: url === local ? `${url} — también si usas un túnel SSH hacia este puerto` : url,
    url,
    up: !!versions[i],
  }));
  items.push({ label: "$(add) Escribir otra dirección…", up: false });

  const picked = await vscode.window.showQuickPick(items, {
    title: `¿Qué Ollama uso? SmartOrch está en ${machineLabel()}`,
    placeHolder: "Se guarda para esta máquina. Si el servidor está corriendo, se reinicia.",
    ignoreFocusOut: true,
  });
  if (!picked) return undefined;

  const url = picked.url ?? (await askUrl());
  if (!url) return undefined;
  const up = picked.url ? picked.up : !!(await probeOllama(url));
  if (up || isLocalUrl(url)) return url;

  const go = await vscode.window.showWarningMessage(
    `Ollama no responde en ${url}`,
    {
      modal: true,
      detail: `Probado desde ${os.hostname()}. Revisa que Ollama esté abierto en ese equipo y que acepte conexiones de la red.`,
    },
    "Usar de todos modos",
  );
  return go ? url : undefined;
}
