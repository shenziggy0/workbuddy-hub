//! 本机路径解析。所有平台相关路径集中在此。

use serde::{Deserialize, Serialize};
use std::path::PathBuf;

/// 可切号的本机客户端。
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Target {
    Workbuddy,
    Codebuddy,
}

impl Target {
    pub fn label(self) -> &'static str {
        match self {
            Target::Workbuddy => "WorkBuddy",
            Target::Codebuddy => "CodeBuddy",
        }
    }
}

fn home() -> PathBuf {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
        .unwrap_or_default()
}

fn workbuddy_auth_file() -> PathBuf {
    let current = home().join(".workbuddy/auth/workbuddy-desktop.info");
    if current.exists() || current.with_file_name("workbuddy-desktop.info.migrated").exists() {
        return current;
    }
    #[cfg(windows)]
    {
        let legacy = local_app_data()
            .join("CodeBuddyExtension/Data/Public/auth/workbuddy-desktop.info");
        if legacy.exists() {
            return legacy;
        }
    }
    current
}

#[cfg(windows)]
fn local_app_data() -> PathBuf {
    std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join("AppData/Local"))
}

/// 本应用的数据目录：桌面配置、本地数据库与日志。
#[cfg(target_os = "macos")]
pub fn data_dir() -> PathBuf {
    home().join("Library/Application Support/workbuddy-auto")
}

#[cfg(windows)]
pub fn data_dir() -> PathBuf {
    std::env::var_os("APPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join("AppData/Roaming"))
        .join("workbuddy-auto")
}

#[cfg(not(any(target_os = "macos", windows)))]
pub fn data_dir() -> PathBuf {
    home().join(".local/share/workbuddy-auto")
}

/// 客户端登录态 `.info` 文件。
pub fn auth_file(target: Target) -> PathBuf {
    match target {
        Target::Workbuddy => workbuddy_auth_file(),
        Target::Codebuddy => codebuddy_auth_file(),
    }
}

#[cfg(target_os = "macos")]
fn codebuddy_auth_file() -> PathBuf {
    home().join(
        "Library/Application Support/CodeBuddyExtension/Data/Public/auth/Tencent-Cloud.coding-copilot.info",
    )
}

#[cfg(windows)]
fn codebuddy_auth_file() -> PathBuf {
    local_app_data().join("CodeBuddyExtension/Data/Public/auth/Tencent-Cloud.coding-copilot.info")
}

#[cfg(not(any(target_os = "macos", windows)))]
fn codebuddy_auth_file() -> PathBuf {
    home().join(".local/share/CodeBuddyExtension/Data/Public/auth/Tencent-Cloud.coding-copilot.info")
}

/// 客户端是否已安装（按常见安装位置判断）。
pub fn is_installed(target: Target) -> bool {
    install_candidates(target).iter().any(|p| p.exists()) || auth_file(target).exists()
}

#[cfg(target_os = "macos")]
fn install_candidates(target: Target) -> Vec<PathBuf> {
    match target {
        Target::Workbuddy => vec![
            PathBuf::from("/Applications/WorkBuddy.app"),
            home().join("Applications/WorkBuddy.app"),
        ],
        Target::Codebuddy => vec![
            home().join(".local/bin/codebuddy"),
            PathBuf::from("/opt/homebrew/bin/codebuddy"),
            PathBuf::from("/usr/local/bin/codebuddy"),
        ],
    }
}

#[cfg(windows)]
fn install_candidates(target: Target) -> Vec<PathBuf> {
    let local = local_app_data();
    let pf = std::env::var_os("ProgramFiles").map(PathBuf::from).unwrap_or_else(|| PathBuf::from(r"C:\Program Files"));
    let pf86 = std::env::var_os("ProgramFiles(x86)")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"C:\Program Files (x86)"));
    match target {
        Target::Workbuddy => vec![
            local.join("Programs/WorkBuddy/WorkBuddy.exe"),
            pf.join("WorkBuddy/WorkBuddy.exe"),
            pf86.join("WorkBuddy/WorkBuddy.exe"),
        ],
        Target::Codebuddy => vec![
            home().join(".local/bin/codebuddy.exe"),
            home().join("AppData/Roaming/npm/codebuddy.cmd"),
            local.join("codebuddy/codebuddy.exe"),
        ],
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
fn install_candidates(target: Target) -> Vec<PathBuf> {
    match target {
        Target::Workbuddy => vec![PathBuf::from("/usr/bin/workbuddy")],
        Target::Codebuddy => vec![home().join(".local/bin/codebuddy")],
    }
}

#[cfg(windows)]
pub fn workbuddy_launch_candidates() -> Vec<PathBuf> {
    install_candidates(Target::Workbuddy)
}
