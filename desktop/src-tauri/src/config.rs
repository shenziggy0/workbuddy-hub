//! 桌面端配置，持久化在数据目录的 `desktop-config.json`。

use crate::{auth_file::write_atomic, paths};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs;
use tauri::Url;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    #[default]
    Local,
    Remote,
}

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct DesktopConfig {
    pub mode: Mode,
    pub remote_url: String,
    pub auto_restart_workbuddy: bool,
    /// uid → 展示名。WorkBuddy 会加密 `.info` 里的昵称，靠这里显示当前账号。
    pub known_names: BTreeMap<String, String>,
}

impl DesktopConfig {
    pub fn load() -> Self {
        fs::read(paths::data_dir().join("desktop-config.json"))
            .ok()
            .and_then(|raw| serde_json::from_slice(&raw).ok())
            .unwrap_or_default()
    }

    pub fn save(&self) -> Result<(), String> {
        let raw = serde_json::to_vec_pretty(self).map_err(|e| e.to_string())?;
        write_atomic(&paths::data_dir().join("desktop-config.json"), &raw)
    }
}

/// 校验并规范化远端地址。远端会下发明文令牌，因此除本机调试外强制 HTTPS。
pub fn normalize_remote_url(raw: &str) -> Result<String, String> {
    let url = Url::parse(raw.trim()).map_err(|_| "远端地址格式不正确，示例：https://wb.example.com")?;
    let is_local = matches!(url.host_str(), Some("127.0.0.1" | "localhost"));
    if url.scheme() != "https" && !(url.scheme() == "http" && is_local) {
        return Err("远端地址必须使用 https://".to_string());
    }
    Ok(url.as_str().trim_end_matches('/').to_string())
}

#[cfg(test)]
mod tests {
    use super::normalize_remote_url;

    #[test]
    fn remote_url_requires_https_except_loopback() {
        assert_eq!(normalize_remote_url(" https://wb.example.com/ ").unwrap(), "https://wb.example.com");
        assert_eq!(normalize_remote_url("http://127.0.0.1:8000").unwrap(), "http://127.0.0.1:8000");
        for bad in ["http://wb.example.com", "wb.example.com", "file:///etc", ""] {
            assert!(normalize_remote_url(bad).is_err(), "{bad}");
        }
    }
}
