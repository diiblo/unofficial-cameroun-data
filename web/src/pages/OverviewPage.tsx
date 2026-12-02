import { useMemo } from "react";
import type * as echarts from "echarts";
import { CameroonMap } from "../components/CameroonMap";
import { EChartBox } from "../components/EChartBox";
import {
  EVENT_TYPE_COLORS,
  EVENT_TYPE_LABELS,
  METRIC_LABELS,
  aggregateByField,
  sumKnown,
} from "../lib/analytics";
import type { ImpactMetric, WebEvent } from "../types";

interface OverviewPageProps {
  events: WebEvent[];
  metric: ImpactMetric;
  selectedRegion: string;
  onSelectRegion: (region: string) => void;
  onSelectEvent: (event: WebEvent) => void;
}

export function OverviewPage({
  events,
  metric,
  selectedRegion,
  onSelectRegion,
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
        data: topCities.map((c) => c.value),
        itemStyle: { color: "#f59e0b", borderRadius: [0, 4, 4, 0] },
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
        data: byType.map((item) => ({
          name: EVENT_TYPE_LABELS[item.name] ?? item.name,
          value: item.value,
          itemStyle: { color: EVENT_TYPE_COLORS[item.name] ?? "#64748b" },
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
          <strong className="kpi-value">{deaths.total}</strong>
          <span className="kpi-sub">{deaths.knownCount} renseigné(s) · {deaths.unknownCount} non précisé(s)</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Blessés signalés</span>
          <strong className="kpi-value">{injured.total}</strong>
          <span className="kpi-sub">{injured.knownCount} renseigné(s) · {injured.unknownCount} non précisé(s)</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Kidnappés / Disparus</span>
          <strong className="kpi-value">{kidnapped.total + missing.total}</strong>
          <span className="kpi-sub">{kidnapped.total} kidnappé(s) · {missing.total} disparu(s)</span>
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
              <EChartBox option={citiesOption} height={240} />
            )}
          </div>

          <div className="panel">
            <div className="panel-head">
              <h2>Répartition par catégorie</h2>
            </div>
            {byType.length === 0 ? (
              <p className="empty-state">Aucune donnée pour ces filtres.</p>
            ) : (
              <EChartBox option={typesOption} height={220} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
