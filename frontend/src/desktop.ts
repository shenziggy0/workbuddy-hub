import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type {
  ClientTarget,
  DesktopAuthBundle,
  DesktopConfig,
  LocalClientsStatus,
  WbAccount,
} from "./types";

/** 是否运行在 Tauri 桌面壳内；普通浏览器访问时所有桌面能力自动隐藏。 */
export const isDesktop = "__TAURI_INTERNALS__" in window;

const HEALTH_TIMEOUT_MS = 30_000;

let config: DesktopConfig | null = null;

function applyConfig(next: DesktopConfig): DesktopConfig {
  config = next;
  return next;
}

/** 当前后端地址；Web 端为空字符串，即沿用相对路径。 */
export function apiBase(): string {
  if (!config) return "";
  return config.mode === "local" ? config.local_api_base : config.remote_url;
}

export function isLocalMode(): boolean {
  return config?.mode === "local";
}

/** 按后端区分令牌，避免把一台服务器的令牌发给另一台。 */
export function tokenStorageKey(): string {
  if (!config) return "wb_panel_token";
  return config.mode === "local" ? "wb_panel_token:local" : `wb_panel_token:${config.remote_url}`;
}

/** 读取桌面配置；本地模式下等待内置服务就绪。 */
export async function initDesktop(): Promise<DesktopConfig> {
  const loaded = applyConfig(await invoke<DesktopConfig>("get_desktop_config"));
  if (loaded.mode === "local") {
    const deadline = Date.now() + HEALTH_TIMEOUT_MS;
    for (;;) {
      const ok = await fetch(`${loaded.local_api_base}/api/health`).then(
        (r) => r.ok,
        () => false
      );
      if (ok) break;
      if (Date.now() > deadline) throw new Error("本地服务启动超时，请重试");
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
  }
  return loaded;
}

export async function saveDesktopConfig(
  next: Omit<DesktopConfig, "local_api_base">
): Promise<DesktopConfig> {
  return applyConfig(await invoke<DesktopConfig>("save_desktop_config", { config: next }));
}

export function getLocalClientsStatus(): Promise<LocalClientsStatus> {
  return invoke("get_local_clients_status");
}

export function readLocalClientCredential(target: ClientTarget) {
  return invoke<{
    refresh_token: string;
    suggested_alias: string;
    local_account_meta: Record<string, unknown>;
  }>("read_local_client_credential", { target });
}

export function writeLocalClientAccount(
  target: ClientTarget,
  bundle: DesktopAuthBundle,
  restartIfRunning: boolean
) {
  return invoke<{ restarted: boolean; backup_path: string | null; active_nickname: string | null }>(
    "switch_local_client_account",
    { target, bundle, restartIfRunning }
  );
}

export function writeLocalClientTokens(
  target: ClientTarget,
  accessToken: string,
  refreshToken: string
) {
  return invoke("write_local_client_tokens", {
    target,
    accessToken,
    refreshToken,
  });
}

export function restartLocalSidecar(): Promise<string> {
  return invoke("restart_local_sidecar");
}

export function rollbackLocalClient(target: ClientTarget) {
  return invoke<{ restarted: boolean }>("rollback_local_client_auth", { target });
}

export async function syncTrayMenu(accounts: WbAccount[]): Promise<void> {
  await invoke("sync_tray_menu", {
    accounts: accounts.map(({ id, alias, auth_channel }) => ({ id, alias, auth_channel })),
  });
}

export type TrayAction =
  | { kind: "switch"; target: ClientTarget; account_id: number }
  | { kind: "checkin_all" };

/** 订阅桌面事件，返回取消订阅函数。 */
export function subscribeDesktopEvents(handlers: {
  onTrayAction: (action: TrayAction) => void;
  onSidecarRestarted: () => void;
  onSidecarGaveUp: (message: string) => void;
}): () => void {
  const subscriptions = [
    listen<TrayAction>("tray-action", (e) => handlers.onTrayAction(e.payload)),
    listen<string>("sidecar-restarted", (e) => {
      // 重启后端口会变化
      if (config) config = { ...config, local_api_base: e.payload };
      handlers.onSidecarRestarted();
    }),
    listen<string>("sidecar-gave-up", (e) => handlers.onSidecarGaveUp(e.payload)),
  ];
  return () => subscriptions.forEach((s) => s.then((unlisten) => unlisten()));
}

/** 二次确认。桌面 WebView 不支持 window.confirm，改用系统对话框。 */
export async function confirmAction(message: string, okLabel = "确定"): Promise<boolean> {
  return isDesktop ? invoke<boolean>("native_confirm", { message, okLabel }) : window.confirm(message);
}

export function nativeMessage(message: string, isError = false): Promise<void> {
  return invoke("native_message", { message, isError });
}

export async function openExternal(url: string): Promise<void> {
  if (isDesktop) {
    await invoke("open_external", { url });
  } else {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}
