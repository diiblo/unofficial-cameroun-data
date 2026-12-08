import { useEffect, useRef, useState } from "react";
import { ExternalLink, MapPin, Calendar, ShieldAlert, X } from "lucide-react";
import {
  CONTEXT_TAG_LABELS,
  EVENT_SUBTYPE_LABELS,
  EVENT_TYPE_COLORS,
  EVENT_TYPE_LABELS,
  PRECISION_LABELS,
  buildTelegramUrl,
  formatNullableCount,
  humanizeLabel,
  normalizeTelegramUsername,
} from "../lib/analytics";
import type { WebEvent, WebMention } from "../types";

const TELEGRAM_HANDLE_STORAGE_KEY = "cameroon-dataviz-telegram-channel";

interface EventDrawerProps {
  event: WebEvent | null;
  mentions: WebMention[];
  publicChannelConfigured: boolean;
  onClose: () => void;
}

export function EventDrawer({
  event,
  mentions,
  publicChannelConfigured,
  onClose,
}: EventDrawerProps) {
  const [savedHandle, setSavedHandle] = useState<string | null>(() =>
    normalizeTelegramUsername(localStorage.getItem(TELEGRAM_HANDLE_STORAGE_KEY) ?? ""),
  );
  const [handleInput, setHandleInput] = useState<string>(() => savedHandle ?? "");
  const [handleError, setHandleError] = useState<string>("");
  const panelRef = useRef<HTMLElement>(null);

  const saveHandle = () => {
    const trimmed = handleInput.trim();
    if (!trimmed) {
      localStorage.removeItem(TELEGRAM_HANDLE_STORAGE_KEY);
      setSavedHandle(null);
      setHandleError("");
      return;
    }
    const normalized = normalizeTelegramUsername(trimmed);
    if (!normalized) {
      setHandleError("Pseudo invalide (5 à 32 caractères : lettres, chiffres ou _).");
      return;
    }
    localStorage.setItem(TELEGRAM_HANDLE_STORAGE_KEY, normalized);
    setSavedHandle(normalized);
    setHandleInput(normalized);
    setHandleError("");
  };

  useEffect(() => {
    if (!event) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const closeOnEscape = (keyboardEvent: KeyboardEvent) => {
      if (keyboardEvent.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    document.body.classList.add("drawer-open");
    panelRef.current?.focus();
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      document.body.classList.remove("drawer-open");
      previousFocus?.focus();
    };
  }, [event, onClose]);

  if (!event) return null;

  const locationParts = [event.neighborhood, event.locality, event.city, event.region].filter(Boolean);
  const impactRows: Array<[string, number | null]> = [
    ["Décès", event.death_count],
    ["Blessés", event.injured_count],
    ["Kidnappés", event.kidnapped_count],
    ["Disparus", event.missing_count],
    ["Déplacés", event.displaced_count],
    ["Interpellés", event.arrested_count],
    ["Secourus", event.rescued_count],
  ];

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside
        ref={panelRef}
        tabIndex={-1}
        className="drawer-panel"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="event-drawer-title"
      >
        <div className="drawer-header">
          <div>
            <span
              className="badge"
              style={{ backgroundColor: EVENT_TYPE_COLORS[event.event_type] ?? "#64748b" }}
            >
              {EVENT_TYPE_LABELS[event.event_type] ?? humanizeLabel(event.event_type)}
            </span>
            {event.event_subtype && (
              <span className="badge badge-muted">
                {EVENT_SUBTYPE_LABELS[event.event_subtype] ?? humanizeLabel(event.event_subtype)}
              </span>
            )}
            {(event.context_tags ?? []).map((tag) => (
              <span key={tag} className="badge badge-muted">
                {CONTEXT_TAG_LABELS[tag] ?? humanizeLabel(tag)}
              </span>
            ))}
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Fermer">
            <X size={18} />
            <span className="drawer-close-label">Fermer</span>
          </button>
        </div>

        <h2 id="event-drawer-title" className="drawer-title">Événement #{event.event_id}</h2>
        <p className="drawer-summary">{event.factual_summary}</p>

        <div className="drawer-meta-grid">
          <div className="meta-card">
            <Calendar size={15} />
            <div>
              <div className="meta-label">Date rapportée</div>
              <div className="meta-value">
                {event.event_date ?? "Non précisée"}
                {event.event_time ? ` · ${event.event_time.slice(0, 5)}` : ""}
              </div>
              <div className="meta-sub">{PRECISION_LABELS[event.temporal_precision] ?? event.temporal_precision}</div>
            </div>
          </div>

          <div className="meta-card">
            <MapPin size={15} />
            <div>
              <div className="meta-label">Localisation normalisée</div>
              <div className="meta-value">{locationParts.length ? locationParts.join(", ") : "Non précisée"}</div>
              <div className="meta-sub">
                Précision : {PRECISION_LABELS[event.location_precision] ?? event.location_precision}
              </div>
            </div>
          </div>
        </div>

        <div className="drawer-section">
          <h3>Bilans humains rapportés (révision v{event.current_revision_no})</h3>
          <p className="hint-text">
            Les valeurs non mentionnées dans les sources restent « Non précisé » et ne sont jamais converties en zéro.
          </p>
          <div className="impact-grid">
            {impactRows.map(([label, val]) => (
              <div key={label} className={`impact-pill ${val !== null ? "impact-known" : ""}`}>
                <span>{label}</span>
                <strong>{formatNullableCount(val)}</strong>
              </div>
            ))}
          </div>
        </div>

        <div className="drawer-section">
          <h3>Sources & publications d’origine ({event.active_mention_count} mention(s))</h3>
          {!publicChannelConfigured && (
            <div className="telegram-handle-box">
              <label htmlFor="tg-channel-input">Pseudo public de la chaîne Telegram</label>
              <div className="telegram-handle-row">
                <input
                  id="tg-channel-input"
                  type="text"
                  value={handleInput}
                  onChange={(e) => {
                    setHandleInput(e.target.value);
                    if (handleError) setHandleError("");
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") saveHandle();
                  }}
                  placeholder="@nom_de_la_chaine"
                />
                <button type="button" onClick={saveHandle}>
                  {savedHandle ? "Mettre à jour" : "Activer les liens"}
                </button>
              </div>
              {handleError && <p className="telegram-handle-error">{handleError}</p>}
              {savedHandle && !handleError && (
                <p className="meta-sub">Liens activés vers t.me/{savedHandle}/…</p>
              )}
            </div>
          )}
          {mentions.length === 0 ? (
            <p className="hint-text">Aucune mention détaillée jointe dans ce snapshot.</p>
          ) : (
            <ul className="mentions-list">
              {mentions.map((m) => {
                const resolvedUrl = m.source_url ?? buildTelegramUrl(savedHandle, m.telegram_message_id);
                return (
                  <li key={m.mention_id} className="mention-row">
                    <div>
                      <div className="mention-id">Publication Telegram #{m.telegram_message_id}</div>
                      <div className="meta-sub">
                        {m.published_at ? m.published_at.slice(0, 16).replace("T", " ") + " UTC" : "Date de publication inconnue"}
                      </div>
                    </div>
                    {resolvedUrl ? (
                      <a
                        href={resolvedUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="source-link"
                      >
                        Voir sur Telegram <ExternalLink size={14} />
                      </a>
                    ) : (
                      <span className="meta-sub">Entrez le @pseudo ci-dessus</span>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          <div className="pii-notice">
            <ShieldAlert size={15} />
            <span>
              Par protection des données personnelles, le texte brut n’est pas republié ici ; seul le lien direct vers la
              publication publique d’origine est proposé.
            </span>
          </div>
        </div>
      </aside>
    </div>
  );
}
