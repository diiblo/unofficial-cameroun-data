export type Tab = "pending" | "published" | "rejected";
export type ItemKind = "review_case" | "event";
export type Counts = Record<Tab, number>;

export interface EventFields {
  event_type: string; event_subtype: string; weapon_raw: string; context_tags: string[];
  region: string; department: string; city: string; neighborhood: string; locality: string;
  location_precision: string; latitude: number | null; longitude: number | null;
  event_date: string; event_time: string; temporal_precision: string;
  death_count: number | null; injured_count: number | null; kidnapped_count: number | null;
  missing_count: number | null; displaced_count: number | null; arrested_count: number | null;
  rescued_count: number | null; factual_summary: string;
}

export interface Meta {
  operator_id: string; public_channel_username: string | null; counts: Counts;
  taxonomy: { event_types: Record<string, string[]>; context_tags: string[] };
  geo_ref: {
    regions: string[];
    cities: Record<string, { region: string; department?: string; latitude: number; longitude: number }>;
    neighborhoods: Record<string, { city: string; latitude: number; longitude: number }>;
  };
}

export interface ListItem {
  kind: ItemKind; id: number; status: string; event_type: string | null; event_subtype: string | null;
  region: string | null; city: string | null; event_date: string | null; published_at: string | null;
  death_count: number | null; summary: string; location_precision?: string | null; has_coords?: boolean;
}
export interface ItemsResponse { tab: Tab; items: ListItem[]; total: number; has_more: boolean }
export interface ItemFilters { q: string; region: string; eventType: string; geoIssue: boolean; limit: number; offset: number }
export interface Detail {
  kind: ItemKind; id: number; case_version?: number; status: string; telegram_message_id: number | null;
  published_at: string | null; clean_text: string; evidence_quotes: string[]; model_name: string | null;
  prompt_version: string | null; confidence: number | null; fields: EventFields;
  matching_candidates: Array<{ event_id: number; label: string }>;
}
