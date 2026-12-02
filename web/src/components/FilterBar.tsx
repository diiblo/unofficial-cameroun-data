import { RotateCcw, Search } from "lucide-react";
import { DEFAULT_FILTERS, EVENT_TYPE_LABELS, METRIC_LABELS } from "../lib/analytics";
import type { FilterState, ImpactMetric, WebEvent } from "../types";

interface FilterBarProps {
  events: WebEvent[];
  resultCount: number;
  filters: FilterState;
  onChange: (next: FilterState) => void;
}

type ClearableFilter = "region" | "city" | "eventType" | "dateFrom" | "dateTo" | "search";

export function FilterBar({ events, resultCount, filters, onChange }: FilterBarProps) {
  const regions = [...new Set(events.map((e) => e.region).filter(Boolean) as string[])].sort();
  const cities = [
    ...new Set(
      events
        .filter((e) => !filters.region || e.region === filters.region)
        .map((e) => e.city)
        .filter(Boolean) as string[],
    ),
  ].sort();
  const types = [...new Set(events.map((e) => e.event_type))].sort();

  const update = (patch: Partial<FilterState>) => onChange({ ...filters, ...patch });
  const activeFilters = [
    filters.region && { key: "region", label: `Région : ${filters.region}` },
    filters.city && { key: "city", label: `Ville : ${filters.city}` },
    filters.eventType && { key: "eventType", label: `Catégorie : ${EVENT_TYPE_LABELS[filters.eventType] ?? filters.eventType}` },
    filters.dateFrom && { key: "dateFrom", label: `Depuis le ${filters.dateFrom}` },
    filters.dateTo && { key: "dateTo", label: `Jusqu’au ${filters.dateTo}` },
    filters.search && { key: "search", label: `Recherche : ${filters.search}` },
  ].filter(Boolean) as Array<{ key: ClearableFilter; label: string }>;

  const clearFilter = (key: ClearableFilter) => {
    if (key === "region") update({ region: "", city: "" });
    else if (key === "eventType") update({ eventType: "", eventSubtype: "" });
    else if (key === "city") update({ city: "" });
    else if (key === "dateFrom") update({ dateFrom: "" });
    else if (key === "dateTo") update({ dateTo: "" });
    else update({ search: "" });
  };

  return (
    <section className="filter-bar" aria-label="Filtres de recherche">
      <div className="filter-field">
        <label htmlFor="metric-select">Indicateur</label>
        <select
          id="metric-select"
          value={filters.metric}
          onChange={(e) => update({ metric: e.target.value as ImpactMetric })}
        >
          {(Object.keys(METRIC_LABELS) as ImpactMetric[]).map((k) => (
            <option key={k} value={k}>
              {METRIC_LABELS[k]}
            </option>
          ))}
        </select>
      </div>

      <div className="filter-field">
        <label htmlFor="region-select">Région</label>
        <select
          id="region-select"
          value={filters.region}
          onChange={(e) => update({ region: e.target.value, city: "" })}
        >
          <option value="">Toutes les régions (10)</option>
          {regions.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </select>
      </div>

      <div className="filter-field">
        <label htmlFor="city-select">Ville</label>
        <select id="city-select" value={filters.city} onChange={(e) => update({ city: e.target.value })}>
          <option value="">Toutes les villes</option>
          {cities.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      </div>

      <div className="filter-field">
        <label htmlFor="type-select">Catégorie</label>
        <select
          id="type-select"
          value={filters.eventType}
          onChange={(e) => update({ eventType: e.target.value, eventSubtype: "" })}
        >
          <option value="">Toutes catégories</option>
          {types.map((t) => (
            <option key={t} value={t}>
              {EVENT_TYPE_LABELS[t] ?? t}
            </option>
          ))}
        </select>
      </div>

      <div className="filter-field">
        <label htmlFor="date-from">Du</label>
        <input
          id="date-from"
          type="date"
          value={filters.dateFrom}
          onChange={(e) => update({ dateFrom: e.target.value })}
        />
      </div>

      <div className="filter-field">
        <label htmlFor="date-to">Au</label>
        <input
          id="date-to"
          type="date"
          value={filters.dateTo}
          onChange={(e) => update({ dateTo: e.target.value })}
        />
      </div>

      <div className="filter-field filter-search">
        <label htmlFor="search-input">Recherche</label>
        <div className="search-wrap">
          <Search size={14} />
          <input
            id="search-input"
            type="text"
            placeholder="Ville, quartier, mot-clé..."
            value={filters.search}
            onChange={(e) => update({ search: e.target.value })}
          />
        </div>
      </div>

      <button
        type="button"
        className="btn-secondary"
        onClick={() => onChange({ ...DEFAULT_FILTERS, metric: filters.metric })}
        title="Réinitialiser les filtres"
      >
        <RotateCcw size={14} /> Réinitialiser
      </button>
      <div className="filter-status" aria-live="polite">
        <span className="result-count">{resultCount} événement(s) affiché(s)</span>
        {activeFilters.map((filter) => (
          <button
            key={filter.key}
            type="button"
            className="filter-chip"
            onClick={() => clearFilter(filter.key)}
            aria-label={`Retirer le filtre ${filter.label}`}
          >
            {filter.label} <span aria-hidden="true">×</span>
          </button>
        ))}
      </div>
    </section>
  );
}
