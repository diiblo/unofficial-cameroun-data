import type {
  ComparisonDimension,
  FilterState,
  ImpactMetric,
  WebEvent,
} from "../types";

export const EVENT_TYPE_LABELS: Record<string, string> = {
  CRIME: "Criminalité",
  ARMED_CONFLICT: "Conflit armé",
  CIVIL_UNREST: "Troubles civils",
  SECURITY_OPERATION: "Opération de sécurité",
  ACCIDENT: "Accident",
  DISASTER: "Catastrophe",
  DISAPPEARANCE: "Disparition",
  OTHER_PUBLIC_SAFETY: "Sécurité publique (autre)",
};

export const EVENT_TYPE_COLORS: Record<string, string> = {
  CRIME: "#ef4444",
  ARMED_CONFLICT: "#f97316",
  CIVIL_UNREST: "#eab308",
  SECURITY_OPERATION: "#3b82f6",
  ACCIDENT: "#f59e0b",
  DISASTER: "#06b6d4",
  DISAPPEARANCE: "#a855f7",
  OTHER_PUBLIC_SAFETY: "#64748b",
};

export const METRIC_LABELS: Record<ImpactMetric, string> = {
  events: "Événements signalés",
  death_count: "Décès signalés",
  injured_count: "Blessés signalés",
  kidnapped_count: "Personnes kidnappées",
  missing_count: "Personnes disparues",
  displaced_count: "Personnes déplacées",
  arrested_count: "Personnes interpellées",
  rescued_count: "Personnes secourues",
};

export const PRECISION_LABELS: Record<string, string> = {
  EXACT: "Date & heure exactes",
  DAY: "Jour exact",
  APPROX: "Date approximative",
  PUBLICATION_DATE: "Date de publication (repli)",
  UNKNOWN: "Non précisé",
  NEIGHBORHOOD: "Quartier",
  CITY: "Ville",
  REGION: "Région seule",
  COUNTRY: "Pays seul",
};

export const EVENT_SUBTYPE_LABELS: Record<string, string> = {
  HOMICIDE: "Homicide",
  FEMICIDE: "Féminicide",
  SEXUAL_VIOLENCE: "Violences sexuelles",
  ASSAULT: "Agression",
  ROBBERY: "Braquage / Vol armé",
  THEFT: "Vol",
  KIDNAPPING: "Enlèvement",
  DOMESTIC_VIOLENCE: "Violence domestique",
  FRAUD: "Fraude / Escroquerie",
  ARSON: "Incendie criminel",
  OTHER_CRIME: "Autre crime",
  CLASH: "Affrontement",
  ATTACK: "Attaque",
  AMBUSH: "Embuscade",
  BOMBING: "Explosion / Attentat",
  REBEL_ACTIVITY: "Activité rebelle",
  CIVILIAN_HARM: "Atteinte aux civils",
  OTHER_CONFLICT: "Autre conflit",
  PROTEST: "Manifestation",
  STRIKE: "Grève",
  RIOT: "Émeute",
  BLOCKADE: "Blocage",
  CROWD_VIOLENCE: "Violence de foule",
  ARREST_OPERATION: "Interpellation",
  RAID: "Descente / Raid",
  SEIZURE: "Saisie",
  RESCUE: "Secours / Sauvetage",
  OTHER_OPERATION: "Autre opération",
  ROAD: "Accident de la route",
  FIRE: "Incendie",
  INDUSTRIAL: "Accident industriel",
  BUILDING: "Effondrement / Bâtiment",
  TRANSPORT: "Accident de transport",
  OTHER_ACCIDENT: "Autre accident",
  FLOOD: "Inondation",
  LANDSLIDE: "Glissement de terrain",
  STORM: "Tempête",
  EPIDEMIC_EVENT: "Épidémie",
  OTHER_DISASTER: "Autre catastrophe",
  MISSING_PERSON: "Personne disparue",
  MASS_DISAPPEARANCE: "Disparition multiple",
  OTHER: "Autre",
};

export const CONTEXT_TAG_LABELS: Record<string, string> = {
  CHILD_INVOLVED: "Enfant impliqué",
  GENDER_BASED: "Basé sur le genre",
  DOMESTIC: "Domestique",
  ROAD_TRAFFIC: "Trafic routier",
  SCHOOL: "Milieu scolaire",
  WORKPLACE: "Lieu de travail",
  MARKET: "Marché",
  RELIGIOUS: "Religieux",
  POLITICAL: "Politique",
  WAR: "Guerre",
  REBELLION: "Rébellion",
  SEPARATIST_CONFLICT: "Conflit séparatiste",
  PROTEST_CONTEXT: "Contexte de manifestation",
  STRIKE_CONTEXT: "Contexte de grève",
  UNKNOWN_CONTEXT: "Contexte non précisé",
};

export function humanizeLabel(value: string): string {
  const words = value.trim().replaceAll("_", " ").toLocaleLowerCase("fr");
  return words ? words[0].toLocaleUpperCase("fr") + words.slice(1) : "";
}

export const DEFAULT_FILTERS: FilterState = {
  region: "",
  city: "",
  eventType: "",
  eventSubtype: "",
  contextTag: "",
  dateFrom: "",
  dateTo: "",
  search: "",
  fatalOnly: false,
  metric: "events",
};

export function metricValue(event: WebEvent, metric: ImpactMetric): number | null {
  if (metric === "events") return 1;
  return event[metric];
}

export function sumKnown(events: WebEvent[], metric: ImpactMetric): {
  total: number;
  knownCount: number;
  unknownCount: number;
} {
  let total = 0;
  let knownCount = 0;
  let unknownCount = 0;
  for (const ev of events) {
    const val = metricValue(ev, metric);
    if (val === null || val === undefined) {
      unknownCount += 1;
    } else {
      total += val;
      knownCount += 1;
    }
  }
  return { total, knownCount, unknownCount };
}

export function filterEvents(events: WebEvent[], filters: FilterState): WebEvent[] {
  const q = filters.search.trim().toLowerCase();
  return events.filter((ev) => {
    if (filters.region && ev.region !== filters.region) return false;
    if (filters.city && ev.city !== filters.city) return false;
    if (filters.eventType && ev.event_type !== filters.eventType) return false;
    if (filters.eventSubtype && ev.event_subtype !== filters.eventSubtype) return false;
    if (filters.contextTag && !(ev.context_tags ?? []).includes(filters.contextTag)) return false;
    if (filters.dateFrom && (!ev.event_date || ev.event_date < filters.dateFrom)) return false;
    if (filters.dateTo && (!ev.event_date || ev.event_date > filters.dateTo)) return false;
    if (filters.fatalOnly && (ev.death_count === null || ev.death_count <= 0)) return false;
    if (q) {
      const hay = [
        ev.factual_summary,
        ev.region,
        ev.city,
        ev.neighborhood,
        ev.locality,
        ev.event_type,
        ev.event_subtype,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export interface RegionRankingEntry {
  name: string;
  eventCount: number;
  share: number;
  deaths: ReturnType<typeof sumKnown>;
}

export function regionRanking(events: WebEvent[], limit = 10): RegionRankingEntry[] {
  const grouped = new Map<string, WebEvent[]>();
  for (const event of events) {
    if (!event.region) continue;
    grouped.set(event.region, [...(grouped.get(event.region) ?? []), event]);
  }
  const coveredCount = [...grouped.values()].reduce((total, regionEvents) => total + regionEvents.length, 0);
  return [...grouped.entries()]
    .map(([name, regionEvents]) => ({
      name,
      eventCount: regionEvents.length,
      share: coveredCount === 0 ? 0 : (regionEvents.length / coveredCount) * 100,
      deaths: sumKnown(regionEvents, "death_count"),
    }))
    .sort((left, right) => right.eventCount - left.eventCount || left.name.localeCompare(right.name, "fr"))
    .slice(0, limit);
}

export function aggregateByField(
  events: WebEvent[],
  field: "region" | "city" | "event_type" | "event_subtype",
  metric: ImpactMetric,
  limit = 10,
): Array<{ name: string; value: number; eventCount: number; unknownCount: number }> {
  const map = new Map<string, { value: number; eventCount: number; unknownCount: number }>();
  for (const ev of events) {
    const key = ev[field] || "Non précisé";
    const entry = map.get(key) ?? { value: 0, eventCount: 0, unknownCount: 0 };
    entry.eventCount += 1;
    const val = metricValue(ev, metric);
    if (val === null) {
      entry.unknownCount += 1;
    } else {
      entry.value += val;
    }
    map.set(key, entry);
  }
  return [...map.entries()]
    .map(([name, stats]) => ({ name, ...stats }))
    .sort((a, b) => b.value - a.value || b.eventCount - a.eventCount || a.name.localeCompare(b.name))
    .filter(({ name }) => name !== "Non précisé")
    .slice(0, limit);
}

export function monthlySeries(
  events: WebEvent[],
  metric: ImpactMetric,
): { months: string[]; totals: number[]; byType: Record<string, number[]> } {
  const dated = events.filter((ev) => ev.event_date && /^\d{4}-\d{2}/.test(ev.event_date));
  const months = [...new Set(dated.map((ev) => ev.event_date!.slice(0, 7)))].sort();
  const types = [...new Set(dated.map((ev) => ev.event_type))].sort();
  const idxMap = new Map(months.map((m, i) => [m, i]));

  const totals = new Array(months.length).fill(0);
  const byType: Record<string, number[]> = {};
  for (const t of types) byType[t] = new Array(months.length).fill(0);

  for (const ev of dated) {
    const idx = idxMap.get(ev.event_date!.slice(0, 7));
    if (idx === undefined) continue;
    const val = metricValue(ev, metric);
    if (val !== null) {
      totals[idx] += val;
      byType[ev.event_type][idx] += val;
    }
  }
  return { months, totals, byType };
}

export function formatNullableCount(value: number | null): string {
  return value === null || value === undefined ? "Non précisé" : String(value);
}

export function formatKnownTotal(stats: { total: number; knownCount: number }): string {
  return stats.knownCount === 0 ? "Non précisé" : String(stats.total);
}

export const COMPARISON_METRICS = [
  "events",
  "death_count",
  "injured_count",
  "kidnapped_count",
  "missing_count",
] as const satisfies readonly ImpactMetric[];

export interface ComparisonGroup {
  key: string;
  events: WebEvent[];
  stats: Record<(typeof COMPARISON_METRICS)[number], ReturnType<typeof sumKnown>>;
}

function comparisonValue(event: WebEvent, dimension: ComparisonDimension): string | null {
  if (dimension === "year") return event.event_date?.slice(0, 4) ?? null;
  return event[dimension];
}

export function comparisonOptions(events: WebEvent[], dimension: ComparisonDimension): string[] {
  return [...new Set(events.map((event) => comparisonValue(event, dimension)).filter((value): value is string => Boolean(value)))].sort(
    (left, right) => left.localeCompare(right, "fr", { numeric: true }),
  );
}

export function filterComparisonEvents(
  events: WebEvent[],
  dimension: ComparisonDimension,
  keys: string[],
): WebEvent[] {
  if (keys.length === 0) return events;
  const selected = new Set(keys);
  return events.filter((event) => {
    const value = comparisonValue(event, dimension);
    return value !== null && selected.has(value);
  });
}

export function buildComparisonGroups(
  events: WebEvent[],
  dimension: ComparisonDimension,
  keys: string[],
): ComparisonGroup[] {
  return keys.map((key) => {
    const groupEvents = filterComparisonEvents(events, dimension, [key]);
    const stats = Object.fromEntries(
      COMPARISON_METRICS.map((metric) => [metric, sumKnown(groupEvents, metric)]),
    ) as ComparisonGroup["stats"];
    return { key, events: groupEvents, stats };
  });
}

export function eventsToCsv(events: WebEvent[]): string {
  const cols: Array<keyof WebEvent> = [
    "event_id",
    "event_date",
    "temporal_precision",
    "event_type",
    "event_subtype",
    "region",
    "city",
    "neighborhood",
    "locality",
    "location_precision",
    "death_count",
    "injured_count",
    "kidnapped_count",
    "missing_count",
    "displaced_count",
    "arrested_count",
    "rescued_count",
    "active_mention_count",
    "factual_summary",
  ];
  const escapeCell = (val: unknown): string => {
    if (val === null || val === undefined) return "";
    const str = String(val);
    return /[",\n\r]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
  };
  const lines = [cols.join(",")];
  for (const ev of events) {
    lines.push(cols.map((c) => escapeCell(ev[c])).join(","));
  }
  return lines.join("\n") + "\n";
}

export function eventsToGeoJson(events: WebEvent[]): GeoJSON.FeatureCollection<GeoJSON.Point> {
  return {
    type: "FeatureCollection",
    features: events
      .filter(
        (ev) =>
          (ev.location_precision === "CITY" || ev.location_precision === "NEIGHBORHOOD") &&
          ev.latitude !== null &&
          ev.longitude !== null,
      )
      .map((ev) => ({
        type: "Feature" as const,
        id: ev.event_id,
        geometry: {
          type: "Point" as const,
          coordinates: [ev.longitude!, ev.latitude!],
        },
        properties: {
          event_id: ev.event_id,
          event_type: ev.event_type,
          event_subtype: ev.event_subtype,
          event_date: ev.event_date,
          region: ev.region,
          city: ev.city,
          neighborhood: ev.neighborhood,
          location_precision: ev.location_precision,
          death_count: ev.death_count,
          injured_count: ev.injured_count,
          kidnapped_count: ev.kidnapped_count,
          missing_count: ev.missing_count,
          factual_summary: ev.factual_summary,
        },
      })),
  };
}

const TELEGRAM_USERNAME_RE = /^[A-Za-z0-9_]{5,32}$/;

export function normalizeTelegramUsername(raw: string): string | null {
  const cleaned = raw
    .trim()
    .replace(/^https?:\/\/t\.me\//i, "")
    .replace(/^@+/, "")
    .split("/")[0]
    .trim();
  return TELEGRAM_USERNAME_RE.test(cleaned) ? cleaned : null;
}

export function buildTelegramUrl(username: string | null, messageId: number): string | null {
  if (!username || !TELEGRAM_USERNAME_RE.test(username) || !Number.isInteger(messageId) || messageId <= 0) {
    return null;
  }
  return `https://t.me/${username}/${messageId}`;
}

export function withPublicationDateFallback(
  events: WebEvent[],
  mentionsByEvent: Record<string, Array<{ published_at: string | null }>>,
): WebEvent[] {
  return events.map((ev) => {
    if (ev.event_date) return ev;
    const mentions = mentionsByEvent[String(ev.event_id)] ?? [];
    const earliest = mentions
      .map((m) => (m.published_at ? m.published_at.slice(0, 10) : null))
      .filter((d): d is string => Boolean(d && /^\d{4}-\d{2}-\d{2}$/.test(d)))
      .sort()[0];
    if (!earliest) return ev;
    return {
      ...ev,
      event_date: earliest,
      temporal_precision: "PUBLICATION_DATE",
    };
  });
}

/**
 * Produit les points pour l'affichage carte en séparant visuellement en couronne
 * déterministe les événements partageant exactement les mêmes coordonnées (ex. centroïde de ville),
 * sans jamais modifier les coordonnées des exports CSV/GeoJSON.
 */
export function eventsToMapGeoJson(events: WebEvent[]): GeoJSON.FeatureCollection<GeoJSON.Point> {
  const base = eventsToGeoJson(events);
  const groups = new Map<string, number[]>();
  base.features.forEach((feat, idx) => {
    const [lon, lat] = feat.geometry.coordinates;
    const key = `${lon.toFixed(5)},${lat.toFixed(5)}`;
    const list = groups.get(key) ?? [];
    list.push(idx);
    groups.set(key, list);
  });

  const features = base.features.map((feat) => ({
    ...feat,
    geometry: { ...feat.geometry, coordinates: [...feat.geometry.coordinates] as [number, number] },
  }));

  for (const indices of groups.values()) {
    if (indices.length <= 1) continue;
    const radius = 0.014;
    indices.forEach((featIdx, pos) => {
      const angle = (2 * Math.PI * pos) / indices.length - Math.PI / 2;
      const [lon, lat] = features[featIdx].geometry.coordinates;
      features[featIdx].geometry.coordinates = [
        Number((lon + radius * Math.cos(angle)).toFixed(6)),
        Number((lat + radius * Math.sin(angle)).toFixed(6)),
      ];
    });
  }

  return { type: "FeatureCollection" as const, features };
}
