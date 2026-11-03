import * as vscode from "vscode";
import { apiFetch, indexWorkspace, registerBridge, serverRoot } from "./bridge";
import { OnboardingPanel } from "./onboarding";
import { currentRuntime, startSmartOrchServer } from "./runtime";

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

const startServerInTerminal = () => startSmartOrchServer(undefined, true);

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
    iconPath: new vscode.ThemeIcon("comment-discussion"),
  });
  term.sendText(
    currentRuntime() === "wsl" ? 'wsl -e bash -lc "smartorch"' : "smartorch",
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
      startServerInTerminal,
    ),
    vscode.commands.registerCommand("smartorch.providerMode", async () => {
      const cfg = await fetchCloudConfig();
      if (!cfg) {
        vscode.window.showErrorMessage(
          "SmartOrch: no pude leer los proveedores (¿servidor caído o desactualizado? Reinícialo con 'smartorch serve').",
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
    vscode.commands.registerCommand("smartorch.status", async () => {
      if (await refresh()) {
        vscode.window.showInformationMessage(
          `SmartOrch activo — ${serverRoot()}`,
        );
      } else {
        const a = await vscode.window.showWarningMessage(
          "SmartOrch no responde. ¿Iniciar en terminal?",
          "Iniciar",
        );
        if (a === "Iniciar") startServerInTerminal();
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
