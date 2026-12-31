//! 本机客户端进程的检测、优雅退出与重新拉起。

use crate::paths::Target;
use objc2::rc::Retained;
use objc2_app_kit::NSRunningApplication;
use objc2_foundation::{NSArray, NSString};
use std::path::PathBuf;
use std::process::Command;
use std::time::{Duration, Instant};

const QUIT_TIMEOUT: Duration = Duration::from_secs(15);

/// WorkBuddy 的 Bundle ID；环境变量仅供测试替换为假客户端。
fn workbuddy_bundle_id() -> String {
    std::env::var("WB_DESKTOP_WORKBUDDY_BUNDLE_ID").unwrap_or_else(|_| "com.tencent.workbuddy.mac".into())
}

#[cfg(target_os = "macos")]
fn workbuddy_instances() -> Retained<NSArray<NSRunningApplication>> {
    let id = NSString::from_str(&workbuddy_bundle_id());
    NSRunningApplication::runningApplicationsWithBundleIdentifier(&id)
}

pub fn is_running(target: Target) -> bool {
    match target {
        // 按 Bundle ID 判断，不会误认 WorkBuddy 常驻的访达扩展进程
        Target::Workbuddy => workbuddy_instances().count() > 0,
        Target::Codebuddy => Command::new("/usr/bin/pgrep")
            .args(["-x", "codebuddy"])
            .output()
            .is_ok_and(|out| out.status.success()),
    }
}

/// 请求 WorkBuddy 正常退出并等待结束，返回其安装路径供之后重新拉起。
pub fn quit_workbuddy() -> Result<Option<PathBuf>, String> {
    let mut bundle_path = None;
    for app in workbuddy_instances().iter() {
        bundle_path = bundle_path.or_else(|| app.bundleURL()?.path().map(|p| PathBuf::from(p.to_string())));
        app.terminate();
    }
    let deadline = Instant::now() + QUIT_TIMEOUT;
    while is_running(Target::Workbuddy) {
        if Instant::now() > deadline {
            return Err("WorkBuddy 未能自动退出（可能有未完成的任务），请手动退出后重试".to_string());
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    Ok(bundle_path)
}

pub fn launch_workbuddy(bundle_path: Option<PathBuf>) -> bool {
    let mut cmd = Command::new("/usr/bin/open");
    match bundle_path {
        Some(path) => cmd.arg(path),
        None => cmd.args(["-b", &workbuddy_bundle_id()]),
    };
    cmd.status().is_ok_and(|s| s.success())
}
