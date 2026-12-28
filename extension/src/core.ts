import * as vscode from "vscode";
import { apiFetch, indexWorkspace, registerBridge, serverRoot } from "./bridge";
import { OnboardingPanel } from "./onboarding";
import { machineLabel, ollamaEnv, ollamaTarget } from "./ollama-host";
import { currentRuntime, isServerRunning, stopSmartOrchServer } from "./runtime";
import { installServer, managedPython } from "./server-install";
import { commandLine } from "./shell";
import { connectOllama, startServerAskingOllama } from "./storage";

async function isAlive(): Promise<boolean> {
  try {
    const r = await fetch(`${serverRoot()}/health`, {
      signal: AbortSignal.timeout(2500),
    });
    return r.ok;
  } catch {
    return false;
  }
}

function openTerminalChat() {
  const existing = vscode.window.terminals.find(
    (t) => t.name === "SmartOrch Chat",
  );
  if (existing) {
    existing.show();
    return;
  }
  const term = vscode.window.createTerminal({
    name: "SmartOrch Chat",
    env: currentRuntime() === "native" ? ollamaEnv() : undefined,
    iconPath: new vscode.ThemeIcon("comment-discussion"),
  });
  const managed = managedPython();
  term.sendText(
    currentRuntime() === "wsl" ? 'wsl -e bash -lc "smartorch"' : managed ? commandLine(managed, ["-m", "smartorch.cli"]) : "smartorch",
  );
  term.show();
}

/** Etiqueta legible del modo configurado en el servidor (Local | Híbrido | Proveedor: X). */
function modeInfo(cfg: any): { short: string; long: string } {
  if (!cfg || typeof cfg !== "object") return { short: "", long: "" };
  const mode: string = cfg.cloud_mode ?? "auto";
  if (mode === "ollama") return { short: "Local", long: "Local — solo Ollama" };
  if (mode === "auto") return { short: "Híbrido", long: "Híbrido — local; cloud solo si la máquina se satura" };
  const label = cfg.providers?.[mode]?.label ?? mode;
  return { short: `☁ ${label}`, long: `Proveedor — siempre ${label}` };
}

async function fetchCloudConfig(): Promise<any | null> {
  try {
    const res = await apiFetch("/smartorch/cloud-config");
    return await res.json();
  } catch {
    return null; // servidor viejo o caído: no rompemos nada, solo no mostramos el modo
  }
}

/** Gestor de servidores MCP: listar, añadir y quitar desde la paleta de comandos. */
async function mcpManager() {
  const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
  if (!root) {
    void vscode.window.showErrorMessage("SmartOrch: abre un proyecto para configurar servidores MCP.");
    return;
  }
  const q = `?workspace=${encodeURIComponent(root)}`;
  const load = async (): Promise<any[]> => {
    const res = await apiFetch(`/smartorch/mcp${q}`);
    const data: any = await res.json();
    return data.servers ?? [];
  };
  let servers: any[];
  try {
    servers = await load();
  } catch {
    void vscode.window.showErrorMessage("SmartOrch: no pude leer los servidores MCP (¿servidor caído o desactualizado?).");
    return;
  }
  const items: vscode.QuickPickItem[] = servers.map((s) => ({
    label: s.name,
    description: `${s.running ? "$(check)" : "$(x)"} ${s.command} ${(s.args ?? []).join(" ")}`,
    detail: s.tools?.length ? `Herramientas: ${s.tools.join(", ")}` : "Sin herramientas detectadas",
  }));
  items.push({ label: "$(add) Añadir servidor MCP", description: "comando y argumentos" });
  if (servers.length) items.push({ label: "$(trash) Quitar servidor MCP", description: "borra uno del proyecto" });

  const picked = await vscode.window.showQuickPick(items, {
    title: "SmartOrch — Servidores MCP",
    placeHolder: "Elige una acción",
  });
  if (!picked) return;

  if (picked.label.startsWith("$(add)")) {
    const name = await vscode.window.showInputBox({ prompt: "Nombre del servidor (sin '__')" });
    if (!name) return;
    const command = await vscode.window.showInputBox({ prompt: "Comando", placeHolder: "npx" });
    if (!command) return;
    const argsRaw = await vscode.window.showInputBox({
      prompt: "Argumentos separados por espacios (opcional)",
      placeHolder: "-y @modelcontextprotocol/server-filesystem .",
    });
    const args = (argsRaw ?? "").split(/\s+/).filter(Boolean);
    try {
      await apiFetch(`/smartorch/mcp/servers${q}`, {
        method: "POST",
        body: JSON.stringify({ name, command, args }),
      });
      void vscode.window.showInformationMessage(`SmartOrch: servidor MCP «${name}» guardado.`);
    } catch (e: any) {
      void vscode.window.showErrorMessage(`SmartOrch: no pude guardar el servidor — ${e?.message ?? e}`);
    }
    return;
  }

  if (picked.label.startsWith("$(trash)")) {
    const target = await vscode.window.showQuickPick(servers.map((s) => ({ label: s.name })), {
      title: "Quitar servidor MCP",
    });
    if (!target) return;
    try {
      await apiFetch(`/smartorch/mcp/servers/${encodeURIComponent(target.label)}${q}`, { method: "DELETE" });
      void vscode.window.showInformationMessage(`SmartOrch: servidor MCP «${target.label}» eliminado.`);
    } catch (e: any) {
      void vscode.window.showErrorMessage(`SmartOrch: no pude eliminarlo — ${e?.message ?? e}`);
    }
  }
}

export function activateSmartOrch(context: vscode.ExtensionContext) {
  const bar = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Right,
    100,
  );
  bar.command = "smartorch.status";
  bar.show();
  context.subscriptions.push(bar);

  let modeShort = "";
  let modeLong = "";

  const refresh = async () => {
    const alive = await isAlive();
    if (alive) {
      const info = modeInfo(await fetchCloudConfig());
      if (info.short) { modeShort = info.short; modeLong = info.long; }
    } else { modeShort = ""; modeLong = ""; }
    bar.text = alive ? `$(server) Orch${modeShort ? " · " + modeShort : ""}` : "$(circle-slash) Orch (offline)";
    bar.tooltip = alive
      ? `SmartOrch activo · Modo: ${modeLong || "—"} · click para estado`
      : "SmartOrch no responde — click para iniciar";
    bar.backgroundColor = alive
      ? undefined
      : new vscode.ThemeColor("statusBarItem.warningBackground");
    return alive;
  };

  const autoIndex = async () => {
    const folder = vscode.workspace.workspaceFolders?.[0];
    if (!folder) return;
    for (let i = 0; i < 6; i++) {
      if (await isAlive()) {
        try {
          await indexWorkspace(folder.uri.fsPath);
        } catch {
          /* silencioso */
        }
        return;
      }
      await new Promise((r) => setTimeout(r, 5000));
    }
  };

  context.subscriptions.push(
    vscode.commands.registerCommand("smartorch.onboarding", () =>
      OnboardingPanel.show(context),
    ),
    vscode.commands.registerCommand(
      "smartorch.startServer",
      () => startServerAskingOllama(),
    ),
    vscode.commands.registerCommand("smartorch.installServer", async () => {
      if ((await isServerRunning()) && !(await stopSmartOrchServer())) {
        void vscode.window.showWarningMessage("SmartOrch: detén el servidor (Ctrl+C en su terminal) antes de reinstalarlo.");
        return;
      }
      if (await installServer()) await startServerAskingOllama();
    }),
    vscode.commands.registerCommand("smartorch.selectOllama", async () => {
      if (await connectOllama()) {
        void vscode.window.showInformationMessage(`SmartOrch: Ollama en ${ollamaTarget().url}`);
      }
    }),
    vscode.commands.registerCommand("smartorch.providerMode", async () => {
      const cfg = await fetchCloudConfig();
      if (!cfg) {
        vscode.window.showErrorMessage(
          "SmartOrch: no pude leer los proveedores (¿servidor caído o desactualizado? Reinícialo desde el chat).",
        );
        return;
      }
      const providers: Record<string, any> = cfg.providers ?? {};
      const activeId: string = cfg.active_provider || Object.keys(providers)[0] || "";
      const active = providers[activeId];
      const items: vscode.QuickPickItem[] = [
        { label: "$(home) Local", description: "Solo Ollama — nada sale de tu máquina" },
        { label: "$(sync) Híbrido", description: "Local; cloud solo si la máquina se satura" },
        {
          label: active ? `$(cloud) Proveedor — ${active.label ?? activeId}` : "$(cloud) Proveedor",
          description: active
            ? "Siempre este proveedor — tu código sale de tu máquina"
            : "No hay proveedor configurado — añádelo desde el chat (⚙ Proveedores de IA)",
        },
      ];
      const picked = await vscode.window.showQuickPick(items, {
        title: "Modo de proveedor SmartOrch",
        placeHolder: "¿Dónde responden las peticiones?",
      });
      if (!picked) return;
      let cloudMode = "auto";
      if (picked.label.startsWith("$(home")) {
        cloudMode = "ollama";
      } else if (picked.label.startsWith("$(cloud")) {
        if (!active) {
          vscode.window.showWarningMessage(
            "SmartOrch: primero añade un proveedor en el chat (⚙ Proveedores de IA) y vuelve a elegir el modo Proveedor.",
          );
          return;
        }
        cloudMode = activeId;
      }
      try {
        await apiFetch("/smartorch/cloud-config", {
          method: "POST",
          body: JSON.stringify({
            cloud_mode: cloudMode,
            ...(cloudMode === activeId ? { active_provider: activeId } : {}),
          }),
        });
        await refresh();
        const now = modeInfo({ ...cfg, cloud_mode: cloudMode });
        vscode.window.showInformationMessage(`SmartOrch: modo guardado → ${now.long}`);
      } catch (e: any) {
        vscode.window.showErrorMessage(`SmartOrch: no se pudo guardar el modo — ${e?.message ?? e}`);
      }
    }),
    vscode.commands.registerCommand("smartorch.terminalChat", openTerminalChat),
    vscode.commands.registerCommand("smartorch.mcp", mcpManager),
    vscode.commands.registerCommand("smartorch.status", async () => {
      if (await refresh()) {
        vscode.window.showInformationMessage(
          `SmartOrch activo en ${machineLabel()} — ${serverRoot()}`,
        );
      } else {
        const a = await vscode.window.showWarningMessage(
          "SmartOrch no responde. ¿Iniciar en terminal?",
          "Iniciar",
        );
        if (a === "Iniciar") await startServerAskingOllama();
      }
    }),
    vscode.commands.registerCommand("smartorch.indexWorkspace", async () => {
      const folder = vscode.workspace.workspaceFolders?.[0];
      if (!folder) {
        vscode.window.showErrorMessage("No hay workspace abierto");
        return;
      }
      await vscode.window.withProgress(
        {
          location: vscode.ProgressLocation.Notification,
          title: "SmartOrch: indexando workspace para RAG...",
        },
        async () => {
          try {
            const n = await indexWorkspace(folder.uri.fsPath);
            vscode.window.showInformationMessage(
              `SmartOrch: ${n} chunks indexados — RAG activo`,
            );
          } catch (e: any) {
            vscode.window.showErrorMessage(`SmartOrch: ${e.message}`);
          }
        },
      );
    }),
  );

  registerBridge(context);

  void refresh();
  const timer = setInterval(refresh, 20000);
  context.subscriptions.push({ dispose: () => clearInterval(timer) });
  void autoIndex();

  if (!context.globalState.get<boolean>("smartorch.onboardingShown")) {
    void context.globalState.update("smartorch.onboardingShown", true);
    void OnboardingPanel.show(context);
  }
}
