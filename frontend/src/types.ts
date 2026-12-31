export interface PanelUser {
  id: number;
  username: string;
  role: "admin" | "member";
  daily_checkin_time?: string;
}

export interface DashboardSummary {
  total_accounts: number;
  checked_in_today: number;
  unchecked_today: number;
  abnormal_accounts: number;
  total_credits: number;
  expiring_48h_credits: number;
  traveling_accounts: number;
}

export interface StreakTier {
  streak_days: number;
  credit: number;
  energy: number;
  makeup_card: number;
  lottery: number;
  type: string;
  remaining: number;
}

export interface TravelLocation {
  id: number;
  code: string;
  name: string;
  duration_min?: number;
  duration_max?: number;
  reward_min?: number;
  reward_max?: number;
}

export interface TravelSnapshot {
  available: boolean;
  state: string | null;
  state_text: string;
  location_name: string | null;
  reward_credit: number | null;
  arrive_at: number | null;
  server_now: number | null;
  remaining_seconds: number | null;
  remaining_text: string | null;
  daily_limit_reached: boolean | null;
  energy: number | null;
  locations: TravelLocation[];
}

export interface ExpiringCreditDetail {
  package_code: string;
  package_name: string;
  remain: number;
  expire_at: string;
  expire_ts: number;
}

export interface AccountSnapshot {
  total_credits: number | null;
  available_credits?: number | null;
  checkin_total_credits?: number | null;
  subscription_name?: string | null;
  expiring_48h_credits?: number | null;
  expiring_48h_available?: boolean;
  expiring_48h_details?: ExpiringCreditDetail[];
  streak_days: number | null;
  today_checked_in: boolean;
  checkin_dates_this_month: string[];
  checkin_dates_total: number;
  week_progress: boolean[];
  week_done: number | null;
  week_total: number | null;
  daily_credit: number | null;
  today_credit: number | null;
  next_streak_day: number | null;
  streak_gap: number | null;
  streak_schedule: StreakTier[];
  activity: {
    active: boolean | null;
    status: string;
    activity_name: string | null;
    start_time: string | null;
    end_time: string | null;
    remaining_days: number | null;
  };
  travel: TravelSnapshot;
}

export interface WbAccount {
  id: number;
  alias: string;
  group_tag: string;
  auth_channel: "rt" | "web";
  credential_masked: string;
  enabled: boolean;
  travel_auto: boolean;
  preferred_location_id: number | null;
  health_status: "healthy" | "auth_expired" | "error" | "unknown";
  last_error: string | null;
  snapshot: AccountSnapshot | null;
  next_travel_check_at: number | null;
  last_checkin_date: string | null;
  updated_at: string;
}

export interface TaskLogItem {
  id: number;
  trigger_source: "schedule" | "manual";
  task_type: "checkin" | "travel" | "refresh";
  result_status: "ok" | "skipped" | "failed";
  points_delta: number | null;
  message: string;
  created_at: string;
}

export interface UserSettingsData {
  daily_checkin_time: string;
  notify_on_summary: boolean;
  notify_on_error: boolean;
  channels: Record<string, Record<string, unknown>>;
}

export interface AdminUserItem {
  id: number;
  username: string;
  role: "admin" | "member";
  is_active: boolean;
  account_count: number;
  abnormal_count: number;
  created_at: string;
}

export interface InviteItem {
  id: number;
  code: string;
  used_by_username: string | null;
  used_at: string | null;
  expires_at: number | null;
  created_at: string;
}

export type ClientTarget = "workbuddy" | "codebuddy";

export const CLIENT_LABEL: Record<ClientTarget, string> = {
  workbuddy: "WorkBuddy",
  codebuddy: "CodeBuddy",
};

export interface DesktopConfig {
  mode: "local" | "remote";
  local_api_base: string;
  remote_url: string;
  auto_restart_workbuddy: boolean;
  launch_at_login: boolean;
}

export interface LocalClientStatus {
  installed: boolean;
  auth_file_exists: boolean;
  credential_readable: boolean;
  uid: string | null;
  nickname: string | null;
  expires_at: number | null;
  is_running: boolean;
  has_backup: boolean;
}

export type LocalClientsStatus = Record<ClientTarget, LocalClientStatus>;

/** 后端下发的认证包，前端只负责转交给桌面壳写入，不读取其中的令牌。 */
export type DesktopAuthBundle = Record<string, unknown>;
