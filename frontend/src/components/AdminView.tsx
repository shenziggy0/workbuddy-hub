import React, { useEffect, useState } from "react";
import { Check, Copy, Play, RefreshCw, Trash2 } from "lucide-react";
import { apiRequest } from "../api";
import type { AdminUserItem, InviteItem } from "../types";

interface AdminAccountItem {
  id: number;
  user_id: number;
  owner_username: string;
  alias: string;
  group_tag: string;
  auth_channel: "rt" | "web";
  enabled: boolean;
  health_status: string;
  last_error: string | null;
  today_checked_in: boolean;
  streak_days: number | null;
  available_credits: number | null;
  expiring_48h_available: boolean;
  expiring_48h_credits: number | null;
  travel_text: string;
  updated_at: string;
}

export const AdminView: React.FC = () => {
  const [users, setUsers] = useState<AdminUserItem[]>([]);
  const [invites, setInvites] = useState<InviteItem[]>([]);
  const [allAccounts, setAllAccounts] = useState<AdminAccountItem[]>([]);
  const [ownerFilter, setOwnerFilter] = useState<string>("");
  const [busyAccId, setBusyAccId] = useState<number | null>(null);
  const [newUser, setNewUser] = useState("");
  const [newPass, setNewPass] = useState("");
  const [copiedCode, setCopiedCode] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const loadAll = async (uidFilter?: string) => {
    const filterVal = uidFilter !== undefined ? uidFilter : ownerFilter;
    const accQuery = filterVal ? `/api/admin/accounts?user_id=${filterVal}` : "/api/admin/accounts";
    const [uRes, iRes, aRes] = await Promise.all([
      apiRequest<{ items: AdminUserItem[] }>("/api/admin/users"),
      apiRequest<{ items: InviteItem[] }>("/api/admin/invites"),
      apiRequest<{ items: AdminAccountItem[] }>(accQuery),
    ]);
    setUsers(uRes.items);
    setInvites(iRes.items);
    setAllAccounts(aRes.items);
  };

  useEffect(() => {
    loadAll().catch(() => {});
  }, []);

  const handleFilterChange = (val: string) => {
    setOwnerFilter(val);
    loadAll(val).catch(() => {});
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setMsg(null);
    try {
      await apiRequest("/api/admin/users", {
        method: "POST",
        body: JSON.stringify({ username: newUser, password: newPass, role: "member" }),
      });
      setNewUser("");
      setNewPass("");
      await loadAll();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "开号失败");
    }
  };

  const handleToggleUser = async (u: AdminUserItem) => {
    setMsg(null);
    try {
      await apiRequest(`/api/admin/users/${u.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !u.is_active }),
      });
      await loadAll();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "操作失败");
    }
  };

  const handleAdminRun = async (accId: number, action: "refresh" | "all") => {
    setBusyAccId(accId);
    setMsg(null);
    try {
      await apiRequest(`/api/admin/accounts/${accId}/run`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      await loadAll();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "执行失败");
    } finally {
      setBusyAccId(null);
    }
  };

  const handleCreateInvite = async () => {
    setMsg(null);
    try {
      await apiRequest("/api/admin/invites", {
        method: "POST",
        body: JSON.stringify({ expires_in_hours: 72, count: 1 }),
      });
      await loadAll();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "生成邀请码失败");
    }
  };

  const handleDeleteInvite = async (id: number) => {
    await apiRequest(`/api/admin/invites/${id}`, { method: "DELETE" });
    await loadAll();
  };

  const copyCode = async (code: string) => {
    await navigator.clipboard.writeText(code);
    setCopiedCode(code);
    setTimeout(() => setCopiedCode(null), 1500);
  };

  return (
    <div className="space-y-8">
      <div>
        <h1 className="aw-display text-[32px] font-semibold leading-tight">团队管理</h1>
        <p className="text-[15px] text-[var(--aw-ink-secondary)] mt-1">
          普通成员互不可见；管理员可查看全员托管账号的运行状态与积分，所有凭据仍全程加密隔离。
        </p>
      </div>

      {msg && (
        <div className="px-4 py-3 rounded-xl bg-red-500/10 text-red-600 dark:text-red-400 text-[13px]">
          {msg}
        </div>
      )}

      {/* 成员列表 */}
      <section className="aw-card p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <h2 className="text-[17px] font-semibold">成员列表</h2>
          <form onSubmit={handleCreateUser} className="flex flex-wrap items-center gap-2.5">
            <input
              type="text"
              required
              minLength={3}
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              value={newUser}
              onChange={(e) => setNewUser(e.target.value)}
              placeholder="新用户名"
              className="aw-input px-3 py-1.5 text-[13px] w-36"
            />
            <input
              type="password"
              required
              minLength={8}
              value={newPass}
              onChange={(e) => setNewPass(e.target.value)}
              placeholder="初始密码 (>=8位)"
              className="aw-input px-3 py-1.5 text-[13px] w-40"
            />
            <button type="submit" className="aw-pill-primary px-4 py-1.5 text-[13px] font-medium">
              手动开号
            </button>
          </form>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-[13px]">
            <thead>
              <tr className="border-b border-[var(--aw-border-subtle)] text-[var(--aw-ink-secondary)]">
                <th className="py-3 px-2 font-medium">用户名</th>
                <th className="py-3 px-2 font-medium">角色</th>
                <th className="py-3 px-2 font-medium">托管账号数</th>
                <th className="py-3 px-2 font-medium">异常数</th>
                <th className="py-3 px-2 font-medium">状态</th>
                <th className="py-3 px-2 font-medium text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--aw-border-subtle)]">
              {users.map((u) => (
                <tr key={u.id}>
                  <td className="py-3 px-2 font-medium">
                    <button
                      type="button"
                      onClick={() => handleFilterChange(String(u.id))}
                      className="text-[var(--aw-link)] hover:underline"
                    >
                      {u.username}
                    </button>
                  </td>
                  <td className="py-3 px-2 text-[var(--aw-ink-secondary)]">{u.role}</td>
                  <td className="py-3 px-2 tabular-nums">{u.account_count}</td>
                  <td className="py-3 px-2 tabular-nums">
                    <span className={u.abnormal_count > 0 ? "text-red-500 font-medium" : ""}>
                      {u.abnormal_count}
                    </span>
                  </td>
                  <td className="py-3 px-2">
                    <span
                      className={
                        u.is_active
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-[var(--aw-ink-muted)]"
                      }
                    >
                      {u.is_active ? "正常" : "已停用"}
                    </span>
                  </td>
                  <td className="py-3 px-2 text-right">
                    <button
                      type="button"
                      onClick={() => handleToggleUser(u)}
                      className="text-[var(--aw-link)] hover:underline text-[13px]"
                    >
                      {u.is_active ? "停用" : "启用"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 全员托管 WorkBuddy 账号监控（超管视角） */}
      <section className="aw-card p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-[17px] font-semibold">全员托管 WorkBuddy 账号</h2>
            <p className="text-[12px] text-[var(--aw-ink-secondary)] mt-0.5">
              共 {allAccounts.length} 个账号（点击上方成员用户名可快速筛选）
            </p>
          </div>
          <select
            value={ownerFilter}
            onChange={(e) => handleFilterChange(e.target.value)}
            className="aw-input px-3 py-1.5 text-[13px]"
          >
            <option value="">全部成员</option>
            {users.map((u) => (
              <option key={u.id} value={String(u.id)}>
                {u.username} ({u.account_count})
              </option>
            ))}
          </select>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-[13px]">
            <thead>
              <tr className="border-b border-[var(--aw-border-subtle)] text-[12px] text-[var(--aw-ink-secondary)]">
                <th className="py-3 px-2 font-medium">所属成员</th>
                <th className="py-3 px-2 font-medium">账号别名</th>
                <th className="py-3 px-2 font-medium">状态</th>
                <th className="py-3 px-2 font-medium">今日签到</th>
                <th className="py-3 px-2 font-medium">可用积分</th>
                <th className="py-3 px-2 font-medium">48h 内过期</th>
                <th className="py-3 px-2 font-medium">派猫猫旅行</th>
                <th className="py-3 px-2 font-medium text-right">代操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--aw-border-subtle)]">
              {allAccounts.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-10 text-center text-[var(--aw-ink-secondary)]">
                    当前筛选下暂无托管账号
                  </td>
                </tr>
              ) : (
                allAccounts.map((acc) => {
                  const busy = busyAccId === acc.id;
                  return (
                    <tr key={acc.id}>
                      <td className="py-3 px-2 text-[var(--aw-ink-secondary)]">
                        {acc.owner_username}
                      </td>
                      <td className="py-3 px-2">
                        <div className="font-medium text-[var(--aw-ink)]">{acc.alias}</div>
                        <div className="text-[11px] text-[var(--aw-ink-muted)]">
                          {acc.group_tag || "默认分组"} · {acc.auth_channel.toUpperCase()}
                        </div>
                      </td>
                      <td className="py-3 px-2">
                        <span className="inline-flex items-center gap-1.5 text-[12px]">
                          <span
                            className={`w-1.5 h-1.5 rounded-full ${
                              acc.health_status === "healthy"
                                ? "bg-emerald-500"
                                : acc.health_status === "auth_expired"
                                  ? "bg-red-500"
                                  : "bg-amber-500"
                            }`}
                          />
                          {acc.health_status === "healthy"
                            ? "正常"
                            : acc.health_status === "auth_expired"
                              ? "凭据失效"
                              : "异常"}
                        </span>
                      </td>
                      <td className="py-3 px-2">
                        {acc.today_checked_in ? (
                          <span className="text-emerald-600 dark:text-emerald-400">
                            已签 ({acc.streak_days ?? "-"}天)
                          </span>
                        ) : (
                          <span className="text-amber-600 dark:text-amber-400">未签到</span>
                        )}
                      </td>
                      <td className="py-3 px-2 font-semibold tabular-nums">
                        {acc.available_credits ?? "-"}
                      </td>
                      <td className="py-3 px-2 tabular-nums">
                        {!acc.expiring_48h_available ? (
                          <span className="text-[var(--aw-ink-muted)]">-</span>
                        ) : (acc.expiring_48h_credits ?? 0) > 0 ? (
                          <span className="font-semibold text-amber-600 dark:text-amber-400">
                            {acc.expiring_48h_credits}
                          </span>
                        ) : (
                          <span className="text-[var(--aw-ink-muted)]">0</span>
                        )}
                      </td>
                      <td className="py-3 px-2 text-[var(--aw-ink-secondary)]">
                        {acc.travel_text}
                      </td>
                      <td className="py-3 px-2 text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleAdminRun(acc.id, "refresh")}
                            title="刷新状态"
                            className="p-1.5 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] disabled:opacity-40"
                          >
                            <RefreshCw className={`w-3.5 h-3.5 ${busy ? "animate-spin" : ""}`} />
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleAdminRun(acc.id, "all")}
                            title="执行签到与旅行"
                            className="p-1.5 rounded-full text-[var(--aw-blue)] hover:bg-[var(--aw-bg-alt)] disabled:opacity-40"
                          >
                            <Play className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* 邀请码管理 */}
      <section className="aw-card p-6 space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-[17px] font-semibold">邀请码</h2>
            <p className="text-[12px] text-[var(--aw-ink-secondary)] mt-0.5">
              单次有效，有效期 72 小时
            </p>
          </div>
          <button
            type="button"
            onClick={handleCreateInvite}
            className="aw-pill-primary px-4 py-1.5 text-[13px] font-medium"
          >
            生成邀请码
          </button>
        </div>

        <div className="space-y-2">
          {invites.length === 0 ? (
            <p className="text-[13px] text-[var(--aw-ink-secondary)]">暂无邀请码</p>
          ) : (
            invites.map((inv) => (
              <div
                key={inv.id}
                className="aw-surface px-4 py-3 flex items-center justify-between text-[13px]"
              >
                <div className="flex items-center gap-3">
                  <code className="font-mono font-semibold">{inv.code}</code>
                  <button
                    type="button"
                    onClick={() => copyCode(inv.code)}
                    className="text-[var(--aw-ink-secondary)] hover:text-[var(--aw-blue)] transition"
                  >
                    {copiedCode === inv.code ? (
                      <Check className="w-3.5 h-3.5 text-emerald-500" />
                    ) : (
                      <Copy className="w-3.5 h-3.5" />
                    )}
                  </button>
                  <span className="text-[12px] text-[var(--aw-ink-secondary)]">
                    {inv.used_by_username ? `已被 ${inv.used_by_username} 使用` : "未使用"}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => handleDeleteInvite(inv.id)}
                  className="text-[var(--aw-ink-muted)] hover:text-red-500 transition"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
};
