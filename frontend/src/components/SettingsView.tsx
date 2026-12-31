import React, { useEffect, useState } from "react";
import { apiRequest } from "../api";
import { isLocalMode } from "../desktop";
import type { UserSettingsData } from "../types";

const CHANNEL_META: {
  key: string;
  label: string;
  fields: { name: string; label: string; placeholder: string }[];
}[] = [
  {
    key: "feishu",
    label: "飞书机器人",
    fields: [
      { name: "webhook", label: "Webhook URL", placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/..." },
      { name: "secret", label: "加签密钥（可选）", placeholder: "留空或填写签名密钥" },
    ],
  },
  {
    key: "dingtalk",
    label: "钉钉机器人",
    fields: [
      { name: "webhook", label: "Webhook URL", placeholder: "https://oapi.dingtalk.com/robot/send?access_token=..." },
      { name: "secret", label: "加签密钥（可选）", placeholder: "SEC..." },
    ],
  },
  {
    key: "wecom",
    label: "企业微信机器人",
    fields: [
      { name: "webhook", label: "Webhook URL", placeholder: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." },
      { name: "secret", label: "加签密钥（可选）", placeholder: "可选" },
    ],
  },
  {
    key: "telegram",
    label: "Telegram Bot",
    fields: [
      { name: "bot_token", label: "Bot Token", placeholder: "123456:ABC-DEF..." },
      { name: "chat_id", label: "Chat ID", placeholder: "-100123456789" },
    ],
  },
  {
    key: "bark",
    label: "Bark (iOS)",
    fields: [
      { name: "device_key", label: "Device Key", placeholder: "你的 Bark Key" },
      { name: "server", label: "服务器地址（可选）", placeholder: "https://api.day.app" },
    ],
  },
  {
    key: "webhook",
    label: "通用 Webhook",
    fields: [
      { name: "url", label: "请求 URL", placeholder: "https://your-endpoint.example.com/hook" },
      { name: "payload_template", label: "JSON 模板（可选）", placeholder: '{"title":"{title}","content":"{content}"}' },
    ],
  },
];

export const SettingsView: React.FC = () => {
  const [data, setData] = useState<UserSettingsData>({
    daily_checkin_time: "09:00",
    notify_on_summary: true,
    notify_on_error: true,
    channels: {},
  });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const [oldPw, setOldPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [pwMsg, setPwMsg] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<UserSettingsData>("/api/settings")
      .then((res) => setData(res))
      .finally(() => setLoading(false));
  }, []);

  const updateChannelField = (chKey: string, field: string, value: unknown) => {
    setData((prev) => ({
      ...prev,
      channels: {
        ...prev.channels,
        [chKey]: {
          ...(prev.channels[chKey] || {}),
          [field]: value,
        },
      },
    }));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMsg(null);
    try {
      const updated = await apiRequest<UserSettingsData>("/api/settings", {
        method: "PUT",
        body: JSON.stringify(data),
      });
      setData(updated);
      setMsg("调度与推送配置已加密保存");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleTestPush = async () => {
    setTesting(true);
    setMsg(null);
    try {
      const res = await apiRequest<{
        results: { channel: string; status: string; detail: string }[];
      }>("/api/settings/push-test", {
        method: "POST",
        body: JSON.stringify({}),
      });
      const summary = res.results
        .map((r) => `${r.channel}: ${r.status} (${r.detail})`)
        .join(" | ");
      setMsg("测试结果：" + summary);
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "测试失败");
    } finally {
      setTesting(false);
    }
  };

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwMsg(null);
    try {
      await apiRequest("/api/auth/password", {
        method: "PUT",
        body: JSON.stringify({ old_password: oldPw, new_password: newPw }),
      });
      setOldPw("");
      setNewPw("");
      setPwMsg("登录密码已更新");
    } catch (err) {
      setPwMsg(err instanceof Error ? err.message : "修改失败");
    }
  };

  if (loading) {
    return <div className="text-[14px] text-[var(--aw-ink-secondary)] py-12">加载设置中...</div>;
  }

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="aw-display text-[32px] font-semibold leading-tight">推送与调度</h1>
          <p className="text-[15px] text-[var(--aw-ink-secondary)] mt-1">
            配置你的每日自动签到时间与独立消息推送渠道，敏感密钥加密存储。
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={handleTestPush}
            disabled={testing}
            className="aw-pill-secondary px-4 py-2 text-[13px] font-medium"
          >
            {testing ? "发送中..." : "测试已启用渠道"}
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="aw-pill-primary px-5 py-2 text-[13px] font-medium"
          >
            {saving ? "保存中..." : "保存配置"}
          </button>
        </div>
      </div>

      {msg && (
        <div className="aw-surface px-4 py-3 text-[13px] text-[var(--aw-link)]">
          {msg}
        </div>
      )}

      <form onSubmit={handleSave} className="space-y-6">
        <div className="aw-surface p-5 grid grid-cols-1 sm:grid-cols-3 gap-5 items-center">
          <div>
            <label className="block text-[12px] font-medium text-[var(--aw-ink-secondary)] mb-1.5">
              每日自动签到时间 (HH:MM)
            </label>
            <input
              type="time"
              value={data.daily_checkin_time}
              onChange={(e) => setData({ ...data, daily_checkin_time: e.target.value })}
              className="aw-input w-full px-3.5 py-2 text-[14px]"
            />
          </div>
          <label className="flex items-center gap-2.5 text-[14px] cursor-pointer pt-4 sm:pt-5">
            <input
              type="checkbox"
              checked={data.notify_on_summary}
              onChange={(e) => setData({ ...data, notify_on_summary: e.target.checked })}
              className="w-4 h-4 accent-[var(--aw-blue)]"
            />
            发送每日签到汇总通知
          </label>
          <label className="flex items-center gap-2.5 text-[14px] cursor-pointer pt-2 sm:pt-5">
            <input
              type="checkbox"
              checked={data.notify_on_error}
              onChange={(e) => setData({ ...data, notify_on_error: e.target.checked })}
              className="w-4 h-4 accent-[var(--aw-blue)]"
            />
            发送凭据失效单次告警
          </label>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {CHANNEL_META.map((ch) => {
            const cfg = (data.channels[ch.key] || {}) as Record<string, unknown>;
            const enabled = Boolean(cfg.enabled);
            return (
              <div key={ch.key} className="aw-card p-5 space-y-3.5">
                <div className="flex items-center justify-between">
                  <span className="text-[15px] font-semibold text-[var(--aw-ink)]">
                    {ch.label}
                  </span>
                  <label className="inline-flex items-center gap-2 text-[13px] text-[var(--aw-ink-secondary)] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={enabled}
                      onChange={(e) => updateChannelField(ch.key, "enabled", e.target.checked)}
                      className="w-4 h-4 accent-[var(--aw-blue)]"
                    />
                    启用
                  </label>
                </div>
                {ch.fields.map((f) => (
                  <div key={f.name}>
                    <label className="block text-[12px] text-[var(--aw-ink-secondary)] mb-1">
                      {f.label}
                    </label>
                    <input
                      type="text"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      value={String(cfg[f.name] || "")}
                      onChange={(e) => updateChannelField(ch.key, f.name, e.target.value)}
                      placeholder={f.placeholder}
                      className="aw-input w-full px-3 py-2 text-[13px] font-mono"
                    />
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </form>

      {/* 桌面本地模式免登，没有可修改的密码 */}
      {!isLocalMode() && (
        <form onSubmit={handlePasswordChange} className="aw-card p-6 space-y-4">
          <h2 className="text-[16px] font-semibold text-[var(--aw-ink)]">修改面板登录密码</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <input
              type="password"
              required
              value={oldPw}
              onChange={(e) => setOldPw(e.target.value)}
              placeholder="原密码"
              className="aw-input px-3.5 py-2.5 text-[14px]"
            />
            <input
              type="password"
              required
              minLength={8}
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              placeholder="新密码（至少 8 位）"
              className="aw-input px-3.5 py-2.5 text-[14px]"
            />
          </div>
          {pwMsg && <p className="text-[13px] text-[var(--aw-link)]">{pwMsg}</p>}
          <button type="submit" className="aw-pill-secondary px-5 py-2 text-[13px] font-medium">
            更新密码
          </button>
        </form>
      )}
    </div>
  );
};
