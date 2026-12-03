import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, BookOpen, Download, MapPinned, Moon, PanelRightClose, PanelRightOpen, Sun } from "lucide-react";
import demoSnapshot from "./data/demo_snapshot.json";
import { CameroonMap } from "./components/CameroonMap";
import { EventDrawer } from "./components/EventDrawer";
import { MethodologyModal } from "./components/MethodologyModal";
import { WorkspacePanel, type PanelMode } from "./components/WorkspacePanel";
import { DEFAULT_FILTERS, METRIC_LABELS, eventsToCsv, eventsToGeoJson, filterComparisonEvents, filterEvents, withPublicationDateFallback } from "./lib/analytics";
import type { ComparisonSelection, ImpactMetric, Theme, WebEvent, WebSnapshot } from "./types";

const THEME_STORAGE_KEY = "cameroon-dataviz-theme";

function initialTheme(): Theme {
  const saved = localStorage.getItem(THEME_STORAGE_KEY);
  return saved === "light" ? "light" : "dark";
}

function triggerDownload(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

const EMPTY_LOADING_SNAPSHOT: WebSnapshot = {
  ...(demoSnapshot as WebSnapshot),
  is_demo: false,
  events: [],
  mentions_by_event: {},
};

export function App() {
  const [snapshot, setSnapshot] = useState<WebSnapshot>(EMPTY_LOADING_SNAPSHOT);
  const [filters, setFilters] = useState(DEFAULT_FILTERS);
  const [panelMode, setPanelMode] = useState<PanelMode>("analysis");
  const [comparison, setComparison] = useState<ComparisonSelection>({ dimension: "city", keys: [] });
  const [selectedEvent, setSelectedEvent] = useState<WebEvent | null>(null);
  const [methodologyOpen, setMethodologyOpen] = useState(false);
  const [panelOpen, setPanelOpen] = useState(true);
  const [theme, setTheme] = useState<Theme>(initialTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  }, [theme]);

  useEffect(() => {
    let active = true;
    fetch("/data/web_snapshot.json", { cache: "no-cache" })
      .then((response) => response.ok ? response.json() as Promise<WebSnapshot> : null)
      .then((data) => {
        if (!active) return;
        if (data && Array.isArray(data.events) && data.events.length > 0) {
          setSnapshot(data);
        } else {
          setSnapshot(demoSnapshot as WebSnapshot);
        }
      })
      .catch(() => {
        if (active) setSnapshot(demoSnapshot as WebSnapshot);
      });
    return () => { active = false; };
  }, []);

  const normalizedEvents = useMemo(
    () => withPublicationDateFallback(snapshot.events, snapshot.mentions_by_event),
    [snapshot.events, snapshot.mentions_by_event],
  );
  const filteredEvents = useMemo(() => filterEvents(normalizedEvents, filters), [normalizedEvents, filters]);
  const mapEvents = useMemo(
    () => panelMode === "compare" && comparison.keys.length > 0
      ? filterComparisonEvents(normalizedEvents, comparison.dimension, comparison.keys)
      : filteredEvents,
    [comparison, filteredEvents, panelMode, normalizedEvents],
  );
  const selectedRegions = panelMode === "compare" && comparison.dimension === "region" ? comparison.keys : [];

  return (
    <div className={`app-shell ${panelOpen ? "panel-is-open" : "panel-is-closed"}`}>
      <main className="map-workspace" aria-label="Carte interactive du Cameroun">
        <CameroonMap
          events={mapEvents}
          metric={filters.metric}
          selectedRegion={panelMode === "analysis" ? filters.region : ""}
          selectedRegions={selectedRegions}
          theme={theme}
          panelOpen={panelOpen}
          onSelectRegion={(region) => {
            setPanelMode("analysis");
            setFilters((current) => ({ ...current, region: current.region === region ? "" : region, city: "" }));
          }}
          onSelectEvent={setSelectedEvent}
        />
      </main>

      <header className="floating-header" aria-label="En-tête de l’observatoire">
        <div className="brand"><span className="brand-mark"><MapPinned size={18} /></span><div><h1>Cameroon DataViz</h1><p>Observatoire national</p></div></div>
        {snapshot.is_demo && <span className="demo-chip" title="Données synthétiques"><AlertTriangle size={13} /> Démo</span>}
        <button type="button" className="header-icon-button" onClick={() => setTheme((current) => current === "dark" ? "light" : "dark")} aria-label={theme === "dark" ? "Activer le mode jour" : "Activer le mode nuit"} title={theme === "dark" ? "Mode Jour" : "Mode Nuit"}>{theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}</button>
        <button type="button" className="methodology-button" onClick={() => setMethodologyOpen(true)}><BookOpen size={14} /><span>Méthodologie</span></button>
      </header>

      {snapshot.is_demo && <div className="demo-notice" role="status">Données synthétiques · non validées</div>}

      <aside className={`control-card ${panelOpen ? "open" : "collapsed"}`} aria-label="Outils d’analyse">
        <button type="button" className="panel-toggle" onClick={() => setPanelOpen((open) => !open)} aria-expanded={panelOpen} aria-label={panelOpen ? "Replier le panneau" : "Ouvrir le panneau"}>{panelOpen ? <PanelRightClose size={18} /> : <PanelRightOpen size={18} />}</button>
        {panelOpen && <>
          <div className="control-card-toolbar">
            <label className="metric-control"><span>Indicateur cartographié</span><select value={filters.metric} onChange={(event) => setFilters((current) => ({ ...current, metric: event.target.value as ImpactMetric }))}>{(Object.keys(METRIC_LABELS) as ImpactMetric[]).map((metric) => <option key={metric} value={metric}>{METRIC_LABELS[metric]}</option>)}</select></label>
            <div className="quick-exports" aria-label="Exports rapides">
              <button type="button" onClick={() => triggerDownload("telegram_data.csv", eventsToCsv(mapEvents), "text/csv;charset=utf-8")}><Download size={13} /> CSV</button>
              <button type="button" onClick={() => triggerDownload("telegram_data.geojson", JSON.stringify(eventsToGeoJson(mapEvents), null, 2), "application/geo+json")}><Download size={13} /> GeoJSON</button>
            </div>
          </div>
          <WorkspacePanel allEvents={normalizedEvents} events={filteredEvents} filters={filters} mentionsByEvent={snapshot.mentions_by_event} mode={panelMode} comparison={comparison} theme={theme} onModeChange={setPanelMode} onComparisonChange={setComparison} onFiltersChange={setFilters} onSelectEvent={setSelectedEvent} />
        </>}
      </aside>

      <MethodologyModal open={methodologyOpen} snapshot={snapshot} onClose={() => setMethodologyOpen(false)} />
      <EventDrawer event={selectedEvent} mentions={selectedEvent ? snapshot.mentions_by_event[String(selectedEvent.event_id)] ?? [] : []} publicChannelConfigured={snapshot.public_channel_configured} onClose={() => setSelectedEvent(null)} />
    </div>
  );
}
