/**
 * Chat nativo de SmartOrch en VS Code.
 *
 * La interfaz (la misma que usa la web, una sola fuente) se carga como webview propio:
 * no es un iframe. Todas las peticiones al servidor las hace la extension y el webview
 * solo recibe resultados, asi la API key nunca llega al HTML y los dialogos (renombrar,
 * borrar) usan los de VS Code.
 */
import { randomBytes } from "crypto";
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { currentRuntime, isServerRunning } from "./runtime";
import { serverRoot } from "./bridge";
import { connectOllama, startServerAskingOllama } from "./storage";
import { bridgeScript } from "./bridge-script";

const MAX_TEXT = 200_000;
const ALLOWED_PATHS = [/^\/v1\//, /^\/smartorch\//, /^\/health$/];

class ChatSurface {
  private streams = new Map<number, AbortController>();
  private queue: object[] = [];
  private poll?: NodeJS.Timeout;
  private ready = false;

  constructor(
    private readonly context: vscode.ExtensionContext,
    private readonly webview: vscode.Webview,
  ) {
    webview.options = {
      enableScripts: true,
      localResourceRoots: [vscode.Uri.joinPath(context.extensionUri, "media")],
    };
    webview.onDidReceiveMessage((m) => void this.onMessage(m));
  }

  dispose() {
    this.stopPolling();
    this.streams.forEach((c) => c.abort());
    this.streams.clear();
  }

  /** Carga la interfaz una vez. Si el servidor se apaga o vuelve solo se le avisa: recargarla borraría la conversación. */
  render() {
    this.stopPolling();
    this.ready = false;
    this.webview.html = this.chatHtml();
    this.poll = setInterval(() => void this.reportServer(), 4000);
  }

  private async reportServer(certain = false) {
    const alive = await isServerRunning();
    if (this.ready) {
      void this.webview.postMessage({ type: "server", alive, certain, url: serverRoot(), remote: currentRuntime() === "remote" });
    }
  }

  /** Envia un mensaje a la interfaz; si aun no esta lista lo guarda. */
  post(message: object) {
    if (this.ready) void this.webview.postMessage(message);
    else this.queue.push(message);
  }

  private stopPolling() {
    if (this.poll) clearInterval(this.poll);
    this.poll = undefined;
  }

  private uri(...parts: string[]) {
    return this.webview.asWebviewUri(vscode.Uri.joinPath(this.context.extensionUri, "media", ...parts));
  }

  private chatHtml(): string {
    const file = vscode.Uri.joinPath(this.context.extensionUri, "media", "chat", "index.html").fsPath;
    if (!fs.existsSync(file)) {
      return this.messageHtml("No encuentro la interfaz del chat. Reinstala la extensión.");
    }
    const nonce = randomBytes(16).toString("hex");
    const csp = `default-src 'none'; style-src ${this.webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}'; img-src ${this.webview.cspSource} data:; font-src ${this.webview.cspSource};`;
    const workspace = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? "";
    const bridge = `<script nonce="${nonce}">${bridgeScript(workspace)}</script>`;

    return fs
      .readFileSync(file, "utf8")
      .replace("<head>", `<head>\n<meta http-equiv="Content-Security-Policy" content="${csp}">`)
      .replace(
        '<link rel="stylesheet" href="/static/app.css">',
        `<link rel="stylesheet" href="${this.uri("chat", "app.css")}">\n<link rel="stylesheet" href="${this.uri("vscode-theme.css")}">`,
      )
      .replace(
        '<script src="/static/app.js"></script>',
        // Función y no texto: un "$" en la ruta del proyecto sería un patrón de reemplazo.
        () => `${bridge}\n<script nonce="${nonce}" src="${this.uri("chat", "app.js")}"></script>`,
      );
  }

  private messageHtml(text: string): string {
    return `<!DOCTYPE html><html><body style="font-family:var(--vscode-font-family);color:var(--vscode-foreground);padding:20px">${text}</body></html>`;
  }

  // ── Mensajes del webview ──────────────────────────────────────────────────
  private async onMessage(m: any) {
    if (!m || m.smartorch !== true) return;
    switch (m.type) {
      case "ready":
        this.ready = true;
        this.queue.splice(0).forEach((q) => void this.webview.postMessage(q));
        await this.reportServer(true);
        break;
      case "check":
        await this.reportServer(true);
        break;
      case "http":
        await this.http(m);
        break;
      case "stream":
        await this.stream(m);
        break;
      case "abort":
        this.streams.get(m.id)?.abort();
        break;
      case "dialog":
        await this.dialog(m);
        break;
      case "start":
        if (!(await startServerAskingOllama((type) => this.post({ type })))) this.post({ type: "startCancelled" });
        break;
      case "startOllama":
        if (await connectOllama()) this.post({ type: "ollamaStarting" });
        break;
      case "setup":
        await vscode.commands.executeCommand("smartorch.onboarding");
        break;
      case "getContext":
        this.post({ type: "context", ...editorContext() });
        break;
      case "insert":
        await insertText(String(m.text ?? "").slice(0, MAX_TEXT));
        break;
      case "newFile":
        await newFile(String(m.text ?? "").slice(0, MAX_TEXT), typeof m.language === "string" ? m.language : undefined);
        break;
      case "openFile":
        await openFile(String(m.path ?? ""));
        break;
      case "diff":
        await showDiff(
          String(m.path ?? ""),
          String(m.content ?? "").slice(0, MAX_TEXT),
          typeof m.before === "string" ? m.before.slice(0, MAX_TEXT) : undefined,
        );
        break;
    }
  }

  private headers() {
    const key = vscode.workspace.getConfiguration("smartorch").get<string>("apiKey", "smartorch-local-key");
    return { Authorization: `Bearer ${key}`, "Content-Type": "application/json" };
  }

  private allowedPath(reqPath: unknown): string | undefined {
    if (typeof reqPath !== "string" || !reqPath.startsWith("/")) return undefined;
    try {
      const root = serverRoot().replace(/\/+$/, "");
      const baseUrl = new URL(root);
      const resolved = new URL(`${root}${reqPath}`); // ya resuelto: "/v1/../otra" cuenta como "/otra"
      if (resolved.origin !== baseUrl.origin) return undefined;
      const base = baseUrl.pathname.replace(/\/+$/, "");
      if (!resolved.pathname.startsWith(`${base}/`)) return undefined;
      const rel = resolved.pathname.slice(base.length);
      return ALLOWED_PATHS.some((re) => re.test(rel)) ? rel : undefined;
    } catch {
      return undefined;
    }
  }

  private async http(m: any) {
    const reply = (extra: object) => void this.webview.postMessage({ type: "http-result", id: m.id, ...extra });
    const rel = this.allowedPath(m.path);
    if (!rel) return reply({ ok: false, status: 403, error: "ruta no permitida" });
    try {
      const root = serverRoot().replace(/\/+$/, "");
      const res = await fetch(`${root}${m.path}`, {
        method: m.method || "GET",
        headers: this.headers(),
        body: typeof m.body === "string" ? m.body : undefined,
        signal: AbortSignal.timeout(60_000),
      });
      const isJson = (res.headers.get("content-type") || "").includes("json");
      let data: any = isJson ? await res.json() : await res.text();
      if (rel === "/smartorch/ui-config" && data && typeof data === "object") {
        data = { ...data, api_key: "", auth: false }; // la key nunca llega al webview
      }
      if (!res.ok) {
        const detail = typeof data?.detail === "string" ? data.detail : res.statusText;
        return reply({ ok: false, status: res.status, error: `${res.status} ${detail}` });
      }
      reply({ ok: true, status: res.status, data });
    } catch (e: any) {
      reply({ ok: false, status: 0, error: e?.message ?? String(e) });
    }
  }

  private async stream(m: any) {
    const send = (extra: object) => void this.webview.postMessage({ id: m.id, ...extra });
    const rel = this.allowedPath(m.path);
    if (!rel) return send({ type: "stream-error", message: "ruta no permitida" });
    const controller = new AbortController();
    this.streams.set(m.id, controller);
    try {
      const root = serverRoot().replace(/\/+$/, "");
      const res = await fetch(`${root}${m.path}`, {
        method: "POST",
        headers: this.headers(),
        body: JSON.stringify(m.body ?? {}),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) throw new Error(`${res.status} ${res.statusText}`);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let i: number;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, i).trim();
          buf = buf.slice(i + 2);
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          if (payload === "[DONE]") continue;
          try {
            send({ type: "stream-event", event: JSON.parse(payload) });
          } catch {
            /* evento incompleto */
          }
        }
      }
      send({ type: "stream-end" });
    } catch (e: any) {
      if (controller.signal.aborted) send({ type: "stream-end" });
      else send({ type: "stream-error", message: e?.message ?? String(e) });
    } finally {
      this.streams.delete(m.id);
    }
  }

  private async dialog(m: any) {
    let value: string | boolean | undefined;
    if (m.kind === "prompt") {
      value = await vscode.window.showInputBox({ prompt: String(m.text ?? ""), value: String(m.value ?? "") });
    } else {
      const pick = await vscode.window.showWarningMessage(String(m.text ?? ""), { modal: true }, "Aceptar");
      value = pick === "Aceptar";
    }
    void this.webview.postMessage({ type: "dialogResult", id: m.id, value });
  }
}

// ── Acciones sobre el editor ────────────────────────────────────────────────

function editorContext() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) return { file: "", language: "", selection: "", text: "" };
  const sel = editor.selection;
  return {
    file: vscode.workspace.asRelativePath(editor.document.uri),
    language: editor.document.languageId,
    selection: sel.isEmpty ? "" : editor.document.getText(sel),
    text: sel.isEmpty ? editor.document.getText().slice(0, 12_000) : "",
  };
}

async function insertText(text: string) {
  const editor = vscode.window.activeTextEditor ?? vscode.window.visibleTextEditors[0];
  if (!editor) {
    void vscode.window.showWarningMessage("SmartOrch: abre un archivo para insertar el código.");
    return;
  }
  await editor.edit((b) => {
    for (const sel of editor.selections) {
      if (sel.isEmpty) b.insert(sel.start, text);
      else b.replace(sel, text);
    }
  });
  await vscode.window.showTextDocument(editor.document, editor.viewColumn);
}

async function newFile(text: string, language?: string) {
  const doc = await vscode.workspace.openTextDocument({ content: text, language });
  await vscode.window.showTextDocument(doc, { viewColumn: vscode.ViewColumn.Beside });
}

/** Dentro de la carpeta de verdad: "/proy-otro" empieza igual que "/proy" y no lo está. */
function isInside(root: string, file: string): boolean {
  const rel = path.relative(root, file);
  return !!rel && rel !== ".." && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel);
}

async function openFile(rel: string) {
  const folder = vscode.workspace.workspaceFolders?.[0];
  if (!folder || !rel) return;
  const uri = vscode.Uri.joinPath(folder.uri, rel);
  if (!isInside(folder.uri.fsPath, uri.fsPath)) return;
  try {
    await vscode.window.showTextDocument(uri, { preview: true });
  } catch {
    void vscode.window.showWarningMessage(`SmartOrch: no pude abrir ${rel}`);
  }
}

// ── Diff nativo de los cambios que propone el agente ───────────────────────

const PROPOSED_SCHEME = "smartorch-proposed";
const proposedContent = new Map<string, string>();
const proposedChanged = new vscode.EventEmitter<vscode.Uri>();

export function registerProposedProvider(context: vscode.ExtensionContext) {
  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider(PROPOSED_SCHEME, {
      onDidChange: proposedChanged.event,
      provideTextDocumentContent: (uri) => proposedContent.get(uri.toString()) ?? "",
    }),
  );
}

/**
 * Abre el visor de diferencias de VS Code con la version propuesta a la derecha.
 * A la izquierda va `before` (el archivo antes del cambio) o, si no se conoce, el archivo real.
 */
async function showDiff(rel: string, content: string, before?: string) {
  const folder = vscode.workspace.workspaceFolders?.[0];
  if (!folder || !rel) return;
  const target = vscode.Uri.joinPath(folder.uri, rel);
  if (!isInside(folder.uri.fsPath, target.fsPath)) return;

  const slug = rel.replace(/\\/g, "/");
  const proposed = vscode.Uri.from({ scheme: PROPOSED_SCHEME, path: `/${slug}`, query: String(Date.now()) });
  proposedContent.set(proposed.toString(), content);
  proposedChanged.fire(proposed);

  let original: vscode.Uri = target;
  if (before === undefined) {
    try {
      await vscode.workspace.fs.stat(target);
    } catch {
      before = ""; // archivo nuevo: se compara contra uno vacio
    }
  }
  if (before !== undefined) {
    original = vscode.Uri.from({ scheme: PROPOSED_SCHEME, path: `/${slug}`, query: `antes-${Date.now()}` });
    proposedContent.set(original.toString(), before);
  }
  await vscode.commands.executeCommand("vscode.diff", original, proposed, `SmartOrch: ${slug}`);
}

// ── Vista lateral + pestaña ────────────────────────────────────────────────

export class ChatPanel implements vscode.WebviewViewProvider {
  static readonly viewId = "smartorch.chatView";

  private side?: ChatSurface;
  private sideView?: vscode.WebviewView;
  private tab?: { panel: vscode.WebviewPanel; surface: ChatSurface };

  constructor(private readonly context: vscode.ExtensionContext) {}

  resolveWebviewView(view: vscode.WebviewView) {
    this.sideView = view;
    this.side = new ChatSurface(this.context, view.webview);
    // Solo renderizamos UNA vez. Si se vuelve a llamar render() al mostrar el panel,
    // el webview recarga el HTML y pierde toda la conversación en curso.
    let rendered = false;
    const tryRender = () => {
      if (view.visible && !rendered) {
        rendered = true;
        void this.side?.render();
      }
    };
    view.onDidChangeVisibility(tryRender);
    tryRender();
    view.onDidDispose(() => {
      this.side?.dispose();
      this.side = undefined;
      this.sideView = undefined;
    });
  }

  /** Abre el chat en una pestaña del editor (ancho: muestra el historial al lado). */
  openTab() {
    if (this.tab) {
      this.tab.panel.reveal();
      return;
    }
    const panel = vscode.window.createWebviewPanel("smartorch.chatTab", "SmartOrch", vscode.ViewColumn.Beside, {
      enableScripts: true,
      retainContextWhenHidden: true,
    });
    panel.iconPath = vscode.Uri.joinPath(this.context.extensionUri, "media", "icons", "smartorch-activity.svg");
    const surface = new ChatSurface(this.context, panel.webview);
    this.tab = { panel, surface };
    panel.onDidDispose(() => {
      surface.dispose();
      this.tab = undefined;
    });
    void surface.render();
  }

  /** Superficie activa: la pestaña si existe, si no la barra lateral. */
  private target(): ChatSurface | undefined {
    return this.tab?.surface ?? this.side;
  }

  async sendPrompt(text: string, autoSend = true) {
    if (!this.tab) await vscode.commands.executeCommand("workbench.view.extension.smartorch");
    this.target()?.post({ type: "prompt", text, send: autoSend });
  }

  /** Conversacion nueva (boton + del titulo del panel). */
  async newChat() {
    if (!this.tab) await vscode.commands.executeCommand("workbench.view.extension.smartorch");
    this.target()?.post({ type: "newChat" });
  }

  async openConversation(id: string) {
    if (!this.tab) await vscode.commands.executeCommand("workbench.view.extension.smartorch");
    this.target()?.post({ type: "open", conv: id });
  }

  refresh() {
    void this.side?.render();
    void this.tab?.surface.render();
  }
}
