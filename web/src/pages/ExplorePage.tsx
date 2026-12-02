import { Download, ExternalLink } from "lucide-react";
import {
  EVENT_TYPE_COLORS,
  EVENT_TYPE_LABELS,
  eventsToCsv,
  eventsToGeoJson,
  formatNullableCount,
} from "../lib/analytics";
import type { WebEvent, WebMention } from "../types";

interface ExplorePageProps {
  events: WebEvent[];
  mentionsByEvent: Record<string, WebMention[]>;
  onSelectEvent: (event: WebEvent) => void;
}

function triggerDownload(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function ExplorePage({ events, mentionsByEvent, onSelectEvent }: ExplorePageProps) {
  const sorted = [...events].sort((a, b) => (b.event_date ?? "").localeCompare(a.event_date ?? "") || b.event_id - a.event_id);

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h2>Exploration des événements sourcés ({sorted.length})</h2>
          <span className="panel-sub">Cliquer sur une ligne pour consulter la fiche complète et les sources d’origine</span>
        </div>
        <div className="export-actions">
          <button
            type="button"
            className="btn-secondary"
            onClick={() => triggerDownload("telegram_data_filtered.csv", eventsToCsv(sorted), "text/csv;charset=utf-8")}
          >
            <Download size={14} /> Exporter CSV
          </button>
          <button
            type="button"
            className="btn-secondary"
            onClick={() =>
              triggerDownload(
                "telegram_data_filtered.geojson",
                JSON.stringify(eventsToGeoJson(sorted), null, 2),
                "application/geo+json",
              )
            }
          >
            <Download size={14} /> Exporter GeoJSON
          </button>
        </div>
      </div>

      {sorted.length === 0 ? (
        <p className="empty-state">Aucun événement ne correspond aux filtres sélectionnés.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Catégorie</th>
                <th>Lieu</th>
                <th>Décès</th>
                <th>Blessés</th>
                <th>Résumé factuel</th>
                <th>Source</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((ev) => {
                const firstLink = (mentionsByEvent[String(ev.event_id)] ?? []).find((m) => m.source_url)?.source_url;
                return (
                  <tr
                    key={ev.event_id}
                    tabIndex={0}
                    onClick={() => onSelectEvent(ev)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectEvent(ev);
                      }
                    }}
                    aria-label={`Ouvrir la fiche de l’événement ${ev.event_id}`}
                  >
                    <td className="mono">{ev.event_date ?? "Non précisée"}</td>
                    <td>
                      <span
                        className="badge"
                        style={{ backgroundColor: EVENT_TYPE_COLORS[ev.event_type] ?? "#64748b" }}
                      >
                        {EVENT_TYPE_LABELS[ev.event_type] ?? ev.event_type}
                      </span>
                    </td>
                    <td>{[ev.city, ev.region].filter(Boolean).join(", ") || "Non précisé"}</td>
                    <td>{formatNullableCount(ev.death_count)}</td>
                    <td>{formatNullableCount(ev.injured_count)}</td>
                    <td className="summary-cell">{ev.factual_summary}</td>
                    <td onClick={(e) => e.stopPropagation()}>
                      {firstLink ? (
                        <a href={firstLink} target="_blank" rel="noopener noreferrer" className="source-link">
                          Telegram <ExternalLink size={13} />
                        </a>
                      ) : (
                        <span className="meta-sub">{ev.active_mention_count} mention(s)</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
