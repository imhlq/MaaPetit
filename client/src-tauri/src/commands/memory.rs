use super::utils::get_exe_directory;
use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant};

static READER: Mutex<Option<Reader>> = Mutex::new(None);
static NAV: Mutex<Option<Reader>> = Mutex::new(None);
const IDLE: Duration = Duration::from_secs(300);

struct Reader {
    child: Child,
    input: ChildStdin,
    replies: mpsc::Receiver<String>,
    used: Instant,
}

impl Drop for Reader {
    fn drop(&mut self) {
        // The desktop owns only its local client bridge.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Reader {
    fn start(nav: bool) -> Result<Self, String> {
        let root = get_exe_directory()?;
        let slot_ref = if nav { &NAV } else { &READER };
        let mut cmd = Command::new(root.join(if nav { ".venv/Scripts/python.exe" } else { "python/python.exe" }));
        if nav {
            cmd.args(["-I", "-B", "-X", "utf8", "scripts/memory-nav.py"]);
        } else {
            cmd.args(["-I", "-B", "-X", "utf8", "scripts/memory-client.py"]);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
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

#[tauri::command]
pub async fn read_petit_memory(section: String) -> Result<Value, String> {
    if !matches!(section.as_str(), "cooking" | "codex" | "market" | "shop" | "publication") {
        return Err("section".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let mut slot = READER.lock().map_err(|_| "reader")?;
        if slot.is_none() { *slot = Some(Reader::start(false)?); }
        let reader = slot.as_mut().ok_or("reader")?;
        let mut response = reader.request(&section, 90).inspect_err(|_| { *slot = None; })?;
        if let Some(code) = response["error"].as_str() { return Err(code.to_owned()); }
        let mut data = response.get_mut("data").ok_or("invalid")?.take();
        data["metrics"] = response["metrics"].take();
        Ok(data)
    }).await.map_err(|_| "reader")?
}

#[tauri::command]
pub async fn memory_navigation(action: String, point: Option<[f64; 2]>, ticket: Option<String>) -> Result<Value, String> {
    if !matches!(action.as_str(), "map" | "route" | "go" | "close" | "survey" | "begin" | "step" | "stop"
        | "star_on" | "star_poll" | "star_catch" | "star_off") {
        return Err("action".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        let mut slot = NAV.try_lock().map_err(|_| "导航忙，请稍后重试")?;
        if action == "close" { *slot = None; return Ok(Value::Null); }
        if action == "map" {
            *slot = None;
            *slot = Some(Reader::start(true).map_err(|_| "请检查内存版开发目录和 Python 环境")?);
        }
        let request = serde_json::json!({"action": action, "point": point, "ticket": ticket});
        let reader = slot.as_mut().ok_or("请刷新地图")?;
        let reply = reader.request(&request.to_string(), if matches!(action.as_str(), "go" | "step" | "star_catch") { 600 } else { 90 }).inspect_err(|_| { *slot = None; })?;
        if let Some(error) = reply["error"].as_str() { return Err(error.to_owned()); }
        Ok(reply)
    }).await.map_err(|_| "导航异常")?
}
