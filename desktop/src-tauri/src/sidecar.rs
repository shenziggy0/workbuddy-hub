//! 本地 FastAPI Sidecar 的启动、守护与停止。

use crate::paths;
use std::fs::{self, File};
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager};

const START_TIMEOUT: Duration = Duration::from_secs(30);
const STOP_TIMEOUT: Duration = Duration::from_secs(6);
const MONITOR_INTERVAL: Duration = Duration::from_secs(3);
/// 连续重启失败达到该次数后停止自动重试，等用户在界面上手动重试。
const MAX_RESTARTS: u32 = 5;

struct Running {
    child: Child,
    /// 持有写端即可：关闭时 Sidecar 读到 EOF 会自行退出，本进程崩溃时同样生效。
    stdin: ChildStdin,
    base: String,
}

#[derive(Default)]
struct State {
    wanted: bool,
    running: Option<Running>,
}

pub struct Sidecar {
    state: Mutex<State>,
    failures: AtomicU32,
    gave_up: AtomicBool,
}

impl Default for Sidecar {
    fn default() -> Self {
        Self {
            state: Mutex::new(State::default()),
            failures: AtomicU32::new(0),
            gave_up: AtomicBool::new(false),
        }
    }
}

/// 开发模式直连已启动的 uvicorn，不拉起打包后的 Sidecar。
fn dev_api_base() -> Option<String> {
    std::env::var("WB_DESKTOP_API_BASE").ok().filter(|s| !s.is_empty())
}

fn sidecar_exe_name() -> &'static str {
    if cfg!(windows) {
        "wb-sidecar.exe"
    } else {
        "wb-sidecar"
    }
}

fn executable(app: &AppHandle) -> Result<PathBuf, String> {
    let path = app
        .path()
        .resource_dir()
        .map_err(|e| format!("无法定位应用资源，请重新安装应用（{e}）"))?
        .join("sidecar")
        .join(sidecar_exe_name());
    if !path.is_file() {
        return Err("未找到本地服务程序，请重新安装应用".to_string());
    }
    Ok(path)
}

fn spawn(app: &AppHandle) -> Result<Running, String> {
    let data_dir = paths::data_dir();
    fs::create_dir_all(&data_dir).map_err(|e| format!("创建数据目录失败：{e}"))?;
    let log = File::create(data_dir.join("sidecar.log")).map_err(|e| format!("创建日志文件失败：{e}"))?;

    let mut command = Command::new(executable(app)?);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let mut child = command
        .env("DATA_DIR", &data_dir)
        .env("LOCAL_AUTO_LOGIN", "true")
        .env(
            "CORS_ORIGINS",
            "tauri://localhost,http://tauri.localhost,https://tauri.localhost",
        )
        // 避免用户终端里的同名变量把本地数据指向别处
        .env_remove("DB_PATH")
        .env_remove("APP_SECRET_KEY")
        .env_remove("FRONTEND_DIST_DIR")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(log)
        .spawn()
        .map_err(|e| format!("启动本地服务失败：{e}"))?;
    let stdin = child.stdin.take().expect("stdin 已设为 piped");
    let stdout = child.stdout.take().expect("stdout 已设为 piped");

    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        // 读到端口后继续读取，避免管道写满阻塞 Sidecar
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Some(port) = line.strip_prefix("WB_SIDECAR_PORT=").and_then(|p| p.parse::<u16>().ok()) {
                let _ = tx.send(port);
            }
        }
    });
    match rx.recv_timeout(START_TIMEOUT) {
        Ok(port) => Ok(Running { child, stdin, base: format!("http://127.0.0.1:{port}") }),
        Err(_) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(format!("本地服务未能启动，详见 {}", data_dir.join("sidecar.log").display()))
        }
    }
}

impl Sidecar {
    /// 确保 Sidecar 正在运行，返回其监听地址。
    pub fn ensure_started(&self, app: &AppHandle) -> Result<String, String> {
        if let Some(base) = dev_api_base() {
            return Ok(base);
        }
        let mut state = self.state.lock().unwrap();
        state.wanted = true;
        if let Some(running) = state.running.as_mut() {
            if matches!(running.child.try_wait(), Ok(None)) {
                return Ok(running.base.clone());
            }
        }
        state.running = None;
        let running = spawn(app)?;
        let base = running.base.clone();
        state.running = Some(running);
        self.failures.store(0, Ordering::SeqCst);
        self.gave_up.store(false, Ordering::SeqCst);
        Ok(base)
    }

    pub fn stop(&self) {
        let mut state = self.state.lock().unwrap();
        state.wanted = false;
        let Some(Running { mut child, stdin, .. }) = state.running.take() else {
            return;
        };
        drop(stdin);
        let deadline = Instant::now() + STOP_TIMEOUT;
        while matches!(child.try_wait(), Ok(None)) {
            if Instant::now() > deadline {
                let _ = child.kill();
                break;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let _ = child.wait();
    }

    /// 应当运行却已退出时返回 true。
    fn crashed(&self) -> bool {
        let mut state = self.state.lock().unwrap();
        state.wanted
            && match state.running.as_mut() {
                Some(running) => !matches!(running.child.try_wait(), Ok(None)),
                None => true,
            }
    }
}

/// 后台守护：Sidecar 意外退出时自动重启，避免定时签到静默中断。
pub fn spawn_monitor(app: AppHandle) {
    std::thread::spawn(move || {
        loop {
            std::thread::sleep(MONITOR_INTERVAL);
            let sidecar = app.state::<Sidecar>();
            if !sidecar.crashed() {
                sidecar.failures.store(0, Ordering::SeqCst);
                continue;
            }
            if sidecar.gave_up.load(Ordering::SeqCst) {
                continue;
            }
            let failures = sidecar.failures.fetch_add(1, Ordering::SeqCst) + 1;
            if failures > MAX_RESTARTS {
                sidecar.gave_up.store(true, Ordering::SeqCst);
                let _ = app.emit(
                    "sidecar-gave-up",
                    "本地服务连续重启失败，定时签到已暂停。请点击重试重新启动。",
                );
                continue;
            }
            match sidecar.ensure_started(&app) {
                Ok(base) => {
                    let _ = app.emit("sidecar-restarted", base);
                }
                Err(e) => eprintln!("重启本地服务失败：{e}"),
            }
        }
    });
}
