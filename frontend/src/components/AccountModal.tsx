import React, { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Copy, ExternalLink, Loader2, X } from "lucide-react";
import { apiRequest } from "../api";
import { openExternal } from "../desktop";
import type { WbAccount } from "../types";

interface AccountModalProps {
  account: WbAccount | null;
  onClose: () => void;
  onSaved: () => void;
}

export const AccountModal: React.FC<AccountModalProps> = ({
  account,
  onClose,
  onSaved,
}) => {
  const isEdit = account !== null;
  const [alias, setAlias] = useState(account?.alias || "");
  const [groupTag, setGroupTag] = useState(account?.group_tag || "");
  const [travelAuto, setTravelAuto] = useState(account ? account.travel_auto : true);
  const [preferredLoc, setPreferredLoc] = useState<string>(
    account?.preferred_location_id ? String(account.preferred_location_id) : ""
  );

  // 官方一键 OAuth 登录状态
  const [oauthState, setOauthState] = useState<string | null>(null);
  const [oauthUrl, setOauthUrl] = useState<string | null>(null);
  const [oauthPolling, setOauthPolling] = useState(false);
  const [copiedUrl, setCopiedUrl] = useState(false);
  const pollTimerRef = useRef<number | null>(null);
  const pollingActiveRef = useRef(false);
  const formRef = useRef({ alias, groupTag, travelAuto, preferredLoc });

  useEffect(() => {
    formRef.current = { alias, groupTag, travelAuto, preferredLoc };
  }, [alias, groupTag, travelAuto, preferredLoc]);

  // 高级手动导入折叠区
  const [showManual, setShowManual] = useState(false);
  const [manualChannel, setManualChannel] = useState<"rt" | "web">(account?.auth_channel || "web");
  const [rawCredential, setRawCredential] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      pollingActiveRef.current = false;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
      }
    };
  }, []);

  const stopPolling = () => {
    pollingActiveRef.current = false;
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setOauthPolling(false);
  };

  const startOAuthFlow = async () => {
    if (!formRef.current.alias.trim()) {
      setError("请先填写账号别名（例如：主号、小号1）");
      return;
    }
    setError(null);
    setStatusMsg("正在生成 WorkBuddy 官方授权链接...");
    stopPolling();
    try {
      const res = await apiRequest<{ state: string; auth_url: string }>(
        "/api/accounts/oauth/start",
        { method: "POST" }
      );
      setOauthState(res.state);
      setOauthUrl(res.auth_url);
      setOauthPolling(true);
      pollingActiveRef.current = true;
      setStatusMsg("已打开官方登录页，请在页面中完成扫码或登录，成功后将自动绑定（有效期 5 分钟）。");
      await openExternal(res.auth_url);

      const deadline = Date.now() + 5 * 60 * 1000;
      const pollOnce = async () => {
        if (!pollingActiveRef.current) return;
        if (Date.now() > deadline) {
          stopPolling();
          setError("授权等待已超时（5 分钟），请重新点击生成登录链接。");
          setStatusMsg(null);
          return;
        }
        const cur = formRef.current;
        try {
          const pollRes = await apiRequest<{
            status: "pending" | "completed" | "failed";
            message?: string;
          }>("/api/accounts/oauth/poll", {
            method: "POST",
            body: JSON.stringify({
              state: res.state,
              alias: cur.alias.trim() || "WorkBuddy账号",
              group_tag: cur.groupTag.trim(),
              travel_auto: cur.travelAuto,
              preferred_location_id: cur.preferredLoc ? Number(cur.preferredLoc) : null,
              update_account_id: isEdit && account ? account.id : null,
            }),
          });
          if (!pollingActiveRef.current) return;
          if (pollRes.status === "completed") {
            stopPolling();
            onSaved();
            onClose();
            return;
          }
          if (pollRes.status === "failed") {
            stopPolling();
            setError(pollRes.message || "官方授权失败，请重试");
            setStatusMsg(null);
            return;
          }
          pollTimerRef.current = window.setTimeout(pollOnce, 2000);
        } catch (err) {
          stopPolling();
          setError(err instanceof Error ? err.message : "轮询授权状态失败");
          setStatusMsg(null);
        }
      };
      pollTimerRef.current = window.setTimeout(pollOnce, 2000);
    } catch (err) {
      setStatusMsg(null);
      setError(err instanceof Error ? err.message : "生成授权链接失败");
    }
  };

  const copyOAuthUrl = async () => {
    if (!oauthUrl) return;
    await navigator.clipboard.writeText(oauthUrl);
    setCopiedUrl(true);
    setTimeout(() => setCopiedUrl(false), 1800);
  };

  const handleManualSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (isEdit && account) {
        const body: Record<string, unknown> = {
          alias: alias.trim(),
          group_tag: groupTag.trim(),
          travel_auto: travelAuto,
        };
        if (preferredLoc === "") {
          body.clear_preferred_location = true;
        } else {
          body.preferred_location_id = Number(preferredLoc);
        }
        if (rawCredential.trim()) {
          body.raw_credential = rawCredential.trim();
        }
        await apiRequest(`/api/accounts/${account.id}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        });
      } else {
        await apiRequest("/api/accounts", {
          method: "POST",
          body: JSON.stringify({
            alias: alias.trim(),
            group_tag: groupTag.trim(),
            auth_channel: manualChannel,
            raw_credential: rawCredential.trim(),
            travel_auto: travelAuto,
            preferred_location_id: preferredLoc ? Number(preferredLoc) : null,
          }),
        });
      }
      onSaved();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm p-4">
      <div className="w-full max-w-[540px] rounded-[20px] bg-[var(--aw-bg-elevated)] border border-[var(--aw-border-subtle)] shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-6 py-5 border-b border-[var(--aw-border-subtle)]">
          <div>
            <h2 className="aw-display text-[19px] font-semibold text-[var(--aw-ink)]">
              {isEdit ? `管理账号 · ${account?.alias}` : "添加 WorkBuddy 账号"}
            </h2>
            <p className="text-[13px] text-[var(--aw-ink-secondary)] mt-0.5">
              推荐使用官方一键登录，自动获取长效续期令牌
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              stopPolling();
              onClose();
            }}
            className="p-2 rounded-full text-[var(--aw-ink-secondary)] hover:bg-[var(--aw-bg-alt)] transition"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 space-y-5 max-h-[82vh] overflow-y-auto">
          {/* 基本信息 */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
            <div>
              <label className="block text-[12px] font-medium text-[var(--aw-ink-secondary)] mb-1.5">
                账号别名
              </label>
              <input
                type="text"
                required
                value={alias}
                onChange={(e) => setAlias(e.target.value)}
                placeholder="例如：主号 / 备用号"
                className="aw-input w-full px-3.5 py-2.5 text-[14px]"
              />
            </div>
            <div>
              <label className="block text-[12px] font-medium text-[var(--aw-ink-secondary)] mb-1.5">
                分组标签（可选）
              </label>
              <input
                type="text"
                value={groupTag}
                onChange={(e) => setGroupTag(e.target.value)}
                placeholder="例如：主力 / 日常"
                className="aw-input w-full px-3.5 py-2.5 text-[14px]"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 items-center">
            <label className="flex items-center gap-2.5 text-[14px] text-[var(--aw-ink)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={travelAuto}
                onChange={(e) => setTravelAuto(e.target.checked)}
                className="w-4 h-4 rounded accent-[var(--aw-blue)]"
              />
              开启派猫猫自动旅行闭环
            </label>
            <select
              value={preferredLoc}
              onChange={(e) => setPreferredLoc(e.target.value)}
              className="aw-input w-full px-3 py-2 text-[13px]"
            >
              <option value="">旅行地点：随机（收益一致）</option>
              <option value="1">1 - 咖啡馆</option>
              <option value="2">2 - 商场店铺</option>
              <option value="3">3 - 健身房</option>
              <option value="4">4 - 古镇客栈</option>
            </select>
          </div>

          {/* 方式一：官方一键登录（推荐） */}
          <div className="aw-surface p-5 space-y-3.5">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-[14px] font-semibold text-[var(--aw-ink)]">
                  官方一键登录授权（推荐）
                </p>
                <p className="text-[12px] text-[var(--aw-ink-secondary)] mt-0.5">
                  无需复制 cURL，登录多账号时可复制链接在无痕窗口打开
                </p>
              </div>
              {oauthPolling && <Loader2 className="w-4 h-4 animate-spin text-[var(--aw-blue)]" />}
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={startOAuthFlow}
                className="aw-pill-primary inline-flex items-center gap-2 px-5 py-2.5 text-[14px] font-medium"
              >
                <ExternalLink className="w-4 h-4" />
                {oauthPolling
                  ? "重新生成登录链接"
                  : isEdit
                    ? "重新一键授权更新凭据"
                    : "打开 WorkBuddy 官方登录页"}
              </button>

              {oauthUrl && (
                <button
                  type="button"
                  onClick={copyOAuthUrl}
                  className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-full bg-[var(--aw-bg-elevated)] border border-[var(--aw-border-subtle)] text-[13px] text-[var(--aw-ink)] hover:opacity-80 transition"
                >
                  {copiedUrl ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                  {copiedUrl ? "已复制链接" : "复制授权链接（无痕窗口登录多号）"}
                </button>
              )}
            </div>

            {statusMsg && (
              <p className="text-[12px] text-[var(--aw-link)] leading-relaxed">
                {statusMsg}
                {oauthState ? ` (会话 ${oauthState.slice(0, 8)})` : ""}
              </p>
            )}
          </div>

          {error && (
            <div className="px-4 py-3 rounded-xl bg-red-500/10 text-red-600 dark:text-red-400 text-[13px]">
              {error}
            </div>
          )}

          {/* 编辑模式下允许仅保存基本信息 */}
          {isEdit && !showManual && (
            <div className="flex justify-end gap-2.5">
              <button
                type="button"
                onClick={() => {
                  stopPolling();
                  onClose();
                }}
                className="aw-pill-secondary px-4 py-2 text-[13px] font-medium"
              >
                取消
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={handleManualSubmit}
                className="aw-pill-primary px-5 py-2 text-[13px] font-medium"
              >
                {loading ? "保存中..." : "仅保存基本设置"}
              </button>
            </div>
          )}

          {/* 方式二：折叠高级手动导入 */}
          <div className="pt-2 border-t border-[var(--aw-border-subtle)]">
            <button
              type="button"
              onClick={() => setShowManual((v) => !v)}
              className="flex items-center gap-1.5 text-[13px] font-medium text-[var(--aw-ink-secondary)] hover:text-[var(--aw-ink)] transition"
            >
              <ChevronDown
                className={`w-4 h-4 transition-transform ${showManual ? "rotate-180" : ""}`}
              />
              高级：手动粘贴 Copy as cURL 或 Refresh Token
            </button>

            {showManual && (
              <form onSubmit={handleManualSubmit} className="mt-4 space-y-3.5">
                {!isEdit && (
                  <div className="grid grid-cols-2 p-1 rounded-full bg-[var(--aw-bg-alt)]">
                    <button
                      type="button"
                      onClick={() => setManualChannel("web")}
                      className={`py-1.5 text-[12px] font-medium rounded-full transition ${
                        manualChannel === "web"
                          ? "bg-[var(--aw-bg-elevated)] text-[var(--aw-ink)] shadow-sm"
                          : "text-[var(--aw-ink-secondary)]"
                      }`}
                    >
                      网页会话（cURL / WBAUTH1）
                    </button>
                    <button
                      type="button"
                      onClick={() => setManualChannel("rt")}
                      className={`py-1.5 text-[12px] font-medium rounded-full transition ${
                        manualChannel === "rt"
                          ? "bg-[var(--aw-bg-elevated)] text-[var(--aw-ink)] shadow-sm"
                          : "text-[var(--aw-ink-secondary)]"
                      }`}
                    >
                      Refresh Token
                    </button>
                  </div>
                )}

                <textarea
                  rows={3}
                  required={!isEdit}
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  value={rawCredential}
                  onChange={(e) => setRawCredential(e.target.value)}
                  placeholder={
                    manualChannel === "rt"
                      ? "粘贴长效 Refresh Token (eyJ...)"
                      : "粘贴开发者工具 Copy as cURL 或 WBAUTH1: 授权码"
                  }
                  className="aw-input w-full px-3.5 py-2.5 text-[12px] font-mono"
                />

                <div className="flex justify-end gap-2.5">
                  <button
                    type="button"
                    onClick={() => {
                      stopPolling();
                      onClose();
                    }}
                    className="aw-pill-secondary px-4 py-2 text-[13px] font-medium"
                  >
                    取消
                  </button>
                  <button
                    type="submit"
                    disabled={loading}
                    className="aw-pill-primary px-5 py-2 text-[13px] font-medium disabled:opacity-50"
                  >
                    {loading ? "校验中..." : "校验并保存"}
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
