import { apiBase, isDesktop, isLocalMode, tokenStorageKey } from "./desktop";
import type { PanelUser } from "./types";

export function getStoredToken(): string | null {
  return localStorage.getItem(tokenStorageKey());
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(tokenStorageKey(), token);
  } else {
    localStorage.removeItem(tokenStorageKey());
  }
}

async function send(path: string, options: RequestInit): Promise<Response> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  try {
    return await fetch(apiBase() + path, { ...options, headers });
  } catch (err) {
    if (!isDesktop) throw err;
    throw new Error(
      isLocalMode()
        ? "本地服务暂时不可用，请稍后重试"
        : "无法连接远端服务器。请检查地址，并确认服务端已设置 CORS_ORIGINS=tauri://localhost"
    );
  }
}

/** 桌面本地模式免登：向内置服务换取本机管理员令牌。 */
export async function localLogin(): Promise<PanelUser> {
  const res = await apiRequest<{ token: string; user: PanelUser }>("/api/auth/local-bootstrap", {
    method: "POST",
  });
  setStoredToken(res.token);
  return res.user;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  let resp = await send(path, options);
  if (resp.status === 401 && isLocalMode() && path !== "/api/auth/local-bootstrap") {
    // 应用常驻超过令牌有效期时自动续签
    await localLogin();
    resp = await send(path, options);
  }
  const text = await resp.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }

  if (!resp.ok) {
    const errObj = data as { detail?: string } | null;
    // 切号接口的 401 也可能表示上游 RT 失效，不能据此清除面板登录态
    const keepToken = path.startsWith("/api/auth/login") || path.endsWith("/desktop-auth-bundle");
    if (resp.status === 401 && !keepToken) {
      setStoredToken(null);
    }
    throw new Error(errObj?.detail || `请求失败（HTTP ${resp.status}）`);
  }
  return data as T;
}
