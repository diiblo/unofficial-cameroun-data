import type { Detail, EventFields, ItemFilters, ItemsResponse, Meta, PipelineAction, PipelineLogsResponse, PipelineStatus, Tab } from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, headers: { "Content-Type": "application/json", ...init?.headers } });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { error?: string } | null;
    throw new Error(body?.error ? `${body.error} (${response.status})` : `Erreur serveur (${response.status})`);
  }
  return response.json() as Promise<T>;
}
export const api = {
  meta: () => request<Meta>("/api/meta"),
  items: (tab: Tab, filters: ItemFilters) => request<ItemsResponse>(`/api/items?${buildItemsQuery(tab, filters)}`),
  detail: (kind: string, id: number, signal?: AbortSignal) => request<Detail>(`/api/items/${kind}/${id}`, { signal }),
  save: (detail: Detail, body: { decision: string; target_event_id?: number | null; reason?: string; fields: EventFields }) =>
    request<{ status: "OK"; event_id: number; counts: Meta["counts"] }>(`/api/items/${detail.kind}/${detail.id}/save`, { method: "POST", body: JSON.stringify({ case_version: detail.case_version, ...body }) }),
  reject: (detail: Detail, reason?: string) => request<{ status: "OK"; counts: Meta["counts"] }>(`/api/items/${detail.kind}/${detail.id}/reject`, { method: "POST", body: JSON.stringify({ case_version: detail.case_version, reason }) }),
  restore: (id: number) => request<{ status: "OK"; event_id: number; counts: Meta["counts"] }>(`/api/items/event/${id}/restore`, { method: "POST", body: "{}" }),
  publish: () => request<{ status: "OK"; active_events_count: number; geolocated_events_count: number; reconciliation_delta: number; public_url?: string | null }>("/api/publish", { method: "POST", body: "{}" }),
  pipelineStatus: (signal?: AbortSignal) => request<PipelineStatus>("/api/pipeline/status", { signal }),
  pipelineAction: (body: PipelineAction) => request<{ status: "OK"; pipeline: PipelineStatus }>("/api/pipeline/action", { method: "POST", body: JSON.stringify(body) }),
  pipelineLogs: (filters: { level: string; stage: string; q: string; limit?: number }, signal?: AbortSignal) => {
    const params = new URLSearchParams({ level: filters.level, stage: filters.stage, q: filters.q, limit: String(filters.limit ?? 200) });
    return request<PipelineLogsResponse>(`/api/pipeline/logs?${params}`, { signal });
  },
  clearPipelineLogs: () => request<{ status: "OK" }>("/api/pipeline/logs/clear", { method: "POST", body: "{}" }),
};

export function buildItemsQuery(tab: Tab, filters: ItemFilters): string {
  const params = new URLSearchParams({
    tab,
    q: filters.q,
    region: filters.region,
    event_type: filters.eventType,
    geo_issue: filters.geoIssue ? "1" : "0",
    limit: String(filters.limit),
    offset: String(filters.offset),
  });
  return params.toString();
}
