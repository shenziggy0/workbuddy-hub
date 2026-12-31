import React from "react";
import { Download, RotateCcw } from "lucide-react";
import { CLIENT_LABEL, type ClientTarget, type LocalClientStatus, type LocalClientsStatus } from "../types";

interface LocalClientsPanelProps {
  status: LocalClientsStatus;
  busy: boolean;
  onImport: (target: ClientTarget) => void;
  onRollback: (target: ClientTarget) => void;
}

function describe(client: LocalClientStatus): string {
  if (!client.installed) return "未安装";
  if (!client.uid) return "未登录";
  return client.nickname || `账号 ${client.uid.slice(0, 8)}`;
}

function importHint(target: ClientTarget, client: LocalClientStatus): string {
  if (!client.uid) return `本机 ${CLIENT_LABEL[target]} 尚未登录`;
  if (!client.credential_readable) {
    return `当前版本的 ${CLIENT_LABEL[target]} 已加密保存登录态，无法直接导入。请用「添加账号」里的官方一键登录添加`;
  }
  return "把当前登录账号加入看板";
}

/** 本机客户端当前登录态，仅桌面端显示。 */
export const LocalClientsPanel: React.FC<LocalClientsPanelProps> = ({
  status,
  busy,
  onImport,
  onRollback,
}) => (
  <section className="space-y-4">
    <h2 className="aw-display text-[20px] font-semibold">本机客户端</h2>
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
      {(Object.keys(CLIENT_LABEL) as ClientTarget[]).map((target) => {
        const client = status[target];
        const canImport = Boolean(client.uid) && client.credential_readable;
        const encrypted = Boolean(client.uid) && !client.credential_readable;
        return (
          <div key={target} className="aw-surface p-4 space-y-3">
            <div>
              <p className="text-[12px] text-[var(--aw-ink-secondary)] inline-flex items-center gap-1.5">
                {CLIENT_LABEL[target]}
                {client.is_running && (
                  <span className="inline-flex items-center gap-1">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                    运行中
                  </span>
                )}
              </p>
              <p className="text-[17px] font-semibold mt-1 truncate">{describe(client)}</p>
              <p className="text-[12px] text-[var(--aw-ink-muted)] mt-0.5">
                {client.expires_at
                  ? `登录有效期至 ${new Date(client.expires_at).toLocaleDateString("zh-CN")}`
                  : "暂无登录信息"}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy || !canImport}
                onClick={() => onImport(target)}
                title={importHint(target, client)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-[var(--aw-bg-elevated)] border border-[var(--aw-border-subtle)] text-[12px] font-medium disabled:opacity-40"
              >
                <Download className="w-3.5 h-3.5" />
                导入本机 {CLIENT_LABEL[target]}
              </button>
              {client.has_backup && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRollback(target)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-[12px] text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)] disabled:opacity-40"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  恢复上次备份
                </button>
              )}
            </div>
            {encrypted && (
              <p className="text-[12px] text-[var(--aw-ink-secondary)] leading-relaxed">
                登录态已被客户端加密，无法直接导入；请用「添加账号」登录，仍可从下方列表切换。
              </p>
            )}
          </div>
        );
      })}
    </div>
  </section>
);
