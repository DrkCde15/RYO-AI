//! RYO Desktop — shell Tauri (Rust) que supervisiona o backend Python.
//!
//! Responsabilidades do Rust:
//!   - escolher porta livre e gerar token efêmero do sidecar;
//!   - subir `python -m api.server` (dev) ou o binário empacotado (produção);
//!   - aguardar o backend responder e repassar `base_url` + token para a UI;
//!   - encerrar o sidecar quando o app fecha;
//!   - exibir o diálogo nativo de aprovação de ferramentas do agente.

use std::fs;
use std::io::{self, ErrorKind};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{Manager, State};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
use uuid::Uuid;

#[derive(Clone, Serialize)]
struct BackendInfo {
    base_url: String,
    token: String,
}

#[derive(Clone, Serialize)]
struct BackendStatus {
    /// `true` quando o processo do backend é supervisionado por este app.
    managed: bool,
    /// `Some(true/false)` quando supervisionado; `None` em backend externo.
    process_alive: Option<bool>,
    base_url: String,
}

#[derive(Clone, Serialize)]
struct AppInfo {
    name: String,
    version: String,
    os: String,
    arch: String,
}

struct SidecarState {
    info: BackendInfo,
    child: Mutex<Option<Child>>,
}

#[tauri::command]
fn backend_info(state: State<SidecarState>) -> BackendInfo {
    state.info.clone()
}

/// Estado do processo do sidecar (sem expor o token efêmero). Em modo de
/// backend externo (`RYO_DESKTOP_BACKEND_URL`), `process_alive` é `None`.
#[tauri::command]
fn backend_status(state: State<SidecarState>) -> BackendStatus {
    let mut guard = state.child.lock().unwrap_or_else(|e| e.into_inner());
    let (managed, process_alive) = match guard.as_mut() {
        Some(child) => (true, Some(matches!(child.try_wait(), Ok(None)))),
        None => (false, None),
    };

    BackendStatus {
        managed,
        process_alive,
        base_url: state.info.base_url.clone(),
    }
}

/// Metadados básicos do app para diagnóstico/suporte.
#[tauri::command]
fn app_info() -> AppInfo {
    AppInfo {
        name: "RYO Desktop".to_string(),
        version: env!("CARGO_PKG_VERSION").to_string(),
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
    }
}

/// Diálogo nativo (OS) de confirmação para execução de ferramenta sensível.
#[tauri::command]
async fn confirm_tool(
    app: tauri::AppHandle,
    tool: String,
    args: serde_json::Value,
) -> Result<bool, String> {
    let args_pretty =
        serde_json::to_string_pretty(&args).unwrap_or_else(|_| args.to_string());

    let approved = tauri::async_runtime::spawn_blocking(move || {
        app.dialog()
            .message(format!(
                "A ferramenta \"{tool}\" solicita permissão para executar:\n\n{args_pretty}\n\nPermitir esta execução?"
            ))
            .title("RYO — Aprovar ferramenta")
            .kind(MessageDialogKind::Warning)
            .buttons(MessageDialogButtons::OkCancelCustom(
                "Permitir".to_string(),
                "Negar".to_string(),
            ))
            .blocking_show()
    })
    .await
    .map_err(|err| err.to_string())?;

    Ok(approved)
}

fn pick_free_port() -> io::Result<u16> {
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    let port = listener.local_addr()?.port();
    drop(listener);
    Ok(port)
}

fn find_repo_root() -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("RYO_REPO_ROOT") {
        let path = PathBuf::from(explicit);
        if path.join("api").join("server.py").exists() {
            return Some(path);
        }
    }

    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    if let Some(root) = manifest.parent().and_then(|p| p.parent()) {
        if root.join("api").join("server.py").exists() {
            return Some(root.to_path_buf());
        }
    }

    let mut dir = std::env::current_dir().ok()?;
    loop {
        if dir.join("api").join("server.py").exists() {
            return Some(dir);
        }
        if !dir.pop() {
            return None;
        }
    }
}

fn resolve_python(repo_root: &Path) -> PathBuf {
    if let Ok(explicit) = std::env::var("RYO_PYTHON") {
        if !explicit.trim().is_empty() {
            return PathBuf::from(explicit);
        }
    }

    let venv_python = if cfg!(windows) {
        repo_root.join(".venv").join("Scripts").join("python.exe")
    } else {
        repo_root.join(".venv").join("bin").join("python")
    };
    if venv_python.exists() {
        return venv_python;
    }

    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}

fn find_bundled_backend() -> Option<PathBuf> {
    let exe_dir = std::env::current_exe().ok()?.parent()?.to_path_buf();
    let name = if cfg!(windows) {
        "ryo-backend.exe"
    } else {
        "ryo-backend"
    };
    let candidate = exe_dir.join(name);
    if candidate.exists() {
        Some(candidate)
    } else {
        None
    }
}

fn wait_until_ready(child: &mut Child, port: u16, timeout: Duration) -> io::Result<()> {
    let addr = format!("127.0.0.1:{port}");
    let socket = addr
        .parse()
        .map_err(|e| io::Error::new(ErrorKind::InvalidInput, format!("addr inválido: {e}")))?;
    let deadline = Instant::now() + timeout;

    loop {
        if let Some(status) = child.try_wait()? {
            return Err(io::Error::new(
                ErrorKind::Other,
                format!("backend Python encerrou antes de subir (status: {status})"),
            ));
        }

        if TcpStream::connect_timeout(&socket, Duration::from_millis(250)).is_ok() {
            return Ok(());
        }

        if Instant::now() >= deadline {
            return Err(io::Error::new(
                ErrorKind::TimedOut,
                format!("timeout aguardando o backend responder em {addr}"),
            ));
        }

        std::thread::sleep(Duration::from_millis(200));
    }
}

fn start_backend(app: &tauri::AppHandle) -> io::Result<SidecarState> {
    // Modo dev externo: aponta para um backend já rodando (ex.: uvicorn manual).
    if let Ok(base_url) = std::env::var("RYO_DESKTOP_BACKEND_URL") {
        let base_url = base_url.trim().trim_end_matches('/').to_string();
        if !base_url.is_empty() {
            let token = std::env::var("RYO_DESKTOP_TOKEN").unwrap_or_default();
            return Ok(SidecarState {
                info: BackendInfo { base_url, token },
                child: Mutex::new(None),
            });
        }
    }

    let app_data = app
        .path()
        .app_data_dir()
        .map_err(|e| io::Error::new(ErrorKind::Other, e.to_string()))?;
    fs::create_dir_all(&app_data)?;
    let log_dir = app_data.join("logs");
    fs::create_dir_all(&log_dir)?;

    let log_file = fs::File::create(log_dir.join("sidecar.log"))?;
    let log_file_err = log_file.try_clone()?;

    let port = pick_free_port()?;
    let token = format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
    let host = "127.0.0.1";

    let (program, args, working_dir): (PathBuf, Vec<String>, PathBuf) =
        if let Some(repo_root) = find_repo_root() {
            let python = resolve_python(&repo_root);
            (python, vec!["-m".to_string(), "api.server".to_string()], repo_root)
        } else if let Some(bundled) = find_bundled_backend() {
            (bundled, Vec::new(), app_data.clone())
        } else {
            return Err(io::Error::new(
                ErrorKind::NotFound,
                "Backend Python não encontrado. Rode a partir do repositório \
                 (com .venv) ou empacote o sidecar como 'ryo-backend' ao lado do executável."
                    .to_string(),
            ));
        };

    let mut command = Command::new(&program);
    command
        .args(&args)
        .current_dir(&working_dir)
        .env("PYTHONUNBUFFERED", "1")
        .env("RYO_API_HOST", host)
        .env("RYO_API_PORT", port.to_string())
        .env("RYO_DESKTOP_TOKEN", &token)
        .env("RYO_DESKTOP_USER", "desktop")
        .env("SQLITE_DB_PATH", app_data.join("ryo.sqlite3"))
        .stdin(Stdio::null())
        .stdout(Stdio::from(log_file))
        .stderr(Stdio::from(log_file_err));

    let mut child = command.spawn().map_err(|e| {
        io::Error::new(
            ErrorKind::Other,
            format!("falha ao iniciar backend ({}): {e}", program.display()),
        )
    })?;

    if let Err(err) = wait_until_ready(&mut child, port, Duration::from_secs(45)) {
        let _ = child.kill();
        let _ = child.wait();
        return Err(io::Error::new(
            err.kind(),
            format!(
                "{err}. Veja o log em {}",
                log_dir.join("sidecar.log").display()
            ),
        ));
    }

    Ok(SidecarState {
        info: BackendInfo {
            base_url: format!("http://{host}:{port}"),
            token,
        },
        child: Mutex::new(Some(child)),
    })
}

fn stop_backend(app: &tauri::AppHandle) {
    let state = app.state::<SidecarState>();
    let mut guard = state.child.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(mut child) = guard.take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            backend_info,
            backend_status,
            app_info,
            confirm_tool
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let state = start_backend(&handle)?;
            app.manage(state);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("erro ao construir o app RYO Desktop");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            stop_backend(app_handle);
        }
    });
}
