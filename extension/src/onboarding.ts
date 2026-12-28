/**
 * SmartOrch Onboarding Panel
 * Muestra análisis del PC y permite hacer ollama pull de los modelos recomendados.
 */
import { randomBytes } from "crypto";
import * as vscode from "vscode";
import {
  detect,
  recommendStack,
  SystemInfo,
  ModelStack,
} from "./system-detector";
import {
  DataInfo,
  fetchDataInfo,
  pickDataFolder,
  resetDataFolder,
  freeGb,
  connectOllama,
  installOllamaHere,
  isCustomModelsPath,
  modelsPath,
  ollamaExe,
  pickModelsFolder,
  pickOllamaExecutable,
  pullModels,
  resetStorage,
  startServerAskingOllama,
} from "./storage";
import {
  currentRuntime,
  detectRuntimes,
  RuntimeId,
  RuntimeOption,
  selectRuntime,
} from "./runtime";
import { isLocalUrl, machineLabel, ollamaModel, ollamaTarget } from "./ollama-host";

const RUNTIME_IDS: RuntimeId[] = ["native", "wsl", "docker", "remote"];

export class OnboardingPanel {
  static currentPanel: OnboardingPanel | undefined;
  private readonly _panel: vscode.WebviewPanel;
  private _disposables: vscode.Disposable[] = [];
  private _open = true;
  private _models: string[] = []; // los que se muestran: el webview no puede pedir otros

  static async show(context: vscode.ExtensionContext) {
    if (OnboardingPanel.currentPanel) {
      OnboardingPanel.currentPanel._panel.reveal();
      return;
    }
    const panel = vscode.window.createWebviewPanel(
      "smartorchOnboarding",
      "SmartOrch — Configuración inicial",
      vscode.ViewColumn.One,
      { enableScripts: true, retainContextWhenHidden: true },
    );
    OnboardingPanel.currentPanel = new OnboardingPanel(panel, context);
  }

  private constructor(
    panel: vscode.WebviewPanel,
    context: vscode.ExtensionContext,
  ) {
    this._panel = panel;

    this._panel.webview.html = _loadingHtml();
    this._panel.onDidDispose(() => this.dispose(), null, this._disposables);

    this._panel.webview.onDidReceiveMessage(
      async (msg) => {
        if (msg.command === "pull" && this._models.includes(msg.model)) {
          pullModels("SmartOrch — Ollama Pull", [msg.model]);
        }
        if (msg.command === "pickModels" && (await pickModelsFolder())) {
          await this._loadData(context);
        }
        if (msg.command === "pickOllama" && (await pickOllamaExecutable())) {
          await this._loadData(context);
        }
        if (msg.command === "pickData" && (await pickDataFolder())) {
          await this._loadData(context);
        }
        if (msg.command === "resetData" && (await resetDataFolder())) {
          await this._loadData(context);
        }
        if (msg.command === "resetStorage") {
          await resetStorage();
          await this._loadData(context);
        }
        if (msg.command === "openOllamaDownload") {
          await installOllamaHere();
          await this._loadData(context);
        }
        if (msg.command === "chooseOllama") {
          await connectOllama();
          await this._loadData(context);
        }
        if (msg.command === "serve") {
          await startServerAskingOllama();
        }
        if (msg.command === "setAutoStart") {
          await vscode.workspace
            .getConfiguration("smartorch")
            .update("autoStart", !!msg.value, vscode.ConfigurationTarget.Global);
          await this._loadData(context);
        }
        if (msg.command === "runtime" && RUNTIME_IDS.includes(msg.id)) {
          await selectRuntime(msg.id as RuntimeId, typeof msg.url === "string" ? msg.url : undefined);
          if (msg.id !== "remote") await startServerAskingOllama();
          await this._loadData(context);
        }
        if (msg.command === "pullAll") {
          pullModels("SmartOrch — Pull modelos", this._models);
        }
      },
      null,
      this._disposables,
    );

    this._loadData(context);
  }

  private async _loadData(context: vscode.ExtensionContext) {
    const wsPaths = (vscode.workspace.workspaceFolders ?? []).map(
      (f) => f.uri.fsPath,
    );
    let sys: SystemInfo;
    try {
      sys = await detect(wsPaths);
    } catch (e: any) {
      if (this._open) this._panel.webview.html = _errorHtml(e.message);
      return;
    }
    const stack = recommendStack(sys);
    const dataInfo = await fetchDataInfo();
    if (!this._open) return; // se cerró mientras se analizaba el equipo
    this._models = stack.models.map((m) => m.name);
    const smartorchCfg = vscode.workspace.getConfiguration("smartorch");
    this._panel.webview.html = _buildHtml(
      sys,
      stack,
      detectRuntimes(),
      currentRuntime(),
      smartorchCfg.get<string>("apiUrl", "http://localhost:8080/v1"),
      dataInfo,
      smartorchCfg.get<boolean>("autoStart", false),
    );
  }

  dispose() {
    this._open = false;
    OnboardingPanel.currentPanel = undefined;
    this._panel.dispose();
    for (const d of this._disposables) d.dispose();
    this._disposables = [];
  }
}

// ── HTML builders ─────────────────────────────────────────────────────────────

function _loadingHtml(): string {
  return `<!DOCTYPE html><html><body style="background:#0d1117;color:#e6edf3;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
    <div style="text-align:center">
      <div style="font-size:2rem;margin-bottom:1rem">⚡</div>
      <div style="color:#00d4ff;font-size:1.1rem">Analizando tu sistema...</div>
    </div>
  </body></html>`;
}

function _errorHtml(msg: string): string {
  return `<!DOCTYPE html><html><body style="background:#0d1117;color:#e6edf3;font-family:sans-serif;padding:2rem">
    <h2 style="color:#ff6b6b">Error al detectar sistema</h2>
    <pre style="background:#161b22;padding:1rem;border-radius:6px;color:#f85149">${_esc(msg)}</pre>
  </body></html>`;
}

function _runtimeCards(
  runtimes: RuntimeOption[],
  selected: RuntimeId,
  apiUrl: string,
): string {
  return runtimes
    .map((r) => {
      const isSel = r.id === selected;
      const badge = r.available
        ? `<span style="color:#3fb950">● disponible</span>`
        : `<span style="color:#f0883e">● no detectado</span>`;
      const remoteInput =
        r.id === "remote"
          ? `<input id="remoteUrl" value="${_esc(apiUrl.startsWith("http://localhost") ? "" : apiUrl)}" placeholder="https://mi-servidor:8080" style="width:100%;margin-top:.5rem;padding:.4rem;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:6px">`
          : "";
      return `
      <div class="rt ${isSel ? "rt-sel" : ""}">
        <div style="display:flex;justify-content:space-between;align-items:center">
          <strong>${_esc(r.label)}</strong><span style="font-size:.75rem">${badge}</span>
        </div>
        <p style="color:#8b949e;font-size:.8rem;margin:.35rem 0">${_esc(r.description)}</p>
        <p style="color:#6e7681;font-size:.75rem">${_esc(r.detail)}</p>
        ${remoteInput}
        <button data-cmd="runtime" data-id="${r.id}" style="${BTN_STYLE}background:${isSel ? "#238636" : "#1f6feb"};margin-top:.6rem">${isSel ? "✔ En uso — reiniciar" : "Usar esta opción"}</button>
      </div>`;
    })
    .join("");
}

function _buildHtml(
  sys: SystemInfo,
  stack: ModelStack,
  runtimes: RuntimeOption[],
  selectedRuntime: RuntimeId,
  apiUrl: string,
  dataInfo: DataInfo | undefined,
  autoStart: boolean,
): string {
  const ollama = sys.ollama;
  const gpu = sys.gpu;
  const storageFree = freeGb(modelsPath());
  const pulled = new Set(ollama?.pulledModels ?? []);
  const nonce = randomBytes(16).toString("hex");

  const modelRows = stack.models
    .map((m) => {
      const isPulled = pulled.has(m.name); // con etiqueta: tener el 7b no es tener el 1.5b
      const badge = isPulled
        ? `<span style="color:#3fb950;font-size:.75rem">✔ instalado</span>`
        : `<button data-cmd="pull" data-model="${_esc(m.name)}" style="${BTN_STYLE}background:#1f6feb">Pull ${_esc(m.name)}</button>`;
      return `
      <tr>
        <td style="padding:.5rem .75rem;color:#e6edf3">${_esc(m.name)}</td>
        <td style="padding:.5rem .75rem;color:#8b949e">${_esc(m.role)}</td>
        <td style="padding:.5rem .75rem;color:#8b949e">${m.sizeGb} GB</td>
        <td style="padding:.5rem .75rem">${badge}</td>
      </tr>`;
    })
    .join("");

  const ollamaStatus = ollama?.running
    ? `<span style="color:#3fb950">● corriendo</span> v${_esc(ollama.version)}`
    : ollama
      ? `<span style="color:#f0883e">● instalado pero no corre</span> v${_esc(ollama.version)}`
      : `<span style="color:#f85149">● no encontrado</span>`;

  const gpuStr = gpu
    ? `${gpu.name} · ${(gpu.vramMb / 1024).toFixed(1)} GB VRAM`
    : "No detectada (se usará RAM)";

  const tierColors: Record<string, string> = {
    minimal: "#f0883e",
    standard: "#3fb950",
    pro: "#00d4ff",
  };
  const tierColor = tierColors[stack.tier] ?? "#e6edf3";

  return `<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SmartOrch Setup</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:#0d1117;color:#e6edf3;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;padding:2rem;max-width:860px;margin:0 auto}
  h1{font-size:1.6rem;color:#00d4ff;margin-bottom:.25rem}
  .sub{color:#8b949e;font-size:.9rem;margin-bottom:2rem}
  .card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:1.25rem;margin-bottom:1.25rem}
  .card-title{font-size:.75rem;text-transform:uppercase;letter-spacing:.08em;color:#8b949e;margin-bottom:.75rem}
  .grid2{display:grid;grid-template-columns:1fr 1fr;gap:.5rem}
  .kv{display:flex;flex-direction:column;gap:.15rem}
  .kv label{font-size:.72rem;color:#8b949e;text-transform:uppercase;letter-spacing:.05em}
  .kv span{color:#e6edf3;font-size:.9rem}
  table{width:100%;border-collapse:collapse}
  tr:nth-child(even) td{background:#0d1117}
  .tier-badge{display:inline-block;padding:.2rem .65rem;border-radius:20px;font-size:.8rem;font-weight:600;border:1px solid currentColor}
  .actions{display:flex;gap:.75rem;flex-wrap:wrap;margin-top:1.25rem}
  .rts{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:.75rem}
  .rt{background:#0d1117;border:1px solid #30363d;border-radius:8px;padding:.9rem}
  .rt-sel{border-color:#238636}
</style>
</head>
<body>
<h1>⚡ SmartOrch — Configuración inicial</h1>
<p class="sub">SmartOrch corre en <strong>${_esc(machineLabel())}</strong> · ${_esc(sys.os)}</p>

<div class="card">
  <div class="card-title">¿Dónde quieres correr SmartOrch?</div>
  <div class="rts">${_runtimeCards(runtimes, selectedRuntime, apiUrl)}</div>
  <label style="display:flex;align-items:center;gap:.5rem;margin-top:1rem;font-size:.85rem;color:#c9d1d9;cursor:pointer">
    <input type="checkbox" id="autoStart" ${autoStart ? "checked" : ""}>
    Arrancar SmartOrch automáticamente al abrir VS Code
  </label>
  <p style="color:#6e7681;font-size:.75rem;margin-top:.25rem">Apagado (recomendado): el servidor solo arranca cuando tú lo pides — desde el chat, la barra de estado o este panel.</p>
</div>

<div class="card">
  <div class="card-title">Almacenamiento — dónde viven Ollama y los modelos</div>
  <div class="grid2">
    <div class="kv"><label>Carpeta de modelos ${isCustomModelsPath() ? "(personalizada)" : "(por defecto)"}</label><span style="word-break:break-all">${_esc(modelsPath())}</span></div>
    <div class="kv"><label>Espacio libre en ese disco</label><span style="color:${storageFree !== undefined && storageFree < stack.totalDiskGb ? "#f85149" : "#3fb950"}">${storageFree !== undefined ? storageFree + " GB" : "desconocido"} <span style="color:#8b949e">· el stack necesita ${stack.totalDiskGb} GB</span></span></div>
    <div class="kv"><label>Ejecutable de Ollama</label><span style="word-break:break-all">${ollamaExe() === "ollama" ? "Del PATH del sistema" : _esc(ollamaExe())}</span></div>
    <div class="kv"><label>Ollama en uso</label><span style="word-break:break-all">${_esc([ollamaTarget().url, ollamaModel()].filter(Boolean).join(" · "))}</span></div>
  </div>
  ${storageFree !== undefined && storageFree < stack.totalDiskGb ? `<p style="color:#f0883e;font-size:.8rem;margin-top:.6rem">⚠ Poco espacio para este stack. Elige otro disco con "Cambiar carpeta de modelos".</p>` : ""}
  <div class="actions">
    <button data-cmd="pickModels" style="${BTN_STYLE}background:#1f6feb">📁 Cambiar carpeta de modelos</button>
    <button data-cmd="pickOllama" style="${BTN_STYLE}background:#1f6feb">📂 Elegir ejecutable de Ollama…</button>
    <button data-cmd="chooseOllama" style="${BTN_STYLE}background:#1f6feb">🔌 Elegir equipo con Ollama…</button>
    <button data-cmd="openOllamaDownload" style="${BTN_STYLE}background:#30363d">⬇ Instalar Ollama</button>
    <button data-cmd="resetStorage" style="${BTN_STYLE}background:#30363d">↺ Restablecer</button>
  </div>
</div>

<div class="card">
  <div class="card-title">Datos de SmartOrch — historial, índice y RAG</div>
  ${
    dataInfo
      ? `<div class="grid2">
    <div class="kv"><label>Carpeta ${dataInfo.custom ? "(personalizada)" : "(por defecto)"}</label><span style="word-break:break-all">${_esc(dataInfo.data_dir)}</span></div>
    <div class="kv"><label>Espacio libre en ese disco</label><span>${_esc(dataInfo.free_gb ?? "?")} GB <span style="color:#8b949e">· ocupa ${_esc(dataInfo.total_mb)} MB</span></span></div>
    ${dataInfo.items.map((i) => `<div class="kv"><label>${_esc(i.label)}</label><span style="color:${i.exists ? "#3fb950" : "#8b949e"}">${i.exists ? _esc(i.mb) + " MB" : "aún no existe"}</span></div>`).join("")}
  </div>`
      : `<p style="color:#8b949e;font-size:.85rem">El servidor no responde, así que no puedo leer el estado. Inicia SmartOrch y vuelve a abrir este panel.</p>`
  }
  <div class="actions">
    <button data-cmd="pickData" style="${BTN_STYLE}background:#1f6feb">📁 Cambiar carpeta de datos</button>
    <button data-cmd="resetData" style="${BTN_STYLE}background:#30363d">↺ Volver a la carpeta por defecto</button>
  </div>
  <p style="color:#6e7681;font-size:.75rem;margin-top:.6rem">Al cambiarla, SmartOrch copia lo existente, reinicia el servidor y no borra lo anterior.</p>
</div>

<div class="card">
  <div class="card-title">Hardware</div>
  <div class="grid2">
    <div class="kv"><label>CPU</label><span>${_esc(sys.cpuModel)} · ${sys.cpuCores} núcleos</span></div>
    <div class="kv"><label>RAM</label><span>${sys.ramGb} GB</span></div>
    <div class="kv"><label>GPU</label><span>${_esc(gpuStr)}</span></div>
    <div class="kv"><label>Disco libre</label><span>${sys.diskFreeGb} GB</span></div>
    <div class="kv"><label>Python</label><span>${_esc(sys.python ?? "No encontrado")}</span></div>
    <div class="kv"><label>Ollama</label><span>${ollamaStatus}</span></div>
  </div>
</div>

${
  sys.workspace.fileCount > 0
    ? `
<div class="card">
  <div class="card-title">Workspace detectado</div>
  <div class="grid2">
    <div class="kv"><label>Lenguajes</label><span>${_esc(sys.workspace.languages.join(", ") || "Ninguno")}</span></div>
    <div class="kv"><label>Frameworks</label><span>${_esc(sys.workspace.frameworks.join(", ") || "Ninguno")}</span></div>
    <div class="kv"><label>Archivos</label><span>${sys.workspace.fileCount}</span></div>
  </div>
</div>`
    : ""
}

<div class="card">
  <div class="card-title">
    Stack recomendado &nbsp;
    <span class="tier-badge" style="color:${tierColor};border-color:${tierColor}">${stack.tier.toUpperCase()}</span>
  </div>
  <p style="color:#8b949e;font-size:.85rem;margin-bottom:1rem">${_esc(stack.description)} · Disco total: ${stack.totalDiskGb} GB${isLocalUrl(ollamaTarget().url) ? "" : ". Es lo adecuado para este equipo; tu Ollama está en otro y puede usar un modelo distinto"}</p>
  <table>
    <thead>
      <tr style="border-bottom:1px solid #30363d">
        <th style="padding:.4rem .75rem;text-align:left;color:#8b949e;font-size:.75rem;font-weight:500">Modelo</th>
        <th style="padding:.4rem .75rem;text-align:left;color:#8b949e;font-size:.75rem;font-weight:500">Rol</th>
        <th style="padding:.4rem .75rem;text-align:left;color:#8b949e;font-size:.75rem;font-weight:500">Tamaño</th>
        <th style="padding:.4rem .75rem;text-align:left;color:#8b949e;font-size:.75rem;font-weight:500">Acción</th>
      </tr>
    </thead>
    <tbody>${modelRows}</tbody>
  </table>
  <div class="actions">
    <button data-cmd="pullAll" style="${BTN_STYLE}background:#238636">⬇ Instalar todos los modelos</button>
    ${!ollama?.running ? `<button data-cmd="serve" style="${BTN_STYLE}background:#1f6feb">▶ Iniciar SmartOrch</button>` : ""}
  </div>
</div>

<div style="color:#8b949e;font-size:.8rem;margin-top:1rem">
  Una vez instalados los modelos, inicia el servidor con <code style="background:#161b22;padding:.1rem .3rem;border-radius:3px">smartorch serve</code> en cualquier terminal.
</div>

<script nonce="${nonce}">
  const vscode = acquireVsCodeApi();
  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-cmd]');
    if (!b) return;
    const { cmd, id, model } = b.dataset;
    const url = id === 'remote' ? document.getElementById('remoteUrl').value : undefined;
    vscode.postMessage({ command: cmd, id, model, url });
  });
  document.getElementById('autoStart').addEventListener('change', (e) => {
    vscode.postMessage({ command: 'setAutoStart', value: e.target.checked });
  });
</script>
</body>
</html>`;
}

const BTN_STYLE =
  "color:#e6edf3;border:none;border-radius:6px;padding:.4rem .9rem;cursor:pointer;font-size:.82rem;";

/** Todo dato pasa por aquí, también los números: la versión de Ollama o los tamaños llegan de otro servidor. */
function _esc(s: unknown): string {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
