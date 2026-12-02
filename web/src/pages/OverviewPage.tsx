import { useMemo } from "react";
import type * as echarts from "echarts";
import { CameroonMap } from "../components/CameroonMap";
import { EChartBox } from "../components/EChartBox";
import {
  EVENT_TYPE_COLORS,
  EVENT_TYPE_LABELS,
  METRIC_LABELS,
  aggregateByField,
  formatKnownTotal,
  sumKnown,
} from "../lib/analytics";
import type { ImpactMetric, WebEvent } from "../types";

interface OverviewPageProps {
  events: WebEvent[];
  metric: ImpactMetric;
  selectedRegion: string;
  selectedCity: string;
  selectedEventType: string;
  onSelectRegion: (region: string) => void;
  onSelectCity: (city: string) => void;
  onSelectEventType: (eventType: string) => void;
  onSelectEvent: (event: WebEvent) => void;
}

export function OverviewPage({
  events,
  metric,
  selectedRegion,
  selectedCity,
  selectedEventType,
  onSelectRegion,
  onSelectCity,
  onSelectEventType,
  onSelectEvent,
}: OverviewPageProps) {
  const deaths = useMemo(() => sumKnown(events, "death_count"), [events]);
  const injured = useMemo(() => sumKnown(events, "injured_count"), [events]);
  const kidnapped = useMemo(() => sumKnown(events, "kidnapped_count"), [events]);
  const missing = useMemo(() => sumKnown(events, "missing_count"), [events]);

  const topCities = useMemo(
    () => aggregateByField(events, "city", metric, 10).filter((item) => item.name !== "Non précisé"),
    [events, metric],
  );
  const byType = useMemo(() => aggregateByField(events, "event_type", metric, 10), [events, metric]);

  const citiesOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 100, right: 20, top: 12, bottom: 24 },
    xAxis: { type: "value", axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "#1e293b" } } },
    yAxis: {
      type: "category",
      inverse: true,
      data: topCities.map((c) => c.name),
      axisLabel: { color: "#e2e8f0" },
    },
    series: [
      {
        name: METRIC_LABELS[metric],
        type: "bar",
        data: topCities.map((c) => ({
          value: c.value,
          itemStyle: {
            color: selectedCity === c.name ? "#fbbf24" : "#d97706",
            opacity: selectedCity && selectedCity !== c.name ? 0.42 : 1,
            borderColor: selectedCity === c.name ? "#fef3c7" : "transparent",
            borderWidth: selectedCity === c.name ? 2 : 0,
            borderRadius: [0, 5, 5, 0],
          },
        })),
      },
    ],
  };

  const typesOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    tooltip: { trigger: "item" },
    series: [
      {
        type: "pie",
        radius: ["42%", "72%"],
        label: { color: "#e2e8f0", fontSize: 11 },
        selectedMode: "single",
        data: byType.map((item) => ({
          name: EVENT_TYPE_LABELS[item.name] ?? item.name,
          value: item.value,
          eventType: item.name,
          selected: selectedEventType === item.name,
          itemStyle: {
            color: EVENT_TYPE_COLORS[item.name] ?? "#64748b",
            opacity: selectedEventType && selectedEventType !== item.name ? 0.38 : 1,
            borderColor: selectedEventType === item.name ? "#f8fafc" : "#0f172a",
            borderWidth: selectedEventType === item.name ? 3 : 1,
          },
        })),
      },
    ],
  };

  return (
    <div className="page-stack">
      <div className="kpi-grid">
        <div className="kpi-card">
          <span className="kpi-label">Événements canoniques</span>
          <strong className="kpi-value">{events.length}</strong>
          <span className="kpi-sub">Dédupliqués et validés</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Décès signalés</span>
          <strong className="kpi-value">{formatKnownTotal(deaths)}</strong>
          <span className="kpi-sub">{deaths.knownCount} renseigné(s) · {deaths.unknownCount} non précisé(s)</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Blessés signalés</span>
          <strong className="kpi-value">{formatKnownTotal(injured)}</strong>
          <span className="kpi-sub">{injured.knownCount} renseigné(s) · {injured.unknownCount} non précisé(s)</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Kidnappés / Disparus</span>
          <strong className="kpi-value">
            {formatKnownTotal({
              total: kidnapped.total + missing.total,
              knownCount: kidnapped.knownCount + missing.knownCount,
            })}
          </strong>
          <span className="kpi-sub">
            {formatKnownTotal(kidnapped)} kidnappé(s) · {formatKnownTotal(missing)} disparu(s)
          </span>
        </div>
      </div>

      <div className="overview-grid">
        <div className="panel map-panel">
          <div className="panel-head">
            <h2>Carte du Cameroun — {METRIC_LABELS[metric]}</h2>
            <span className="panel-sub">Cliquer sur une région pour filtrer, ou sur un point pour voir la fiche</span>
          </div>
          <CameroonMap
            events={events}
            metric={metric}
            selectedRegion={selectedRegion}
            onSelectRegion={onSelectRegion}
            onSelectEvent={onSelectEvent}
          />
        </div>

        <div className="side-charts">
          <div className="panel">
            <div className="panel-head">
              <h2>Top 10 villes — {METRIC_LABELS[metric]}</h2>
            </div>
            {topCities.length === 0 ? (
              <p className="empty-state">Aucune ville renseignée pour ces filtres.</p>
            ) : (
              <EChartBox
                option={citiesOption}
                height={240}
                ariaLabel="Classement interactif des dix premières villes"
                onChartClick={(params) => typeof params.name === "string" && onSelectCity(params.name)}
              />
            )}
            <p className="chart-hint">Cliquer sur une barre pour {selectedCity ? "retirer ou remplacer" : "appliquer"} le filtre ville.</p>
          </div>

          <div className="panel">
            <div className="panel-head">
              <h2>Répartition par catégorie</h2>
            </div>
            {byType.length === 0 ? (
              <p className="empty-state">Aucune donnée pour ces filtres.</p>
            ) : (
              <EChartBox
                option={typesOption}
                height={220}
                ariaLabel="Répartition interactive des événements par catégorie"
                onChartClick={(params) => {
                  const data = params.data as { eventType?: unknown } | undefined;
                  if (typeof data?.eventType === "string") onSelectEventType(data.eventType);
                }}
              />
            )}
            <p className="chart-hint">Cliquer sur une catégorie pour activer ou retirer ce filtre.</p>
          </div>
        </div>
      </div>
    </div>
  );
}
