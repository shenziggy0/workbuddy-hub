//! 暴露给前端的 IPC 命令。耗时操作统一标注 `async`，在后台线程执行，不阻塞界面。

use crate::auth_file::{self, AuthBundle, LocalCredential};
use crate::config::{normalize_remote_url, DesktopConfig, Mode};
use crate::paths::{self, Target};
use crate::sidecar::Sidecar;
use crate::tray::{self, CurrentNames, TrayAccount};
use crate::process;
use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use tauri::{AppHandle, Manager, State, Wry};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_dialog::{DialogExt, MessageDialogBuilder, MessageDialogButtons, MessageDialogKind};

/// 前端据此错误码弹出「退出并重启 WorkBuddy」确认框。
const ERR_WORKBUDDY_RUNNING: &str = "WORKBUDDY_RUNNING";

pub struct ConfigState(pub Mutex<DesktopConfig>);

/// 串行化切号与回滚，防止连续点击时并发改写同一个 `.info`。
#[derive(Default)]
pub struct SwitchLock(Mutex<()>);

#[derive(Serialize)]
pub struct DesktopConfigView {
    mode: Mode,
    local_api_base: String,
    remote_url: String,
    auto_restart_workbuddy: bool,
    launch_at_login: bool,
}

#[derive(Deserialize)]
pub struct DesktopConfigInput {
    mode: Mode,
    remote_url: String,
    auto_restart_workbuddy: bool,
    launch_at_login: bool,
}

#[derive(Serialize)]
pub struct ClientStatus {
    installed: bool,
    auth_file_exists: bool,
    credential_readable: bool,
    uid: Option<String>,
    nickname: Option<String>,
    expires_at: Option<i64>,
    is_running: bool,
    has_backup: bool,
}

#[derive(Serialize)]
pub struct ClientsStatus {
    workbuddy: ClientStatus,
    codebuddy: ClientStatus,
}

#[derive(Serialize)]
pub struct SwitchResult {
    ok: bool,
    restarted: bool,
    /// 原先没有登录态文件时无需备份，返回 null
    backup_path: Option<String>,
    active_nickname: Option<String>,
}

#[derive(Serialize)]
pub struct RollbackResult {
    ok: bool,
    restarted: bool,
}

fn config_view(app: &AppHandle, config: &DesktopConfig) -> Result<DesktopConfigView, String> {
    let local_api_base = match config.mode {
        Mode::Local => app_sidecar(app).ensure_started(app)?,
        Mode::Remote => String::new(),
    };
    Ok(DesktopConfigView {
        mode: config.mode,
        local_api_base,
        remote_url: config.remote_url.clone(),
        auto_restart_workbuddy: config.auto_restart_workbuddy,
        launch_at_login: app.autolaunch().is_enabled().unwrap_or(false),
    })
}

fn app_sidecar(app: &AppHandle) -> State<'_, Sidecar> {
    tauri::Manager::state::<Sidecar>(app)
}

#[tauri::command(async)]
pub fn get_desktop_config(app: AppHandle, config: State<ConfigState>) -> Result<DesktopConfigView, String> {
    let config = config.0.lock().unwrap().clone();
    config_view(&app, &config)
}

#[tauri::command(async)]
pub fn save_desktop_config(
    app: AppHandle,
    state: State<ConfigState>,
    config: DesktopConfigInput,
) -> Result<DesktopConfigView, String> {
    let remote_url = if config.mode == Mode::Remote || !config.remote_url.trim().is_empty() {
        normalize_remote_url(&config.remote_url)?
    } else {
        String::new()
    };

    let autolaunch = app.autolaunch();
    if autolaunch.is_enabled().unwrap_or(false) != config.launch_at_login {
        let result = if config.launch_at_login { autolaunch.enable() } else { autolaunch.disable() };
        result.map_err(|e| format!("设置开机自启失败：{e}"))?;
    }

    let saved = {
        let mut current = state.0.lock().unwrap();
        let mut next = current.clone();
        next.mode = config.mode;
        next.remote_url = remote_url;
        next.auto_restart_workbuddy = config.auto_restart_workbuddy;
        next.save()?;
        *current = next.clone();
        next
    };
    if saved.mode == Mode::Remote {
        app_sidecar(&app).stop();
    }
    config_view(&app, &saved)
}

fn client_status(target: Target, config: &DesktopConfig) -> ClientStatus {
    let path = paths::auth_file(target);
    let summary = auth_file::summarize(&path);
    let known = summary.uid.as_ref().and_then(|uid| config.known_names.get(uid).cloned());
    ClientStatus {
        installed: paths::is_installed(target),
        auth_file_exists: path.is_file(),
        credential_readable: summary.credential_readable,
        nickname: summary.nickname.or(known),
        uid: summary.uid,
        expires_at: summary.expires_at,
        is_running: process::is_running(target),
        has_backup: auth_file::has_backup(&path),
    }
}

#[tauri::command(async)]
pub fn get_local_clients_status(config: State<ConfigState>) -> ClientsStatus {
    let config = config.0.lock().unwrap().clone();
    ClientsStatus {
        workbuddy: client_status(Target::Workbuddy, &config),
        codebuddy: client_status(Target::Codebuddy, &config),
    }
}

#[tauri::command(async)]
pub fn read_local_client_credential(target: Target) -> Result<LocalCredential, String> {
    auth_file::read_credential(&paths::auth_file(target), target)
}

/// 在 WorkBuddy 已退出的前提下执行 `action`；原先在运行则结束后重新拉起（失败时也会拉起）。
fn with_client_stopped<T>(
    target: Target,
    action: impl FnOnce() -> Result<T, String>,
) -> Result<(T, bool), String> {
    if target != Target::Workbuddy || !process::is_running(target) {
        return action().map(|value| (value, false));
    }
    let bundle_path = process::quit_workbuddy()?;
    let result = action();
    let restarted = process::launch_workbuddy(bundle_path);
    result.map(|value| (value, restarted))
}

#[tauri::command(async)]
pub fn switch_local_client_account(
    config: State<ConfigState>,
    lock: State<SwitchLock>,
    target: Target,
    bundle: AuthBundle,
    restart_if_running: bool,
) -> Result<SwitchResult, String> {
    let _guard = lock.0.lock().unwrap();
    if target == Target::Workbuddy && !restart_if_running && process::is_running(target) {
        return Err(ERR_WORKBUDDY_RUNNING.to_string());
    }
    let path = paths::auth_file(target);
    // 先退出再备份：WorkBuddy 退出时可能刷新登录态，这样备份到的才是最新内容
    let (backup, restarted) = with_client_stopped(target, || auth_file::switch_account(&path, &bundle, target))?;
    if target == Target::Workbuddy && restarted {
        // 客户端重新打开后会把明文令牌加密写回；等不到也不回滚，避免把已切过去的账号撤掉
        let _ = auth_file::wait_until_encrypted(&path, std::time::Duration::from_secs(12));
    }

    let account = bundle.account.as_ref();
    let field = |key: &str| account?.get(key)?.as_str().map(str::to_owned);
    let nickname = field("nickname");
    if let Some(uid) = field("uid") {
        let mut config = config.0.lock().unwrap();
        config.known_names.insert(uid, nickname.clone().unwrap_or_else(|| bundle.alias.clone()));
        // 仅影响展示名，保存失败不应让已完成的切号报错
        if let Err(e) = config.save() {
            eprintln!("保存账号展示名失败：{e}");
        }
    }
    Ok(SwitchResult {
        ok: true,
        restarted,
        backup_path: backup.map(|p| p.display().to_string()),
        active_nickname: nickname,
    })
}

#[tauri::command(async)]
pub fn write_local_client_tokens(
    lock: State<SwitchLock>,
    target: Target,
    access_token: String,
    refresh_token: String,
) -> Result<(), String> {
    let _guard = lock.0.lock().unwrap();
    auth_file::write_tokens(&paths::auth_file(target), &access_token, &refresh_token)
}

#[tauri::command(async)]
pub fn restart_local_sidecar(app: AppHandle) -> Result<String, String> {
    app_sidecar(&app).ensure_started(&app)
}

#[tauri::command(async)]
pub fn rollback_local_client_auth(lock: State<SwitchLock>, target: Target) -> Result<RollbackResult, String> {
    let _guard = lock.0.lock().unwrap();
    let path = paths::auth_file(target);
    if !auth_file::has_backup(&path) {
        return Err("没有可恢复的备份".to_string());
    }
    let (_, restarted) = with_client_stopped(target, || auth_file::rollback(&path))?;
    Ok(RollbackResult { ok: true, restarted })
}

/// 把 uid 转成菜单里可读的名字。
pub fn current_names(config: &DesktopConfig) -> CurrentNames {
    let name = |target| {
        let summary = auth_file::summarize(&paths::auth_file(target));
        let uid = summary.uid?;
        Some(
            summary
                .nickname
                .or_else(|| config.known_names.get(&uid).cloned())
                .unwrap_or_else(|| format!("账号 {}", uid.chars().take(8).collect::<String>())),
        )
    };
    CurrentNames { workbuddy: name(Target::Workbuddy), codebuddy: name(Target::Codebuddy) }
}

#[tauri::command(async)]
pub fn sync_tray_menu(
    app: AppHandle,
    config: State<ConfigState>,
    accounts: Vec<TrayAccount>,
) -> Result<serde_json::Value, String> {
    let names = current_names(&config.0.lock().unwrap());
    tray::update(&app, &accounts, &names).map_err(|e| e.to_string())?;
    Ok(serde_json::json!({ "ok": true }))
}

/// 主窗口可见时把对话框挂在窗口上，避免被其他应用遮住或误关；
/// 窗口隐藏时（从托盘触发）用独立对话框，不强行弹出主窗口。
fn message_dialog(app: &AppHandle, message: String, kind: MessageDialogKind) -> MessageDialogBuilder<Wry> {
    let dialog = app.dialog().message(message).title("WorkBuddy Auto").kind(kind);
    match app.get_webview_window("main") {
        Some(window) if window.is_visible().unwrap_or(false) && !window.is_minimized().unwrap_or(false) => {
            dialog.parent(&window)
        }
        _ => dialog,
    }
}

/// 系统确认框。WebView 不支持 `window.confirm`，且托盘操作时主窗口可能是隐藏的。
#[tauri::command(async)]
pub fn native_confirm(app: AppHandle, message: String, ok_label: String) -> bool {
    message_dialog(&app, message, MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom(ok_label, "取消".into()))
        .blocking_show()
}

#[tauri::command(async)]
pub fn native_message(app: AppHandle, message: String, is_error: bool) {
    let kind = if is_error { MessageDialogKind::Error } else { MessageDialogKind::Info };
    message_dialog(&app, message, kind).blocking_show();
}

/// 用系统浏览器打开官方授权页；只放行 https，避免被用来打开本地文件或其他协议。
#[tauri::command(async)]
pub fn open_external(url: String) -> Result<(), String> {
    let parsed = tauri::Url::parse(&url).map_err(|_| "链接无效")?;
    if parsed.scheme() != "https" {
        return Err("仅支持打开 https 链接".to_string());
    }
    open_in_browser(parsed.as_str())
}

fn open_in_browser(url: &str) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    let mut cmd = {
        let mut cmd = std::process::Command::new("/usr/bin/open");
        cmd.arg(url);
        cmd
    };
    #[cfg(windows)]
    let mut cmd = {
        let mut cmd = std::process::Command::new("cmd");
        cmd.args(["/C", "start", "", url]);
        cmd
    };
    #[cfg(not(any(target_os = "macos", windows)))]
    let mut cmd = {
        let mut cmd = std::process::Command::new("xdg-open");
        cmd.arg(url);
        cmd
    };
    cmd.status()
        .map(|_| ())
        .map_err(|e| format!("打开浏览器失败：{e}"))
}
