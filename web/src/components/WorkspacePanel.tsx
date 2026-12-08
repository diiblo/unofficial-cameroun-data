import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { CalendarDays, Check, ChevronDown, ExternalLink, RotateCcw, Search, Skull, X } from "lucide-react";
import type { EChartsCoreOption } from "echarts/core";
import { EChartBox } from "./EChartBox";
import {
  COMPARISON_METRICS,
  CONTEXT_TAG_LABELS,
  EVENT_SUBTYPE_LABELS,
  EVENT_TYPE_COLORS,
  EVENT_TYPE_LABELS,
  aggregateByField,
  buildComparisonGroups,
  comparisonOptions,
  formatKnownTotal,
  formatNullableCount,
  humanizeLabel,
  monthlySeries,
  regionRanking,
  sumKnown,
} from "../lib/analytics";
import type {
  ComparisonDimension,
  ComparisonSelection,
  FilterState,
  ImpactMetric,
  WebEvent,
  WebMention,
  Theme,
} from "../types";

export type PanelMode = "analysis" | "compare" | "events";

interface WorkspacePanelProps {
  allEvents: WebEvent[];
  events: WebEvent[];
  filters: FilterState;
  mentionsByEvent: Record<string, WebMention[]>;
  mode: PanelMode;
  comparison: ComparisonSelection;
  theme: Theme;
  onModeChange: (mode: PanelMode) => void;
  onComparisonChange: (selection: ComparisonSelection) => void;
  onFiltersChange: (filters: FilterState) => void;
  onReset: () => void;
  onSelectEvent: (event: WebEvent) => void;
}

const DIMENSION_LABELS: Record<ComparisonDimension, string> = {
  city: "Villes",
  region: "Régions",
  event_type: "Catégories",
  event_subtype: "Sous-catégories",
  year: "Années",
};

const SERIES_COLORS = ["#aa794b", "#62858d", "#8d7890", "#6d8972", "#ac7276", "#9a884f"];
const CHART_COLORS = {
  dark: { text: "#a7a8a6", ink: "#ebeae7", grid: "#35383c", surface: "#15181d", series: "#a49b88", selection: "#d7ad71", area: "rgba(164,155,136,.12)" },
  light: { text: "#5d5c56", ink: "#17191c", grid: "#dedbd4", surface: "#ffffff", series: "#80745d", selection: "#80551f", area: "rgba(128,116,93,.12)" },
};
type ClearableFilter = "region" | "city" | "eventType" | "eventSubtype" | "contextTag" | "dateFrom" | "dateTo" | "search" | "fatalOnly";

function activeFilterEntries(filters: FilterState): Array<[ClearableFilter, string]> {
  return [
    filters.region && ["region", `Région · ${filters.region}`],
    filters.city && ["city", `Ville · ${filters.city}`],
    filters.eventType && ["eventType", EVENT_TYPE_LABELS[filters.eventType] ?? humanizeLabel(filters.eventType)],
    filters.eventSubtype && ["eventSubtype", EVENT_SUBTYPE_LABELS[filters.eventSubtype] ?? humanizeLabel(filters.eventSubtype)],
    filters.contextTag && ["contextTag", CONTEXT_TAG_LABELS[filters.contextTag] ?? humanizeLabel(filters.contextTag)],
    filters.dateFrom && ["dateFrom", `Depuis ${filters.dateFrom}`],
    filters.dateTo && ["dateTo", `Jusqu’au ${filters.dateTo}`],
    filters.search && ["search", `“${filters.search}”`],
    filters.fatalOnly && ["fatalOnly", "Avec décès signalés"],
  ].filter(Boolean) as Array<[ClearableFilter, string]>;
}

function clearActiveFilter(filters: FilterState, key: ClearableFilter): FilterState {
  if (key === "region") return { ...filters, region: "", city: "" };
  if (key === "eventType") return { ...filters, eventType: "", eventSubtype: "" };
  if (key === "fatalOnly") return { ...filters, fatalOnly: false };
  return { ...filters, [key]: "" };
}

function ActiveFilterPills({ filters, onFiltersChange }: Pick<WorkspacePanelProps, "filters" | "onFiltersChange">) {
  const entries = activeFilterEntries(filters);
  if (entries.length === 0) return null;
  return <div className="active-pills" aria-label="Filtres actifs">{entries.map(([key, label]) => <button key={key} type="button" onClick={() => onFiltersChange(clearActiveFilter(filters, key))}>{label}<X size={11} /></button>)}</div>;
}

function displayComparisonKey(key: string, dimension: ComparisonDimension): string {
  if (dimension === "event_type") return EVENT_TYPE_LABELS[key] ?? humanizeLabel(key);
  if (dimension === "event_subtype") return EVENT_SUBTYPE_LABELS[key] ?? humanizeLabel(key);
  return key;
}

function compactMetricLabel(metric: ImpactMetric): string {
  const labels: Record<ImpactMetric, string> = {
    events: "Événements",
    death_count: "Décès",
    injured_count: "Blessés",
    kidnapped_count: "Kidnappés",
    missing_count: "Disparus",
    displaced_count: "Déplacés",
    arrested_count: "Interpellés",
    rescued_count: "Secourus",
  };
  return labels[metric];
}

export function WorkspacePanel(props: WorkspacePanelProps) {
  const { mode, onModeChange } = props;
  return (
    <aside className="workspace-panel" aria-label="Outils d’analyse">
      <div className="segmented-control" role="tablist" aria-label="Mode du panneau">
        {(["analysis", "compare", "events"] as const).map((value) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={mode === value}
            className={mode === value ? "active" : ""}
            onClick={() => onModeChange(value)}
          >
            {value === "analysis" ? "Analyse" : value === "compare" ? "Comparer" : "Événements"}
          </button>
        ))}
      </div>
      <div className="panel-scroll">
        {mode === "analysis" && <AnalysisMode {...props} />}
        {mode === "compare" && <CompareMode {...props} />}
        {mode === "events" && <EventsMode {...props} />}
      </div>
    </aside>
  );
}

function AnalysisMode({ allEvents, events, filters, theme, onFiltersChange, onReset }: WorkspacePanelProps) {
  const activeFilters = activeFilterEntries(filters);
  const [filtersOpen, setFiltersOpen] = useState(activeFilters.length > 0);
  const regions = useMemo(() => [...new Set(allEvents.map((event) => event.region).filter((value): value is string => Boolean(value)))].sort(), [allEvents]);
  const cities = useMemo(
    () => [...new Set(allEvents.filter((event) => !filters.region || event.region === filters.region).map((event) => event.city).filter((value): value is string => Boolean(value)))].sort(),
    [allEvents, filters.region],
  );
  const categories = useMemo(() => [...new Set(allEvents.map((event) => event.event_type))].sort(), [allEvents]);
  const subtypes = useMemo(
    () =>
      [
        ...new Set(
          allEvents
            .filter((event) => !filters.eventType || event.event_type === filters.eventType)
            .map((event) => event.event_subtype)
            .filter((value): value is string => Boolean(value)),
        ),
      ].sort((a, b) => (EVENT_SUBTYPE_LABELS[a] ?? humanizeLabel(a)).localeCompare(EVENT_SUBTYPE_LABELS[b] ?? humanizeLabel(b), "fr")),
    [allEvents, filters.eventType],
  );
  const contextTags = useMemo(
    () =>
      [...new Set(allEvents.flatMap((event) => event.context_tags ?? []))].sort((a, b) =>
        (CONTEXT_TAG_LABELS[a] ?? humanizeLabel(a)).localeCompare(CONTEXT_TAG_LABELS[b] ?? humanizeLabel(b), "fr"),
      ),
    [allEvents],
  );
  const deaths = sumKnown(events, "death_count");
  const injured = sumKnown(events, "injured_count");
  const kidnapped = sumKnown(events, "kidnapped_count");
  const missing = sumKnown(events, "missing_count");
  const update = (patch: Partial<FilterState>) => onFiltersChange({ ...filters, ...patch });
  const topCities = aggregateByField(events, "city", filters.metric, 10);
  const byType = aggregateByField(events, "event_type", filters.metric, 8);
  const bySubtype = aggregateByField(events, "event_subtype", filters.metric, 10).filter((item) => item.name !== "Non précisé");
  const trend = monthlySeries(events, filters.metric);
  const ranking = regionRanking(events);
  const { text: chartText, grid: chartGrid, ink, surface, series, selection, area } = CHART_COLORS[theme];
  const tooltip = { backgroundColor: surface, borderColor: chartGrid, textStyle: { color: ink } };
  const trendOption: EChartsCoreOption = {
    tooltip: { trigger: "axis", ...tooltip },
    grid: { left: 38, right: 12, top: 16, bottom: 28 },
    xAxis: { type: "category", data: trend.months, axisLabel: { color: chartText, fontSize: 9, hideOverlap: true }, axisLine: { lineStyle: { color: chartGrid } } },
    yAxis: { type: "value", min: 0, minInterval: 1, axisLabel: { color: chartText, fontSize: 9 }, splitLine: { lineStyle: { color: chartGrid } } },
    series: [{ type: "line", data: trend.totals, smooth: 0.2, smoothMonotone: "x", symbolSize: 6, lineStyle: { color: series, width: 3 }, itemStyle: { color: series }, areaStyle: { color: area } }],
  };
  const citiesOption: EChartsCoreOption = {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, ...tooltip },
    grid: { left: 108, right: 12, top: 8, bottom: 20 },
    xAxis: { type: "value", minInterval: 1, axisLabel: { color: chartText }, splitLine: { lineStyle: { color: chartGrid } } },
    yAxis: { type: "category", inverse: true, data: topCities.map((item) => item.name), axisLabel: { color: chartText, fontSize: 11, width: 96, overflow: "truncate" } },
    series: [{ type: "bar", data: topCities.map((item) => ({ value: item.value, itemStyle: { color: filters.city === item.name ? selection : series, borderRadius: [0, 5, 5, 0] } })) }],
  };
  const typesOption: EChartsCoreOption = {
    tooltip: { trigger: "item", formatter: "{b}<br/><b>{c}</b> ({d}%)", ...tooltip },
    legend: { type: "scroll", bottom: 0, left: 8, right: 8, textStyle: { color: chartText, fontSize: 9 } },
    series: [{ type: "pie", radius: ["42%", "68%"], center: ["50%", "42%"], label: { show: false }, data: byType.map((item) => ({ name: EVENT_TYPE_LABELS[item.name] ?? humanizeLabel(item.name), value: item.value, eventType: item.name, itemStyle: { color: EVENT_TYPE_COLORS[item.name] ?? "#64748b" } })) }],
  };
  const subtypesOption: EChartsCoreOption = {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, ...tooltip },
    grid: { left: 118, right: 12, top: 8, bottom: 20 },
    xAxis: { type: "value", minInterval: 1, axisLabel: { color: chartText }, splitLine: { lineStyle: { color: chartGrid } } },
    yAxis: {
      type: "category",
      inverse: true,
      data: bySubtype.map((item) => EVENT_SUBTYPE_LABELS[item.name] ?? humanizeLabel(item.name)),
      axisLabel: { color: chartText, fontSize: 11, width: 106, overflow: "truncate" },
    },
    series: [
      {
        type: "bar",
        data: bySubtype.map((item) => ({
          value: item.value,
          subtypeKey: item.name,
          itemStyle: { color: filters.eventSubtype === item.name ? selection : series, borderRadius: [0, 5, 5, 0] },
        })),
      },
    ],
  };

  return (
    <div className="mode-stack analysis-stack">
      <div className="section-heading"><div><span className="eyebrow">Vue filtrée</span><h2>{events.length} événements</h2></div><button type="button" className="text-button" onClick={onReset}><RotateCcw size={13} /> Réinitialiser</button></div>
      <button type="button" className="filter-toggle" aria-expanded={filtersOpen} onClick={() => setFiltersOpen((open) => !open)}><span>Filtres · {activeFilters.length} actif{activeFilters.length === 1 ? "" : "s"}</span><ChevronDown size={15} /></button>
      {filtersOpen && <div className="filter-panel"><div className="filter-grid">
        <label><span>Du</span><input type="date" value={filters.dateFrom} onChange={(event) => update({ dateFrom: event.target.value })} /></label>
        <label><span>Au</span><input type="date" value={filters.dateTo} onChange={(event) => update({ dateTo: event.target.value })} /></label>
        <label><span>Région</span><select value={filters.region} onChange={(event) => update({ region: event.target.value, city: "" })}><option value="">Toutes</option>{regions.map((region) => <option key={region}>{region}</option>)}</select></label>
        <label><span>Ville</span><select value={filters.city} onChange={(event) => update({ city: event.target.value })}><option value="">Toutes</option>{cities.map((city) => <option key={city}>{city}</option>)}</select></label>
        <label><span>Catégorie</span><select value={filters.eventType} onChange={(event) => update({ eventType: event.target.value, eventSubtype: "" })}><option value="">Toutes</option>{categories.map((category) => <option key={category} value={category}>{EVENT_TYPE_LABELS[category] ?? humanizeLabel(category)}</option>)}</select></label>
        <label><span>Sous-catégorie</span><select value={filters.eventSubtype} onChange={(event) => update({ eventSubtype: event.target.value })}><option value="">Toutes</option>{subtypes.map((subtype) => <option key={subtype} value={subtype}>{EVENT_SUBTYPE_LABELS[subtype] ?? humanizeLabel(subtype)}</option>)}</select></label>
        {contextTags.length > 0 && (
          <label className="filter-wide"><span>Contexte</span><select value={filters.contextTag} onChange={(event) => update({ contextTag: event.target.value })}><option value="">Tous les contextes</option>{contextTags.map((tag) => <option key={tag} value={tag}>{CONTEXT_TAG_LABELS[tag] ?? humanizeLabel(tag)}</option>)}</select></label>
        )}
        <label className="filter-wide"><span>Recherche</span><div className="input-with-icon"><Search size={14} /><input value={filters.search} onChange={(event) => update({ search: event.target.value })} placeholder="Ville, quartier, mot-clé…" /></div></label>
      </div>
      <button type="button" className={`fatal-filter ${filters.fatalOnly ? "active" : ""}`} aria-pressed={filters.fatalOnly} onClick={() => update({ fatalOnly: !filters.fatalOnly })}><Skull size={14} /> Avec décès signalés uniquement</button></div>}
      <ActiveFilterPills filters={filters} onFiltersChange={onFiltersChange} />
      <div className="compact-kpis">
        <Kpi label="Événements" value={String(events.length)} />
        <Kpi label="Décès" value={formatKnownTotal(deaths)} />
        <Kpi label="Blessés" value={formatKnownTotal(injured)} />
        <Kpi label="Kidnappés / disparus" value={formatKnownTotal({ total: kidnapped.total + missing.total, knownCount: kidnapped.knownCount + missing.knownCount })} />
      </div>
      <ChartSection title="Évolution mensuelle" hint="Tendance sur les faits datés.">
        {trend.months.length ? <EChartBox option={trendOption} height={180} /> : <EmptyState />}
      </ChartSection>
      <ChartSection title="Top 10 villes" hint="Cliquez sur une barre pour filtrer.">
        {topCities.length ? <EChartBox option={citiesOption} height={Math.max(185, topCities.length * 26 + 32)} onChartClick={(params) => typeof params.name === "string" && update({ city: filters.city === params.name ? "" : params.name })} /> : <EmptyState />}
      </ChartSection>
      <ChartSection title="Répartition par catégorie" hint="Cliquez sur un segment pour filtrer.">
        {byType.length ? <EChartBox option={typesOption} height={205} onChartClick={(params) => {
          const data = params.data as { eventType?: unknown } | undefined;
          if (typeof data?.eventType === "string") update({ eventType: filters.eventType === data.eventType ? "" : data.eventType, eventSubtype: "" });
        }} /> : <EmptyState />}
      </ChartSection>
      <ChartSection title="Sous-catégories" hint="Féminicide, homicide, accident de la route…">
        {bySubtype.length ? (
          <EChartBox
            option={subtypesOption}
            height={Math.max(165, bySubtype.length * 26 + 30)}
            onChartClick={(params) => {
              const data = params.data as { subtypeKey?: unknown } | undefined;
              if (typeof data?.subtypeKey === "string") {
                update({ eventSubtype: filters.eventSubtype === data.subtypeKey ? "" : data.subtypeKey });
              }
            }}
          />
        ) : (
          <EmptyState />
        )}
      </ChartSection>
      <ChartSection title="Classement des 10 régions" hint="Part des événements filtrés.">
        <div className="region-ranking">{ranking.length ? ranking.map((region, index) => <button key={region.name} type="button" className={filters.region === region.name ? "active" : ""} onClick={() => update({ region: filters.region === region.name ? "" : region.name, city: "" })}><span className="rank-index">{index + 1}</span><strong>{region.name}</strong><span>{region.share.toFixed(1)}%</span><span>{region.eventCount} faits</span><span>{formatKnownTotal(region.deaths)} décès</span></button>) : <EmptyState />}</div>
      </ChartSection>
    </div>
  );
}

function CompareMode({ allEvents, comparison, theme, onComparisonChange }: WorkspacePanelProps) {
  const [query, setQuery] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const options = comparisonOptions(allEvents, comparison.dimension);
  const validKeys = comparison.keys.filter((key) => options.includes(key));
  const shownOptions = options.filter((option) =>
    displayComparisonKey(option, comparison.dimension).toLowerCase().includes(query.trim().toLowerCase()),
  );
  const groups = buildComparisonGroups(allEvents, comparison.dimension, validKeys);

  useEffect(() => {
    const onDocClick = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  const topAvailable = useMemo(() => {
    const counts = new Map<string, number>();
    for (const ev of allEvents) {
      const k =
        comparison.dimension === "city"
          ? ev.city
          : comparison.dimension === "region"
            ? ev.region
            : comparison.dimension === "event_type"
              ? ev.event_type
              : comparison.dimension === "event_subtype"
                ? ev.event_subtype
                : ev.event_date?.slice(0, 4) ?? null;
      if (k) counts.set(k, (counts.get(k) ?? 0) + 1);
    }
    return [...counts.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .slice(0, 3)
      .map(([k]) => k);
  }, [allEvents, comparison.dimension]);

  const { text: chartText, grid: compareGrid, surface, ink } = CHART_COLORS[theme];
  const chartOption: EChartsCoreOption = {
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: surface,
      borderColor: compareGrid,
      textStyle: { color: ink },
    },
    legend: { type: "scroll", bottom: 0, textStyle: { color: chartText, fontSize: 10 } },
    grid: { left: 42, right: 10, top: 16, bottom: 58 },
    xAxis: { type: "category", data: COMPARISON_METRICS.map(compactMetricLabel), axisLabel: { color: chartText, fontSize: 10, rotate: 18, hideOverlap: true } },
    yAxis: { type: "value", minInterval: 1, axisLabel: { color: chartText }, splitLine: { lineStyle: { color: compareGrid } } },
    series: groups.map((group, index) => ({
      name: displayComparisonKey(group.key, comparison.dimension),
      type: "bar",
      data: COMPARISON_METRICS.map((metric) => group.stats[metric].knownCount === 0 ? null : group.stats[metric].total),
      itemStyle: { color: SERIES_COLORS[index % SERIES_COLORS.length], borderRadius: [4, 4, 0, 0] },
    })),
  };
  const toggle = (key: string) =>
    onComparisonChange({
      ...comparison,
      keys: validKeys.includes(key) ? validKeys.filter((item) => item !== key) : [...validKeys, key],
    });

  return (
    <div className="mode-stack">
      <div className="section-heading">
        <div>
          <span className="eyebrow">Comparaison libre</span>
          <h2>Sélection multiple ({DIMENSION_LABELS[comparison.dimension].toLowerCase()})</h2>
        </div>
        {validKeys.length > 0 && (
          <button type="button" className="text-button" onClick={() => onComparisonChange({ ...comparison, keys: [] })}>
            Tout effacer
          </button>
        )}
      </div>

      <div className="dimension-pills">
        {(Object.keys(DIMENSION_LABELS) as ComparisonDimension[]).map((dimension) => (
          <button
            key={dimension}
            type="button"
            className={comparison.dimension === dimension ? "active" : ""}
            onClick={() => {
              setQuery("");
              setMenuOpen(false);
              onComparisonChange({ dimension, keys: [] });
            }}
          >
            {DIMENSION_LABELS[dimension]}
          </button>
        ))}
      </div>

      <div
        className="multi-select"
        ref={dropdownRef}
        onKeyDown={(event) => {
          if (event.key === "Escape" && menuOpen) {
            event.preventDefault();
            setMenuOpen(false);
          }
        }}
      >
        <button
          type="button"
          className={`multi-select-trigger ${menuOpen ? "open" : ""}`}
          aria-expanded={menuOpen}
          aria-haspopup="listbox"
          onClick={() => setMenuOpen((prev) => !prev)}
        >
          <span>
            {validKeys.length === 0
              ? `Choisir des ${DIMENSION_LABELS[comparison.dimension].toLowerCase()} (${options.length} dispo.)…`
              : `${validKeys.length} élément(s) sélectionné(s)`}
          </span>
          <ChevronDown size={15} />
        </button>

        {menuOpen && (
          <div className="multi-select-menu" role="listbox" aria-multiselectable="true">
            <div className="input-with-icon multi-select-search">
              <Search size={13} />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={`Filtrer parmi ${options.length} option(s)…`}
                autoFocus
              />
            </div>
            <div className="multi-select-actions">
              {topAvailable.length >= 2 && (
                <button
                  type="button"
                  className="multi-select-action-primary"
                  onClick={() => onComparisonChange({ ...comparison, keys: topAvailable })}
                >
                  Top {topAvailable.length} présents
                </button>
              )}
              {validKeys.length > 0 && (
                <button className="multi-select-action-clear" type="button" onClick={() => onComparisonChange({ ...comparison, keys: [] })}>
                  Vider
                </button>
              )}
            </div>
            <div className="multi-select-list">
              {shownOptions.length === 0 ? (
                <p className="empty-state">Aucune option correspondante.</p>
              ) : (
                shownOptions.map((option) => {
                  const selected = validKeys.includes(option);
                  return (
                    <button
                      key={option}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className={`multi-select-option ${selected ? "selected" : ""}`}
                      onClick={() => toggle(option)}
                    >
                      <span className="multi-select-check">{selected && <Check size={12} />}</span>
                      <span>{displayComparisonKey(option, comparison.dimension)}</span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {validKeys.length > 0 && (
        <div className="active-pills" aria-label="Éléments sélectionnés">
          {validKeys.map((key) => (
            <button key={key} type="button" onClick={() => toggle(key)}>
              {displayComparisonKey(key, comparison.dimension)}
              <X size={11} />
            </button>
          ))}
        </div>
      )}

      <p className="selection-note">
        {validKeys.length === 0
          ? "La carte affiche toutes les données."
          : `${validKeys.length} sélection(s) synchronisée(s) avec la carte.`}
      </p>

      {groups.length < 2 ? (
        <div className="compare-empty">
          <span>+</span>
          <strong>
            Sélectionnez encore {2 - groups.length} élément{groups.length === 0 ? "s" : ""}
          </strong>
          <p>Ouvrez le menu ci-dessus pour cocher 2 éléments ou plus présents dans vos données.</p>
        </div>
      ) : (
        <>
          <ChartSection title="Comparaison des bilans" hint="Une absence de valeur reste vide, jamais ramenée à zéro.">
            <EChartBox option={chartOption} height={260} />
          </ChartSection>
          <div className="comparison-table-wrap">
            <table className="comparison-table">
              <thead>
                <tr>
                  <th>Élément</th>
                  <th>Évén.</th>
                  <th>Décès</th>
                  <th>Blessés</th>
                  <th>K./D.</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((group) => (
                  <tr key={group.key}>
                    <th>{displayComparisonKey(group.key, comparison.dimension)}</th>
                    <td>{formatKnownTotal(group.stats.events)}</td>
                    <td>{formatKnownTotal(group.stats.death_count)}</td>
                    <td>{formatKnownTotal(group.stats.injured_count)}</td>
                    <td>
                      {formatKnownTotal({
                        total: group.stats.kidnapped_count.total + group.stats.missing_count.total,
                        knownCount: group.stats.kidnapped_count.knownCount + group.stats.missing_count.knownCount,
                      })}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function EventsMode({ events, filters, mentionsByEvent, onFiltersChange, onSelectEvent }: WorkspacePanelProps) {
  const [query, setQuery] = useState("");
  const [sortOrder, setSortOrder] = useState<"recent" | "oldest" | "deaths">("recent");
  const [pageSize, setPageSize] = useState(30);
  const visible = [...events].filter((event) => [event.factual_summary, event.city, event.region, EVENT_TYPE_LABELS[event.event_type]].filter(Boolean).join(" ").toLowerCase().includes(query.trim().toLowerCase())).sort((left, right) => sortOrder === "deaths" ? (right.death_count ?? -1) - (left.death_count ?? -1) : sortOrder === "oldest" ? (left.event_date ?? "9999").localeCompare(right.event_date ?? "9999") : (right.event_date ?? "").localeCompare(left.event_date ?? "") || right.event_id - left.event_id);
  useEffect(() => {
    setPageSize(30);
  }, [filters, query, sortOrder]);
  const shown = visible.slice(0, pageSize);
  return <div className="mode-stack"><div className="section-heading"><div><span className="eyebrow">Faits sourcés</span><h2>{visible.length} événements</h2></div><select className="sort-select" value={sortOrder} onChange={(event) => setSortOrder(event.target.value as typeof sortOrder)} aria-label="Trier les événements"><option value="recent">Plus récents</option><option value="oldest">Plus anciens</option><option value="deaths">Décès signalés</option></select></div><ActiveFilterPills filters={filters} onFiltersChange={onFiltersChange} /><div className="input-with-icon event-search"><Search size={14} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Rechercher dans les résultats…" /></div><div className="event-list">{visible.length === 0 ? <EmptyState /> : shown.map((event) => {
    const source = (mentionsByEvent[String(event.event_id)] ?? []).find((mention) => mention.source_url)?.source_url;
    return <article key={event.event_id} className="event-card" tabIndex={0} role="button" onClick={() => onSelectEvent(event)} onKeyDown={(keyboardEvent) => { if (keyboardEvent.key === "Enter" || keyboardEvent.key === " ") { keyboardEvent.preventDefault(); onSelectEvent(event); } }}><div className="event-card-top"><span className="event-category" style={{ color: EVENT_TYPE_COLORS[event.event_type] ?? "#64748b" }}>{EVENT_TYPE_LABELS[event.event_type] ?? humanizeLabel(event.event_type)}</span><span className="event-date"><CalendarDays size={12} />{event.event_date ?? "Date non précisée"}</span></div><p>{event.factual_summary}</p><div className="event-card-meta"><span>{[event.city, event.region].filter(Boolean).join(", ") || "Lieu non précisé"}</span><span>{formatNullableCount(event.death_count)} décès · {formatNullableCount(event.injured_count)} {event.injured_count === 1 ? "blessé" : "blessés"}</span>{source && <a href={source} target="_blank" rel="noopener noreferrer" onClick={(clickEvent) => clickEvent.stopPropagation()}>Telegram <ExternalLink size={11} /></a>}</div></article>;
  })}</div>{shown.length < visible.length && <button type="button" className="load-more-button" onClick={() => setPageSize((size) => size + 30)}>Afficher 30 suivants (affichés : {shown.length} / {visible.length})</button>}</div>;
}

function Kpi({ label, value }: { label: string; value: string }) {
  return <div className="compact-kpi"><span>{label}</span><strong>{value}</strong></div>;
}

function ChartSection({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return <section className="chart-section"><div className="chart-title"><h3>{title}</h3><span>{hint}</span></div>{children}</section>;
}

function EmptyState() {
  return <p className="empty-state">Aucune donnée pour cette sélection.</p>;
}
