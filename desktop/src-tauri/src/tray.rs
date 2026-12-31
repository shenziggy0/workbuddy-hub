//! 菜单栏托盘。需要后端数据的动作通过 `tray-action` 事件交给前端执行，复用同一套切号逻辑。

use crate::paths::Target;
use serde::{Deserialize, Serialize};
use tauri::image::Image;
use tauri::menu::{Menu, MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Wry};

const TRAY_ID: &str = "main";

#[derive(Clone, Deserialize)]
pub struct TrayAccount {
    pub id: i64,
    pub alias: String,
    pub auth_channel: String,
}

#[derive(Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
enum TrayAction {
    Switch { target: Target, account_id: i64 },
    CheckinAll,
}

/// 当前账号的展示名；None 表示未登录。
pub struct CurrentNames {
    pub workbuddy: Option<String>,
    pub codebuddy: Option<String>,
}

fn build_menu(app: &AppHandle, accounts: &[TrayAccount], names: &CurrentNames) -> tauri::Result<Menu<Wry>> {
    let current = |target: Target, name: &Option<String>| {
        let text = format!("{}：{}", target.label(), name.as_deref().unwrap_or("未登录"));
        MenuItemBuilder::new(text).enabled(false).build(app)
    };
    let switch_menu = |target: Target, prefix: &str| {
        let mut menu = SubmenuBuilder::new(app, format!("切换 {} 账号", target.label()));
        let mut empty = true;
        for acc in accounts.iter().filter(|a| a.auth_channel == "rt") {
            menu = menu.text(format!("{prefix}:{}", acc.id), &acc.alias);
            empty = false;
        }
        if empty {
            menu = menu.item(&MenuItemBuilder::new("暂无可切换的 RT 账号").enabled(false).build(app)?);
        }
        menu.build()
    };

    MenuBuilder::new(app)
        .item(&current(Target::Workbuddy, &names.workbuddy)?)
        .item(&current(Target::Codebuddy, &names.codebuddy)?)
        .separator()
        .item(&switch_menu(Target::Workbuddy, "wb")?)
        .item(&switch_menu(Target::Codebuddy, "cb")?)
        .text("checkin", "全员立即签到")
        .separator()
        .text("open", "打开主窗口")
        .text("quit", "退出")
        .build()
}

fn on_menu_event(app: &AppHandle, id: &str) {
    let action = match id {
        "open" => return crate::show_main_window(app),
        "quit" => return app.exit(0),
        "checkin" => TrayAction::CheckinAll,
        _ => {
            let Some((prefix, account_id)) = id.split_once(':') else { return };
            let Ok(account_id) = account_id.parse() else { return };
            let target = if prefix == "wb" { Target::Workbuddy } else { Target::Codebuddy };
            TrayAction::Switch { target, account_id }
        }
    };
    let _ = app.emit("tray-action", action);
}

pub fn create(app: &AppHandle, names: &CurrentNames) -> tauri::Result<()> {
    let icon = Image::from_bytes(include_bytes!("../icons/tray.png"))?;
    let builder = TrayIconBuilder::with_id(TRAY_ID).tooltip("WorkBuddy Auto");
    #[cfg(target_os = "macos")]
    let builder = builder.icon_templated(icon);
    #[cfg(not(target_os = "macos"))]
    let builder = builder.icon(icon);
    builder
        .menu(&build_menu(app, &[], names)?)
        .show_menu_on_left_click(true)
        .on_menu_event(|app, event| on_menu_event(app, event.id().as_ref()))
        .build(app)?;
    Ok(())
}

pub fn update(app: &AppHandle, accounts: &[TrayAccount], names: &CurrentNames) -> tauri::Result<()> {
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        tray.set_menu(Some(build_menu(app, accounts, names)?))?;
    }
    Ok(())
}
