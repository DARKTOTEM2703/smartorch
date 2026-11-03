/**
 * Puente de diagnósticos: escucha los errores/warnings del LSP de VS Code (Pylance,
 * tsc, ESLint…) y los empuja al servidor de SmartOrch. Así la herramienta `diagnostics`
 * del agente ve los errores reales del editor, no solo una comprobación de sintaxis.
 */
import * as vscode from "vscode";

import { apiFetch } from "./bridge";

const MAX = 500;

interface Pushed {
  file: string;
  severity: string;
  message: string;
  line: number;
  character: number;
  source: string;
}

function severityName(s: vscode.DiagnosticSeverity): string {
  if (s === vscode.DiagnosticSeverity.Error) return "error";
  if (s === vscode.DiagnosticSeverity.Warning) return "warning";
  if (s === vscode.DiagnosticSeverity.Information) return "info";
  return "hint";
}

function collect(): Pushed[] {
  const out: Pushed[] = [];
  for (const [uri, diags] of vscode.languages.getDiagnostics()) {
    if (uri.scheme !== "file") continue;
    const rel = vscode.workspace.asRelativePath(uri, false).replace(/\\/g, "/");
    for (const d of diags) {
      out.push({
        file: rel,
        severity: severityName(d.severity),
        message: d.message,
        line: d.range.start.line + 1,
        character: d.range.start.character + 1,
        source: d.source ?? "",
      });
      if (out.length >= MAX) return out;
    }
  }
  return out;
}

export function registerDiagnostics(context: vscode.ExtensionContext) {
  let timer: NodeJS.Timeout | undefined;
  let last = "";

  const push = async () => {
    const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
    if (!root) return;
    const payload = JSON.stringify({ workspace: root, diagnostics: collect() });
    if (payload === last) return; // sin cambios: no repetir
    last = payload;
    try {
      await apiFetch("/smartorch/diagnostics", { method: "POST", body: payload });
    } catch {
      last = ""; // servidor caído o reiniciando: se reintenta en el próximo cambio
    }
  };

  const schedule = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => void push(), 1200);
  };

  context.subscriptions.push(
    vscode.languages.onDidChangeDiagnostics(schedule),
    vscode.workspace.onDidChangeWorkspaceFolders(schedule),
    vscode.window.onDidChangeActiveTextEditor(schedule),
    { dispose: () => { if (timer) clearTimeout(timer); } },
  );
  schedule();
}
