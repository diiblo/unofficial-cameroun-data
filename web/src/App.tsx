import { useEffect, useMemo, useState } from "react";
import { BarChart3, BookOpen, Compass, Map as MapIcon, AlertTriangle } from "lucide-react";
import demoSnapshot from "./data/demo_snapshot.json";
import { EventDrawer } from "./components/EventDrawer";
import { FilterBar } from "./components/FilterBar";
import { DEFAULT_FILTERS, filterEvents } from "./lib/analytics";
import { ComparePage } from "./pages/ComparePage";
import { ExplorePage } from "./pages/ExplorePage";
import { MethodologyPage } from "./pages/MethodologyPage";
import { OverviewPage } from "./pages/OverviewPage";
import type { FilterState, WebEvent, WebSnapshot } from "./types";

type TabId = "overview" | "explore" | "compare" | "methodology";

export function App() {
  const [snapshot, setSnapshot] = useState<WebSnapshot>(demoSnapshot as WebSnapshot);
  const [tab, setTab] = useState<TabId>("overview");
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS);
  const [selectedEvent, setSelectedEvent] = useState<WebEvent | null>(null);

  useEffect(() => {
    let active = true;
    fetch("/data/web_snapshot.json", { cache: "no-cache" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: WebSnapshot | null) => {
        if (active && data && Array.isArray(data.events) && data.events.length > 0) {
          setSnapshot(data);
        }
      })
      .catch(() => {
        // Repli sur le jeu de démonstration synthétique tant qu’aucun export réel non vide n’est monté.
      });
    return () => {
      active = false;
    };
  }, []);

  const filteredEvents = useMemo(
    () => filterEvents(snapshot.events, filters),
    [snapshot.events, filters],
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-dot" />
          <div>
            <h1>Observatoire Telegram Data — Cameroun</h1>
            <p>Faits de sécurité publique signalés, dédupliqués et sourcés</p>
          </div>
        </div>
        <nav className="nav-tabs" aria-label="Navigation principale">
          <button type="button" className={tab === "overview" ? "active" : ""} onClick={() => setTab("overview")}>
            <MapIcon size={15} /> Vue d’ensemble
          </button>
          <button type="button" className={tab === "explore" ? "active" : ""} onClick={() => setTab("explore")}>
            <Compass size={15} /> Explorer
          </button>
          <button type="button" className={tab === "compare" ? "active" : ""} onClick={() => setTab("compare")}>
            <BarChart3 size={15} /> Statistiques & Comparateur
          </button>
          <button type="button" className={tab === "methodology" ? "active" : ""} onClick={() => setTab("methodology")}>
            <BookOpen size={15} /> Méthodologie
          </button>
        </nav>
      </header>

      {snapshot.is_demo && (
        <div className="demo-banner" role="status">
          <AlertTriangle size={16} />
          <span>
            <strong>Données de démonstration synthétiques</strong> — aucun événement validé exporté dans{" "}
            <code>data/output/web/web_snapshot.json</code> pour le moment. Exécutez{" "}
            <code>python3 scripts/run_app_local.py export all --output-dir /app/data/output/web</code> après revue humaine
            pour afficher vos données réelles.
          </span>
        </div>
      )}

      <main className="main-content">
        {tab !== "methodology" && (
          <FilterBar
            events={snapshot.events}
            resultCount={filteredEvents.length}
            filters={filters}
            onChange={setFilters}
          />
        )}

        {tab === "overview" && (
          <OverviewPage
            events={filteredEvents}
            metric={filters.metric}
            selectedRegion={filters.region}
            selectedCity={filters.city}
            selectedEventType={filters.eventType}
            onSelectRegion={(region) => setFilters((prev) => ({ ...prev, region, city: "" }))}
            onSelectCity={(city) => setFilters((prev) => ({ ...prev, city: prev.city === city ? "" : city }))}
            onSelectEventType={(eventType) =>
              setFilters((prev) => ({
                ...prev,
                eventType: prev.eventType === eventType ? "" : eventType,
                eventSubtype: "",
              }))
            }
            onSelectEvent={setSelectedEvent}
          />
        )}
        {tab === "explore" && (
          <ExplorePage
            events={filteredEvents}
            mentionsByEvent={snapshot.mentions_by_event}
            onSelectEvent={setSelectedEvent}
          />
        )}
        {tab === "compare" && <ComparePage events={filteredEvents} metric={filters.metric} />}
        {tab === "methodology" && <MethodologyPage snapshot={snapshot} />}
      </main>

      <EventDrawer
        event={selectedEvent}
        mentions={selectedEvent ? snapshot.mentions_by_event[String(selectedEvent.event_id)] ?? [] : []}
        publicChannelConfigured={snapshot.public_channel_configured}
        onClose={() => setSelectedEvent(null)}
      />
    </div>
  );
}
