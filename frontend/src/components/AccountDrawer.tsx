import React, { useEffect, useState } from "react";
import { X } from "lucide-react";
import { apiRequest } from "../api";
import type { TaskLogItem, WbAccount } from "../types";

interface AccountDrawerProps {
  account: WbAccount | null;
  onClose: () => void;
}

export const AccountDrawer: React.FC<AccountDrawerProps> = ({ account, onClose }) => {
  const [logs, setLogs] = useState<TaskLogItem[]>([]);
  const [loadingLogs, setLoadingLogs] = useState(false);

  useEffect(() => {
    if (!account) return;
    setLoadingLogs(true);
    apiRequest<{ items: TaskLogItem[] }>(`/api/accounts/${account.id}/logs?limit=30`)
      .then((res) => setLogs(res.items))
      .catch(() => setLogs([]))
      .finally(() => setLoadingLogs(false));
  }, [account]);

  if (!account) return null;

  const snap = account.snapshot;
  const now = new Date();
  const year = now.getFullYear();
  const month = now.getMonth();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const monthPrefix = `${year}-${String(month + 1).padStart(2, "0")}-`;
  const checkedDays = new Set(
    (snap?.checkin_dates_this_month || []).map((d) => Number(d.slice(8, 10)))
  );
  const availCredits = snap?.available_credits ?? snap?.total_credits;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-xs">
      <div className="w-full max-w-[480px] h-full bg-[var(--aw-bg-elevated)] border-l border-[var(--aw-border-subtle)] shadow-2xl flex flex-col">
        <div className="flex items-center justify-between px-6 py-5 border-b border-[var(--aw-border-subtle)]">
          <div>
            <h2 className="aw-display text-[20px] font-semibold text-[var(--aw-ink)]">
              {account.alias}
            </h2>
            <p className="text-[12px] text-[var(--aw-ink-secondary)] mt-0.5">
              {account.auth_channel === "rt" ? "Refresh Token 自续期" : "网页会话"} ·{" "}
              {snap?.subscription_name || "标准版"} · {account.credential_masked}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] transition"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-6 space-y-7">
          {/* 核心积分概览 */}
          <section className="grid grid-cols-2 gap-3">
            <div className="aw-surface p-4">
              <p className="text-[12px] text-[var(--aw-ink-secondary)]">当前可用积分</p>
              <p className="aw-display text-[26px] font-semibold tabular-nums mt-1 text-[var(--aw-ink)]">
                {availCredits ?? "-"}
              </p>
              {snap?.checkin_total_credits != null && (
                <p className="text-[11px] text-[var(--aw-ink-muted)] mt-1">
                  活动累计发放 {snap.checkin_total_credits}
                </p>
              )}
            </div>
            <div className="aw-surface p-4">
              <p className="text-[12px] text-[var(--aw-ink-secondary)]">48h 内即将过期</p>
              <p
                className={`aw-display text-[26px] font-semibold tabular-nums mt-1 ${
                  (snap?.expiring_48h_credits ?? 0) > 0
                    ? "text-amber-600 dark:text-amber-400"
                    : "text-[var(--aw-ink)]"
                }`}
              >
                {snap?.expiring_48h_available ? (snap.expiring_48h_credits ?? 0) : "-"}
              </p>
              <p className="text-[11px] text-[var(--aw-ink-muted)] mt-1">
                {snap?.expiring_48h_details?.length
                  ? `涉及 ${snap.expiring_48h_details.length} 个资源包`
                  : "48 小时内无到期积分"}
              </p>
            </div>
          </section>

          {/* 48h 过期明细 */}
          {snap?.expiring_48h_details && snap.expiring_48h_details.length > 0 && (
            <section className="space-y-2.5">
              <h3 className="text-[13px] font-semibold text-[var(--aw-ink)]">
                48 小时内过期资源包明细
              </h3>
              <div className="aw-surface divide-y divide-[var(--aw-border-subtle)] overflow-hidden">
                {snap.expiring_48h_details.map((item, idx) => (
                  <div
                    key={item.package_code + idx}
                    className="px-4 py-3 flex items-center justify-between text-[13px]"
                  >
                    <div>
                      <p className="font-medium text-[var(--aw-ink)]">{item.package_name}</p>
                      <p className="text-[11px] text-[var(--aw-ink-secondary)] mt-0.5 tabular-nums">
                        到期：{item.expire_at}
                      </p>
                    </div>
                    <span className="font-semibold tabular-nums text-amber-600 dark:text-amber-400">
                      {item.remain}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* 本月打卡日历 */}
          <section className="space-y-2.5">
            <div className="flex items-center justify-between">
              <h3 className="text-[13px] font-semibold text-[var(--aw-ink)]">
                本月打卡记录（{year} 年 {month + 1} 月）
              </h3>
              <span className="text-[12px] text-[var(--aw-ink-secondary)] tabular-nums">
                本月 {snap?.checkin_dates_this_month.length ?? 0} 天 · 连续 {snap?.streak_days ?? 0} 天
              </span>
            </div>
            <div className="aw-surface p-3.5 grid grid-cols-7 gap-1.5">
              {Array.from({ length: daysInMonth }, (_, i) => i + 1).map((day) => {
                const isChecked = checkedDays.has(day);
                const isToday = day === now.getDate();
                return (
                  <div
                    key={monthPrefix + day}
                    className={`h-8 rounded-lg flex items-center justify-center text-[12px] tabular-nums font-medium ${
                      isChecked
                        ? "bg-[var(--aw-blue)] text-white"
                        : isToday
                          ? "border border-[var(--aw-blue)] text-[var(--aw-blue)]"
                          : "bg-[var(--aw-bg-elevated)] text-[var(--aw-ink-secondary)]"
                    }`}
                  >
                    {day}
                  </div>
                );
              })}
            </div>
          </section>

          {/* 活动与派猫猫旅行 */}
          <section className="space-y-2.5">
            <h3 className="text-[13px] font-semibold text-[var(--aw-ink)]">活动与派猫猫旅行</h3>
            <div className="aw-surface px-4 py-3.5 space-y-2.5 text-[13px]">
              <div className="flex justify-between gap-4">
                <span className="text-[var(--aw-ink-secondary)]">当前活动</span>
                <span className="font-medium text-right text-[var(--aw-ink)]">
                  {snap?.activity?.activity_name || "暂无"}（{snap?.activity?.status || "-"}）
                </span>
              </div>
              <div className="flex justify-between gap-4">
                <span className="text-[var(--aw-ink-secondary)]">下一档连续奖励</span>
                <span className="font-medium text-right text-[var(--aw-ink)]">
                  {snap?.streak_schedule?.length
                    ? `${snap.streak_schedule[0].streak_days} 天（差 ${snap.streak_schedule[0].remaining} 天，+${snap.streak_schedule[0].credit} 分）`
                    : "已达最高档位"}
                </span>
              </div>
              <div className="flex justify-between gap-4">
                <span className="text-[var(--aw-ink-secondary)]">派猫猫旅行</span>
                <span className="font-medium text-right text-[var(--aw-ink)]">
                  {snap?.travel?.available
                    ? `${snap.travel.state_text}${snap.travel.location_name ? ` · ${snap.travel.location_name}` : ""}`
                    : "暂无旅行数据"}
                </span>
              </div>
            </div>
          </section>

          {/* 执行日志 */}
          <section className="space-y-2.5">
            <h3 className="text-[13px] font-semibold text-[var(--aw-ink)]">最近执行日志</h3>
            {loadingLogs ? (
              <p className="text-[13px] text-[var(--aw-ink-secondary)]">加载中...</p>
            ) : logs.length === 0 ? (
              <p className="text-[13px] text-[var(--aw-ink-secondary)]">暂无执行记录</p>
            ) : (
              <div className="space-y-2">
                {logs.map((log) => (
                  <div key={log.id} className="aw-surface px-4 py-3 text-[12px] space-y-1">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span
                          className={`font-medium ${
                            log.result_status === "ok"
                              ? "text-emerald-600 dark:text-emerald-400"
                              : log.result_status === "skipped"
                                ? "text-[var(--aw-ink-secondary)]"
                                : "text-red-600 dark:text-red-400"
                          }`}
                        >
                          {log.task_type} · {log.result_status}
                        </span>
                        <span className="text-[var(--aw-ink-muted)]">
                          {log.trigger_source === "schedule" ? "定时" : "手动"}
                        </span>
                      </div>
                      <span className="text-[var(--aw-ink-muted)] tabular-nums">{log.created_at}</span>
                    </div>
                    <p className="text-[var(--aw-ink)] leading-relaxed">{log.message}</p>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
};
