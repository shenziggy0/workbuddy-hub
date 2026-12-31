//! WorkBuddy 多账号看板桌面端：承载现有 React 看板，并提供本机切号、托盘常驻与本地服务管理。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod auth_file;
mod commands;
mod config;
mod paths;
mod process;
mod sidecar;
mod tray;

use commands::{ConfigState, SwitchLock};
use config::{DesktopConfig, Mode};
use sidecar::Sidecar;
use std::sync::Mutex;
use tauri::{AppHandle, Manager, RunEvent, WindowEvent};
use tauri_plugin_autostart::MacosLauncher;
#[cfg(target_os = "macos")]
use tauri::ActivationPolicy;

/// 开机自启时附带的参数：只驻留菜单栏，不弹出主窗口。
const AUTOSTART_ARG: &str = "--autostart";

pub fn show_main_window(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    let _ = app.set_activation_policy(ActivationPolicy::Regular);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn main() {
    let app = tauri::Builder::default()
        // 必须最先注册：重复启动时唤起已有窗口，避免出现两个本地服务与两套定时任务
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show_main_window(app)))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec![AUTOSTART_ARG])))
        .plugin(tauri_plugin_dialog::init())
        .manage(ConfigState(Mutex::new(DesktopConfig::load())))
        .manage(SwitchLock::default())
        .manage(Sidecar::default())
        .invoke_handler(tauri::generate_handler![
            commands::get_desktop_config,
            commands::save_desktop_config,
            commands::get_local_clients_status,
            commands::read_local_client_credential,
            commands::switch_local_client_account,
            commands::write_local_client_tokens,
            commands::rollback_local_client_auth,
            commands::restart_local_sidecar,
            commands::sync_tray_menu,
            commands::native_confirm,
            commands::native_message,
            commands::open_external,
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let config = app.state::<ConfigState>().0.lock().unwrap().clone();
            tray::create(&handle, &commands::current_names(&config))?;

            if std::env::args().any(|arg| arg == AUTOSTART_ARG) {
                #[cfg(target_os = "macos")]
                app.set_activation_policy(ActivationPolicy::Accessory);
            } else {
                show_main_window(&handle);
            }
            // 不依赖界面加载，确保开机自启后定时签到立即生效
            if config.mode == Mode::Local {
                let handle = handle.clone();
                std::thread::spawn(move || {
                    if let Err(e) = handle.state::<Sidecar>().ensure_started(&handle) {
                        eprintln!("{e}");
                    }
                });
            }
            sidecar::spawn_monitor(handle);
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                // 关窗只隐藏到菜单栏，后台签到继续运行
                api.prevent_close();
                let _ = window.hide();
                #[cfg(target_os = "macos")]
                let _ = window.app_handle().set_activation_policy(ActivationPolicy::Accessory);
            }
        })
        .build(tauri::generate_context!())
        .expect("启动桌面应用失败");

    app.run(|app, event| match event {
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_main_window(app),
        RunEvent::Exit => app.state::<Sidecar>().stop(),
        _ => {}
    });
}
