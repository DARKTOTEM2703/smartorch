/**
 * Único lugar donde se arman comandos. Una ruta es texto, nunca código: una carpeta llamada
 * `$(comando)` no debe ejecutar nada, ni en un proceso ni en la terminal integrada.
 */
import * as child_process from "child_process";
import * as vscode from "vscode";

export type ShellKind = "posix" | "powershell" | "cmd";

const SAFE = /^[\w+=:./-]+$/;

/** Shell de la terminal integrada. */
export function terminalShell(): ShellKind {
  const name = (vscode.env.shell ?? "").split(/[\\/]/).pop()!.toLowerCase();
  if (name.startsWith("cmd")) return "cmd";
  if (name.startsWith("pwsh") || name.startsWith("powershell")) return "powershell";
  if (name) return "posix"; // bash, zsh, fish… también Git Bash en Windows
  return process.platform === "win32" ? "powershell" : "posix";
}

export function quoteArg(arg: string, kind: ShellKind): string {
  if (SAFE.test(arg)) return arg;
  if (kind === "posix") return `'${arg.replace(/'/g, `'\\''`)}'`;
  // PowerShell acepta también las comillas tipográficas como cierre.
  if (kind === "powershell") return `'${arg.replace(/['\u2018\u2019\u201a\u201b]/g, "$&$&")}'`;
  // Una \ final escaparía la comilla de cierre: "D:\" → "D:\\"
  return `"${arg.replace(/"/g, '""').replace(/\\+$/, "$&$&")}"`;
}

/** Línea lista para `terminal.sendText`. */
export function commandLine(cmd: string, args: string[] = [], kind: ShellKind = terminalShell()): string {
  const exe = quoteArg(cmd, kind);
  const call = kind === "powershell" && exe !== cmd ? "& " : ""; // sin &, PowerShell solo imprime el texto
  return [call + exe, ...args.map((a) => quoteArg(a, kind))].join(" ");
}

/** Ejecuta y espera. Solo Windows pasa por la shell (los .cmd de pyenv o scoop la necesitan), con todo citado. */
export function runSync(
  cmd: string,
  args: string[],
  options: { timeout?: number; env?: NodeJS.ProcessEnv } = {},
): child_process.SpawnSyncReturns<string> {
  const shell = process.platform === "win32";
  return child_process.spawnSync(
    shell ? quoteArg(cmd, "cmd") : cmd,
    shell ? args.map((a) => quoteArg(a, "cmd")) : args,
    { timeout: 8000, ...options, encoding: "utf8", shell },
  );
}

export function hasCommand(cmd: string): boolean {
  return runSync(process.platform === "win32" ? "where" : "which", [cmd], { timeout: 5000 }).status === 0;
}
