import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, BookOpen, Download, MapPinned } from "lucide-react";
import demoSnapshot from "./data/demo_snapshot.json";
import { CameroonMap } from "./components/CameroonMap";
import { EventDrawer } from "./components/EventDrawer";
import { MethodologyModal } from "./components/MethodologyModal";
import { WorkspacePanel, type PanelMode } from "./components/WorkspacePanel";
import { DEFAULT_FILTERS, METRIC_LABELS, eventsToCsv, eventsToGeoJson, filterComparisonEvents, filterEvents } from "./lib/analytics";
import type { ComparisonSelection, FilterState, ImpactMetric, WebEvent, WebSnapshot } from "./types";

function triggerDownload(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function App() {
  const [snapshot, setSnapshot] = useState<WebSnapshot>(demoSnapshot as WebSnapshot);
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS);
  const [panelMode, setPanelMode] = useState<PanelMode>("analysis");
  const [comparison, setComparison] = useState<ComparisonSelection>({ dimension: "city", keys: [] });
  const [selectedEvent, setSelectedEvent] = useState<WebEvent | null>(null);
  const [methodologyOpen, setMethodologyOpen] = useState(false);

  useEffect(() => {
    let active = true;
    fetch("/data/web_snapshot.json", { cache: "no-cache" })
      .then((response) => response.ok ? response.json() as Promise<WebSnapshot> : null)
      .then((data) => {
        if (active && data && Array.isArray(data.events) && data.events.length > 0) setSnapshot(data);
      })
      .catch(() => {
        // Le snapshot synthétique typé reste le repli explicite lorsque l’export réel est indisponible.
      });
    return () => { active = false; };
  }, []);

  const filteredEvents = useMemo(() => filterEvents(snapshot.events, filters), [snapshot.events, filters]);
  const mapEvents = useMemo(
    () => panelMode === "compare" && comparison.keys.length > 0
      ? filterComparisonEvents(snapshot.events, comparison.dimension, comparison.keys)
      : filteredEvents,
    [comparison, filteredEvents, panelMode, snapshot.events],
  );
  const selectedRegions = panelMode === "compare" && comparison.dimension === "region" ? comparison.keys : [];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand"><span className="brand-mark"><MapPinned size={20} /></span><div><h1>Cameroon DataViz</h1><p>Observatoire des faits de sécurité publique</p></div></div>
        {snapshot.is_demo && <div className="demo-badge" role="status"><AlertTriangle size={14} /><span><strong>Démo synthétique</strong><small>Données fictives, non validées</small></span></div>}
        <div className="header-actions">
          <label className="metric-control"><span>Indicateur</span><select value={filters.metric} onChange={(event) => setFilters((current) => ({ ...current, metric: event.target.value as ImpactMetric }))}>{(Object.keys(METRIC_LABELS) as ImpactMetric[]).map((metric) => <option key={metric} value={metric}>{METRIC_LABELS[metric]}</option>)}</select></label>
          <div className="quick-exports" aria-label="Exports rapides">
            <button type="button" onClick={() => triggerDownload("telegram_data.csv", eventsToCsv(mapEvents), "text/csv;charset=utf-8")}><Download size={14} /> CSV</button>
            <button type="button" onClick={() => triggerDownload("telegram_data.geojson", JSON.stringify(eventsToGeoJson(mapEvents), null, 2), "application/geo+json")}><Download size={14} /> GeoJSON</button>
          </div>
          <button type="button" className="methodology-button" onClick={() => setMethodologyOpen(true)}><BookOpen size={14} /> Méthodologie</button>
        </div>
      </header>
      {snapshot.is_demo && <div className="demo-strip"><AlertTriangle size={14} /><span>Mode démonstration : ces données sont entièrement synthétiques et servent uniquement à prévisualiser l’interface.</span></div>}
      <main className="workspace">
        <section className="map-workspace" aria-label="Carte interactive du Cameroun">
          <div className="map-heading"><div><span className="eyebrow">Couverture nationale</span><h2>{METRIC_LABELS[filters.metric]}</h2></div><div className="map-count"><strong>{mapEvents.length}</strong><span>faits affichés</span></div></div>
          <CameroonMap events={mapEvents} metric={filters.metric} selectedRegion={panelMode === "analysis" ? filters.region : ""} selectedRegions={selectedRegions} onSelectRegion={(region) => { setPanelMode("analysis"); setFilters((current) => ({ ...current, region: current.region === region ? "" : region, city: "" })); }} onSelectEvent={setSelectedEvent} />
        </section>
        <WorkspacePanel allEvents={snapshot.events} events={filteredEvents} filters={filters} mentionsByEvent={snapshot.mentions_by_event} mode={panelMode} comparison={comparison} onModeChange={setPanelMode} onComparisonChange={setComparison} onFiltersChange={setFilters} onSelectEvent={setSelectedEvent} />
      </main>
      <MethodologyModal open={methodologyOpen} snapshot={snapshot} onClose={() => setMethodologyOpen(false)} />
      <EventDrawer event={selectedEvent} mentions={selectedEvent ? snapshot.mentions_by_event[String(selectedEvent.event_id)] ?? [] : []} publicChannelConfigured={snapshot.public_channel_configured} onClose={() => setSelectedEvent(null)} />
    </div>
  );
}
