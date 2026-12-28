/**
 * SmartOrch System Detector
 * Analiza el PC del usuario y recomienda el stack óptimo de modelos.
 */
import * as os from "os";
import * as fs from "fs";
import * as path from "path";
import { execFileSync, execSync } from "child_process";
import { ollamaTarget, probeOllama } from "./ollama-host";
import { ollamaExe } from "./storage";

export interface SystemInfo {
  os: string; // "Windows 11" | "Ubuntu 22.04" | "macOS 14"
  arch: string; // "x64" | "arm64"
  ramGb: number;
  cpuCores: number;
  cpuModel: string;
  gpu: GpuInfo | null;
  python: string | null; // "3.11.4" | null
  ollama: OllamaInfo | null;
  diskFreeGb: number;
  workspace: WorkspaceInfo;
}

export interface GpuInfo {
  name: string;
  vramMb: number;
  vendor: "nvidia" | "amd" | "intel" | "apple" | "unknown";
}

export interface OllamaInfo {
  version: string;
  running: boolean;
  pulledModels: string[];
}

export interface WorkspaceInfo {
  languages: string[]; // ["python", "typescript", "dart"]
  frameworks: string[]; // ["react", "fastapi", "flutter"]
  fileCount: number;
}

// ── Recomendación de modelos ─────────────────────────────────────────────────

export interface ModelStack {
  tier: "minimal" | "standard" | "pro";
  description: string;
  models: {
    name: string;
    role: string;
    sizeGb: number;
  }[];
  totalDiskGb: number;
}

const AUTOCOMPLETE = { name: "qwen2.5-coder:1.5b", sizeGb: 1.0 };

/**
 * Los modelos que el servidor va a pedir en este equipo: mismos umbrales de RAM que
 * hardware.MODEL_TIERS con 14B como tope (hay un test que los compara).
 * Los embeddings no van aquí: el servidor trae los suyos.
 */
export function recommendStack(sys: Pick<SystemInfo, "ramGb">): ModelStack {
  if (sys.ramGb < 10) {
    return {
      tier: "minimal",
      description: "Un solo modelo ligero para todo",
      models: [{ ...AUTOCOMPLETE, role: "Chat, agente y autocompletado" }],
      totalDiskGb: AUTOCOMPLETE.sizeGb,
    };
  }
  const main =
    sys.ramGb >= 15
      ? { name: "qwen2.5-coder:14b", sizeGb: 9.0 }
      : { name: "qwen2.5-coder:7b", sizeGb: 4.7 };
  return {
    tier: sys.ramGb >= 15 ? "pro" : "standard",
    description: "Un modelo para chat y agente, y otro ligero para autocompletar",
    models: [
      { ...main, role: "Chat y agente" },
      { ...AUTOCOMPLETE, role: "Autocompletado" },
    ],
    totalDiskGb: main.sizeGb + AUTOCOMPLETE.sizeGb,
  };
}

// ── Detección ─────────────────────────────────────────────────────────────────

export async function detect(workspacePaths: string[]): Promise<SystemInfo> {
  const platform = os.platform();

  return {
    os: _detectOs(),
    arch: os.arch(),
    ramGb: Math.floor((os.totalmem() / 1_073_741_824) * 10) / 10, // sin redondear hacia arriba: decide el modelo
    cpuCores: os.cpus().length,
    cpuModel: os.cpus()[0]?.model?.trim() ?? "Desconocido",
    gpu: _detectGpu(platform),
    python: _detectPython(platform),
    ollama: await _detectOllama(),
    diskFreeGb: _detectDiskFree(platform),
    workspace: _detectWorkspace(workspacePaths),
  };
}

function _detectOs(): string {
  const p = os.platform();
  const r = os.release();
  if (p === "win32") {
    const build = parseInt(r.split(".")[2] ?? "0");
    return build >= 22000
      ? `Windows 11 (build ${build})`
      : `Windows 10 (build ${build})`;
  }
  if (p === "darwin") return `macOS ${r}`;
  try {
    const rel = execSync("cat /etc/os-release 2>/dev/null | grep PRETTY_NAME", {
      timeout: 2000,
    })
      .toString()
      .match(/PRETTY_NAME="(.+)"/)?.[1];
    return rel ?? `Linux ${r}`;
  } catch {
    return `Linux ${r}`;
  }
}

function _detectGpu(platform: string): GpuInfo | null {
  // NVIDIA — nvidia-smi
  try {
    const raw = execSync(
      "nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits",
      { timeout: 5000, stdio: ["pipe", "pipe", "ignore"] },
    )
      .toString()
      .trim();
    if (raw) {
      const [name, memStr] = raw.split(",").map((s) => s.trim());
      const vramMb = parseInt(memStr ?? "0");
      if (name && vramMb > 0) {
        return { name, vramMb, vendor: "nvidia" };
      }
    }
  } catch {
    /* no NVIDIA */
  }

  // Windows WMIC fallback
  if (platform === "win32") {
    try {
      const raw = execSync(
        "wmic path win32_VideoController get Name,AdapterRAM /format:csv",
        { timeout: 5000, stdio: ["pipe", "pipe", "ignore"] },
      ).toString();
      const lines = raw
        .split("\n")
        .filter((l) => l.includes(",") && !l.startsWith("Node"));
      for (const line of lines) {
        const parts = line.split(",");
        const name = parts[2]?.trim() ?? "";
        const ramB = parseInt(parts[1]?.trim() ?? "0");
        if (name && ramB > 0) {
          const vramMb = Math.round(ramB / 1_048_576);
          const vendor = name.toLowerCase().includes("nvidia")
            ? "nvidia"
            : name.toLowerCase().includes("amd") ||
                name.toLowerCase().includes("radeon")
              ? "amd"
              : name.toLowerCase().includes("intel")
                ? "intel"
                : "unknown";
          return { name, vramMb, vendor: vendor as any };
        }
      }
    } catch {
      /* ignore */
    }
  }

  // Apple Silicon
  if (platform === "darwin" && os.arch() === "arm64") {
    try {
      const raw = execSync(
        'system_profiler SPDisplaysDataType 2>/dev/null | grep "Total Number of Cores"',
        { timeout: 3000 },
      ).toString();
      const ramGb = Math.round(os.totalmem() / 1_073_741_824);
      return {
        name: "Apple Silicon (shared RAM)",
        vramMb: ramGb * 1024 * 0.7,
        vendor: "apple",
      };
    } catch {
      /* ignore */
    }
  }

  return null;
}

function _detectPython(platform: string): string | null {
  const cmds =
    platform === "win32"
      ? ["python --version", "python3 --version", "py --version"]
      : ["python3 --version", "python --version"];
  for (const cmd of cmds) {
    try {
      const out = execSync(cmd, {
        timeout: 3000,
        stdio: ["pipe", "pipe", "ignore"],
      })
        .toString()
        .trim();
      const ver = out.match(/Python (\d+\.\d+\.\d+)/)?.[1];
      if (ver) return ver;
    } catch {
      /* try next */
    }
  }
  return null;
}

async function _detectOllama(): Promise<OllamaInfo | null> {
  // Verificar si Ollama responde
  const { url } = ollamaTarget();
  const running = await probeOllama(url);
  const isRunning = running !== undefined;

  // Versión
  let version = "unknown";
  try {
    const raw = execFileSync(ollamaExe(), ["--version"], {
      timeout: 3000,
      stdio: ["pipe", "pipe", "ignore"],
    }).toString();
    version = raw.match(/(\d+\.\d+\.\d+)/)?.[1] ?? "unknown";
  } catch {
    // Intentar rutas no estándar
    const candidates = [
      "D:\\Ollama\\ollama.exe",
      "C:\\Ollama\\ollama.exe",
      process.env.LOCALAPPDATA
        ? `${process.env.LOCALAPPDATA}\\Programs\\Ollama\\ollama.exe`
        : "",
    ].filter(Boolean);
    for (const c of candidates) {
      try {
        if (fs.existsSync(c)) {
          const raw = execFileSync(c, ["--version"], {
            timeout: 3000,
          }).toString();
          version = raw.match(/(\d+\.\d+\.\d+)/)?.[1] ?? "found";
          break;
        }
      } catch {
        /* try next */
      }
    }
  }

  if (!isRunning && version === "unknown") return null;

  let pulledModels: string[] = [];
  if (isRunning) {
    try {
      const res = await fetch(`${url}/api/tags`, {
        signal: AbortSignal.timeout(3000),
      });
      const data = (await res.json()) as any;
      pulledModels = (data.models ?? []).map((m: any) => m.name as string);
    } catch {
      /* no models */
    }
  }

  return { version: running ?? version, running: isRunning, pulledModels };
}

function _detectDiskFree(platform: string): number {
  try {
    const s = (fs as any).statfsSync?.(os.homedir());
    if (s) return Math.round((s.bavail * s.bsize) / 1_073_741_824);
  } catch {
    /* fall back to shell */
  }
  try {
    if (platform === "win32") {
      const raw = execSync(
        "wmic logicaldisk where \"DeviceID='C:'\" get FreeSpace /format:value",
        { timeout: 3000, stdio: ["pipe", "pipe", "ignore"] },
      ).toString();
      const match = raw.match(/FreeSpace=(\d+)/);
      if (match) return Math.round(parseInt(match[1]) / 1_073_741_824);
    } else {
      const raw = execSync("df -BG / | awk 'NR==2{print $4}'", {
        timeout: 3000,
      }).toString();
      return parseInt(raw.replace("G", "").trim()) || 0;
    }
  } catch {
    /* ignore */
  }
  return 0;
}

function _detectWorkspace(workspacePaths: string[]): WorkspaceInfo {
  const langs = new Set<string>();
  const fws = new Set<string>();
  let files = 0;

  const EXT_MAP: Record<string, string> = {
    ts: "typescript",
    tsx: "typescript",
    js: "javascript",
    jsx: "javascript",
    py: "python",
    rs: "rust",
    go: "go",
    java: "java",
    kt: "kotlin",
    dart: "dart",
    swift: "swift",
    cs: "csharp",
    cpp: "cpp",
    c: "c",
    rb: "ruby",
    php: "php",
    ex: "elixir",
    hs: "haskell",
  };
  const FW_MARKERS: Record<string, string[]> = {
    react: ["package.json"], // checked for content
    vue: ["vue.config.js", "vite.config.ts"],
    angular: ["angular.json"],
    nextjs: ["next.config.js", "next.config.ts"],
    flutter: ["pubspec.yaml"],
    fastapi: ["requirements.txt"], // checked for content
    django: ["manage.py"],
    nestjs: ["nest-cli.json"],
    rust: ["Cargo.toml"],
    go: ["go.mod"],
    kotlin: ["build.gradle.kts"],
  };

  for (const wsPath of workspacePaths.slice(0, 2)) {
    if (!wsPath || !fs.existsSync(wsPath)) continue;
    try {
      _walkDir(wsPath, 0, 3, (f) => {
        files++;
        const ext = path.extname(f).slice(1).toLowerCase();
        const lang = EXT_MAP[ext];
        if (lang) langs.add(lang);

        // Framework markers
        const base = path.basename(f).toLowerCase();
        for (const [fw, markers] of Object.entries(FW_MARKERS)) {
          if (markers.some((m) => base === m.toLowerCase())) {
            if (fw === "react") {
              try {
                const pkg = JSON.parse(fs.readFileSync(f, "utf8"));
                if (pkg.dependencies?.react || pkg.devDependencies?.react)
                  fws.add("react");
              } catch {
                /* skip */
              }
            } else if (fw === "fastapi") {
              try {
                const req = fs.readFileSync(f, "utf8");
                if (req.includes("fastapi")) fws.add("fastapi");
              } catch {
                /* skip */
              }
            } else {
              fws.add(fw);
            }
          }
        }
      });
    } catch {
      /* ignore unreadable workspace */
    }
  }

  return { languages: [...langs], frameworks: [...fws], fileCount: files };
}

function _walkDir(
  dir: string,
  depth: number,
  maxDepth: number,
  cb: (f: string) => void,
) {
  if (depth > maxDepth) return;
  let entries: string[];
  try {
    entries = fs.readdirSync(dir);
  } catch {
    return;
  }
  for (const e of entries) {
    if (
      e.startsWith(".") ||
      e === "node_modules" ||
      e === "__pycache__" ||
      e === "target" ||
      e === "dist"
    )
      continue;
    const full = path.join(dir, e);
    try {
      const stat = fs.statSync(full);
      if (stat.isDirectory()) _walkDir(full, depth + 1, maxDepth, cb);
      else cb(full);
    } catch {
      /* skip */
    }
  }
}
