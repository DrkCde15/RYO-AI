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

#[derive(Clone, Serialize)]
struct SelectedAttachmentFile {
    name: String,
    size: u64,
    mime_type: String,
    data_base64: String,
    error: Option<String>,
}

const MAX_ATTACHMENT_BYTES: u64 = 20 * 1024 * 1024;

const ALLOWED_ATTACHMENT_EXTENSIONS: &[&str] = &[
    "pdf", "docx", "pptx", "txt", "md", "csv", "json", "png", "jpg", "jpeg", "webp",
    "gif", "bmp", "log", "yaml", "yml", "xml", "html", "css", "js", "jsx", "ts", "tsx",
    "py", "java", "go", "rs", "c", "cpp", "h", "sh", "sql",
];

fn encode_base64(input: &[u8]) -> String {
    const TABLE: &[u8; 64] =
        b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as usize;
        let b1 = if chunk.len() > 1 { chunk[1] as usize } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as usize } else { 0 };
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[(triple >> 18) & 0x3F] as char);
        out.push(TABLE[(triple >> 12) & 0x3F] as char);
        if chunk.len() > 1 {
            out.push(TABLE[(triple >> 6) & 0x3F] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(TABLE[triple & 0x3F] as char);
        } else {
            out.push('=');
        }
    }
    out
}

fn guess_mime_type(ext: &str) -> &'static str {
    match ext {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "bmp" => "image/bmp",
        "pdf" => "application/pdf",
        "docx" => "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pptx" => "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "txt" | "log" | "md" => "text/plain",
        "csv" => "text/csv",
        "json" => "application/json",
        "yaml" | "yml" => "application/yaml",
        "xml" => "application/xml",
        "html" => "text/html",
        "css" => "text/css",
        "js" | "jsx" => "text/javascript",
        _ => "application/octet-stream",
    }
}

fn read_picked_file(path: &Path) -> SelectedAttachmentFile {
    let name = path
        .file_name()
        .and_then(|n| n.to_str())
        .map(|s| s.to_string())
        .unwrap_or_else(|| "arquivo".to_string());

    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_default();

    let mime_type = guess_mime_type(&ext).to_string();

    if ext.is_empty() || !ALLOWED_ATTACHMENT_EXTENSIONS.contains(&ext.as_str()) {
        return SelectedAttachmentFile {
            name: name.clone(),
            size: 0,
            mime_type,
            data_base64: String::new(),
            error: Some(format!("Formato não suportado: {name}")),
        };
    }

    let meta = match fs::metadata(path) {
        Ok(m) => m,
        Err(err) => {
            return SelectedAttachmentFile {
                name,
                size: 0,
                mime_type,
                data_base64: String::new(),
                error: Some(format!("Não foi possível ler o arquivo: {err}")),
            };
        }
    };

    if !meta.is_file() {
        return SelectedAttachmentFile {
            name,
            size: 0,
            mime_type,
            data_base64: String::new(),
            error: Some("O item selecionado não é um arquivo válido.".to_string()),
        };
    }

    let size = meta.len();
    if size == 0 {
        return SelectedAttachmentFile {
            name,
            size: 0,
            mime_type,
            data_base64: String::new(),
            error: Some("Arquivo vazio.".to_string()),
        };
    }

    if size > MAX_ATTACHMENT_BYTES {
        return SelectedAttachmentFile {
            name,
            size,
            mime_type,
            data_base64: String::new(),
            error: Some("Arquivo excede o limite de 20 MB.".to_string()),
        };
    }

    match fs::read(path) {
        Ok(bytes) => {
            let actual_size = bytes.len() as u64;
            if actual_size == 0 {
                return SelectedAttachmentFile {
                    name,
                    size: 0,
                    mime_type,
                    data_base64: String::new(),
                    error: Some("Arquivo vazio.".to_string()),
                };
            }
            if actual_size > MAX_ATTACHMENT_BYTES {
                return SelectedAttachmentFile {
                    name,
                    size: actual_size,
                    mime_type,
                    data_base64: String::new(),
                    error: Some("Arquivo excede o limite de 20 MB.".to_string()),
                };
            }
            SelectedAttachmentFile {
                name,
                size: actual_size,
                mime_type,
                data_base64: encode_base64(&bytes),
                error: None,
            }
        }
        Err(err) => SelectedAttachmentFile {
            name,
            size,
            mime_type,
            data_base64: String::new(),
            error: Some(format!("Falha ao ler arquivo: {err}")),
        },
    }
}

/// Abre o seletor nativo do sistema operacional para escolher múltiplos anexos
/// e lê apenas os arquivos explicitamente selecionados pelo usuário.
#[tauri::command]
async fn select_files(app: tauri::AppHandle) -> Result<Vec<SelectedAttachmentFile>, String> {
    let picked = tauri::async_runtime::spawn_blocking(move || {
        app.dialog()
            .file()
            .set_title("Selecionar arquivos")
            .add_filter("Arquivos suportados", ALLOWED_ATTACHMENT_EXTENSIONS)
            .add_filter("Todos os arquivos", &["*"])
            .blocking_pick_files()
    })
    .await
    .map_err(|err| format!("Falha ao abrir seletor de arquivos: {err}"))?;

    let Some(paths) = picked else {
        return Ok(Vec::new());
    };

    let mut files = Vec::with_capacity(paths.len());
    for file_path in paths {
        match file_path.into_path() {
            Ok(path) => files.push(read_picked_file(&path)),
            Err(err) => files.push(SelectedAttachmentFile {
                name: "arquivo".to_string(),
                size: 0,
                mime_type: "application/octet-stream".to_string(),
                data_base64: String::new(),
                error: Some(format!("Caminho de arquivo não suportado: {err}")),
            }),
        }
    }

    Ok(files)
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
            confirm_tool,
            select_files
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
