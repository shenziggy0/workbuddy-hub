//! 本机路径解析。所有平台相关路径集中在此，扩展 Windows 时只需补充对应分支。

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
    PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
}

/// 本应用的数据目录：桌面配置、本地数据库与日志。
#[cfg(target_os = "macos")]
pub fn data_dir() -> PathBuf {
    home().join("Library/Application Support/workbuddy-auto")
}

/// 客户端登录态 `.info` 文件。
#[cfg(target_os = "macos")]
pub fn auth_file(target: Target) -> PathBuf {
    match target {
        Target::Workbuddy => home().join(".workbuddy/auth/workbuddy-desktop.info"),
        Target::Codebuddy => home().join(
            "Library/Application Support/CodeBuddyExtension/Data/Public/auth/Tencent-Cloud.coding-copilot.info",
        ),
    }
}

/// 客户端是否已安装（按常见安装位置判断）。
#[cfg(target_os = "macos")]
pub fn is_installed(target: Target) -> bool {
    let candidates = match target {
        Target::Workbuddy => vec![
            PathBuf::from("/Applications/WorkBuddy.app"),
            home().join("Applications/WorkBuddy.app"),
        ],
        Target::Codebuddy => vec![
            home().join(".local/bin/codebuddy"),
            PathBuf::from("/opt/homebrew/bin/codebuddy"),
            PathBuf::from("/usr/local/bin/codebuddy"),
        ],
    };
    candidates.iter().any(|p| p.exists()) || auth_file(target).exists()
}
