"use strict";
// vscode de mentira: guarda en `state` lo que la extensión hace para poder comprobarlo.

const Module = require("node:module");
const path = require("node:path");

const state = {
  settings: {},
  workspaceRoot: "/tmp/proy",
  openedDocs: [],
  executedCommands: [],
  infoMessages: [],
  warnMessages: [],
  errorMessages: [],
  terminals: [],
  registered: new Map(),
  panels: [],
  external: [],
  quickPicks: [],
  openDialogResult: undefined,
  infoChoice: undefined,
  warnChoice: undefined,
  quickPick: undefined, // (items) => elegido
  inputs: [],
  uriHandler: undefined,
  progress: [],
  log: [],
};

function makeUri(fsPath) {
  return { scheme: "file", fsPath, path: fsPath, toString: () => `file://${fsPath}` };
}

const disposable = () => ({ dispose() {} });

class Position {
  constructor(line, character) { Object.assign(this, { line, character }); }
}
class Range {
  constructor(a, b, c, d) {
    this.start = a instanceof Position ? a : new Position(a, b);
    this.end = a instanceof Position ? b : new Position(c, d);
  }
}

function makePanel(viewType) {
  const listeners = { message: undefined, dispose: undefined };
  const panel = {
    viewType,
    revealed: 0,
    posted: [],
    reveal() { panel.revealed++; },
    dispose() { panel.disposed = true; },
    onDidDispose: (fn) => { listeners.dispose = fn; return disposable(); },
    webview: {
      options: {},
      cspSource: "vscode-webview://test",
      asWebviewUri: (u) => u.toString(),
      postMessage: async (m) => { panel.posted.push(m); return true; },
      onDidReceiveMessage: (fn) => { listeners.message = fn; return disposable(); },
    },
    send: (m) => listeners.message(m),
    close: () => listeners.dispose(),
  };
  let html = "";
  Object.defineProperty(panel.webview, "html", {
    get: () => html,
    set: (v) => { if (panel.disposed) throw new Error("Webview is disposed"); html = v; },
  });
  return panel;
}

const vscodeMock = {
  env: {
    remoteName: undefined,
    shell: "/bin/bash",
    clipboard: { writeText: async (t) => { state.clipboard = t; } },
    openExternal: async (u) => { state.external.push(u.toString()); return true; },
  },
  ConfigurationTarget: { Global: 1 },
  ProgressLocation: { Notification: 15 },
  ViewColumn: { One: 1, Beside: 2 },
  StatusBarAlignment: { Left: 1, Right: 2 },
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  Position,
  Range,
  ThemeIcon: class ThemeIcon { constructor(id) { this.id = id; } },
  ThemeColor: class ThemeColor { constructor(id) { this.id = id; } },
  TreeItem: class TreeItem { constructor(label, collapsibleState) { Object.assign(this, { label, collapsibleState }); } },
  InlineCompletionItem: class { constructor(insertText, range) { Object.assign(this, { insertText, range }); } },
  InlineCompletionList: class { constructor(items) { this.items = items; } },
  EventEmitter: class EventEmitter {
    constructor() { this.event = disposable; }
    fire() {}
    dispose() {}
  },
  Uri: {
    file: (p) => makeUri(p),
    parse: (text) => ({ toString: () => text }),
    from: ({ scheme, path: p, query }) => ({
      scheme, fsPath: p, path: p, query, toString: () => `${scheme}://${p}${query ? "?" + query : ""}`,
    }),
    joinPath: (base, ...segs) => makeUri(path.resolve(base.fsPath, ...segs)),
  },
  workspace: {
    get workspaceFolders() {
      return state.workspaceRoot ? [{ uri: makeUri(state.workspaceRoot) }] : [];
    },
    getConfiguration: () => ({
      get: (k, def) => (k in state.settings ? state.settings[k] : def),
      update: async (k, v) => {
        if (v === undefined) delete state.settings[k];
        else state.settings[k] = v;
      },
    }),
    fs: { stat: async () => ({ type: 1 }) },
    asRelativePath: (u) => path.relative(state.workspaceRoot, u.fsPath),
    registerTextDocumentContentProvider: disposable,
    openTextDocument: async (opts) => opts,
  },
  commands: {
    registerCommand: (id, fn) => { state.registered.set(id, fn); return disposable(); },
    executeCommand: async (cmd, ...args) => { state.executedCommands.push({ cmd, args }); },
  },
  window: {
    get terminals() { return state.terminals; },
    activeTextEditor: undefined,
    visibleTextEditors: [],
    setStatusBarMessage: () => {},
    createStatusBarItem: () => (state.statusBar = { show() {}, dispose() {} }),
    registerTreeDataProvider: (id, provider) => { state.treeProvider = provider; return disposable(); },
    registerUriHandler: (h) => { state.uriHandler = h; return disposable(); },
    createWebviewPanel: (viewType) => { const p = makePanel(viewType); state.panels.push(p); return p; },
    showTextDocument: async (uri) => { state.openedDocs.push(uri.fsPath ?? uri); },
    showOpenDialog: async () => state.openDialogResult,
    showInformationMessage: async (msg, opts) => { state.infoMessages.push(opts?.detail ? `${msg}\n${opts.detail}` : msg); return state.infoChoice; },
    showWarningMessage: async (msg) => { state.warnMessages.push(msg); return state.warnChoice; },
    showErrorMessage: async (msg) => { state.errorMessages.push(msg); return undefined; },
    showInputBox: async () => state.inputs.shift(),
    showQuickPick: async (items) => { state.quickPicks.push(items); return state.quickPick?.(items); },
    withProgress: async (_opts, fn) =>
      fn({ report: (p) => state.progress.push(p.message) }, { isCancellationRequested: false, onCancellationRequested: disposable }),
    createOutputChannel: () => ({ appendLine: (l) => state.log.push(l), show() {}, dispose() {} }),
    createTerminal: (opts) => {
      const t = { name: opts.name, env: opts.env, cmds: [], show() {}, sendText(c) { t.cmds.push(c); }, dispose() { t.disposed = true; } };
      state.terminals.push(t);
      return t;
    },
  },
};

const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "vscode") return vscodeMock;
  return origLoad.call(this, request, parent, isMain);
};

module.exports = { state, vscodeMock, makeUri, Position, Range };
