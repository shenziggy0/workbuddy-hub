import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronRight,
  Compass,
  Edit3,
  Moon,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sun,
  Trash2,
} from "lucide-react";
import { apiRequest, getStoredToken, localLogin, setStoredToken } from "./api";
import { AccountDrawer } from "./components/AccountDrawer";
import { AccountModal } from "./components/AccountModal";
import { AdminView } from "./components/AdminView";
import { AuthPage } from "./components/AuthPage";
import { CoffeeButton, CoffeeSupport } from "./components/CoffeeSupport";
import { DesktopSettings } from "./components/DesktopSettings";
import { LocalClientsPanel } from "./components/LocalClientsPanel";
import { SettingsView } from "./components/SettingsView";
import {
  confirmAction,
  getLocalClientsStatus,
  initDesktop,
  isDesktop,
  nativeMessage,
  restartLocalSidecar,
  saveDesktopConfig,
  subscribeDesktopEvents,
  syncTrayMenu,
  type TrayAction,
} from "./desktop";
import { errorText, importLocalClient, rollbackClient, switchLocalClient } from "./localClients";
import {
  CLIENT_LABEL,
  type ClientTarget,
  type DashboardSummary,
  type DesktopConfig,
  type LocalClientsStatus,
  type PanelUser,
  type WbAccount,
} from "./types";

type TabView = "dashboard" | "settings" | "admin";

function formatCountdown(arriveAt: number | null | undefined, nowSec: number): string {
  if (!arriveAt) return "进行中";
  const diff = Math.max(0, arriveAt - nowSec);
  if (diff === 0) return "已到点待领";
  const h = Math.floor(diff / 3600);
  const m = Math.floor((diff % 3600) / 60);
  const s = diff % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

export default function App() {
  const [dark, setDark] = useState(() => localStorage.getItem("wb_theme") === "dark");
  const [booting, setBooting] = useState(true);
  const [initialized, setInitialized] = useState(true);
  const [user, setUser] = useState<PanelUser | null>(null);
  const [tab, setTab] = useState<TabView>("dashboard");

  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [accounts, setAccounts] = useState<WbAccount[]>([]);
  const [groupFilter, setGroupFilter] = useState("");
  const [keyword, setKeyword] = useState("");
  const [busyId, setBusyId] = useState<number | null>(null);
  const [batchMsg, setBatchMsg] = useState<string | null>(null);

  const [modalAccount, setModalAccount] = useState<WbAccount | null | undefined>(undefined);
  const [drawerAccount, setDrawerAccount] = useState<WbAccount | null>(null);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));

  // 以下状态仅桌面端使用
  const [bootError, setBootError] = useState<string | null>(null);
  const [sidecarError, setSidecarError] = useState<string | null>(null);
  const [desktopConfig, setDesktopConfig] = useState<DesktopConfig | null>(null);
  const [clients, setClients] = useState<LocalClientsStatus | null>(null);
  const [clientBusy, setClientBusy] = useState(false);
  const [coffeeOpen, setCoffeeOpen] = useState(false);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("wb_theme", dark ? "dark" : "light");
  }, [dark]);

  useEffect(() => {
    const timer = setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => clearInterval(timer);
  }, []);

  const bootstrap = useCallback(async () => {
    setBooting(true);
    setBootError(null);
    try {
      if (isDesktop) {
        const cfg = await initDesktop();
        setDesktopConfig(cfg);
        if (cfg.mode === "local") {
          setUser(await localLogin());
          return;
        }
      }
      const boot = await apiRequest<{ initialized: boolean }>("/api/auth/bootstrap-status");
      setInitialized(boot.initialized);
      if (getStoredToken()) {
        try {
          const me = await apiRequest<PanelUser>("/api/auth/me");
          setUser(me);
        } catch {
          setUser(null);
        }
      }
    } catch (err) {
      if (!isDesktop) throw err;
      setBootError(errorText(err, "启动失败"));
    } finally {
      setBooting(false);
    }
  }, []);

  useEffect(() => {
    bootstrap();
  }, [bootstrap]);

  const loadDashboard = useCallback(async () => {
    if (!user) return;
    const [sumRes, accRes] = await Promise.all([
      apiRequest<DashboardSummary>("/api/dashboard/summary"),
      apiRequest<{ items: WbAccount[] }>("/api/accounts"),
    ]);
    setSummary(sumRes);
    setAccounts(accRes.items);
  }, [user]);

  useEffect(() => {
    if (user && tab === "dashboard") {
      loadDashboard().catch(() => {});
    }
  }, [user, tab, loadDashboard]);

  const refreshClients = useCallback(async () => {
    if (isDesktop) setClients(await getLocalClientsStatus());
  }, []);

  useEffect(() => {
    if (!isDesktop || !user) return;
    // 应用长期常驻，切回窗口时同步后台签到结果与本机登录态
    const refresh = () => {
      refreshClients().catch(() => {});
      loadDashboard().catch(() => {});
    };
    refreshClients().catch(() => {});
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [user, refreshClients, loadDashboard]);

  useEffect(() => {
    if (isDesktop) syncTrayMenu(accounts).catch(() => {});
  }, [accounts, clients]);

  /** 统一处理导入、切号、回滚：同一时间只执行一个，完成后刷新状态。返回提示文案，取消时返回 null。 */
  const runClientAction = async (action: () => Promise<string | null>): Promise<string | null> => {
    setClientBusy(true);
    setBatchMsg(null);
    try {
      const message = await action();
      if (message) setBatchMsg(message);
      return message;
    } finally {
      setClientBusy(false);
      refreshClients().catch(() => {});
      loadDashboard().catch(() => {});
    }
  };

  const handleClientAction = (action: () => Promise<string | null>) => {
    runClientAction(action).catch((err) => setBatchMsg(errorText(err, "操作失败")));
  };

  const switchTo = (acc: WbAccount, target: ClientTarget) => () =>
    switchLocalClient(acc, target, desktopConfig?.auto_restart_workbuddy ?? false);

  // 托盘操作时主窗口通常是隐藏的，结果用系统对话框反馈
  const handleTrayAction = async (action: TrayAction) => {
    try {
      if (!user) throw new Error("请先在主窗口登录");
      if (action.kind === "checkin_all") {
        const res = await apiRequest<{ queued_count: number }>("/api/accounts/run-all", {
          method: "POST",
          body: JSON.stringify({ action: "all" }),
        });
        await nativeMessage(`已开始为 ${res.queued_count} 个启用账号签到，将在后台依次完成。`);
        return;
      }
      const acc = accounts.find((a) => a.id === action.account_id);
      if (!acc) throw new Error("账号不存在，请打开主窗口刷新");
      const message = await runClientAction(switchTo(acc, action.target));
      if (message) await nativeMessage(message);
    } catch (err) {
      await nativeMessage(errorText(err, "操作失败"), true);
    }
  };

  // 事件只订阅一次，通过 ref 始终调用最新的处理函数
  const desktopHandlers = useRef({ handleTrayAction, loadDashboard });
  desktopHandlers.current = { handleTrayAction, loadDashboard };
  useEffect(() => {
    if (!isDesktop) return;
    return subscribeDesktopEvents({
      onTrayAction: (action) => void desktopHandlers.current.handleTrayAction(action),
      onSidecarRestarted: () => {
        setSidecarError(null);
        void desktopHandlers.current.loadDashboard().catch(() => {});
      },
      onSidecarGaveUp: (message) => setSidecarError(message),
    });
  }, []);

  const retrySidecar = async () => {
    try {
      await restartLocalSidecar();
      const cfg = await initDesktop();
      setDesktopConfig(cfg);
      setSidecarError(null);
      await loadDashboard();
    } catch (err) {
      setSidecarError(errorText(err, "本地服务重启失败"));
    }
  };

  const switchToLocalMode = async () => {
    if (!desktopConfig) return;
    const { local_api_base: _, ...rest } = desktopConfig;
    try {
      await saveDesktopConfig({ ...rest, mode: "local" });
      window.location.reload();
    } catch (err) {
      setBootError(errorText(err, "切换失败"));
    }
  };

  const groups = useMemo(() => {
    const set = new Set<string>();
    accounts.forEach((a) => {
      if (a.group_tag) set.add(a.group_tag);
    });
    return Array.from(set);
  }, [accounts]);

  const filteredAccounts = useMemo(() => {
    return accounts.filter((a) => {
      if (groupFilter && a.group_tag !== groupFilter) return false;
      if (keyword.trim()) {
        const kw = keyword.trim().toLowerCase();
        return (
          a.alias.toLowerCase().includes(kw) || a.group_tag.toLowerCase().includes(kw)
        );
      }
      return true;
    });
  }, [accounts, groupFilter, keyword]);

  const handleRunAccount = async (
    accountId: number,
    action: "refresh" | "checkin" | "travel" | "all"
  ) => {
    setBusyId(accountId);
    setBatchMsg(null);
    try {
      await apiRequest(`/api/accounts/${accountId}/run`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      await loadDashboard();
    } catch (err) {
      setBatchMsg(err instanceof Error ? err.message : "执行失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRunAll = async () => {
    setBatchMsg(null);
    try {
      const res = await apiRequest<{ queued_count: number }>("/api/accounts/run-all", {
        method: "POST",
        body: JSON.stringify({ action: "all" }),
      });
      setBatchMsg(`已开始执行全部 ${res.queued_count} 个启用账号，后台带随机延迟依次完成。`);
      setTimeout(() => loadDashboard().catch(() => {}), 3000);
    } catch (err) {
      setBatchMsg(err instanceof Error ? err.message : "批量触发失败");
    }
  };

  const handleDeleteAccount = async (acc: WbAccount) => {
    if (!(await confirmAction(`确定删除托管账号「${acc.alias}」？`, "删除"))) return;
    await apiRequest(`/api/accounts/${acc.id}`, { method: "DELETE" });
    await loadDashboard();
  };

  const handleLogout = () => {
    setStoredToken(null);
    setUser(null);
    setAccounts([]);
    setTab("dashboard");
  };

  if (booting) {
    return (
      <div className="min-h-screen flex items-center justify-center text-[14px] text-[var(--aw-ink-secondary)]">
        正在加载...
      </div>
    );
  }

  const remoteBar = desktopConfig?.mode === "remote" && (
    <div className="fixed bottom-0 inset-x-0 py-4 px-6 flex flex-wrap items-center justify-center gap-3 text-[13px] text-[var(--aw-ink-secondary)]">
      <span>远端服务器：{desktopConfig.remote_url}</span>
      <button type="button" onClick={switchToLocalMode} className="text-[var(--aw-link)] hover:underline">
        切回本地模式
      </button>
    </div>
  );

  if (bootError) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-4 px-6 text-center">
        <p className="text-[15px] max-w-[460px]">{bootError}</p>
        <button
          type="button"
          onClick={() => bootstrap()}
          className="aw-pill-primary px-5 py-2 text-[13px] font-medium"
        >
          重试
        </button>
        {remoteBar}
      </div>
    );
  }

  if (!user) {
    return (
      <>
        <AuthPage
          initialized={initialized}
          onSuccess={(u) => {
            setInitialized(true);
            setUser(u);
          }}
        />
        {remoteBar}
      </>
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-[var(--aw-bg)]">
      {/* Apple 44px 玻璃态全局导航栏 */}
      <header className="aw-nav sticky top-0 z-30 h-[44px]">
        <div className="max-w-[1080px] mx-auto px-5 h-full flex items-center justify-between">
          <div className="flex items-center gap-7">
            <button
              type="button"
              onClick={() => setTab("dashboard")}
              className="aw-display text-[15px] font-semibold tracking-tight text-[var(--aw-ink)]"
            >
              WorkBuddy
            </button>
            <nav className="flex items-center gap-5 text-[12px]">
              <button
                type="button"
                onClick={() => setTab("dashboard")}
                className={`transition ${
                  tab === "dashboard"
                    ? "text-[var(--aw-ink)] font-medium"
                    : "text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)]"
                }`}
              >
                概览
              </button>
              <button
                type="button"
                onClick={() => setTab("settings")}
                className={`transition ${
                  tab === "settings"
                    ? "text-[var(--aw-ink)] font-medium"
                    : "text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)]"
                }`}
              >
                推送与调度
              </button>
              {user.role === "admin" && (
                <button
                  type="button"
                  onClick={() => setTab("admin")}
                  className={`transition ${
                    tab === "admin"
                      ? "text-[var(--aw-ink)] font-medium"
                      : "text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)]"
                  }`}
                >
                  团队管理
                </button>
              )}
              <CoffeeButton onClick={() => setCoffeeOpen(true)} />
            </nav>
          </div>

          <div className="flex items-center gap-4 text-[12px]">
            <span className="hidden sm:inline text-[var(--aw-ink-secondary)]">
              {user.username}
            </span>
            <button
              type="button"
              onClick={() => setDark((d) => !d)}
              className="text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)] transition"
              title="切换深浅色"
            >
              {dark ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            </button>
            {desktopConfig?.mode !== "local" && (
              <button
                type="button"
                onClick={handleLogout}
                className="text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)] transition"
              >
                退出
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-[1080px] w-full mx-auto px-5 py-8 sm:py-10">
        {sidecarError && (
          <div className="aw-card p-4 mb-6 flex flex-wrap items-center justify-between gap-3">
            <p className="text-[13px]">{sidecarError}</p>
            <button
              type="button"
              onClick={() => void retrySidecar()}
              className="aw-pill-primary px-4 py-1.5 text-[12px] font-medium"
            >
              重试本地服务
            </button>
          </div>
        )}
        {tab === "settings" && desktopConfig && (
          <DesktopSettings config={desktopConfig} onSaved={setDesktopConfig} />
        )}
        {tab === "settings" && <SettingsView />}
        {tab === "admin" && user.role === "admin" && <AdminView />}
        {tab === "dashboard" && (
          <div className="space-y-8">
            {/* Editorial 紧凑标题区 */}
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <p className="text-[12px] font-medium text-[var(--aw-ink-secondary)] mb-1">
                  多账号自动托管
                </p>
                <h1 className="aw-display text-[32px] sm:text-[36px] font-semibold leading-tight text-[var(--aw-ink)]">
                  签到与积分概览
                </h1>
              </div>

              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={handleRunAll}
                  className="aw-pill-secondary inline-flex items-center gap-1.5 px-4 py-2 text-[13px] font-medium"
                >
                  <Play className="w-3.5 h-3.5" />
                  全部立即执行
                </button>
                <button
                  type="button"
                  onClick={() => setModalAccount(null)}
                  className="aw-pill-primary inline-flex items-center gap-1.5 px-4 py-2 text-[13px] font-medium"
                >
                  <Plus className="w-3.5 h-3.5" />
                  添加账号
                </button>
              </div>
            </div>

            {/* 6 项克制指标条 */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
              <div className="aw-surface p-4">
                <p className="text-[12px] text-[var(--aw-ink-secondary)]">托管账号</p>
                <p className="aw-display text-[26px] font-semibold tabular-nums mt-1">
                  {summary?.total_accounts ?? 0}
                </p>
              </div>
              <div className="aw-surface p-4">
                <p className="text-[12px] text-[var(--aw-ink-secondary)]">今日已签 / 未签</p>
                <p className="aw-display text-[26px] font-semibold tabular-nums mt-1">
                  <span>{summary?.checked_in_today ?? 0}</span>
                  <span className="text-[var(--aw-ink-muted)] mx-1 font-normal">/</span>
                  <span className="text-[var(--aw-ink-secondary)]">{summary?.unchecked_today ?? 0}</span>
                </p>
              </div>
              <div className="aw-surface p-4">
                <p className="text-[12px] text-[var(--aw-ink-secondary)]">当前可用积分</p>
                <p className="aw-display text-[26px] font-semibold tabular-nums mt-1 text-[var(--aw-blue)]">
                  {summary?.total_credits ?? 0}
                </p>
              </div>
              <div className="aw-surface p-4">
                <p className="text-[12px] text-[var(--aw-ink-secondary)]">48h 内过期</p>
                <p
                  className={`aw-display text-[26px] font-semibold tabular-nums mt-1 ${
                    (summary?.expiring_48h_credits ?? 0) > 0
                      ? "text-amber-600 dark:text-amber-400"
                      : ""
                  }`}
                >
                  {summary?.expiring_48h_credits ?? 0}
                </p>
              </div>
              <div className="aw-surface p-4">
                <p className="text-[12px] text-[var(--aw-ink-secondary)]">旅行中</p>
                <p className="aw-display text-[26px] font-semibold tabular-nums mt-1">
                  {summary?.traveling_accounts ?? 0}
                </p>
              </div>
              <div className="aw-surface p-4">
                <p className="text-[12px] text-[var(--aw-ink-secondary)]">凭据异常</p>
                <p
                  className={`aw-display text-[26px] font-semibold tabular-nums mt-1 ${
                    (summary?.abnormal_accounts ?? 0) > 0 ? "text-red-500" : ""
                  }`}
                >
                  {summary?.abnormal_accounts ?? 0}
                </p>
              </div>
            </div>

            {batchMsg && (
              <div className="aw-surface px-4 py-3 text-[13px] text-[var(--aw-link)]">
                {batchMsg}
              </div>
            )}

            {clients && (
              <LocalClientsPanel
                status={clients}
                busy={clientBusy}
                onImport={(target) => handleClientAction(() => importLocalClient(target))}
                onRollback={(target) => handleClientAction(() => rollbackClient(target))}
              />
            )}

            {/* 筛选栏 + 账号列表 */}
            <section className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="aw-display text-[20px] font-semibold">账号列表</h2>
                <div className="flex flex-wrap items-center gap-2.5">
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-[var(--aw-ink-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={keyword}
                      onChange={(e) => setKeyword(e.target.value)}
                      placeholder="搜索别名或分组"
                      className="aw-input pl-8 pr-3 py-1.5 text-[13px] w-44"
                    />
                  </div>
                  <select
                    value={groupFilter}
                    onChange={(e) => setGroupFilter(e.target.value)}
                    className="aw-input px-3 py-1.5 text-[13px]"
                  >
                    <option value="">全部分组</option>
                    {groups.map((g) => (
                      <option key={g} value={g}>
                        {g}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="aw-card overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[13px]">
                    <thead>
                      <tr className="border-b border-[var(--aw-border-subtle)] text-[12px] text-[var(--aw-ink-secondary)]">
                        <th className="py-3.5 px-5 font-medium">账号</th>
                        <th className="py-3.5 px-4 font-medium">状态</th>
                        <th className="py-3.5 px-4 font-medium">今日签到</th>
                        <th className="py-3.5 px-4 font-medium">连签</th>
                        <th className="py-3.5 px-4 font-medium">可用积分</th>
                        <th className="py-3.5 px-4 font-medium">48h 内过期</th>
                        <th className="py-3.5 px-4 font-medium">派猫猫旅行</th>
                        <th className="py-3.5 px-5 font-medium text-right">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--aw-border-subtle)]">
                      {filteredAccounts.length === 0 ? (
                        <tr>
                          <td
                            colSpan={8}
                            className="py-16 text-center text-[14px] text-[var(--aw-ink-secondary)]"
                          >
                            还没有绑定 WorkBuddy 账号，点击右上角「添加账号」即可一键授权接入。
                          </td>
                        </tr>
                      ) : (
                        filteredAccounts.map((acc) => {
                          const snap = acc.snapshot;
                          const travel = snap?.travel;
                          const isBusy = busyId === acc.id;
                          const availCredits = snap?.available_credits ?? snap?.total_credits;
                          return (
                            <tr
                              key={acc.id}
                              className="hover:bg-[var(--aw-bg-alt)]/60 transition"
                            >
                              <td className="py-4 px-5">
                                <button
                                  type="button"
                                  onClick={() => setDrawerAccount(acc)}
                                  className="text-left group inline-flex items-center gap-1.5"
                                >
                                  <div>
                                    <div className="font-semibold text-[14px] text-[var(--aw-ink)] group-hover:text-[var(--aw-link)] transition">
                                      {acc.alias}
                                    </div>
                                    <div className="text-[11px] text-[var(--aw-ink-muted)] mt-0.5">
                                      {acc.group_tag || "默认分组"} · {acc.auth_channel.toUpperCase()}
                                    </div>
                                  </div>
                                  <ChevronRight className="w-3.5 h-3.5 text-[var(--aw-ink-muted)] opacity-0 group-hover:opacity-100 transition" />
                                </button>
                              </td>
                              <td className="py-4 px-4">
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
                              <td className="py-4 px-4">
                                {snap?.today_checked_in ? (
                                  <span className="text-emerald-600 dark:text-emerald-400 font-medium">
                                    已签到
                                  </span>
                                ) : (
                                  <span className="text-amber-600 dark:text-amber-400 font-medium">
                                    未签到
                                  </span>
                                )}
                              </td>
                              <td className="py-4 px-4 tabular-nums text-[var(--aw-ink-secondary)]">
                                {snap?.streak_days ?? "-"} 天
                              </td>
                              <td className="py-4 px-4 tabular-nums">
                                <div className="font-semibold text-[14px] text-[var(--aw-ink)]">
                                  {availCredits ?? "-"}
                                </div>
                              </td>
                              <td className="py-4 px-4 tabular-nums">
                                {!snap?.expiring_48h_available ? (
                                  <span className="text-[var(--aw-ink-muted)]">-</span>
                                ) : (snap.expiring_48h_credits ?? 0) > 0 ? (
                                  <span className="font-semibold text-amber-600 dark:text-amber-400">
                                    {snap.expiring_48h_credits}
                                  </span>
                                ) : (
                                  <span className="text-[var(--aw-ink-muted)]">0</span>
                                )}
                              </td>
                              <td className="py-4 px-4 tabular-nums">
                                {!travel?.available ? (
                                  <span className="text-[var(--aw-ink-muted)]">-</span>
                                ) : travel.state === "traveling" ? (
                                  <span className="text-[var(--aw-ink)]">
                                    {travel.location_name || "旅行中"} ·{" "}
                                    <span className="text-[var(--aw-ink-secondary)]">
                                      {formatCountdown(travel.arrive_at, nowSec)}
                                    </span>
                                  </span>
                                ) : travel.state === "arrived" ? (
                                  <span className="text-emerald-600 dark:text-emerald-400 font-medium">
                                    已到达（+{travel.reward_credit ?? "?"} 待领）
                                  </span>
                                ) : (
                                  <span className="text-[var(--aw-ink-secondary)]">
                                    {travel.daily_limit_reached ? "今日已达上限" : "空闲"}
                                  </span>
                                )}
                              </td>
                              <td className="py-4 px-5">
                                <div className="flex items-center justify-end gap-1">
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRunAccount(acc.id, "refresh")}
                                    title="刷新状态"
                                    className="p-2 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] hover:text-[var(--aw-ink)] disabled:opacity-40 transition"
                                  >
                                    <RefreshCw className={`w-3.5 h-3.5 ${isBusy ? "animate-spin" : ""}`} />
                                  </button>
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRunAccount(acc.id, "all")}
                                    title="立即签到并执行旅行闭环"
                                    className="p-2 rounded-full text-[var(--aw-blue)] hover:bg-[var(--aw-bg-alt)] disabled:opacity-40 transition"
                                  >
                                    <Play className="w-3.5 h-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => handleRunAccount(acc.id, "travel")}
                                    title="仅执行派猫猫旅行"
                                    className="p-2 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] hover:text-[var(--aw-ink)] disabled:opacity-40 transition"
                                  >
                                    <Compass className="w-3.5 h-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setModalAccount(acc)}
                                    title="编辑或重新授权"
                                    className="p-2 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] hover:text-[var(--aw-ink)] transition"
                                  >
                                    <Edit3 className="w-3.5 h-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleDeleteAccount(acc)}
                                    title="删除账号"
                                    className="p-2 rounded-full text-[var(--aw-ink-muted)] hover:bg-red-500/10 hover:text-red-500 transition"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                                {isDesktop && (
                                  <div className="flex justify-end gap-1.5 mt-1.5">
                                    {(Object.keys(CLIENT_LABEL) as ClientTarget[]).map((target) => (
                                      <button
                                        key={target}
                                        type="button"
                                        disabled={clientBusy || acc.auth_channel !== "rt"}
                                        onClick={() => handleClientAction(switchTo(acc, target))}
                                        title={
                                          acc.auth_channel === "rt"
                                            ? `把本机 ${CLIENT_LABEL[target]} 切换为该账号`
                                            : "网页会话账号没有 Refresh Token，不支持切换到本机客户端"
                                        }
                                        className="whitespace-nowrap px-2.5 py-1 rounded-full border border-[var(--aw-border-subtle)] text-[11px] text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)] disabled:opacity-40 disabled:hover:text-[var(--aw-ink-secondary)] transition"
                                      >
                                        切到 {CLIENT_LABEL[target]}
                                      </button>
                                    ))}
                                  </div>
                                )}
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          </div>
        )}
      </main>

      <footer className="border-t border-[var(--aw-border-subtle)] py-5">
        <div className="max-w-[1080px] mx-auto px-5 flex items-center justify-between text-[12px] text-[var(--aw-ink-muted)]">
          <span>WorkBuddy Multi-Account Console</span>
          <span>凭据全量加密存储</span>
        </div>
      </footer>

      {modalAccount !== undefined && (
        <AccountModal
          account={modalAccount}
          onClose={() => setModalAccount(undefined)}
          onSaved={() => loadDashboard().catch(() => {})}
        />
      )}

      <AccountDrawer
        account={drawerAccount}
        onClose={() => setDrawerAccount(null)}
      />

      <CoffeeSupport open={coffeeOpen} onClose={() => setCoffeeOpen(false)} />
    </div>
  );
}
