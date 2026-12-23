export interface SegmentSpec {
  id: number;
  start: number;
  stop: number;
  len: number;
  pin?: number | null;
  name: string;
}

export interface ControllerProfile {
  id: number;
  host: string;
  name: string;
  version: string;
  led_count: number;
  fx_count: number;
  pal_count: number;
  latitude: number;
  longitude: number;
  timezone: string;
  segments: SegmentSpec[];
  effects: string[];
  fx_data?: string[];
  palettes: string[];
  palette_colors?: Record<string, any[]>;
  enabled: boolean;
  is_default: boolean;
  last_synced_at: string | null;
}

export interface ControllerStatus {
  online: boolean;
  error: string | null;
  profile: ControllerProfile;
  controllers?: ControllerProfile[];
  live_state: Record<string, any> | null;
  live_info: Record<string, any> | null;
}

export interface EffectRecord {
  id: number;
  name: string;
  source_type: string;
  source_url: string | null;
  payload: Record<string, any>;
  segment_mode: "mirror" | "custom" | "normalized";
  tags: string[];
  preview_colors: string[];
  created_at: string;
}

export interface CalendarEventRecord {
  id: number;
  feed_id: number;
  uid: string;
  summary: string;
  description: string;
  start_dt: string;
  end_dt: string;
  is_all_day: boolean;
  matched_effect_id: number | null;
  matched_effect_name: string | null;
  match_source: string | null;
}

export interface DayScheduleSummary {
  date: string;
  effect_id: number | null;
  effect_name: string | null;
  preview_colors: string[];
  source: string | null;
  trigger_type: "fixed_time" | "sunset" | "sunrise" | null;
  trigger_time_resolved: string | null;
  sunset_time: string | null;
  timed_events: CalendarEventRecord[];
  all_day_events: CalendarEventRecord[];
}

export interface ScheduleRuleRecord {
  id: number;
  rule_type: "date" | "date_range" | "day_of_week" | "holiday" | "default";
  start_date: string | null;
  end_date: string | null;
  days_of_week: number[];
  holiday_name: string | null;
  effect_id: number;
  effect_name: string | null;
  trigger_type: "fixed_time" | "sunset" | "sunrise";
  trigger_time: string | null;
  offset_minutes: number;
  brightness_override: number | null;
  priority: number;
  controller_id?: number | null;
  enabled: boolean;
  google_event_id?: string | null;
  google_calendar_id?: string | null;
  created_at: string;
}

export interface FeedRecord {
  id: number;
  name: string;
  feed_type: "google_calendar" | "holiday_ics" | "google_oauth";
  url: string;
  sync_interval_minutes: number;
  auto_map_keywords: Record<string, number>;
  match_titles_directly: boolean;
  google_calendar_id: string | null;
  two_way_sync: boolean;
  enabled: boolean;
  last_synced_at: string | null;
  created_at: string;
}

export interface GoogleOAuthStatus {
  configured: boolean;
  connected: boolean;
  account_email: string | null;
  client_id: string;
  has_client_secret: boolean;
  redirect_uri: string;
}

export interface GoogleCalendarListItem {
  id: string;
  summary: string;
  description: string;
  primary: boolean;
  access_role: string;
  background_color?: string | null;
  connected: boolean;
  feed_id: number | null;
  two_way_sync: boolean;
}

export function buildGoogleCalendarTemplateUrl(effectName: string, dateIso?: string): string {
  const params = new URLSearchParams({
    action: "TEMPLATE",
    text: effectName,
    details: `[wled: ${effectName}]\nScheduled from WLED Calendar`,
  });
  if (dateIso && /^\d{4}-\d{2}-\d{2}$/.test(dateIso)) {
    const startCompact = dateIso.replace(/-/g, "");
    const next = new Date(`${dateIso}T00:00:00`);
    next.setDate(next.getDate() + 1);
    const endCompact = `${next.getFullYear()}${String(next.getMonth() + 1).padStart(2, "0")}${String(
      next.getDate()
    ).padStart(2, "0")}`;
    params.set("dates", `${startCompact}/${endCompact}`);
  }
  return `https://calendar.google.com/calendar/render?${params.toString()}`;
}

export interface ExecutionLog {
  id: number;
  scheduled_for: string;
  executed_at: string;
  effect_id: number | null;
  effect_name: string;
  trigger_source: string;
  status: string;
  error_message: string | null;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  listControllers: () => request<{ controllers: ControllerProfile[] }>("/api/controller/list"),
  createController: (data: { host: string; name: string; enabled?: boolean; is_default?: boolean }) =>
    request<{ controller: ControllerProfile; synced: boolean }>("/api/controller/list", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateController: (controllerId: number, data: Partial<ControllerProfile>) =>
    request<{ profile: ControllerProfile }>(`/api/controller/${controllerId}`, {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  deleteController: (controllerId: number) =>
    request<{ deleted: boolean }>(`/api/controller/${controllerId}`, { method: "DELETE" }),
  syncControllerById: (controllerId: number) =>
    request<{ profile: ControllerProfile }>(`/api/controller/${controllerId}/sync`, { method: "POST" }),
  syncAllControllers: () =>
    request<{ results: { controller_id: number; name: string; host: string; ok: boolean; error?: string }[] }>(
      "/api/controller/sync-all",
      { method: "POST" }
    ),

  getControllerStatus: (controllerId?: number | null) =>
    request<ControllerStatus>(
      controllerId ? `/api/controller/status?controller_id=${controllerId}` : "/api/controller/status"
    ),
  syncController: (controllerId?: number | null) =>
    request<{ profile: ControllerProfile }>(
      controllerId ? `/api/controller/sync?controller_id=${controllerId}` : "/api/controller/sync",
      { method: "POST" }
    ),
  getControllerPresets: (controllerId?: number | null) =>
    request<{ presets: any[] }>(
      controllerId ? `/api/controller/presets?controller_id=${controllerId}` : "/api/controller/presets"
    ),
  savePresetToController: (effectId: number, slotId: number, name?: string, controllerId?: number | null) =>
    request<{ ok: boolean; slot_id: number; name: string }>("/api/controller/presets/save", {
      method: "POST",
      body: JSON.stringify({ effect_id: effectId, slot_id: slotId, name, controller_id: controllerId ?? undefined }),
    }),
  deleteControllerPreset: (slotId: number, controllerId?: number | null) =>
    request<{ ok: boolean; deleted_slot: number }>(
      controllerId
        ? `/api/controller/presets/${slotId}?controller_id=${controllerId}`
        : `/api/controller/presets/${slotId}`,
      {
        method: "DELETE",
      }
    ),
  updateControllerSettings: (data: Partial<ControllerProfile>, controllerId?: number | null) =>
    request<{ profile: ControllerProfile }>(
      controllerId ? `/api/controller/settings?controller_id=${controllerId}` : "/api/controller/settings",
      {
        method: "PUT",
        body: JSON.stringify(data),
      }
    ),
  applyEffectNow: (
    effectId: number,
    brightnessOverride?: number,
    options?: { controllerId?: number | null; controllerIds?: number[]; allControllers?: boolean }
  ) =>
    request<{ ok: boolean; results?: any[] }>("/api/controller/apply", {
      method: "POST",
      body: JSON.stringify({
        effect_id: effectId,
        brightness_override: brightnessOverride,
        controller_id: options?.controllerId ?? undefined,
        controller_ids: options?.controllerIds,
        all_controllers: options?.allControllers ?? false,
      }),
    }),
  applyPayloadNow: (
    payload: Record<string, any>,
    segmentMode: "mirror" | "custom" | "normalized" = "mirror",
    brightnessOverride?: number,
    options?: { controllerId?: number | null; controllerIds?: number[]; allControllers?: boolean }
  ) =>
    request<{ ok: boolean; results?: any[] }>("/api/controller/apply", {
      method: "POST",
      body: JSON.stringify({
        payload,
        segment_mode: segmentMode,
        brightness_override: brightnessOverride,
        controller_id: options?.controllerId ?? undefined,
        controller_ids: options?.controllerIds,
        all_controllers: options?.allControllers ?? false,
      }),
    }),

  listEffects: () => request<{ effects: EffectRecord[] }>("/api/effects"),
  createEffect: (data: Partial<EffectRecord>) =>
    request<{ effect: EffectRecord }>("/api/effects", { method: "POST", body: JSON.stringify(data) }),
  updateEffect: (id: number, data: Partial<EffectRecord>) =>
    request<{ effect: EffectRecord }>(`/api/effects/${id}`, { method: "PUT", body: JSON.stringify(data) }),
  deleteEffect: (id: number) => request<{ deleted: boolean }>(`/api/effects/${id}`, { method: "DELETE" }),

  previewUrlImport: (url: string) =>
    request<{ raw_url: string; presets: any[] }>("/api/effects/import/url", {
      method: "POST",
      body: JSON.stringify({ url, import_all: false }),
    }),
  commitUrlImport: (url: string, selectedKeys: string[]) =>
    request<{ imported: EffectRecord[]; skipped?: number }>("/api/effects/import/url", {
      method: "POST",
      body: JSON.stringify({ url, selected_keys: selectedKeys }),
    }),
  importJson: (name: string, rawJson: string, segmentMode: "mirror" | "custom" | "normalized") =>
    request<{ imported: EffectRecord[] }>("/api/effects/import/json", {
      method: "POST",
      body: JSON.stringify({ name, raw_json: rawJson, segment_mode: segmentMode }),
    }),
  listCurated: () => request<{ curated: any[] }>("/api/effects/curated"),
  importCurated: (slugs: string[]) =>
    request<{ imported: EffectRecord[]; skipped?: number }>("/api/effects/import/curated", {
      method: "POST",
      body: JSON.stringify({ slugs }),
    }),

  getMonthSchedule: (year: number, month: number) =>
    request<{ year: number; month: number; days: DayScheduleSummary[] }>(
      `/api/schedule/month?year=${year}&month=${month}`
    ),
  listRules: () => request<{ rules: ScheduleRuleRecord[] }>("/api/schedule/rules"),
  createRule: (data: Partial<ScheduleRuleRecord>) =>
    request<{ rule: ScheduleRuleRecord; google_synced?: boolean }>("/api/schedule/rules", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateRule: (id: number, data: Partial<ScheduleRuleRecord>) =>
    request<{ rule: ScheduleRuleRecord }>(`/api/schedule/rules/${id}`, { method: "PUT", body: JSON.stringify(data) }),
  deleteRule: (id: number) => request<{ deleted: boolean }>(`/api/schedule/rules/${id}`, { method: "DELETE" }),
  listLogs: () => request<{ logs: ExecutionLog[] }>("/api/schedule/logs"),

  listFeeds: () => request<{ feeds: FeedRecord[] }>("/api/feeds"),
  createFeed: (data: Partial<FeedRecord>) =>
    request<{ feed: FeedRecord }>("/api/feeds", { method: "POST", body: JSON.stringify(data) }),
  updateFeed: (id: number, data: Partial<FeedRecord>) =>
    request<{ feed: FeedRecord; total_events: number; matched_events: number }>(`/api/feeds/${id}`, {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  mapFeedKeyword: (feedId: number, keyword: string, effectId: number) =>
    request<{ feed: FeedRecord; total_events: number; matched_events: number }>(`/api/feeds/${feedId}/map-keyword`, {
      method: "POST",
      body: JSON.stringify({ keyword, effect_id: effectId }),
    }),
  deleteFeed: (id: number) => request<{ deleted: boolean }>(`/api/feeds/${id}`, { method: "DELETE" }),
  syncFeed: (id: number) =>
    request<{ synced_events: number; matched_events: number }>(`/api/feeds/${id}/sync`, { method: "POST" }),
  syncAllFeeds: () =>
    request<{
      feeds_synced: number;
      synced_events: number;
      matched_events: number;
      errors: { feed_id: number; name: string; error: string }[];
    }>("/api/feeds/sync-all", { method: "POST" }),

  getGoogleStatus: () => request<GoogleOAuthStatus>("/api/google/status"),
  saveGoogleConfig: (data: { client_id: string; client_secret?: string; redirect_uri?: string }) =>
    request<GoogleOAuthStatus>("/api/google/config", { method: "PUT", body: JSON.stringify(data) }),
  getGoogleAuthUrl: () => request<{ url: string; redirect_uri: string }>("/api/google/auth-url"),
  disconnectGoogle: () => request<{ disconnected: boolean }>("/api/google/disconnect", { method: "POST" }),
  listGoogleCalendars: () => request<{ calendars: GoogleCalendarListItem[] }>("/api/google/calendars"),
  connectGoogleCalendar: (data: {
    google_calendar_id: string;
    name: string;
    sync_interval_minutes?: number;
    match_titles_directly?: boolean;
    two_way_sync?: boolean;
  }) =>
    request<{ feed: FeedRecord; synced_events: number; matched_events: number }>("/api/google/calendars/connect", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  createWledGoogleCalendar: () =>
    request<{ feed: FeedRecord; synced_events: number; matched_events: number }>("/api/google/calendars/create-wled", {
      method: "POST",
    }),
};
