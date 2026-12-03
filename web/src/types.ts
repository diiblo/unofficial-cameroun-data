export type ImpactMetric =
  | "events"
  | "death_count"
  | "injured_count"
  | "kidnapped_count"
  | "missing_count"
  | "displaced_count"
  | "arrested_count"
  | "rescued_count";

export interface WebEvent {
  event_id: number;
  canonical_event_uid: string;
  current_revision_no: number;
  event_type: string;
  event_subtype: string | null;
  event_date: string | null;
  event_time: string | null;
  temporal_precision: string;
  country: string | null;
  region: string | null;
  department: string | null;
  city: string | null;
  district: string | null;
  neighborhood: string | null;
  locality: string | null;
  location_precision: string;
  latitude: number | null;
  longitude: number | null;
  factual_summary: string;
  context_tags: string[];
  weapon_raw: string | null;
  death_count: number | null;
  injured_count: number | null;
  missing_count: number | null;
  displaced_count: number | null;
  arrested_count: number | null;
  kidnapped_count: number | null;
  rescued_count: number | null;
  active_mention_count: number;
}

export interface WebMention {
  mention_id: number;
  telegram_message_id: number;
  published_at: string | null;
  initial_review_action: string | null;
  source_url: string | null;
}

export interface WebSnapshot {
  schema_version: string;
  contract_version: string;
  application_version: string;
  is_demo: boolean;
  exported_at: string;
  public_channel_configured: boolean;
  volumes: Record<string, number>;
  sql_aggregates: Record<string, unknown>;
  events: WebEvent[];
  mentions_by_event: Record<string, WebMention[]>;
}

export interface FilterState {
  region: string;
  city: string;
  eventType: string;
  eventSubtype: string;
  contextTag: string;
  dateFrom: string;
  dateTo: string;
  search: string;
  fatalOnly: boolean;
  metric: ImpactMetric;
}

export type Theme = "dark" | "light";

export type ComparisonDimension = "city" | "region" | "event_type" | "event_subtype" | "year";

export interface ComparisonSelection {
  dimension: ComparisonDimension;
  keys: string[];
}
