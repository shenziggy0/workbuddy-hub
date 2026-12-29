import React, { useState } from "react";
import { apiRequest, setStoredToken } from "../api";
import type { PanelUser } from "../types";

interface AuthPageProps {
  initialized: boolean;
  onSuccess: (user: PanelUser) => void;
}

export const AuthPage: React.FC<AuthPageProps> = ({ initialized, onSuccess }) => {
  const [mode, setMode] = useState<"login" | "register">(initialized ? "login" : "register");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const path = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const payload =
        mode === "login"
          ? { username, password }
          : {
              username,
              password,
              invite_code: initialized ? inviteCode : undefined,
            };
      const res = await apiRequest<{ token: string; user: PanelUser }>(path, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setStoredToken(res.token);
      onSuccess(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col items-center justify-center px-6 py-12 bg-[var(--aw-bg)]">
      <div className="w-full max-w-[420px]">
        <div className="mb-8">
          <p className="text-[13px] font-medium text-[var(--aw-ink-secondary)] mb-2">
            WorkBuddy Console
          </p>
          <h1 className="aw-display text-[32px] font-semibold leading-tight text-[var(--aw-ink)]">
            {!initialized
              ? "创建首个管理员"
              : mode === "login"
                ? "登录控制台"
                : "受邀注册"}
          </h1>
          <p className="mt-2 text-[15px] leading-relaxed text-[var(--aw-ink-secondary)]">
            {!initialized
              ? "首次启动需要初始化超级管理员账号，用于后续签发邀请码。"
              : mode === "login"
                ? "管理名下多个 WorkBuddy 账号的自动签到、派猫猫旅行与过期提醒。"
                : "输入管理员签发的邀请码，创建你的独立托管空间。"}
          </p>
        </div>

        {initialized && (
          <div className="grid grid-cols-2 p-1 rounded-full bg-[var(--aw-bg-alt)] mb-6">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
              className={`py-2 text-[13px] font-medium rounded-full transition ${
                mode === "login"
                  ? "bg-[var(--aw-bg-elevated)] text-[var(--aw-ink)] shadow-sm"
                  : "text-[var(--aw-ink-secondary)]"
              }`}
            >
              登录
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("register");
                setError(null);
              }}
              className={`py-2 text-[13px] font-medium rounded-full transition ${
                mode === "register"
                  ? "bg-[var(--aw-bg-elevated)] text-[var(--aw-ink)] shadow-sm"
                  : "text-[var(--aw-ink-secondary)]"
              }`}
            >
              邀请码注册
            </button>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-[13px] font-medium text-[var(--aw-ink-secondary)] mb-1.5">
              用户名
            </label>
            <input
              type="text"
              required
              minLength={3}
              maxLength={32}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="3-32 位字母、数字或下划线"
              className="aw-input w-full px-4 py-3 text-[15px]"
            />
          </div>

          <div>
            <label className="block text-[13px] font-medium text-[var(--aw-ink-secondary)] mb-1.5">
              密码
            </label>
            <input
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="至少 8 位"
              className="aw-input w-full px-4 py-3 text-[15px]"
            />
          </div>

          {mode === "register" && initialized && (
            <div>
              <label className="block text-[13px] font-medium text-[var(--aw-ink-secondary)] mb-1.5">
                邀请码
              </label>
              <input
                type="text"
                required
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value)}
                placeholder="例如 WB-A1B2C3D4E5F6"
                className="aw-input w-full px-4 py-3 text-[15px] font-mono"
              />
            </div>
          )}

          {error && (
            <div className="px-4 py-3 rounded-xl bg-red-500/10 text-red-600 dark:text-red-400 text-[13px]">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="aw-pill-primary w-full py-3 text-[15px] font-medium disabled:opacity-50 mt-2"
          >
            {loading
              ? "正在处理..."
              : !initialized
                ? "初始化并进入看板"
                : mode === "login"
                  ? "继续"
                  : "创建账号"}
          </button>
        </form>
      </div>
    </div>
  );
};
