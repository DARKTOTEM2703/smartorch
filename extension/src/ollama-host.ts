/**
 * Decide qué Ollama usa SmartOrch. La extensión corre en la máquina donde está abierta la
 * carpeta (por SSH, la remota), así que "localhost" siempre es esa máquina, no la de la pantalla.
 */
import * as dns from "dns/promises";
import * as fs from "fs";
import * as net from "net";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";

const DEFAULT_URL = "http://localhost:11434";
// Puerto de este equipo por el que el túnel SSH trae el Ollama de la otra PC. Distinto de 11434 por si aquí también hay uno.
const TUNNEL_URL = "http://localhost:11435";
const TUNNEL_LINE = "RemoteForward 11435 localhost:11434";
const MODEL_NAME = /^\w[\w.:/-]*$/;
const MODEL_ROLES = ["CODE", "AGENT", "CHAT", "SECURITY", "COMPRESS", "DRAFT"];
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

const isLoopback = (url: string) => ["localhost", "127.0.0.1", "[::1]", "0.0.0.0"].includes(new URL(url).hostname);
const isTunnel = (url: string) => isLoopback(url) && new URL(url).port === new URL(TUNNEL_URL).port;

/** El Ollama es el de este equipo. El túnel usa localhost, pero lleva a otro. */
export function isLocalUrl(url: string): boolean {
  return isLoopback(url) && !isTunnel(url);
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

/** Modelo elegido para un Ollama de otro equipo ('' = lo decide el servidor). */
export function ollamaModel(): string {
  const model = cfg().get<string>("ollamaModel", "").trim();
  return MODEL_NAME.test(model) ? model : "";
}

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
  const model = ollamaModel();
  const roles = model ? MODEL_ROLES.map((r) => [`MODEL_${r}`, model]) : [];
  return { ...Object.fromEntries(missing), ...Object.fromEntries(roles), OLLAMA_URL: url };
}

/** Puede haber un Ollama en otro equipo (configurado, o la PC del otro lado del SSH) y el usuario aún no ha elegido. */
export function needsOllamaChoice(): boolean {
  const { url, source } = ollamaTarget();
  return source !== "setting" && (!isLocalUrl(url) || sshClient() !== undefined);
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

/** Modelos que sirven para chatear en ese Ollama, o undefined si no responde. */
async function listModels(url: string): Promise<string[] | undefined> {
  try {
    const res = await fetch(`${url}/api/tags`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) return undefined;
    const { models } = (await res.json()) as { models?: { name?: unknown }[] };
    return (models ?? [])
      .map((m) => m.name)
      .filter((n): n is string => typeof n === "string" && MODEL_NAME.test(n) && !/embed/i.test(n));
  } catch {
    return undefined;
  }
}

/** `model` vacío: lo elige el servidor según la RAM de este equipo. */
export async function saveOllama(url: string, model: string): Promise<void> {
  await cfg().update("ollamaModel", model, vscode.ConfigurationTarget.Global);
  await cfg().update("ollamaUrl", url, vscode.ConfigurationTarget.Global);
}

/** IP de la PC desde la que el usuario se conectó por SSH: donde está sentado, y a menudo donde está la GPU. */
export function sshClient(): string | undefined {
  if (vscode.env.remoteName !== "ssh-remote") return undefined;
  const ip = (process.env.SSH_CONNECTION ?? process.env.SSH_CLIENT ?? "").trim().split(/\s+/)[0].replace(/%.*$/, "");
  if (!net.isIP(ip) || ip === "::1" || ip.startsWith("127.")) return undefined;
  return ip;
}

const urlFor = (ip: string) => `http://${net.isIPv6(ip) ? `[${ip}]` : ip}:11434`;

async function pointsTo(url: string, ip: string): Promise<boolean> {
  const host = new URL(url).hostname.replace(/^\[|\]$/g, "");
  if (host === ip) return true;
  try {
    return (await dns.lookup(host, { all: true })).some((a) => a.address === ip);
  } catch {
    return false;
  }
}

interface Machine {
  label: string;
  /** Por orden de preferencia; se usa la primera que responde. */
  urls: string[];
  ssh?: boolean;
}

async function machines(): Promise<Machine[]> {
  const known = [savedUrl(), normalizeUrl(process.env.OLLAMA_URL), normalizeUrl(readConf().OLLAMA_URL)].filter(
    (u): u is string => !!u,
  );
  const list: Machine[] = [
    { label: `$(device-desktop) Este equipo: ${os.hostname()}`, urls: [known.find(isLocalUrl) ?? DEFAULT_URL] },
  ];
  let others = [...new Set(known.filter((u) => !isLocalUrl(u)))];
  const ip = sshClient();
  if (ip) {
    const same = await Promise.all(others.map((u) => pointsTo(u, ip)));
    const direct = others.filter((_, i) => same[i]);
    list.push({
      label: `$(vm-connect) La PC desde la que te conectas: ${direct.length ? new URL(direct[0]).hostname : ip}`,
      urls: [TUNNEL_URL, ...(direct.length ? direct : [urlFor(ip)])],
      ssh: true,
    });
    others = others.filter((u, i) => !same[i] && u !== TUNNEL_URL);
  }
  return [...list, ...others.map((u) => ({ label: `$(remote) Otro equipo: ${new URL(u).host}`, urls: [u] }))];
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

/** Ollama no pide contraseña: el túnel evita abrirlo a toda la red. */
async function explainTunnel(): Promise<void> {
  const copy = "Copiar la línea";
  const choice = await vscode.window.showInformationMessage(
    "SmartOrch no llega al Ollama de tu PC",
    {
      modal: true,
      detail:
        `1. Abre Ollama en tu PC.\n` +
        `2. En tu PC, agrega esta línea a tu configuración SSH (F1 → Remote-SSH: Open SSH Configuration File), dentro del Host con el que te conectas a ${os.hostname()}:\n\n` +
        `    ${TUNNEL_LINE}\n\n` +
        `3. Vuelve a conectarte por SSH y elige otra vez tu PC.\n\n` +
        `Así Ollama viaja por tu conexión SSH y no queda abierto a la red.`,
    },
    copy,
  );
  if (choice === copy) await vscode.env.clipboard.writeText(TUNNEL_LINE);
}

const PREFERRED = ["qwen2.5-coder:14b", "qwen2.5-coder:7b", "qwen2.5-coder:32b", "qwen2.5-coder:1.5b"];

/** En otro equipo, la RAM de este no dice qué modelo cabe: se elige entre los que ya tiene. */
async function pickModel(url: string, models: string[]): Promise<string | undefined> {
  if (!models.length) {
    void vscode.window.showWarningMessage(
      `SmartOrch: ese Ollama no tiene modelos. Ejecuta en ese equipo: ollama pull qwen2.5-coder:7b`,
    );
    return "";
  }
  if (models.length === 1) return models[0];
  const best = PREFERRED.find((m) => models.includes(m)) ?? models[0];
  const picked = await vscode.window.showQuickPick(
    [best, ...models.filter((m) => m !== best)].map((m) => ({ label: m, description: m === best ? "recomendado" : "" })),
    { title: `¿Qué modelo uso en ${new URL(url).host}?`, ignoreFocusOut: true },
  );
  return picked?.label;
}

/** Pregunta en qué equipo corre el modelo. Devuelve lo elegido o undefined si se cancela. */
export async function pickOllama(): Promise<{ url: string; model: string } | undefined> {
  const found = await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: "SmartOrch: buscando Ollama…" },
    async () =>
      Promise.all(
        (await machines()).map(async (m) => {
          const models = await Promise.all(m.urls.map(listModels));
          const i = models.findIndex((x) => x !== undefined);
          return { ...m, url: m.urls[Math.max(i, 0)], models: models[Math.max(i, 0)] };
        }),
      ),
  );

  // Que responda aquí no dice quién más puede entrar: eso depende del firewall de la otra PC.
  const detail = (m: { url: string; ssh?: boolean }) =>
    isTunnel(m.url) ? "Por túnel SSH: privado" : m.ssh ? `${m.url} — directo por tu red` : m.url;
  const items: (vscode.QuickPickItem & { machine?: (typeof found)[number] })[] = found.map((m) => ({
    label: m.label,
    description: m.models ? `$(check) responde (${m.models.length} modelos)` : "$(warning) no responde",
    detail: m.ssh && !m.models ? "Elígela para ver cómo conectarla" : detail(m),
    machine: m,
  }));
  items.push({ label: "$(add) Escribir otra dirección…" });

  const picked = await vscode.window.showQuickPick(items, {
    title: `¿En qué equipo corre el modelo? SmartOrch está en ${machineLabel()}`,
    placeHolder: "Se guarda para esta máquina. Si el servidor está corriendo, se reinicia.",
    ignoreFocusOut: true,
  });
  if (!picked) return undefined;
  if (picked.machine?.ssh && !picked.machine.models) {
    await explainTunnel();
    return undefined;
  }

  const url = picked.machine?.url ?? (await askUrl());
  if (!url) return undefined;
  if (isLocalUrl(url)) return { url, model: "" };
  const models = picked.machine ? picked.machine.models : await listModels(url);
  if (models) {
    const model = await pickModel(url, models);
    return model === undefined ? undefined : { url, model };
  }

  const go = await vscode.window.showWarningMessage(
    `Ollama no responde en ${url}`,
    {
      modal: true,
      detail: `Probado desde ${os.hostname()}. Revisa que Ollama esté abierto en ese equipo y que acepte conexiones de la red.`,
    },
    "Usar de todos modos",
  );
  return go ? { url, model: "" } : undefined;
}
