import React, { useState } from "react";
import { saveDesktopConfig } from "../desktop";
import { errorText } from "../localClients";
import type { DesktopConfig } from "../types";

interface DesktopSettingsProps {
  config: DesktopConfig;
  onSaved: (config: DesktopConfig) => void;
}

const MODES = [
  { value: "local", label: "本地模式", hint: "数据保存在这台 Mac，应用常驻菜单栏时自动签到。" },
  { value: "remote", label: "远端服务器", hint: "连接你部署的 workbuddy-auto，本机的定时签到会停止。" },
] as const;

/** 桌面端专属设置：运行模式、切号时是否自动重启、开机自启。 */
export const DesktopSettings: React.FC<DesktopSettingsProps> = ({ config, onSaved }) => {
  const [form, setForm] = useState(config);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMsg(null);
    try {
      const { local_api_base: _, ...input } = form;
      const saved = await saveDesktopConfig(input);
      if (saved.mode !== config.mode || saved.remote_url !== config.remote_url) {
        // 数据源已变更，整页重载以清空旧数据
        window.location.reload();
        return;
      }
      setForm(saved);
      onSaved(saved);
      setMsg("桌面端设置已保存");
    } catch (err) {
      setMsg(errorText(err, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={handleSave} className="aw-card p-6 space-y-5 mb-8">
      <div className="flex items-center justify-between gap-4">
        <h2 className="text-[17px] font-semibold">桌面端</h2>
        <button
          type="submit"
          disabled={saving}
          className="aw-pill-primary px-5 py-2 text-[13px] font-medium disabled:opacity-50"
        >
          {saving ? "保存中..." : "保存桌面端设置"}
        </button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {MODES.map((m) => (
          <label key={m.value} className="aw-surface p-4 flex gap-3 cursor-pointer">
            <input
              type="radio"
              name="desktop-mode"
              checked={form.mode === m.value}
              onChange={() => setForm({ ...form, mode: m.value })}
              className="mt-1 accent-[var(--aw-blue)]"
            />
            <span>
              <span className="block text-[14px] font-medium">{m.label}</span>
              <span className="block text-[12px] text-[var(--aw-ink-secondary)] mt-0.5">{m.hint}</span>
            </span>
          </label>
        ))}
      </div>

      {form.mode === "remote" && (
        <div>
          <label
            htmlFor="desktop-remote-url"
            className="block text-[12px] font-medium text-[var(--aw-ink-secondary)] mb-1.5"
          >
            服务器地址（需 HTTPS，且服务端已设置 CORS_ORIGINS=tauri://localhost）
          </label>
          <input
            id="desktop-remote-url"
            type="text"
            required
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={form.remote_url}
            onChange={(e) => setForm({ ...form, remote_url: e.target.value })}
            placeholder="https://wb.example.com"
            className="aw-input w-full px-3.5 py-2 text-[14px]"
          />
        </div>
      )}

      <div className="flex flex-wrap gap-x-8 gap-y-3">
        <label className="flex items-center gap-2.5 text-[14px] cursor-pointer">
          <input
            type="checkbox"
            checked={form.auto_restart_workbuddy}
            onChange={(e) => setForm({ ...form, auto_restart_workbuddy: e.target.checked })}
            className="w-4 h-4 accent-[var(--aw-blue)]"
          />
          切号时直接重启 WorkBuddy，不再确认
        </label>
        <label className="flex items-center gap-2.5 text-[14px] cursor-pointer">
          <input
            type="checkbox"
            checked={form.launch_at_login}
            onChange={(e) => setForm({ ...form, launch_at_login: e.target.checked })}
            className="w-4 h-4 accent-[var(--aw-blue)]"
          />
          开机自启（只驻留菜单栏）
        </label>
      </div>

      {msg && <p className="text-[13px] text-[var(--aw-link)]">{msg}</p>}
    </form>
  );
};
