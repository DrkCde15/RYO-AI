#!/usr/bin/env node
/*
 * RYO AI — postinstall script
 *
 * Executado automaticamente após `npm install -g ryo-ai` ou `npm install`.
 * Detecta/instala as dependências nativas necessárias para o desktop Tauri:
 *   - Rust/Cargo (via rustup)
 *   - Tauri CLI v2 (via npm global)
 *   - Python 3.10+ + .venv + dependências base
 *   - Sysroot local (Linux sem sudo)
 *
 * É idempotente: pode ser executado várias vezes com segurança.
 */

import { execSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir, platform, arch } from "node:os";
import { join } from "node:path";

const HOME = homedir();
const IS_LINUX = platform() === "linux";
const IS_MACOS = platform() === "darwin";
const IS_WINDOWS = platform() === "win32";
const REPO_ROOT = process.cwd();

const CARGO_BIN = join(HOME, ".cargo", "bin", IS_WINDOWS ? "cargo.exe" : "cargo");
const RUSTUP_BIN = join(HOME, ".cargo", "bin", IS_WINDOWS ? "rustup.exe" : "rustup");
const TAURI_CLI = "tauri";
const PYTHON_BIN = IS_WINDOWS ? "python.exe" : "python3";
const VENV_DIR = join(REPO_ROOT, ".venv");
const SYSROOT_DIR = join(HOME, ".local", "share", "ryo-tauri", "sysroot");

let warnings = [];
let errors = [];

function log(msg) {
  process.stdout.write(msg + "\n");
}

function warn(msg) {
  warnings.push(msg);
  process.stderr.write(`[aviso] ${msg}\n`);
}

function error(msg) {
  errors.push(msg);
  process.stderr.write(`[erro] ${msg}\n`);
}

function which(cmd) {
  try {
    execSync(`which ${cmd}`, { stdio: "pipe" });
    return true;
  } catch {
    return false;
  }
}

function run(cmd, opts = {}) {
  try {
    const result = spawnSync(cmd, [], {
      ...opts,
      shell: true,
      stdio: ["pipe", "pipe", "pipe"],
      encoding: "utf-8",
    });
    return {
      ok: result.status === 0,
      stdout: result.stdout || "",
      stderr: result.stderr || "",
      code: result.status,
    };
  } catch (err) {
    return { ok: false, stdout: "", stderr: String(err), code: -1 };
  }
}

function step(title) {
  log(`\n=== ${title} ===`);
}

/* ------------------------------------------------------------------ */
/* 1. Detectar Node.js                                                */
/* ------------------------------------------------------------------ */
step("Verificando Node.js");
const nodeVersion = process.versions.node;
const [nodeMajor] = nodeVersion.split(".").map(Number);
if (nodeMajor < 20) {
  warn(`Node.js ${nodeVersion} detectado. Recomendado: >=20.`);
} else {
  log(`Node.js ${nodeVersion} OK.`);
}

/* ------------------------------------------------------------------ */
/* 2. Rust / Cargo                                                    */
/* ------------------------------------------------------------------ */
step("Verificando Rust / Cargo");
if (!existsSync(CARGO_BIN)) {
  log("Cargo não encontrado. Instalando Rust via rustup...");
  const rustupResult = run(
    "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable",
    { timeout: 300000 },
  );
  if (!rustupResult.ok) {
    error(
      "Falha ao instalar Rust via rustup. Instale manualmente em https://rustup.rs/",
    );
  } else {
    log("Rust instalado com sucesso.");
  }
} else {
  log("Cargo já está instalado.");
}

/* Garantir que ~/.cargo/bin esteja no PATH para os próximos passos */
const cargoDir = join(HOME, ".cargo", "bin");
const currentPath = process.env.PATH || "";
if (!currentPath.split(":").includes(cargoDir)) {
  process.env.PATH = `${cargoDir}:${currentPath}`;
}

/* ------------------------------------------------------------------ */
/* 3. Tauri CLI v2                                                    */
/* ------------------------------------------------------------------ */
step("Verificando Tauri CLI");
let tauriInstalled = false;
try {
  execSync("taurin --version", { stdio: "pipe" }); // placeholder, não existe
} catch {}
const tauriVersion = run("taurin --version");
const tauriCliVersion = run("taurin --version");
// Tauri CLI pode ser `tauri` ou `cargo tauri`
const tauriCheck = run("taurin --version || cargo taurin --version");
if (which("tauri") || which("cargo")) {
  const tauriResult = run("tauri --version || cargo tauri --version");
  if (tauriResult.ok) {
    log(`Tauri CLI: ${tauriResult.stdout.trim()}`);
    tauriInstalled = true;
  }
}

if (!tauriInstalled) {
  log("Tauri CLI não encontrado. Instalando via npm global...");
  const npmInstall = run("npm install -g @tauri-apps/cli@^2", {
    timeout: 180000,
  });
  if (!npmInstall.ok) {
    error(
      "Falha ao instalar @tauri-apps/cli via npm. Tente: npm install -g @tauri-apps/cli@^2",
    );
  } else {
    log("Tauri CLI instalado.");
    tauriInstalled = true;
  }
}

/* ------------------------------------------------------------------ */
/* 4. Python 3.10+                                                    */
/* ------------------------------------------------------------------ */
step("Verificando Python");
let pythonPath = null;
for (const cand of [PYTHON_BIN, "python"]) {
  const check = run(`${cand} --version`);
  if (check.ok) {
    const verMatch = check.stdout.match(/(\d+)\.(\d+)/);
    if (verMatch) {
      const major = Number(verMatch[1]);
      const minor = Number(verMatch[2]);
      if (major >= 3 && minor >= 10) {
        pythonPath = cand;
        log(`Python ${verMatch[0]} OK (${cand}).`);
        break;
      }
    }
  }
}

if (!pythonPath) {
  error(
    "Python 3.10+ não encontrado. Instale em https://python.org e tente novamente.",
  );
}

/* ------------------------------------------------------------------ */
/* 5. Criar .venv e instalar dependências base                        */
/* ------------------------------------------------------------------ */
if (pythonPath) {
  step("Configurando ambiente virtual Python");
  if (!existsSync(join(VENV_DIR, "bin", "python"))) {
    log("Criando .venv...");
    const venvResult = run(`${pythonPath} -m venv .venv`, {
      timeout: 120000,
    });
    if (!venvResult.ok) {
      error("Falha ao criar .venv.");
    } else {
      log(".venv criado.");
    }
  } else {
    log(".venv já existe.");
  }

  const venvPython = IS_WINDOWS
    ? join(VENV_DIR, "Scripts", "python.exe")
    : join(VENV_DIR, "bin", "python");

  const reqFile = join(REPO_ROOT, "requirements.txt");
  if (existsSync(reqFile)) {
    log("Instalando dependências Python base...");
    const pipResult = run(
      `"${venvPython}" -m pip install --upgrade pip && "${venvPython}" -m pip install -r requirements.txt`,
      { timeout: 600000 },
    );
    if (!pipResult.ok) {
      warn(
        "Falha ao instalar algumas dependências Python. Veja requirements.txt.",
      );
    } else {
      log("Dependências Python instaladas.");
    }
  } else {
    warn("requirements.txt não encontrado na raiz do repositório.");
  }
}

/* ------------------------------------------------------------------ */
/* 6. Sysroot local (Linux sem sudo)                                  */
/* ------------------------------------------------------------------ */
if (IS_LINUX) {
  step("Verificando sysroot local (Linux)");
  if (!existsSync(SYSROOT_DIR)) {
    log(
      "Sysroot local não encontrado em ~/.local/share/ryo-tauri/sysroot. " +
        "O launcher tentará usá-lo se RYO_TAURI_SYSROOT estiver definido. " +
        "Se houver erro de link ao compilar o Tauri, extraia os .deb de " +
        "desenvolvimento (libwebkit2gtk-4.1-dev, libgtk-3-dev, etc.) " +
        "neste diretório.",
    );
  } else {
    log(`Sysroot local encontrado: ${SYSROOT_DIR}`);
  }
}

/* ------------------------------------------------------------------ */
/* 7. Dependências de sistema (apt)                                   */
/* ------------------------------------------------------------------ */
if (IS_LINUX) {
  step("Verificando dependências de sistema (Linux)");
  const missingSysDeps = [];
  for (const pkg of [
    "libwebkit2gtk-4.1-dev",
    "libgtk-3-dev",
    "libayatana-appindicator3-dev",
    "librsvg2-dev",
    "build-essential",
  ]) {
    const check = run(`dpkg -s ${pkg}`, { stdio: "pipe" });
    if (!check.ok) missingSysDeps.push(pkg);
  }
  if (missingSysDeps.length > 0) {
    warn(
      "Pacotes de sistema ausentes (necessários para compilar o Tauri): " +
        missingSysDeps.join(", ") +
        "\n  Se tiver sudo: sudo apt install " + missingSysDeps.join(" ") +
        "\n  Sem sudo: extraia os .deb em ~/.local/share/ryo-tauri/sysroot e defina RYO_TAURI_SYSROOT",
    );
  } else {
    log("Dependências de sistema OK.");
  }
}

/* ------------------------------------------------------------------ */
/* 8. Resumo                                                          */
/* ------------------------------------------------------------------ */
step("Resumo da instalação");
log("");
log("  ryo          -> CLI (terminal)");
log("  ryo-ai       -> Interface desktop nativa (Tauri)");
log("");
if (errors.length > 0) {
  log("Algumas etapas falharam. Revise os erros acima antes de usar.");
  for (const e of errors) log(`  [erro] ${e}`);
} else {
  log("Todas as dependências críticas estão presentes.");
}
if (warnings.length > 0) {
  log("");
  log("Avisos:");
  for (const w of warnings) log(`  [aviso] ${w}`);
}

process.exit(errors.length > 0 ? 1 : 0);
