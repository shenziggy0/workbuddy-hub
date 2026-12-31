//! 本机客户端进程的检测、优雅退出与重新拉起。

use crate::paths::Target;
use std::path::PathBuf;
use std::process::Command;
use std::time::{Duration, Instant};

const QUIT_TIMEOUT: Duration = Duration::from_secs(15);

#[cfg(target_os = "macos")]
mod macos {
    use super::*;
    use objc2::rc::Retained;
    use objc2_app_kit::NSRunningApplication;
    use objc2_foundation::{NSArray, NSString};

    /// WorkBuddy 的 Bundle ID；环境变量仅供测试替换为假客户端。
    fn workbuddy_bundle_id() -> String {
        std::env::var("WB_DESKTOP_WORKBUDDY_BUNDLE_ID").unwrap_or_else(|_| "com.tencent.workbuddy.mac".into())
    }

    fn workbuddy_instances() -> Retained<NSArray<NSRunningApplication>> {
        let id = NSString::from_str(&workbuddy_bundle_id());
        NSRunningApplication::runningApplicationsWithBundleIdentifier(&id)
    }

    pub fn is_running(target: Target) -> bool {
        match target {
            Target::Workbuddy => workbuddy_instances().count() > 0,
            Target::Codebuddy => Command::new("/usr/bin/pgrep")
                .args(["-x", "codebuddy"])
                .output()
                .is_ok_and(|out| out.status.success()),
        }
    }

    pub fn quit_workbuddy() -> Result<Option<PathBuf>, String> {
        let mut bundle_path = None;
        for app in workbuddy_instances().iter() {
            bundle_path = bundle_path.or_else(|| app.bundleURL()?.path().map(|p| PathBuf::from(p.to_string())));
            app.terminate();
        }
        wait_until_stopped()?;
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
}

#[cfg(windows)]
mod windows {
    use super::*;
    use crate::paths;

    const WORKBUDDY_IMAGES: [&str; 2] = ["WorkBuddy-app.exe", "WorkBuddy.exe"];
    const CODEBUDDY_IMAGES: [&str; 2] = ["codebuddy.exe", "cbc.exe"];

    fn tasklist_has(image: &str) -> bool {
        Command::new("tasklist")
            .args(["/FI", &format!("IMAGENAME eq {image}"), "/FO", "CSV", "/NH"])
            .output()
            .ok()
            .and_then(|out| String::from_utf8(out.stdout).ok())
            .is_some_and(|text| text.to_ascii_lowercase().contains(&image.to_ascii_lowercase()))
    }

    pub fn is_running(target: Target) -> bool {
        match target {
            Target::Workbuddy => WORKBUDDY_IMAGES.iter().any(|name| tasklist_has(name)),
            Target::Codebuddy => CODEBUDDY_IMAGES.iter().any(|name| tasklist_has(name)),
        }
    }

    pub fn quit_workbuddy() -> Result<Option<PathBuf>, String> {
        let launch = paths::workbuddy_launch_candidates()
            .into_iter()
            .find(|p| p.is_file());
        for image in WORKBUDDY_IMAGES {
            let _ = Command::new("taskkill").args(["/IM", image, "/T"]).status();
        }
        wait_until_stopped()?;
        Ok(launch)
    }

    pub fn launch_workbuddy(bundle_path: Option<PathBuf>) -> bool {
        let exe = bundle_path.or_else(|| {
            paths::workbuddy_launch_candidates()
                .into_iter()
                .find(|p| p.is_file())
        });
        exe.is_some_and(|path| Command::new(path).spawn().is_ok())
    }
}

fn wait_until_stopped() -> Result<(), String> {
    let deadline = Instant::now() + QUIT_TIMEOUT;
    while is_running(Target::Workbuddy) {
        if Instant::now() > deadline {
            return Err("WorkBuddy 未能自动退出（可能有未完成的任务），请手动退出后重试".to_string());
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    Ok(())
}

pub fn is_running(target: Target) -> bool {
    #[cfg(target_os = "macos")]
    {
        macos::is_running(target)
    }
    #[cfg(windows)]
    {
        windows::is_running(target)
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = target;
        false
    }
}

pub fn quit_workbuddy() -> Result<Option<PathBuf>, String> {
    #[cfg(target_os = "macos")]
    {
        macos::quit_workbuddy()
    }
    #[cfg(windows)]
    {
        windows::quit_workbuddy()
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        Err("当前系统暂不支持自动退出 WorkBuddy".to_string())
    }
}

pub fn launch_workbuddy(bundle_path: Option<PathBuf>) -> bool {
    #[cfg(target_os = "macos")]
    {
        macos::launch_workbuddy(bundle_path)
    }
    #[cfg(windows)]
    {
        windows::launch_workbuddy(bundle_path)
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = bundle_path;
        false
    }
}
