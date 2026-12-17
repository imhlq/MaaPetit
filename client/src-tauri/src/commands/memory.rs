use super::utils::get_exe_directory;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant};

static READER: Mutex<Option<Reader>> = Mutex::new(None);
static NAV: Mutex<Option<Reader>> = Mutex::new(None);
const IDLE: Duration = Duration::from_secs(300);

#[cfg(windows)]
fn navigation_stop_event() -> String {
    format!(r"Local\MaaPetit.Navigation.Stop.{}", std::process::id())
}

struct Reader {
    child: Child,
    input: ChildStdin,
    replies: mpsc::Receiver<String>,
    used: Instant,
}

impl Drop for Reader {
    fn drop(&mut self) {
        // Only this app's adapter is owned here. Other clients keep their service.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Reader {
    fn start(nav: bool) -> Result<Self, String> {
        let root = get_exe_directory()?;
        let slot_ref = if nav { &NAV } else { &READER };
        let python = root.join("python/python.exe");
        let script = if nav { "scripts/memory-nav.py" } else { "scripts/memory-client.py" };
        let mut cmd = Command::new(python);
        cmd.args(["-I", "-B", "-X", "utf8", script]);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
            if nav { cmd.env("MAAPETIT_NAV_STOP_EVENT", navigation_stop_event()); }
        }
        let mut child = cmd.current_dir(root)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null())
            .spawn().map_err(|_| "reader")?;
        let input = child.stdin.take().ok_or("reader")?;
        let output = child.stdout.take().ok_or("reader")?;
        let (tx, replies) = mpsc::sync_channel(1);
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                if tx.send(line).is_err() { break; }
            }
        });
        let id = child.id();
        std::thread::spawn(move || {
            let mut wait = IDLE;
            loop {
                std::thread::sleep(wait);
                let Ok(mut slot) = slot_ref.lock() else { return };
                let Some(reader) = slot.as_ref() else { return };
                if reader.child.id() != id { return; }
                wait = IDLE.saturating_sub(reader.used.elapsed());
                if wait.is_zero() { *slot = None; return; }
            }
        });
        Ok(Self { child, input, replies, used: Instant::now() })
    }

    fn request(&mut self, section: &str, seconds: u64) -> Result<Value, String> {
        writeln!(self.input, "{section}").map_err(|_| "reader")?;
        let reply = self.replies.recv_timeout(Duration::from_secs(seconds))
            .map_err(|e| match e {
                mpsc::RecvTimeoutError::Timeout => "timeout",
                mpsc::RecvTimeoutError::Disconnected => "reader",
            })?;
        self.used = Instant::now();
        serde_json::from_str(&reply).map_err(|_| "invalid".into())
    }
}

const RADAR_CONFIG: &str = "config/petit-radar.txt";

fn marked(dir: &Path) -> bool {
    dir.is_absolute() && !dir.to_string_lossy().starts_with(r"\\") && dir.join("current.json").is_file()
}

// Keep this cheap presence check in sync with radar_client.home(). The SDK
// verifies the manifest and hashes before loading any installation.
fn location(root: &Path) -> (Option<PathBuf>, bool) {
    if let Ok(value) = std::fs::read_to_string(root.join(RADAR_CONFIG)) {
        if !value.trim().is_empty() {
            return (Some(PathBuf::from(value.trim())), true);
        }
    }
    if let Some(dir) = std::env::var_os("PETITRADAR_HOME").filter(|s| !s.is_empty()) {
        return (Some(PathBuf::from(dir)), false);
    }
    let dirs = [
        Some(root.join("PetitRadar")),
        root.parent().map(|p| p.join("PetitRadar.Runtime")),
        std::env::var_os("LOCALAPPDATA").map(|p| PathBuf::from(p).join("PetitRadar")),
    ];
    (dirs.into_iter().flatten().find(|dir| marked(dir)), false)
}

fn has_installation() -> bool {
    cfg!(windows) && get_exe_directory().ok().and_then(|root| location(&root).0)
        .is_some_and(|dir| marked(&dir))
}

#[tauri::command]
pub fn petit_radar_location() -> Result<Value, String> {
    let (path, custom) = location(&get_exe_directory()?);
    Ok(serde_json::json!({ "path": path, "custom": custom }))
}

#[tauri::command]
pub async fn set_petit_radar_location(app: tauri::AppHandle, reset: bool) -> Result<Value, String> {
    use tauri_plugin_dialog::DialogExt;
    tauri::async_runtime::spawn_blocking(move || {
        let config = get_exe_directory()?.join(RADAR_CONFIG);
        let selected = if reset {
            None
        } else {
            let Some(folder) = app.dialog().file().set_title("选择含 current.json 的 PetitRadar 安装目录")
                .blocking_pick_folder() else { return petit_radar_location(); };
            let dir = folder.into_path().map_err(|_| "请选择本机目录")?;
            if !marked(&dir) { return Err("请选择包含 current.json 的本机安装目录".into()); }
            Some(dir)
        };
        let mut nav = NAV.try_lock().map_err(|_| "请先停止寻路任务")?;
        let mut reader = READER.try_lock().map_err(|_| "读取中，请稍后重试")?;
        if let Some(dir) = selected {
            std::fs::create_dir_all(config.parent().unwrap()).map_err(|e| e.to_string())?;
            let tmp = config.with_extension("tmp");
            std::fs::write(&tmp, dir.to_str().ok_or("目录编码无效")?).map_err(|e| e.to_string())?;
            std::fs::rename(tmp, config).map_err(|e| e.to_string())?;
        } else if config.is_file() {
            std::fs::remove_file(config).map_err(|e| e.to_string())?;
        }
        *nav = None;
        *reader = None;
        petit_radar_location()
    }).await.map_err(|_| "目录设置失败".to_owned())?
}

fn offline(reason: &str) -> Value {
    serde_json::json!({"ready": false, "reason": reason})
}

/// Installation is optional. A missing marker never starts Python or opens a game.
/// A busy query owns its connection until the complete reply has been consumed.
#[tauri::command]
pub async fn petit_radar_status() -> Value {
    tauri::async_runtime::spawn_blocking(|| {
        let installed = has_installation();
        let Ok(mut slot) = READER.try_lock() else {
            return if installed { serde_json::json!({"busy": true}) } else { offline("missing") };
        };
        if !installed {
            *slot = None;
            return offline("missing");
        }
        if slot.is_none() { *slot = Reader::start(false).ok(); }
        let Some(reader) = slot.as_mut() else { return offline("unavailable"); };
        let reply = reader.request("status", 16).unwrap_or_else(|_| offline("disconnected"));
        if reply["ready"] != true { *slot = None; }
        reply
    }).await.unwrap_or_else(|_| offline("unavailable"))
}

#[tauri::command]
pub async fn read_petit_memory(section: String) -> Result<Value, String> {
    if !matches!(section.as_str(), "cooking" | "codex" | "market" | "shop" | "publication") {
        return Err("section".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        if !has_installation() { return Err("unavailable".to_owned()); }
        let mut slot = READER.lock().map_err(|_| "reader")?;
        if slot.is_none() { *slot = Some(Reader::start(false)?); }
        let reader = slot.as_mut().ok_or("reader")?;
        let mut response = reader.request(&section, 110).inspect_err(|_| { *slot = None; })?;
        if let Some(code) = response["error"].as_str() {
            if code == "unavailable" { *slot = None; }
            return Err(code.to_owned());
        }
        let mut data = response.get_mut("data").ok_or("invalid")?.take();
        data["metrics"] = response["metrics"].take();
        Ok(data)
    }).await.map_err(|_| "reader")?
}

#[tauri::command]
pub async fn memory_navigation(action: String, point: Option<[f64; 2]>, ticket: Option<String>) -> Result<Value, String> {
    // An active step owns NAV until its reply. Signal it without taking that lock.
    #[cfg(windows)]
    if action == "interrupt" {
        winsafe::HEVENT::CreateEvent(None, true, false, Some(&navigation_stop_event()))
            .and_then(|event| event.SetEvent())
            .map_err(|_| "无法发送停止信号，请按 F8")?;
        return Ok(Value::Null);
    }
    if !matches!(action.as_str(), "map" | "confirm_home" | "route" | "go" | "close" | "survey" | "begin" | "step" | "stop"
        | "star_on" | "star_poll" | "star_catch" | "star_off") {
        return Err("action".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let mut slot = NAV.try_lock().map_err(|_| "导航忙，请稍后重试")?;
        if action == "close" { *slot = None; return Ok(Value::Null); }
        if !matches!(action.as_str(), "stop" | "star_off") && !has_installation() {
            return Err("PetitRadar 已断开，导航已停止".to_owned());
        }
        if action == "map" {
            *slot = None;
            *slot = Some(Reader::start(true).map_err(|_| "请检查 PetitRadar 安装和本地运行环境")?);
        }
        let request = serde_json::json!({"action": action, "point": point, "ticket": ticket});
        let reader = slot.as_mut().ok_or("请刷新地图")?;
        // The desktop owns foreground permission after the user's Start click.
        // The navigation controller verifies the bound HWND before any input.
        if matches!(action.as_str(), "begin" | "go") {
            super::overlay_common::win32_overlay::focus_game_window();
        }
        let reply = reader.request(&request.to_string(), if matches!(action.as_str(), "go" | "step" | "star_catch") { 600 } else { 90 }).inspect_err(|_| { *slot = None; })?;
        if let Some(error) = reply["error"].as_str() { return Err(error.to_owned()); }
        Ok(reply)
    }).await.map_err(|_| "导航异常")?
}
