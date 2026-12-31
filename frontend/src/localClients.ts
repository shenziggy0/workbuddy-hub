import { apiRequest } from "./api";
import {
  confirmAction,
  getLocalClientsStatus,
  readLocalClientCredential,
  rollbackLocalClient,
  writeLocalClientAccount,
  writeLocalClientTokens,
} from "./desktop";
import { CLIENT_LABEL, type ClientTarget, type DesktopAuthBundle, type WbAccount } from "./types";

interface ImportedAccount extends WbAccount {
  client_sync?: { accessToken: string; refreshToken: string };
}

/** 仅 WorkBuddy 需要退出重启；用户取消时返回 null。 */
async function confirmRestart(
  target: ClientTarget,
  action: string,
  skipConfirm: boolean
): Promise<{ wasRunning: boolean } | null> {
  const wasRunning = target === "workbuddy" && (await getLocalClientsStatus()).workbuddy.is_running;
  if (wasRunning && !skipConfirm) {
    const ok = await confirmAction(
      `WorkBuddy 正在运行，${action}需要先退出再重新打开。请先保存进行中的任务。`,
      "退出并重启"
    );
    if (!ok) return null;
  }
  return { wasRunning };
}

function effectHint(target: ClientTarget, wasRunning: boolean, restarted: boolean): string {
  if (target === "codebuddy") return "CodeBuddy 新开会话后生效。";
  if (restarted) return "WorkBuddy 已重新启动。";
  return wasRunning ? "WorkBuddy 未能自动打开，请手动启动。" : "下次打开 WorkBuddy 时生效。";
}

/** 把看板账号切换为本机客户端的登录账号；返回结果提示，用户取消时返回 null。 */
export async function switchLocalClient(
  account: WbAccount,
  target: ClientTarget,
  autoRestart: boolean
): Promise<string | null> {
  // 先确认再刷新令牌，避免取消后白白轮换一次 RT
  const confirmed = await confirmRestart(target, `切换到「${account.alias}」`, autoRestart);
  if (!confirmed) return null;
  const bundle = await apiRequest<DesktopAuthBundle>(
    `/api/accounts/${account.id}/desktop-auth-bundle`,
    { method: "POST" }
  );
  const restart = confirmed.wasRunning || autoRestart;
  try {
    const res = await writeLocalClientAccount(target, bundle, restart);
    return `${CLIENT_LABEL[target]} 已切换到「${account.alias}」。${effectHint(target, confirmed.wasRunning, res.restarted)}`;
  } catch (err) {
    if (err === "WORKBUDDY_RUNNING") throw new Error("WorkBuddy 刚刚启动，请重新点击切换");
    // 认证包已经轮换 RT，写入失败时再试一次，避免客户端继续拿旧令牌
    try {
      const res = await writeLocalClientAccount(target, bundle, restart);
      return `${CLIENT_LABEL[target]} 已切换到「${account.alias}」。${effectHint(target, confirmed.wasRunning, res.restarted)}`;
    } catch (retryErr) {
      if (retryErr === "WORKBUDDY_RUNNING") throw new Error("WorkBuddy 刚刚启动，请重新点击切换");
      throw retryErr;
    }
  }
}

export async function rollbackClient(target: ClientTarget): Promise<string | null> {
  const confirmed = await confirmRestart(target, "恢复上次备份", false);
  if (!confirmed) return null;
  if (!confirmed.wasRunning) {
    const ok = await confirmAction(`将 ${CLIENT_LABEL[target]} 恢复到上次切号前的登录账号？`, "恢复");
    if (!ok) return null;
  }
  const res = await rollbackLocalClient(target);
  return `已恢复 ${CLIENT_LABEL[target]} 切号前的登录态。${effectHint(target, confirmed.wasRunning, res.restarted)}`;
}

export async function importLocalClient(target: ClientTarget): Promise<string> {
  const cred = await readLocalClientCredential(target);
  const account = await apiRequest<ImportedAccount>("/api/accounts", {
    method: "POST",
    body: JSON.stringify({
      alias: cred.suggested_alias.slice(0, 64),
      auth_channel: "rt",
      raw_credential: cred.refresh_token,
      local_account_meta: cred.local_account_meta,
    }),
  });
  if (account.client_sync) {
    await writeLocalClientTokens(target, account.client_sync.accessToken, account.client_sync.refreshToken);
  }
  return `已导入本机 ${CLIENT_LABEL[target]} 账号「${account.alias}」。`;
}

/** Tauri 命令以字符串形式抛错，统一转成可展示文案。 */
export function errorText(err: unknown, fallback: string): string {
  if (typeof err === "string") return err;
  return err instanceof Error ? err.message : fallback;
}
