import { useEffect, useState } from "react";
import { Calendar, Download, Layers, Settings, Wifi, WifiOff } from "lucide-react";
import { api, ControllerProfile, ControllerStatus, EffectRecord } from "./api";
import { CalendarPage } from "./pages/CalendarPage";
import { EffectsPage } from "./pages/EffectsPage";
import { ImportPage } from "./pages/ImportPage";
import { SettingsPage } from "./pages/SettingsPage";

type Page = "calendar" | "effects" | "import" | "settings";

export default function App() {
  const [page, setPage] = useState<Page>("calendar");
  const [status, setStatus] = useState<ControllerStatus | null>(null);
  const [controllers, setControllers] = useState<ControllerProfile[]>([]);
  const [selectedControllerId, setSelectedControllerId] = useState<number | null>(null);
  const [effects, setEffects] = useState<EffectRecord[]>([]);
  const [authBanner, setAuthBanner] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const [openGoogleModalOnCal, setOpenGoogleModalOnCal] = useState(false);

  const loadController = (targetId?: number | null) => {
    const cid = targetId !== undefined ? targetId : selectedControllerId;
    return api
      .getControllerStatus(cid)
      .then((s) => {
        setStatus(s);
        if (s.controllers) setControllers(s.controllers);
        if (cid === null && s.profile?.id) setSelectedControllerId(s.profile.id);
      })
      .catch(console.error);
  };
  const loadEffects = () => api.listEffects().then((r) => setEffects(r.effects)).catch(console.error);

  useEffect(() => {
    loadController(selectedControllerId);
  }, [selectedControllerId]);

  useEffect(() => {
    loadEffects();

    const params = new URLSearchParams(window.location.search);
    const googleAuth = params.get("google_auth");
    if (googleAuth === "success") {
      setAuthBanner({
        kind: "success",
        text: "Connected to Google Calendar! Choose a calendar to sync or create a dedicated 'WLED Lights' calendar.",
      });
      setPage("calendar");
      setOpenGoogleModalOnCal(true);
      window.history.replaceState({}, "", window.location.pathname);
    } else if (googleAuth === "error") {
      const reason = params.get("reason") || "unknown error";
      setAuthBanner({ kind: "error", text: `Google Calendar sign-in failed: ${reason}` });
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, []);

  const navItems: { key: Page; label: string; icon: any }[] = [
    { key: "calendar", label: "Calendar", icon: Calendar },
    { key: "effects", label: `Effects (${effects.length})`, icon: Layers },
    { key: "import", label: "Import Hub", icon: Download },
    { key: "settings", label: "Controller & Logs", icon: Settings },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-40 border-b border-slate-800 bg-slate-950/85 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3">
          <div className="flex items-center gap-3">
            <div className="h-8 w-8 rounded-xl bg-gradient-to-br from-sky-400 via-violet-500 to-amber-400" />
            <div>
              <h1 className="text-base font-bold tracking-tight">WLED Calendar</h1>
              <p className="text-[11px] text-slate-400">Daily Effect Scheduler & Importer</p>
            </div>
          </div>

          <nav className="flex flex-wrap items-center gap-1.5">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = page === item.key;
              return (
                <button
                  key={item.key}
                  onClick={() => setPage(item.key)}
                  className={`flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-medium transition ${
                    active ? "bg-sky-500 text-slate-950" : "text-slate-300 hover:bg-slate-900"
                  }`}
                >
                  <Icon className="h-4 w-4" /> {item.label}
                </button>
              );
            })}
          </nav>

          <div className="flex items-center gap-2 rounded-full border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs">
            {status?.online ? (
              <Wifi className="h-3.5 w-3.5 text-emerald-400" />
            ) : (
              <WifiOff className="h-3.5 w-3.5 text-amber-400" />
            )}
            {controllers.length > 1 ? (
              <select
                aria-label="Active WLED Controller"
                value={selectedControllerId ?? status?.profile.id ?? ""}
                onChange={(e) => setSelectedControllerId(Number(e.target.value))}
                className="bg-transparent text-slate-200 font-medium focus:outline-none cursor-pointer"
              >
                {controllers.map((c) => (
                  <option key={c.id} value={c.id} className="bg-slate-900 text-slate-200">
                    {c.name} ({c.host})
                  </option>
                ))}
              </select>
            ) : (
              <span className={status?.online ? "text-emerald-300 font-medium" : "text-slate-300"}>
                {status?.profile.host || "192.168.68.200"}
              </span>
            )}
            {status?.online && (
              <>
                <span className="text-slate-500">·</span>
                <span className="text-slate-300">{status.profile.led_count} LEDs</span>
              </>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6 space-y-4">
        {authBanner && (
          <div
            className={`flex items-center justify-between rounded-xl border px-4 py-2.5 text-sm ${
              authBanner.kind === "success"
                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                : "border-rose-500/30 bg-rose-500/10 text-rose-200"
            }`}
          >
            <span>{authBanner.text}</span>
            <button onClick={() => setAuthBanner(null)} className="text-xs opacity-75 hover:opacity-100">
              Dismiss
            </button>
          </div>
        )}
        {page === "calendar" && (
          <CalendarPage
            effects={effects}
            profile={status?.profile || null}
            onRefreshEffects={loadEffects}
            initialOpenGoogleModal={openGoogleModalOnCal}
            onConsumeGoogleModal={() => setOpenGoogleModalOnCal(false)}
          />
        )}
        {page === "effects" && (
          <EffectsPage
            effects={effects}
            profile={status?.profile || null}
            controllers={controllers}
            selectedControllerId={selectedControllerId}
            onRefresh={loadEffects}
          />
        )}
        {page === "import" && <ImportPage profile={status?.profile || null} effects={effects} onImported={loadEffects} />}
        {page === "settings" && (
          <SettingsPage
            profile={status?.profile || null}
            controllers={controllers}
            selectedControllerId={selectedControllerId}
            onSelectController={setSelectedControllerId}
            liveState={status?.live_state || null}
            effects={effects}
            onRefreshController={() => loadController(selectedControllerId)}
          />
        )}
      </main>
    </div>
  );
}
