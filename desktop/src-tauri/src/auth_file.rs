//! 本机客户端 `.info` 登录态文件的读取、合并、原子写入、备份与回滚。

use crate::paths::Target;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};

const BACKUP_SUFFIX: &str = ".workbuddy-auto.bak";
/// 官方客户端登出后留下的标记；存在时客户端会忽略 `.info`，因此写入新登录态后必须清除。
const LOGGED_OUT_SUFFIX: &str = ".logged-out";

/// 后端 `desktop-auth-bundle` 接口的返回体（只取写入所需字段）。
#[derive(Deserialize)]
pub struct AuthBundle {
    pub alias: String,
    pub auth: Map<String, Value>,
    pub account: Option<Map<String, Value>>,
    pub accounts: Option<Vec<Value>>,
    pub all_accounts: Option<Vec<Value>>,
}

#[derive(Default, Debug, PartialEq)]
pub struct AuthSummary {
    pub uid: Option<String>,
    pub nickname: Option<String>,
    pub expires_at: Option<i64>,
    /// refreshToken 是否为明文；WorkBuddy 新版会加密，此时无法导入但仍可切号。
    pub credential_readable: bool,
}

#[derive(Serialize)]
pub struct LocalCredential {
    pub refresh_token: String,
    pub suggested_alias: String,
    pub local_account_meta: Value,
}

fn with_suffix(path: &Path, suffix: &str) -> PathBuf {
    let mut name = OsString::from(path.as_os_str());
    name.push(suffix);
    PathBuf::from(name)
}

pub fn has_backup(path: &Path) -> bool {
    with_suffix(path, BACKUP_SUFFIX).is_file()
}

/// 读取 `.info`；文件不存在或客户端已登出时返回 None。
fn load(path: &Path) -> Result<Option<Value>, String> {
    if with_suffix(path, LOGGED_OUT_SUFFIX).exists() {
        return Ok(None);
    }
    let raw = match fs::read(path) {
        Ok(raw) => raw,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("读取登录态文件失败：{e}")),
    };
    serde_json::from_slice(&raw)
        .map(Some)
        .map_err(|_| "本机客户端登录态格式暂不兼容".to_string())
}

fn text(value: &Value) -> Option<String> {
    value.as_str().filter(|s| !s.is_empty()).map(str::to_owned)
}

/// 只提取可展示的非敏感字段，不返回任何令牌。
pub fn summarize(path: &Path) -> AuthSummary {
    let Ok(Some(info)) = load(path) else {
        return AuthSummary::default();
    };
    AuthSummary {
        uid: text(&info["account"]["uid"]),
        nickname: text(&info["account"]["nickname"]),
        expires_at: info["auth"]["expiresAt"].as_i64(),
        credential_readable: text(&info["auth"]["refreshToken"]).is_some(),
    }
}

pub fn read_credential(path: &Path, target: Target) -> Result<LocalCredential, String> {
    let name = target.label();
    let info = load(path)?.ok_or_else(|| format!("本机 {name} 尚未登录"))?;
    let refresh_token = text(&info["auth"]["refreshToken"]).ok_or_else(|| {
        if info["auth"]["refreshToken"].is_object() {
            format!("当前版本的 {name} 已加密保存登录态，无法直接导入。请用「添加账号」里的官方一键登录添加，添加后仍可切换到 {name}。")
        } else {
            "本机客户端登录态格式暂不兼容".to_string()
        }
    })?;
    if !info["account"].is_object() {
        return Err("本机客户端登录态格式暂不兼容".to_string());
    }
    Ok(LocalCredential {
        refresh_token,
        suggested_alias: text(&info["account"]["nickname"]).unwrap_or_else(|| format!("本机 {name}")),
        local_account_meta: json!({
            "account": info["account"],
            "accounts": info["accounts"],
            "all_accounts": info["allAccounts"],
        }),
    })
}

/// 把认证包合并进现有内容：只替换登录相关的键，保留客户端写入的其他顶层字段。
fn merge(existing: Option<Value>, bundle: &AuthBundle, target: Target) -> Result<Value, String> {
    let account = bundle
        .account
        .as_ref()
        .filter(|a| a.get("uid").and_then(text).is_some())
        .ok_or("缺少账号资料，为避免写入错误的登录态已取消切换，请稍后重试")?;
    for key in ["accessToken", "refreshToken"] {
        if bundle.auth.get(key).and_then(text).is_none() {
            return Err("认证包缺少有效令牌，已取消切换".to_string());
        }
    }

    let mut info = match existing {
        Some(Value::Object(map)) => map,
        _ => Map::new(),
    };
    let auth: Map<String, Value> =
        bundle.auth.iter().filter(|(_, v)| !v.is_null()).map(|(k, v)| (k.clone(), v.clone())).collect();
    let current = Value::Object(account.clone());
    let list_or_current = |list: &Option<Vec<Value>>| match list {
        Some(items) if !items.is_empty() => Value::Array(items.clone()),
        _ => json!([current]),
    };

    info.insert("auth".into(), Value::Object(auth));
    info.insert("accounts".into(), list_or_current(&bundle.accounts));
    // CodeBuddy 的 .info 没有 allAccounts，仅在原文件已有该键时才更新
    if target == Target::Workbuddy || info.contains_key("allAccounts") {
        info.insert("allAccounts".into(), list_or_current(&bundle.all_accounts));
    }
    info.insert("account".into(), current);
    Ok(Value::Object(info))
}

/// 先写同目录临时文件再 rename，保证客户端不会读到半个文件；Unix 权限固定 0600。
pub fn write_atomic(path: &Path, content: &[u8]) -> Result<(), String> {
    let dir = path.parent().ok_or("目标路径无效")?;
    fs::create_dir_all(dir).map_err(|e| format!("创建目录失败：{e}"))?;
    let tmp = with_suffix(path, &format!(".{}.tmp", std::process::id()));
    let _ = fs::remove_file(&tmp);
    let mut opts = OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let result = opts
        .open(&tmp)
        .and_then(|mut file| {
            file.write_all(content)?;
            file.sync_all()
        })
        .and_then(|_| fs::rename(&tmp, path));
    if let Err(e) = result {
        let _ = fs::remove_file(&tmp);
        return Err(format!("写入文件失败：{e}"));
    }
    Ok(())
}

/// 导入刷新 RT 后，把新令牌写回本机客户端，避免看板与客户端各持一份。
pub fn write_tokens(path: &Path, access_token: &str, refresh_token: &str) -> Result<(), String> {
    if access_token.is_empty() || refresh_token.is_empty() {
        return Err("缺少有效令牌，已取消写回".to_string());
    }
    let mut info = load(path)?.ok_or("本机客户端尚未登录，无法写回令牌")?;
    let auth = info
        .get_mut("auth")
        .and_then(Value::as_object_mut)
        .ok_or("本机客户端登录态格式暂不兼容")?;
    auth.insert("accessToken".into(), Value::String(access_token.to_owned()));
    auth.insert("refreshToken".into(), Value::String(refresh_token.to_owned()));
    let content = serde_json::to_vec(&info).map_err(|e| format!("序列化登录态失败：{e}"))?;
    write_atomic(path, &content)
}

pub fn tokens_encrypted(path: &Path) -> bool {
    let Ok(Some(info)) = load(path) else {
        return false;
    };
    info["auth"]["refreshToken"].is_object() && info["auth"]["accessToken"].is_object()
}

/// WorkBuddy 重新打开后会把明文令牌加密写回；等到加密完成或超时。
pub fn wait_until_encrypted(path: &Path, timeout: std::time::Duration) -> bool {
    let deadline = std::time::Instant::now() + timeout;
    loop {
        if tokens_encrypted(path) {
            return true;
        }
        if std::time::Instant::now() > deadline {
            return tokens_encrypted(path);
        }
        std::thread::sleep(std::time::Duration::from_millis(200));
    }
}

pub fn current_uid(path: &Path) -> Option<String> {
    summarize(path).uid
}

fn clear_logged_out_marker(path: &Path) -> Result<(), String> {
    match fs::remove_file(with_suffix(path, LOGGED_OUT_SUFFIX)) {
        Err(e) if e.kind() != ErrorKind::NotFound => Err(format!("清除登出标记失败：{e}")),
        _ => Ok(()),
    }
}

/// 备份原文件并写入新登录态，返回备份路径（原先没有登录态文件时为 None）。
pub fn switch_account(path: &Path, bundle: &AuthBundle, target: Target) -> Result<Option<PathBuf>, String> {
    let original = match fs::read(path) {
        Ok(raw) => Some(raw),
        Err(e) if e.kind() == ErrorKind::NotFound => None,
        Err(e) => return Err(format!("读取登录态文件失败：{e}")),
    };
    // 原文件损坏时按空内容处理，备份仍保留原始字节
    let existing = original.as_deref().and_then(|raw| serde_json::from_slice(raw).ok());
    let merged = merge(existing, bundle, target)?;
    let content = serde_json::to_vec(&merged).map_err(|e| format!("序列化登录态失败：{e}"))?;

    let backup = match original {
        Some(raw) => {
            let backup = with_suffix(path, BACKUP_SUFFIX);
            write_atomic(&backup, &raw)?;
            Some(backup)
        }
        None => None,
    };
    write_atomic(path, &content)?;
    clear_logged_out_marker(path)?;
    let expected = bundle
        .account
        .as_ref()
        .and_then(|a| a.get("uid"))
        .and_then(text);
    if current_uid(path) != expected {
        return Err("写入后登录账号与目标不一致，请重试".to_string());
    }
    Ok(backup)
}

/// 用最近一次备份恢复；备份随 rename 消耗，权限沿用备份的 0600。
pub fn rollback(path: &Path) -> Result<(), String> {
    fs::rename(with_suffix(path, BACKUP_SUFFIX), path).map_err(|e| match e.kind() {
        ErrorKind::NotFound => "没有可恢复的备份".to_string(),
        _ => format!("恢复备份失败：{e}"),
    })?;
    clear_logged_out_marker(path)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(unix)]
    use std::os::unix::fs::PermissionsExt;

    fn bundle(uid: &str) -> AuthBundle {
        serde_json::from_value(json!({
            "account_id": 1,
            "alias": "主号",
            "auth": {"accessToken": format!("at-{uid}"), "refreshToken": format!("rt-{uid}"), "sessionState": null, "expiresAt": 123},
            "account": {"uid": uid, "nickname": "新昵称"},
            "accounts": null,
            "all_accounts": null
        }))
        .unwrap()
    }

    fn read(path: &Path) -> Value {
        serde_json::from_slice(&fs::read(path).unwrap()).unwrap()
    }

    #[cfg(unix)]
    fn mode(path: &Path) -> u32 {
        fs::metadata(path).unwrap().permissions().mode() & 0o777
    }

    #[test]
    fn switch_merges_backs_up_and_rolls_back() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wb.info");
        // 原文件带加密信封、未知顶层键，且权限过宽
        let original = json!({
            "auth": {"accessToken": {"$wbEncrypted": 1, "envelope": "x"}, "refreshToken": {"$wbEncrypted": 1, "envelope": "y"}},
            "account": {"uid": "old"}, "accounts": [], "allAccounts": [], "extra": {"keep": true}
        })
        .to_string();
        fs::write(&path, &original).unwrap();
        #[cfg(unix)]
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        fs::write(dir.path().join("wb.info.logged-out"), "x").unwrap();

        let backup = switch_account(&path, &bundle("new"), Target::Workbuddy).unwrap().unwrap();

        let info = read(&path);
        assert_eq!(info["auth"], json!({"accessToken": "at-new", "refreshToken": "rt-new", "expiresAt": 123}));
        assert_eq!(info["account"]["uid"], "new");
        assert_eq!(info["accounts"][0]["uid"], "new");
        assert_eq!(info["allAccounts"][0]["uid"], "new");
        assert_eq!(info["extra"]["keep"], true);
        #[cfg(unix)]
        assert_eq!((mode(&path), mode(&backup)), (0o600, 0o600));
        assert_eq!(fs::read_to_string(&backup).unwrap(), original);
        // 不残留临时文件与登出标记
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 2);

        rollback(&path).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), original);
        #[cfg(unix)]
        assert_eq!(mode(&path), 0o600);
        assert!(!has_backup(&path));
        assert!(rollback(&path).is_err());
    }

    #[test]
    fn first_login_creates_file_without_backup() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("nested/cb.info");
        assert!(switch_account(&path, &bundle("a"), Target::Codebuddy).unwrap().is_none());
        #[cfg(unix)]
        assert_eq!(mode(&path), 0o600);
        assert!(read(&path).get("allAccounts").is_none());
    }

    #[test]
    fn write_tokens_updates_existing_login() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cb.info");
        switch_account(&path, &bundle("u1"), Target::Codebuddy).unwrap();
        write_tokens(&path, "at-new", "rt-new").unwrap();
        let info = read(&path);
        assert_eq!(info["auth"]["accessToken"], "at-new");
        assert_eq!(info["auth"]["refreshToken"], "rt-new");
        assert_eq!(info["account"]["uid"], "u1");
        assert!(!tokens_encrypted(&path));
    }

    #[test]
    fn wait_until_encrypted_observes_client_rewrite() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wb.info");
        switch_account(&path, &bundle("u1"), Target::Workbuddy).unwrap();
        let rewrite = path.clone();
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(250));
            let envelope = json!({"$wbEncrypted": 1, "envelope": "x"});
            let info = json!({"auth": {"accessToken": envelope, "refreshToken": envelope}, "account": {"uid": "u1"}});
            fs::write(&rewrite, info.to_string()).unwrap();
        });
        assert!(wait_until_encrypted(&path, std::time::Duration::from_secs(2)));
    }

    #[test]
    fn invalid_bundle_leaves_files_untouched() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("wb.info");
        fs::write(&path, "{}").unwrap();
        let mut no_account = bundle("a");
        no_account.account = None;
        let mut no_token = bundle("a");
        no_token.auth.remove("refreshToken");
        for bad in [no_account, no_token] {
            assert!(switch_account(&path, &bad, Target::Workbuddy).is_err());
        }
        assert_eq!(fs::read_to_string(&path).unwrap(), "{}");
        assert!(!has_backup(&path));
    }

    #[test]
    fn reads_plaintext_and_rejects_encrypted_or_logged_out() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cb.info");
        switch_account(&path, &bundle("u1"), Target::Codebuddy).unwrap();
        let cred = read_credential(&path, Target::Codebuddy).unwrap();
        assert_eq!((cred.refresh_token.as_str(), cred.suggested_alias.as_str()), ("rt-u1", "新昵称"));
        assert_eq!(cred.local_account_meta["account"]["uid"], "u1");

        let marker = dir.path().join("cb.info.logged-out");
        fs::write(&marker, "x").unwrap();
        assert!(read_credential(&path, Target::Codebuddy).is_err());
        assert_eq!(summarize(&path), AuthSummary::default());
        fs::remove_file(marker).unwrap();

        let envelope = json!({"$wbEncrypted": 1, "envelope": "x"});
        let info = json!({"auth": {"refreshToken": envelope, "expiresAt": 9}, "account": {"uid": "u2", "nickname": envelope}});
        fs::write(&path, info.to_string()).unwrap();
        assert!(read_credential(&path, Target::Workbuddy).err().unwrap().contains("已加密"));
        let summary = summarize(&path);
        assert_eq!((summary.uid.as_deref(), summary.nickname, summary.credential_readable), (Some("u2"), None, false));
    }
}
