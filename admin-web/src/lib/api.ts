import type { Detail, EventFields, ItemsResponse, Meta, Tab } from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, headers: { "Content-Type": "application/json", ...init?.headers } });
  if (!response.ok) throw new Error(`Erreur serveur (${response.status})`);
  return response.json() as Promise<T>;
}
export const api = {
  meta: () => request<Meta>("/api/meta"),
  items: (tab: Tab, q: string) => request<ItemsResponse>(`/api/items?tab=${tab}&q=${encodeURIComponent(q)}&limit=100`),
  detail: (kind: string, id: number) => request<Detail>(`/api/items/${kind}/${id}`),
  save: (detail: Detail, body: { decision: string; target_event_id?: number | null; reason?: string; fields: EventFields }) =>
    request<{ status: "OK"; event_id: number; counts: Meta["counts"] }>(`/api/items/${detail.kind}/${detail.id}/save`, { method: "POST", body: JSON.stringify({ case_version: detail.case_version, ...body }) }),
  reject: (detail: Detail, reason?: string) => request<{ status: "OK"; counts: Meta["counts"] }>(`/api/items/${detail.kind}/${detail.id}/reject`, { method: "POST", body: JSON.stringify({ case_version: detail.case_version, reason }) }),
  publish: () => request<{ status: "OK"; active_events_count: number; geolocated_events_count: number; reconciliation_delta: number }>("/api/publish", { method: "POST", body: "{}" }),
};
