import { useMemo, useState } from "react";
import type * as echarts from "echarts";
import { EChartBox } from "../components/EChartBox";
import {
  EVENT_TYPE_COLORS,
  EVENT_TYPE_LABELS,
  METRIC_LABELS,
  formatKnownTotal,
  monthlySeries,
  sumKnown,
} from "../lib/analytics";
import type { ImpactMetric, WebEvent } from "../types";

interface ComparePageProps {
  events: WebEvent[];
  metric: ImpactMetric;
}

export function ComparePage({ events, metric }: ComparePageProps) {
  const [mode, setMode] = useState<"city" | "region" | "year">("city");
  const options = useMemo(() => {
    if (mode === "year") {
      return [...new Set(events.map((e) => e.event_date?.slice(0, 4)).filter(Boolean) as string[])].sort();
    }
    return [...new Set(events.map((e) => e[mode]).filter(Boolean) as string[])].sort();
  }, [events, mode]);

  const [leftKey, setLeftKey] = useState<string>("Douala");
  const [rightKey, setRightKey] = useState<string>("Yaoundé");

  const effectiveLeft = options.includes(leftKey) ? leftKey : options[0] ?? "";
  const effectiveRight = options.includes(rightKey) ? rightKey : options[1] ?? options[0] ?? "";

  const filterByKey = (key: string) =>
    events.filter((e) => (mode === "year" ? e.event_date?.slice(0, 4) === key : e[mode] === key));

  const leftEvents = useMemo(() => filterByKey(effectiveLeft), [events, mode, effectiveLeft]);
  const rightEvents = useMemo(() => filterByKey(effectiveRight), [events, mode, effectiveRight]);

  const trend = useMemo(() => monthlySeries(events, metric), [events, metric]);

  const trendOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    tooltip: { trigger: "axis" },
    legend: { textStyle: { color: "#cbd5e1" }, bottom: 0 },
    grid: { left: 48, right: 20, top: 18, bottom: 52 },
    xAxis: { type: "category", data: trend.months, axisLabel: { color: "#94a3b8" } },
    yAxis: { type: "value", axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "#1e293b" } } },
    series: Object.entries(trend.byType).map(([etype, values]) => ({
      name: EVENT_TYPE_LABELS[etype] ?? etype,
      type: "bar",
      stack: "total",
      data: values,
      itemStyle: { color: EVENT_TYPE_COLORS[etype] ?? "#64748b" },
    })),
  };

  const compareTypes = [...new Set([...leftEvents, ...rightEvents].map((e) => e.event_type))].sort();
  const leftStats = sumKnown(leftEvents, metric);
  const rightStats = sumKnown(rightEvents, metric);
  const compareOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    legend: { textStyle: { color: "#cbd5e1" }, bottom: 0 },
    grid: { left: 48, right: 20, top: 18, bottom: 44 },
    xAxis: {
      type: "category",
      data: compareTypes.map((t) => EVENT_TYPE_LABELS[t] ?? t),
      axisLabel: { color: "#cbd5e1", interval: 0, rotate: 12 },
    },
    yAxis: { type: "value", axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "#1e293b" } } },
    series: [
      {
        name: effectiveLeft || "Sélection A",
        type: "bar",
        data: compareTypes.map((t) => sumKnown(leftEvents.filter((e) => e.event_type === t), metric).total),
        itemStyle: { color: "#f59e0b" },
      },
      {
        name: effectiveRight || "Sélection B",
        type: "bar",
        data: compareTypes.map((t) => sumKnown(rightEvents.filter((e) => e.event_type === t), metric).total),
        itemStyle: { color: "#38bdf8" },
      },
    ],
  };

  return (
    <div className="page-stack">
      <div className="panel">
        <div className="panel-head">
          <h2>Évolution mensuelle — {METRIC_LABELS[metric]}</h2>
          <span className="panel-sub">Événements datés uniquement</span>
        </div>
        {trend.months.length === 0 ? (
          <p className="empty-state">Aucun événement daté dans la sélection courante.</p>
        ) : (
          <EChartBox option={trendOption} height={290} />
        )}
      </div>

      <div className="panel">
        <div className="panel-head">
          <h2>Comparateur territorial et temporel</h2>
          <div className="compare-controls">
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as "city" | "region" | "year")}
              aria-label="Mode de comparaison"
            >
              <option value="city">Comparer 2 villes</option>
              <option value="region">Comparer 2 régions</option>
              <option value="year">Comparer 2 années</option>
            </select>
            <select value={effectiveLeft} onChange={(e) => setLeftKey(e.target.value)} aria-label="Côté A">
              {options.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
            <span className="vs-pill">vs</span>
            <select value={effectiveRight} onChange={(e) => setRightKey(e.target.value)} aria-label="Côté B">
              {options.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="compare-summary">
          <div className="kpi-card">
            <span className="kpi-label">{effectiveLeft || "A"}</span>
            <strong className="kpi-value">{formatKnownTotal(leftStats)}</strong>
            <span className="kpi-sub">
              {leftEvents.length} événement(s){leftStats.unknownCount ? ` · ${leftStats.unknownCount} non précisé(s)` : ""}
            </span>
          </div>
          <div className="kpi-card">
            <span className="kpi-label">{effectiveRight || "B"}</span>
            <strong className="kpi-value">{formatKnownTotal(rightStats)}</strong>
            <span className="kpi-sub">
              {rightEvents.length} événement(s){rightStats.unknownCount ? ` · ${rightStats.unknownCount} non précisé(s)` : ""}
            </span>
          </div>
        </div>

        {compareTypes.length > 0 && <EChartBox option={compareOption} height={270} />}
      </div>
    </div>
  );
}
