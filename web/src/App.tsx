import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { AlertTriangle, BookOpen, Check, ChevronDown, ChevronUp, Download, Link, MapPinned, Moon, PanelRightClose, PanelRightOpen, Sun } from "lucide-react";
import demoSnapshot from "./data/demo_snapshot.json";
import { CameroonMap } from "./components/CameroonMap";
import { EventDrawer } from "./components/EventDrawer";
import { MethodologyModal } from "./components/MethodologyModal";
import { WorkspacePanel, type PanelMode } from "./components/WorkspacePanel";
import { DEFAULT_FILTERS, METRIC_LABELS, eventsToCsv, eventsToGeoJson, filterComparisonEvents, filterEvents, withPublicationDateFallback } from "./lib/analytics";
import type { ComparisonSelection, ImpactMetric, Theme, WebEvent, WebSnapshot } from "./types";

const THEME_STORAGE_KEY = "cameroon-dataviz-theme";
const PANEL_WIDTH_STORAGE_KEY = "cameroon-dataviz-panel-width";
const MIN_PANEL_WIDTH = 340;
const MAX_PANEL_WIDTH = 680;
const SHAREABLE_FILTER_KEYS = ["region", "city", "eventType", "eventSubtype", "contextTag", "dateFrom", "dateTo", "search"] as const;
const IMPACT_METRICS = new Set<ImpactMetric>(["events", "death_count", "injured_count", "kidnapped_count", "missing_count", "displaced_count", "arrested_count", "rescued_count"]);

function initialFilters() {
  const params = new URLSearchParams(window.location.search);
  const metric = params.get("metric");
  return {
    ...DEFAULT_FILTERS,
    region: params.get("region") ?? "",
    city: params.get("city") ?? "",
    eventType: params.get("eventType") ?? "",
    eventSubtype: params.get("eventSubtype") ?? "",
    contextTag: params.get("contextTag") ?? "",
    dateFrom: params.get("dateFrom") ?? "",
    dateTo: params.get("dateTo") ?? "",
    search: params.get("search") ?? "",
    fatalOnly: params.get("fatalOnly") === "true",
    metric: metric && IMPACT_METRICS.has(metric as ImpactMetric) ? metric as ImpactMetric : DEFAULT_FILTERS.metric,
  };
}

function formatSnapshotFreshness(exportedAt: string, count: number): string {
  const date = new Date(exportedAt);
  const formatted = Number.isNaN(date.getTime()) ? null : new Intl.DateTimeFormat("fr-FR", { day: "2-digit", month: "2-digit" }).format(date);
  return `${formatted ? `MAJ ${formatted} · ` : ""}${count} faits`;
}

async function copyText(value: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("Copie indisponible");
}

function initialPanelWidth(): number {
  const raw = Number(localStorage.getItem(PANEL_WIDTH_STORAGE_KEY));
  return Number.isFinite(raw) && raw >= MIN_PANEL_WIDTH && raw <= MAX_PANEL_WIDTH ? raw : 410;
}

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
  const [filters, setFilters] = useState(initialFilters);
  const [panelMode, setPanelMode] = useState<PanelMode>("analysis");
  const [comparison, setComparison] = useState<ComparisonSelection>({ dimension: "city", keys: [] });
  const [selectedEvent, setSelectedEvent] = useState<WebEvent | null>(null);
  const [methodologyOpen, setMethodologyOpen] = useState(false);
  const [disclaimerOpen, setDisclaimerOpen] = useState<boolean>(() => {
    try { return window.localStorage.getItem("cameroon-dataviz-disclaimer-v1") !== "accepted"; } catch { return true; }
  });
  const dismissDisclaimer = () => {
    setDisclaimerOpen(false);
    try { window.localStorage.setItem("cameroon-dataviz-disclaimer-v1", "accepted"); } catch {}
  };
  const [panelOpen, setPanelOpen] = useState<boolean>(() => typeof window === "undefined" ? true : window.innerWidth > 1024);
  const sheetTouchY = useRef<number | null>(null);
  const onSheetTouchStart = (e: React.TouchEvent) => { sheetTouchY.current = e.touches[0]?.clientY ?? null; };
  const onSheetTouchEnd = (e: React.TouchEvent) => {
    const startY = sheetTouchY.current;
    sheetTouchY.current = null;
    if (startY === null) return;
    const deltaY = (e.changedTouches[0]?.clientY ?? startY) - startY;
    if (deltaY < -35) setPanelOpen(true);
    else if (deltaY > 35) setPanelOpen(false);
  };
  const [panelWidth, setPanelWidth] = useState<number>(initialPanelWidth);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [linkCopied, setLinkCopied] = useState(false);
  const [snapshotError, setSnapshotError] = useState(false);
  const [snapshotRetry, setSnapshotRetry] = useState(0);
  const closeEvent = useCallback(() => setSelectedEvent(null), []);
  const closeMethodology = useCallback(() => setMethodologyOpen(false), []);

  const share = async () => {
    const url = new URL(window.location.href);
    url.search = "";
    for (const key of SHAREABLE_FILTER_KEYS) {
      if (filters[key]) url.searchParams.set(key, filters[key]);
    }
    if (filters.fatalOnly) url.searchParams.set("fatalOnly", "true");
    if (filters.metric !== DEFAULT_FILTERS.metric) url.searchParams.set("metric", filters.metric);
    window.history.replaceState(null, "", url);
    try {
      await copyText(url.toString());
      setLinkCopied(true);
      window.setTimeout(() => setLinkCopied(false), 1800);
    } catch {
      setLinkCopied(false);
    }
  };

  const startResize = (startEvent: React.PointerEvent<HTMLDivElement>) => {
    startEvent.preventDefault();
    const startX = startEvent.clientX;
    const startW = panelWidth;
    let latestW = startW;
    document.body.style.cursor = "ew-resize";
    document.body.style.userSelect = "none";
    const onMove = (moveEvent: PointerEvent) => {
      const maxAllowed = Math.min(MAX_PANEL_WIDTH, window.innerWidth - 160);
      latestW = Math.round(Math.max(MIN_PANEL_WIDTH, Math.min(maxAllowed, startW + (startX - moveEvent.clientX))));
      setPanelWidth(latestW);
    };
    const onUp = () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      localStorage.setItem(PANEL_WIDTH_STORAGE_KEY, String(latestW));
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  }, [theme]);

  useEffect(() => {
    const controller = new AbortController();
    setSnapshotError(false);
    fetch("/data/web_snapshot.json", { cache: "no-cache", signal: controller.signal })
      .then((response) => response.ok ? response.json() as Promise<WebSnapshot> : Promise.reject(new Error("Snapshot indisponible")))
      .then((data) => {
        if (Array.isArray(data.events) && data.events.length > 0) {
          setSnapshot(data);
        } else {
          setSnapshot(demoSnapshot as WebSnapshot);
          setSnapshotError(true);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) { setSnapshot(demoSnapshot as WebSnapshot); setSnapshotError(true); }
      });
    return () => controller.abort();
  }, [snapshotRetry]);

  const resetFilters = () => {
    setFilters(DEFAULT_FILTERS);
    window.history.replaceState(null, "", window.location.pathname);
  };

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
    <div className="app-shell">
      <header className="floating-header" aria-label="En-tête Cameroon DataViz">
        <div className="brand"><span className="brand-mark"><MapPinned size={18} /></span><div><h1>Cameroon DataViz</h1><p>Projet indépendant · Non officiel</p></div></div>
        <div className="header-status">
          {snapshot.is_demo && <span className="demo-chip" title="Données synthétiques"><AlertTriangle size={13} /> Démo</span>}
          <span className="snapshot-freshness">{formatSnapshotFreshness(snapshot.exported_at, normalizedEvents.length)}</span>
        </div>
        <button type="button" className="share-button" aria-label={linkCopied ? "Lien copié" : "Partager"} title={linkCopied ? "Lien copié" : "Partager"} onClick={() => void share()}>{linkCopied ? <Check size={13} /> : <Link size={13} />}<span>{linkCopied ? "Lien copié" : "Partager"}</span></button>
        <button type="button" className="header-icon-button" onClick={() => setTheme((current) => current === "dark" ? "light" : "dark")} aria-label={theme === "dark" ? "Activer le mode jour" : "Activer le mode nuit"} title={theme === "dark" ? "Mode Jour" : "Mode Nuit"}>{theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}</button>
        <button type="button" className="methodology-button" aria-label="Avertissement" title="Avertissement" onClick={() => setMethodologyOpen(true)}><BookOpen size={14} /><span>Avertissement</span></button>
      </header>

      {disclaimerOpen && (
        <div className="disclaimer-banner" role="dialog" aria-label="Avertissement sources non officielles">
          <AlertTriangle size={16} className="disclaimer-icon" />
          <p>
            <strong>Projet indépendant — Sources non officielles.</strong> Données issues de publications Telegram publiques, pouvant contenir des erreurs ou omissions. Aucune responsabilité engagée ; retrait de données ou fermeture du site possible à tout moment.
          </p>
          <div className="disclaimer-actions">
            <button type="button" className="disclaimer-link" onClick={() => setMethodologyOpen(true)}>Détails</button>
            <button type="button" className="disclaimer-accept" onClick={dismissDisclaimer}>J’ai compris</button>
          </div>
        </div>
      )}

      {snapshot.is_demo && <div className="demo-notice" role="status">Données synthétiques · non validées</div>}
      {snapshotError && <div className="snapshot-error" role="status" aria-live="polite"><span>Données réelles indisponibles — mode démonstration</span><button type="button" onClick={() => setSnapshotRetry((value) => value + 1)}>Réessayer</button></div>}

      <main className="map-workspace" aria-label="Carte interactive du Cameroun">
        <CameroonMap
          events={mapEvents}
          metric={filters.metric}
          selectedRegion={panelMode === "analysis" ? filters.region : ""}
          selectedRegions={selectedRegions}
          theme={theme}
          panelOpen={panelOpen}
          panelWidth={panelWidth}
          onSelectRegion={(region) => {
            setPanelMode("analysis");
            setFilters((current) => ({ ...current, region: current.region === region ? "" : region, city: "" }));
          }}
          onSelectEvent={setSelectedEvent}
        />
      </main>

      {panelOpen && <div className="sheet-backdrop" onClick={() => setPanelOpen(false)} aria-hidden="true" />}

      <aside
        className={`control-card ${panelOpen ? "open" : "collapsed"}`}
        style={panelOpen ? { "--panel-width": `${panelWidth}px` } as CSSProperties : undefined}
        aria-label="Outils d’analyse"
      >
        {panelOpen && (
          <div
            className="panel-resize-handle"
            role="separator"
            aria-orientation="vertical"
            aria-label="Redimensionner le panneau"
            title="Glisser pour ajuster la largeur"
            onPointerDown={startResize}
          />
        )}
        <button
          type="button"
          className="panel-toggle"
          onClick={() => setPanelOpen((open) => !open)}
          onTouchStart={onSheetTouchStart}
          onTouchEnd={onSheetTouchEnd}
          aria-expanded={panelOpen}
          aria-label={panelOpen ? "Replier le panneau d’analyse" : "Ouvrir le panneau d’analyse"}
        >
          <span className="desktop-toggle-icon">{panelOpen ? <PanelRightClose size={18} /> : <PanelRightOpen size={18} />}</span>
          <span className="sheet-handle">
            <span className="sheet-grabber" aria-hidden="true" />
            <span className="sheet-summary">
              <strong>{filteredEvents.length.toLocaleString("fr-FR")} événements</strong>
              <span className="sheet-summary-action">{panelOpen ? "Masquer" : "Analyse & filtres"} {panelOpen ? <ChevronDown size={16} /> : <ChevronUp size={16} />}</span>
            </span>
          </span>
        </button>
        {panelOpen && <>
          <div className="control-card-toolbar">
            <label className="metric-control"><span>Indicateur cartographié</span><select value={filters.metric} onChange={(event) => setFilters((current) => ({ ...current, metric: event.target.value as ImpactMetric }))}>{(Object.keys(METRIC_LABELS) as ImpactMetric[]).map((metric) => <option key={metric} value={metric}>{METRIC_LABELS[metric]}</option>)}</select></label>
            <div className="quick-exports" aria-label="Exports rapides">
              <button type="button" onClick={() => triggerDownload("telegram_data.csv", eventsToCsv(mapEvents), "text/csv;charset=utf-8")}><Download size={13} /> CSV</button>
              <button type="button" onClick={() => triggerDownload("telegram_data.geojson", JSON.stringify(eventsToGeoJson(mapEvents), null, 2), "application/geo+json")}><Download size={13} /> GeoJSON</button>
            </div>
          </div>
          <WorkspacePanel allEvents={normalizedEvents} events={filteredEvents} filters={filters} mentionsByEvent={snapshot.mentions_by_event} mode={panelMode} comparison={comparison} theme={theme} onModeChange={setPanelMode} onComparisonChange={setComparison} onFiltersChange={setFilters} onReset={resetFilters} onSelectEvent={setSelectedEvent} />
        </>}
      </aside>

      <MethodologyModal open={methodologyOpen} snapshot={snapshot} onClose={closeMethodology} />
      <EventDrawer event={selectedEvent} mentions={selectedEvent ? snapshot.mentions_by_event[String(selectedEvent.event_id)] ?? [] : []} publicChannelConfigured={snapshot.public_channel_configured} onClose={closeEvent} />
    </div>
  );
}
