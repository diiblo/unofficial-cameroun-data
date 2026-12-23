export type Tab = "pending" | "published" | "rejected" | "failed" | "pipeline";
export type ItemKind = "review_case" | "event" | "failed_job";
export type Counts = Record<Exclude<Tab, "pipeline">, number>;

export type PipelineState = "IDLE" | "RUNNING" | "PAUSED" | "STOPPING" | "COMPLETED" | "ERROR";
export type PipelineStage = "IDLE" | "EXTRACT" | "VALIDATE" | "EMBED" | "MATCH" | "EXPORT";
export type PipelineLogLevel = "INFO" | "OK" | "WARN" | "ERROR";
export type PipelineLogStage = Exclude<PipelineStage, "IDLE"> | "OLLAMA" | "SYSTEM";

export interface PipelineStatus {
  state: PipelineState; run_id: string | null; model_id: string; prompt_version: string;
  batch_size: number; auto_publish: boolean; current_stage: PipelineStage;
  active_message_id: number | null; started_at: string | null; elapsed_seconds: number;
  eta_seconds: number | null; rate_per_min: number | null;
  batch: { target: number; processed: number; published: number; ignored: number; failed: number; remaining: number; percent: number };
  stages: {
    extract: { done: number; p50_s: number | null }; validate: { done: number; p50_s: number | null };
    embed: { done: number; p50_s: number | null }; match: { done: number; p50_s: number | null };
    export: { published: number; delta: number | null };
  };
  corpus: { total_messages: number; processed_messages: number; pending_messages?: number; percent: number; published_events: number; geolocated_events: number; sans_gps_events: number; failed_jobs: number };
  system: { cpu_percent: number | null; ram_used_gb: number | null; ram_total_gb: number | null; db_ok: boolean; db_latency_ms: number | null; ollama_ok: boolean; web_ok: boolean };
  last_error: string | null;
}

export interface PipelineLogEntry {
  id: number; ts: string; iso: string; level: PipelineLogLevel; stage: PipelineLogStage;
  message_id: number | null; job_id: number | null; text: string; retryable?: boolean;
}
export interface PipelineLogsResponse {
  logs: PipelineLogEntry[];
  counts: { all: number; info: number; ok: number; warn: number; error: number };
  retention_note: string;
}
export interface PipelineAction {
  action: "play" | "pause" | "continue" | "stop" | "renew" | "retry_failed" | "retry_job" | "config";
  batch_size?: number; auto_publish?: boolean; job_id?: number; message_id?: number;
}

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
  operator_id: string; public_channel_username: string | null; public_web_url?: string | null; counts: Counts;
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
