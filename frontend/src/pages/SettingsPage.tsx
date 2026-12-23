import { useEffect, useState } from "react";
import { CheckCircle2, Cpu, Plus, RefreshCw, Save, ScrollText, Star, Trash2 } from "lucide-react";
import { api, ControllerProfile, EffectRecord, ExecutionLog, ScheduleRuleRecord } from "../api";
import { SegmentSimulator } from "../components/SegmentSimulator";
import { matchesThemeFilter, ThemeFilterBar } from "../components/ThemeFilterBar";

interface Props {
  profile: ControllerProfile | null;
  controllers: ControllerProfile[];
  selectedControllerId: number | null;
  onSelectController: (id: number) => void;
  liveState: Record<string, any> | null;
  effects: EffectRecord[];
  onRefreshController: () => void;
}

export function SettingsPage({
  profile,
  controllers,
  selectedControllerId,
  onSelectController,
  liveState,
  effects,
  onRefreshController,
}: Props) {
  const [name, setName] = useState(profile?.name || "WLED");
  const [host, setHost] = useState(profile?.host || "192.168.68.200");
  const [lat, setLat] = useState(profile?.latitude ?? 43.45);
  const [lon, setLon] = useState(profile?.longitude ?? -112.03);
  const [tz, setTz] = useState(profile?.timezone || "America/Boise");
  const [newName, setNewName] = useState("");
  const [newHost, setNewHost] = useState("");
  const [newDefault, setNewDefault] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);
  const [defaultEffectId, setDefaultEffectId] = useState<number>(effects[0]?.id || 0);
  const [defaultThemeFilter, setDefaultThemeFilter] = useState<string>("all");
  const [defaultTrigger, setDefaultTrigger] = useState<"sunset" | "sunrise" | "fixed_time">("sunset");
  const [defaultTime, setDefaultTime] = useState("18:00");
  const [currentDefault, setCurrentDefault] = useState<ScheduleRuleRecord | null>(null);
  const [logs, setLogs] = useState<ExecutionLog[]>([]);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    if (profile) {
      setName(profile.name);
      setHost(profile.host);
      setLat(profile.latitude);
      setLon(profile.longitude);
      setTz(profile.timezone);
    }
  }, [profile]);

  useEffect(() => {
    if (effects.length && defaultEffectId === 0) {
      setDefaultEffectId(effects[0].id);
    }
  }, [effects]);

  useEffect(() => {
    api.listLogs().then((r) => setLogs(r.logs)).catch(console.error);
    api
      .listRules()
      .then((r) => {
        const def = r.rules.find((rule) => rule.rule_type === "default") || null;
        setCurrentDefault(def);
        if (def) {
          setDefaultEffectId(def.effect_id);
          setDefaultTrigger(def.trigger_type);
          if (def.trigger_time) setDefaultTime(def.trigger_time);
        }
      })
      .catch(console.error);
  }, []);

  const handleSaveSettings = async () => {
    try {
      if (profile?.id) {
        await api.updateController(profile.id, { name, host, latitude: lat, longitude: lon, timezone: tz });
      } else {
        await api.updateControllerSettings({ name, host, latitude: lat, longitude: lon, timezone: tz });
      }
      setMsg("Saved controller & location settings.");
      onRefreshController();
    } catch (e: any) {
      setMsg(`Failed to save settings: ${e.message}`);
    }
  };

  const handleSync = async () => {
    try {
      if (profile?.id) {
        await api.syncControllerById(profile.id);
      } else {
        await api.syncController();
      }
      setMsg("Synced hardware segments, effects, and palettes from WLED!");
      onRefreshController();
    } catch (e: any) {
      setMsg(`Sync failed: ${e.message}`);
    }
  };

  const handleAddController = async () => {
    if (!newHost.trim()) return;
    try {
      const res = await api.createController({
        name: newName.trim() || "WLED",
        host: newHost.trim(),
        enabled: true,
        is_default: newDefault,
      });
      setNewName("");
      setNewHost("");
      setNewDefault(false);
      setShowAddForm(false);
      onSelectController(res.controller.id);
      setMsg(
        res.synced
          ? `Added and synced controller "${res.controller.name}" (${res.controller.host}).`
          : `Added controller "${res.controller.name}" (${res.controller.host}); hardware sync deferred (offline).`
      );
      onRefreshController();
    } catch (e: any) {
      setMsg(`Failed to add controller: ${e.message}`);
    }
  };

  const handleToggleEnabled = async (ctrl: ControllerProfile) => {
    try {
      await api.updateController(ctrl.id, { enabled: !ctrl.enabled });
      onRefreshController();
    } catch (e: any) {
      setMsg(`Failed to update controller: ${e.message}`);
    }
  };

  const handleSetDefault = async (ctrl: ControllerProfile) => {
    try {
      await api.updateController(ctrl.id, { is_default: true });
      setMsg(`Set "${ctrl.name}" as default controller.`);
      onRefreshController();
    } catch (e: any) {
      setMsg(`Failed to set default controller: ${e.message}`);
    }
  };

  const handleDeleteController = async (ctrl: ControllerProfile) => {
    if (!window.confirm(`Remove controller "${ctrl.name}" (${ctrl.host})?`)) return;
    try {
      await api.deleteController(ctrl.id);
      if (selectedControllerId === ctrl.id) {
        const remaining = controllers.find((c) => c.id !== ctrl.id);
        if (remaining) onSelectController(remaining.id);
      }
      setMsg(`Removed controller "${ctrl.name}".`);
      onRefreshController();
    } catch (e: any) {
      setMsg(`Failed to remove controller: ${e.message}`);
    }
  };

  const handleSyncAll = async () => {
    try {
      const res = await api.syncAllControllers();
      const okCount = res.results.filter((r) => r.ok).length;
      setMsg(`Synced ${okCount}/${res.results.length} enabled controllers.`);
      onRefreshController();
    } catch (e: any) {
      setMsg(`Sync all failed: ${e.message}`);
    }
  };

  const handleSetDefaultRule = async () => {
    if (!defaultEffectId) return;
    try {
      const res = await api.createRule({
        rule_type: "default",
        effect_id: defaultEffectId,
        trigger_type: defaultTrigger,
        trigger_time: defaultTrigger === "fixed_time" ? defaultTime : null,
      });
      setCurrentDefault(res.rule);
      setMsg("Updated daily fallback rule!");
    } catch (e: any) {
      setMsg(`Failed to update daily fallback rule: ${e.message}`);
    }
  };

  return (
    <div className="space-y-6">
      {msg && (
        <div className="rounded-xl border border-sky-500/30 bg-sky-500/10 px-4 py-2 text-sm text-sky-200">{msg}</div>
      )}

      <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="font-semibold flex items-center gap-2">
              <Cpu className="h-5 w-5 text-sky-400" /> WLED Controllers ({controllers.length})
            </h3>
            <p className="text-xs text-slate-400">
              Manage multiple WLED devices. Scheduled rules broadcast to all enabled controllers unless targeted to one.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleSyncAll}
              className="flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs hover:bg-slate-700"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Sync All
            </button>
            <button
              onClick={() => setShowAddForm((v) => !v)}
              className="flex items-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400"
            >
              <Plus className="h-3.5 w-3.5" /> Add Controller
            </button>
          </div>
        </div>

        {showAddForm && (
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4 text-sm">
            <input
              placeholder="Name (e.g. Patio)"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2"
            />
            <input
              placeholder="IP / Host (e.g. 192.168.68.201)"
              value={newHost}
              onChange={(e) => setNewHost(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2"
            />
            <label className="flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={newDefault}
                onChange={(e) => setNewDefault(e.target.checked)}
                className="rounded border-slate-600"
              />
              Set as default
            </label>
            <button
              onClick={handleAddController}
              className="rounded-lg bg-emerald-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
            >
              Save Controller
            </button>
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {controllers.map((ctrl) => {
            const isSelected = (selectedControllerId ?? profile?.id) === ctrl.id;
            return (
              <div
                key={ctrl.id}
                onClick={() => onSelectController(ctrl.id)}
                className={`cursor-pointer rounded-xl border p-3.5 transition space-y-2 ${
                  isSelected
                    ? "border-sky-500/60 bg-sky-500/10"
                    : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="font-semibold text-sm text-slate-100 truncate">{ctrl.name}</div>
                  <div className="flex items-center gap-1">
                    {ctrl.is_default && (
                      <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                        Default
                      </span>
                    )}
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        ctrl.enabled ? "bg-emerald-500/20 text-emerald-300" : "bg-slate-800 text-slate-400"
                      }`}
                    >
                      {ctrl.enabled ? "Enabled" : "Disabled"}
                    </span>
                  </div>
                </div>
                <div className="text-xs text-slate-400">
                  {ctrl.host} · {ctrl.led_count} LEDs · {ctrl.segments.length} segs
                </div>
                <div className="flex items-center gap-1.5 pt-1" onClick={(e) => e.stopPropagation()}>
                  <button
                    onClick={() => handleToggleEnabled(ctrl)}
                    className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
                  >
                    <CheckCircle2 className="h-3 w-3" /> {ctrl.enabled ? "Disable" : "Enable"}
                  </button>
                  {!ctrl.is_default && (
                    <button
                      onClick={() => handleSetDefault(ctrl)}
                      className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
                    >
                      <Star className="h-3 w-3" /> Default
                    </button>
                  )}
                  <button
                    disabled={controllers.length <= 1}
                    onClick={() => handleDeleteController(ctrl)}
                    className="ml-auto rounded bg-rose-500/15 p-1 text-rose-300 hover:bg-rose-500/25 disabled:opacity-30"
                    title="Remove controller"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-6 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold flex items-center gap-2">
              <Cpu className="h-5 w-5 text-sky-400" /> {profile?.name || "WLED"} Settings
            </h3>
            <button
              onClick={handleSync}
              className="flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-1.5 text-xs hover:bg-slate-700"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Sync Hardware
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
            <div>
              <label className="text-xs text-slate-400">Controller Name</label>
              <input value={name} onChange={(e) => setName(e.target.value)} className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2" />
            </div>
            <div>
              <label className="text-xs text-slate-400">Controller IP / Host</label>
              <input value={host} onChange={(e) => setHost(e.target.value)} className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2" />
            </div>
            <div>
              <label className="text-xs text-slate-400">Timezone</label>
              <input value={tz} onChange={(e) => setTz(e.target.value)} className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2" />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="text-xs text-slate-400">Latitude</label>
                <input type="number" step="0.01" value={lat} onChange={(e) => setLat(Number(e.target.value))} className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2" />
              </div>
              <div>
                <label className="text-xs text-slate-400">Longitude</label>
                <input type="number" step="0.01" value={lon} onChange={(e) => setLon(Number(e.target.value))} className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2" />
              </div>
            </div>
          </div>

          <button
            onClick={handleSaveSettings}
            className="flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-sky-400"
          >
            <Save className="h-4 w-4" /> Save Settings
          </button>

          {profile && (
            <div className="border-t border-slate-800 pt-4 space-y-3">
              <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Detected Segments ({profile.led_count} Total LEDs · WLED {profile.version})
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                {profile.segments.map((s) => (
                  <div key={s.id} className="rounded-xl border border-slate-800 bg-slate-950/60 p-2.5 text-xs">
                    <div className="font-semibold text-sky-300">Seg {s.id + 1}</div>
                    <div className="text-slate-300">{s.start} – {s.stop} ({s.len} LEDs)</div>
                    {s.pin !== null && s.pin !== undefined && <div className="text-slate-500">GPIO {s.pin}</div>}
                  </div>
                ))}
              </div>
              {liveState && (
                <SegmentSimulator
                  segments={profile.segments}
                  payload={liveState}
                  segmentMode="custom"
                  effectNames={profile.effects}
                  paletteNames={profile.palettes}
                  paletteColors={profile.palette_colors}
                  compact
                  defaultLive
                  controllerId={profile.id}
                  label={`Live Controller Output (${profile.host})`}
                />
              )}
            </div>
          )}
        </div>

        <div className="space-y-6">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-6 space-y-4">
            <h3 className="font-semibold">Daily Fallback Rule</h3>
            <p className="text-xs text-slate-400">
              Runs every day unless overridden by a specific date, holiday, or Google Calendar event.
            </p>
            {currentDefault && (
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs text-slate-300">
                Current default: <strong className="text-sky-300">{currentDefault.effect_name}</strong> ({currentDefault.trigger_type}
                {currentDefault.trigger_time ? ` @ ${currentDefault.trigger_time}` : ""})
              </div>
            )}
            <ThemeFilterBar
              compact
              value={defaultThemeFilter}
              onChange={(theme) => {
                setDefaultThemeFilter(theme);
                const nextList = effects.filter((e) => matchesThemeFilter(e, theme));
                if (nextList.length > 0 && !nextList.some((e) => e.id === defaultEffectId)) {
                  setDefaultEffectId(nextList[0].id);
                }
              }}
            />
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <select
                value={defaultEffectId}
                onChange={(e) => setDefaultEffectId(Number(e.target.value))}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
              >
                {effects
                  .filter((e) => matchesThemeFilter(e, defaultThemeFilter))
                  .map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.name}
                    </option>
                  ))}
              </select>
              <div className="flex gap-2">
                <select
                  value={defaultTrigger}
                  onChange={(e) => setDefaultTrigger(e.target.value as any)}
                  className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-2 text-sm"
                >
                  <option value="sunset">At Sunset</option>
                  <option value="sunrise">At Sunrise</option>
                  <option value="fixed_time">Fixed Time</option>
                </select>
                {defaultTrigger === "fixed_time" && (
                  <input
                    type="time"
                    value={defaultTime}
                    onChange={(e) => setDefaultTime(e.target.value)}
                    className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-2 text-sm"
                  />
                )}
              </div>
            </div>
            <button
              disabled={!defaultEffectId}
              onClick={handleSetDefaultRule}
              className="rounded-xl bg-emerald-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              Set Daily Default
            </button>
          </div>

          <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-6 space-y-3">
            <h3 className="font-semibold flex items-center gap-2">
              <ScrollText className="h-4 w-4 text-sky-400" /> Recent Execution Logs
            </h3>
            <div className="max-h-64 overflow-y-auto space-y-2">
              {logs.map((l) => (
                <div key={l.id} className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs flex items-center justify-between">
                  <div>
                    <div className="font-medium text-slate-200">{l.effect_name}</div>
                    <div className="text-slate-400">
                      {l.trigger_source} · {new Date(l.executed_at).toLocaleString()}
                    </div>
                    {l.error_message && <div className="text-rose-400">{l.error_message}</div>}
                  </div>
                  <span
                    className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase ${
                      l.status === "success" ? "bg-emerald-500/20 text-emerald-300" : "bg-rose-500/20 text-rose-300"
                    }`}
                  >
                    {l.status}
                  </span>
                </div>
              ))}
              {logs.length === 0 && <p className="text-xs text-slate-500">No executions logged yet.</p>}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
