import { useEffect, useState } from "react";
import {
  ArrowLeftRight,
  CalendarPlus,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  KeyRound,
  Link2,
  LogOut,
  Plus,
  RefreshCw,
  Settings2,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, EffectRecord, FeedRecord, GoogleCalendarListItem, GoogleOAuthStatus } from "../api";

interface Props {
  effects: EffectRecord[];
  onChanged?: () => void;
}

const US_HOLIDAYS_ICS =
  "https://calendar.google.com/calendar/ical/en.usa%23holiday%40group.v.calendar.google.com/public/basic.ics";

export function GoogleCalendarPanel({ effects, onChanged }: Props) {
  const [feeds, setFeeds] = useState<FeedRecord[]>([]);
  const [googleStatus, setGoogleStatus] = useState<GoogleOAuthStatus | null>(null);
  const [googleCalendars, setGoogleCalendars] = useState<GoogleCalendarListItem[]>([]);
  const [showOAuthSetup, setShowOAuthSetup] = useState(false);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [redirectUri, setRedirectUri] = useState("");
  const [copiedUri, setCopiedUri] = useState(false);

  // ICS form state
  const [feedName, setFeedName] = useState("My Google Calendar");
  const [feedType, setFeedType] = useState<"google_calendar" | "holiday_ics">("google_calendar");
  const [feedUrl, setFeedUrl] = useState("");
  const [matchTitlesDirectly, setMatchTitlesDirectly] = useState(true);
  const [syncInterval, setSyncInterval] = useState(15);

  // Feed edit / keyword mapping state
  const [expandedFeedId, setExpandedFeedId] = useState<number | null>(null);
  const [newKeyword, setNewKeyword] = useState("");
  const [newKeywordEffectId, setNewKeywordEffectId] = useState<number>(effects[0]?.id || 0);

  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (effects.length > 0 && newKeywordEffectId === 0) {
      setNewKeywordEffectId(effects[0].id);
    }
  }, [effects]);

  const loadAll = async () => {
    try {
      const [feedsRes, statusRes] = await Promise.all([api.listFeeds(), api.getGoogleStatus()]);
      setFeeds(feedsRes.feeds);
      setGoogleStatus(statusRes);
      setClientId(statusRes.client_id || "");
      setRedirectUri(statusRes.redirect_uri || "");
      if (statusRes.connected) {
        api
          .listGoogleCalendars()
          .then((r) => setGoogleCalendars(r.calendars))
          .catch(() => setGoogleCalendars([]));
      } else {
        setGoogleCalendars([]);
      }
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSaveOAuthConfig = async () => {
    if (!clientId.trim()) return;
    setBusy(true);
    try {
      const updated = await api.saveGoogleConfig({
        client_id: clientId.trim(),
        client_secret: clientSecret.trim(),
        redirect_uri: redirectUri.trim(),
      });
      setGoogleStatus(updated);
      setClientSecret("");
      setShowOAuthSetup(false);
      setMessage("Saved Google OAuth credentials. Click 'Sign in with Google' to connect your account.");
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleSignInWithGoogle = async () => {
    setBusy(true);
    try {
      const res = await api.getGoogleAuthUrl();
      window.location.href = res.url;
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
      setBusy(false);
    }
  };

  const handleDisconnectGoogle = async () => {
    if (!window.confirm("Disconnect your Google account? Existing OAuth feeds will stop syncing until you reconnect.")) {
      return;
    }
    setBusy(true);
    try {
      await api.disconnectGoogle();
      setMessage("Disconnected Google account.");
      await loadAll();
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleCreateWledCalendar = async () => {
    setBusy(true);
    try {
      const res = await api.createWledGoogleCalendar();
      setMessage(
        `Created & connected "${res.feed.name}" with 2-way sync and direct title matching (${res.synced_events} events).`
      );
      await loadAll();
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleConnectGoogleCalendar = async (cal: GoogleCalendarListItem, twoWay: boolean) => {
    setBusy(true);
    try {
      const res = await api.connectGoogleCalendar({
        google_calendar_id: cal.id,
        name: cal.summary,
        sync_interval_minutes: 5,
        match_titles_directly: true,
        two_way_sync: twoWay,
      });
      setMessage(
        `Connected "${res.feed.name}" (${res.synced_events} events, ${res.matched_events} matched).`
      );
      await loadAll();
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleAddIcsFeed = async () => {
    if (!feedUrl.trim()) return;
    setBusy(true);
    try {
      const created = await api.createFeed({
        name: feedName.trim() || "Google Calendar",
        feed_type: feedType,
        url: feedUrl.trim(),
        sync_interval_minutes: syncInterval,
        match_titles_directly: matchTitlesDirectly,
      });
      const syncRes = await api.syncFeed(created.feed.id);
      setFeedUrl("");
      setMessage(
        `Added & synced "${created.feed.name}": ${syncRes.synced_events} events (${syncRes.matched_events} matched).`
      );
      await loadAll();
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleAddUsHolidays = async () => {
    setBusy(true);
    try {
      const created = await api.createFeed({
        name: "US Holidays",
        feed_type: "holiday_ics",
        url: US_HOLIDAYS_ICS,
        sync_interval_minutes: 360,
        match_titles_directly: false,
      });
      const syncRes = await api.syncFeed(created.feed.id);
      setMessage(
        `Added US Holidays feed: ${syncRes.synced_events} holidays synced (${syncRes.matched_events} matched to effects).`
      );
      await loadAll();
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleSyncFeed = async (id: number) => {
    setBusy(true);
    try {
      const res = await api.syncFeed(id);
      setMessage(`Synced ${res.synced_events} events (${res.matched_events} matched to effects).`);
      await loadAll();
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateFeed = async (feedId: number, patch: Partial<FeedRecord>) => {
    setBusy(true);
    try {
      const res = await api.updateFeed(feedId, patch);
      setFeeds((prev) => prev.map((f) => (f.id === feedId ? res.feed : f)));
      setMessage(`Updated "${res.feed.name}" (${res.matched_events}/${res.total_events} events matched).`);
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleAddKeyword = async (feed: FeedRecord) => {
    const kw = newKeyword.trim();
    if (!kw || !newKeywordEffectId) return;
    setBusy(true);
    try {
      const res = await api.mapFeedKeyword(feed.id, kw, newKeywordEffectId);
      setFeeds((prev) => prev.map((f) => (f.id === feed.id ? res.feed : f)));
      setNewKeyword("");
      setMessage(`Mapped "${kw}" (${res.matched_events}/${res.total_events} events matched).`);
      onChanged?.();
    } catch (e: any) {
      setMessage(`Error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveKeyword = async (feed: FeedRecord, keyword: string) => {
    const next = { ...feed.auto_map_keywords };
    delete next[keyword];
    await handleUpdateFeed(feed.id, { auto_map_keywords: next });
  };

  const copyRedirectUri = () => {
    const uri = redirectUri || googleStatus?.redirect_uri || `${window.location.origin}/api/google/callback`;
    navigator.clipboard?.writeText(uri).catch(() => {});
    setCopiedUri(true);
    setTimeout(() => setCopiedUri(false), 1800);
  };

  const effectNameById = (id: number) => effects.find((e) => e.id === id)?.name || `Effect #${id}`;

  return (
    <div className="space-y-6">
      {message && (
        <div className="rounded-xl border border-sky-500/30 bg-sky-500/10 px-4 py-2.5 text-sm text-sky-200">
          {message}
        </div>
      )}

      {/* Section 1: Native Google OAuth 2.0 & Two-Way Sync */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <ArrowLeftRight className="h-5 w-5 text-sky-400" />
              <h3 className="font-semibold text-slate-100">Google Calendar OAuth (Picker & 2-Way Sync)</h3>
              {googleStatus?.connected ? (
                <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                  Connected{googleStatus.account_email ? ` · ${googleStatus.account_email}` : ""}
                </span>
              ) : googleStatus?.configured ? (
                <span className="rounded-full bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-medium text-sky-300">
                  Ready to Sign In
                </span>
              ) : (
                <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-[11px] text-slate-400">
                  Optional Setup
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-slate-400">
              Sign in with Google to pick calendars directly, sync every 5 minutes, and automatically push WLED date overrides back to Google Calendar.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setShowOAuthSetup((s) => !s)}
              className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
            >
              <KeyRound className="h-3.5 w-3.5" />
              {showOAuthSetup ? "Hide Credentials" : "OAuth Credentials"}
            </button>
            {googleStatus?.connected ? (
              <button
                type="button"
                disabled={busy}
                onClick={handleDisconnectGoogle}
                className="flex items-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-500/20"
              >
                <LogOut className="h-3.5 w-3.5" /> Disconnect
              </button>
            ) : (
              <button
                type="button"
                disabled={busy || !googleStatus?.configured}
                onClick={handleSignInWithGoogle}
                className="flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-40"
              >
                Sign in with Google
              </button>
            )}
          </div>
        </div>

        {(showOAuthSetup || (!googleStatus?.configured && !googleStatus?.connected)) && (
          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-3 text-xs">
            <div className="text-slate-300 space-y-1">
              <div className="font-semibold text-slate-200">Quick Google Cloud Setup (one-time, free):</div>
              <ol className="list-decimal list-inside space-y-0.5 text-slate-400">
                <li>
                  In Google Cloud Console, enable the <strong>Google Calendar API</strong>.
                </li>
                <li>
                  Create an <strong>OAuth 2.0 Client ID (Web application)</strong> and add this Authorized Redirect URI:
                </li>
              </ol>
              <div className="flex items-center gap-2 pt-1">
                <code className="flex-1 truncate rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-sky-300">
                  {redirectUri || googleStatus?.redirect_uri || `${window.location.origin}/api/google/callback`}
                </code>
                <button
                  type="button"
                  onClick={copyRedirectUri}
                  className="flex items-center gap-1 rounded-lg bg-slate-800 px-2.5 py-1.5 text-slate-200 hover:bg-slate-700"
                >
                  {copiedUri ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedUri ? "Copied" : "Copy"}
                </button>
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
              <div>
                <label className="text-[11px] text-slate-400">Google Client ID</label>
                <input
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                  placeholder="xxxx.apps.googleusercontent.com"
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100"
                />
              </div>
              <div>
                <label className="text-[11px] text-slate-400">
                  Google Client Secret {googleStatus?.has_client_secret ? "(saved — leave blank to keep)" : ""}
                </label>
                <input
                  type="password"
                  value={clientSecret}
                  onChange={(e) => setClientSecret(e.target.value)}
                  placeholder="GOCSPX-..."
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100"
                />
              </div>
            </div>
            <button
              type="button"
              disabled={busy || !clientId.trim()}
              onClick={handleSaveOAuthConfig}
              className="rounded-lg bg-emerald-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              Save OAuth Credentials
            </button>
          </div>
        )}

        {googleStatus?.connected && (
          <div className="space-y-3 border-t border-slate-800 pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Your Google Calendars ({googleCalendars.length})
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={handleCreateWledCalendar}
                className="flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" /> Create "WLED Lights" Calendar (2-Way Sync)
              </button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 max-h-56 overflow-y-auto pr-1">
              {googleCalendars.map((cal) => {
                const canWrite = cal.access_role === "owner" || cal.access_role === "writer";
                return (
                  <div
                    key={cal.id}
                    className="flex items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
                  >
                    <div className="min-w-0 flex items-center gap-2">
                      <span
                        className="h-2.5 w-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: cal.background_color || "#38bdf8" }}
                      />
                      <div className="min-w-0">
                        <div className="truncate font-medium text-slate-200">
                          {cal.summary} {cal.primary && <span className="text-[10px] text-slate-500">(Primary)</span>}
                        </div>
                        <div className="text-[10px] text-slate-500">{cal.access_role}</div>
                      </div>
                    </div>
                    {cal.connected ? (
                      <span className="rounded-md bg-emerald-500/15 px-2 py-1 text-[10px] font-medium text-emerald-300 shrink-0">
                        {cal.two_way_sync ? "2-Way Synced" : "Connected"}
                      </span>
                    ) : (
                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleConnectGoogleCalendar(cal, false)}
                          className="rounded-md bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-sky-500 hover:text-slate-950"
                        >
                          Connect
                        </button>
                        {canWrite && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleConnectGoogleCalendar(cal, true)}
                            title="Connect with 2-Way Sync (pushes WLED date overrides to this calendar)"
                            className="rounded-md bg-sky-500/15 px-2 py-1 text-[11px] text-sky-300 hover:bg-sky-500 hover:text-slate-950"
                          >
                            2-Way
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Section 2: Zero-Auth ICS / Secret iCal URL + Connected Feeds */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-3.5">
          <div className="flex items-start justify-between gap-2">
            <div>
              <h3 className="font-semibold flex items-center gap-2 text-slate-100">
                <Link2 className="h-4 w-4 text-sky-400" /> Quick iCal / ICS Feed (Zero-Auth)
              </h3>
              <p className="text-xs text-slate-400 mt-1">
                Paste your Google Calendar <strong>Secret address in iCal format</strong> or any public <code>.ics</code> feed.
              </p>
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={handleAddUsHolidays}
              className="shrink-0 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-xs font-medium text-amber-300 hover:bg-amber-500/20"
            >
              + US Holidays
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <input
              value={feedName}
              onChange={(e) => setFeedName(e.target.value)}
              placeholder="Calendar Name (e.g. WLED Lights)"
              className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            />
            <select
              value={feedType}
              onChange={(e) => setFeedType(e.target.value as any)}
              className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            >
              <option value="google_calendar">Google Calendar (Secret iCal)</option>
              <option value="holiday_ics">Holiday ICS Feed</option>
            </select>
          </div>

          <input
            value={feedUrl}
            onChange={(e) => setFeedUrl(e.target.value)}
            placeholder="https://calendar.google.com/calendar/ical/.../basic.ics"
            className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
          />

          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={matchTitlesDirectly}
                onChange={(e) => setMatchTitlesDirectly(e.target.checked)}
                className="rounded border-slate-600"
              />
              <span>
                Match event titles directly to effect names{" "}
                <span className="text-slate-500">(no [wled:] tag needed)</span>
              </span>
            </label>
            <div className="flex items-center gap-1.5 text-slate-400">
              <span>Sync every</span>
              <select
                value={syncInterval}
                onChange={(e) => setSyncInterval(Number(e.target.value))}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
              >
                <option value={5}>5 min</option>
                <option value={15}>15 min</option>
                <option value={30}>30 min</option>
                <option value={60}>1 hr</option>
                <option value={360}>6 hrs</option>
              </select>
            </div>
          </div>

          <button
            type="button"
            disabled={busy || !feedUrl.trim()}
            onClick={handleAddIcsFeed}
            className="flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            <CalendarPlus className="h-4 w-4" /> Add & Sync Calendar
          </button>
        </div>

        {/* Connected Feeds & Keyword Mapping Manager */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-slate-100">Connected Calendars ({feeds.length})</h3>
            {feeds.length > 0 && (
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const res = await api.syncAllFeeds();
                    setMessage(
                      `Synced ${res.feeds_synced} feed(s): ${res.synced_events} events (${res.matched_events} matched).`
                    );
                    await loadAll();
                    onChanged?.();
                  } catch (e: any) {
                    setMessage(`Error: ${e.message}`);
                  } finally {
                    setBusy(false);
                  }
                }}
                className="flex items-center gap-1 rounded-lg bg-slate-800 px-2.5 py-1 text-xs text-sky-300 hover:bg-slate-700"
              >
                <RefreshCw className="h-3.5 w-3.5" /> Sync All
              </button>
            )}
          </div>

          <div className="space-y-2.5 max-h-[420px] overflow-y-auto pr-1">
            {feeds.map((f) => {
              const isExpanded = expandedFeedId === f.id;
              const kwEntries = Object.entries(f.auto_map_keywords || {});
              return (
                <div key={f.id} className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-sm text-slate-100 truncate">{f.name}</span>
                        {f.feed_type === "google_oauth" && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                            OAuth
                          </span>
                        )}
                        {f.two_way_sync && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                            2-Way
                          </span>
                        )}
                        {f.match_titles_directly && (
                          <span className="rounded bg-violet-500/15 px-1.5 py-0.5 text-[10px] font-medium text-violet-300">
                            Direct Titles
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-400 truncate mt-0.5">
                        Every {f.sync_interval_minutes}m · Last synced:{" "}
                        {f.last_synced_at ? new Date(f.last_synced_at).toLocaleString() : "Never"}
                        {kwEntries.length > 0 && ` · ${kwEntries.length} keyword rule(s)`}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() => setExpandedFeedId(isExpanded ? null : f.id)}
                        className="flex items-center gap-1 rounded-lg bg-slate-800 px-2 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
                        title="Configure matching & keywords"
                      >
                        <Settings2 className="h-3.5 w-3.5" />
                        {isExpanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleSyncFeed(f.id)}
                        className="rounded-lg bg-slate-800 p-1.5 text-sky-300 hover:bg-slate-700"
                        title="Sync now"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          if (!window.confirm(`Remove calendar feed "${f.name}"?`)) return;
                          try {
                            await api.deleteFeed(f.id);
                            setFeeds((prev) => prev.filter((x) => x.id !== f.id));
                            onChanged?.();
                          } catch (e: any) {
                            setMessage(`Error: ${e.message}`);
                          }
                        }}
                        className="rounded-lg bg-slate-800 p-1.5 text-rose-400 hover:bg-slate-700"
                        aria-label={`Remove feed ${f.name}`}
                        title="Remove feed"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="border-t border-slate-800 pt-2.5 space-y-3 text-xs">
                      <div className="flex flex-wrap gap-4">
                        <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={f.match_titles_directly}
                            onChange={(e) => handleUpdateFeed(f.id, { match_titles_directly: e.target.checked })}
                          />
                          Direct Title Matching
                        </label>
                        {f.feed_type === "google_oauth" && (
                          <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={f.two_way_sync}
                              onChange={(e) => handleUpdateFeed(f.id, { two_way_sync: e.target.checked })}
                            />
                            2-Way Sync (Push Date Overrides)
                          </label>
                        )}
                      </div>

                      <div className="space-y-1.5">
                        <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                          Keyword → Effect Rules
                        </div>
                        {kwEntries.length > 0 ? (
                          <div className="flex flex-wrap gap-1.5">
                            {kwEntries.map(([kw, effId]) => (
                              <span
                                key={kw}
                                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
                              >
                                <span className="text-sky-300">"{kw}"</span> → {effectNameById(effId)}
                                <button
                                  type="button"
                                  onClick={() => handleRemoveKeyword(f, kw)}
                                  className="text-slate-500 hover:text-rose-400"
                                  title="Remove keyword rule"
                                >
                                  ×
                                </button>
                              </span>
                            ))}
                          </div>
                        ) : (
                          <div className="text-[11px] text-slate-500">
                            No custom keyword rules yet (e.g. map "Date Night" → Warm White).
                          </div>
                        )}

                        {effects.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            <input
                              value={newKeyword}
                              onChange={(e) => setNewKeyword(e.target.value)}
                              placeholder="Event keyword (e.g. Date Night)"
                              className="flex-1 min-w-[130px] rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs"
                            />
                            <select
                              value={newKeywordEffectId}
                              onChange={(e) => setNewKeywordEffectId(Number(e.target.value))}
                              className="flex-1 min-w-[130px] rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
                            >
                              {effects.map((eff) => (
                                <option key={eff.id} value={eff.id}>
                                  {eff.name}
                                </option>
                              ))}
                            </select>
                            <button
                              type="button"
                              disabled={busy || !newKeyword.trim()}
                              onClick={() => handleAddKeyword(f)}
                              className="flex items-center gap-1 rounded-lg bg-sky-500 px-2.5 py-1 text-xs font-medium text-slate-950 hover:bg-sky-400 disabled:opacity-40"
                            >
                              <Plus className="h-3 w-3" /> Add
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
            {feeds.length === 0 && <p className="text-xs text-slate-500">No calendars connected yet.</p>}
          </div>
        </div>
      </div>
    </div>
  );
}
