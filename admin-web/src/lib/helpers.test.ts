import { describe, expect, it } from "vitest";
import { buildItemsQuery } from "./api";
import { contextLabel, formatDuration, parseNullableImpact, progressWidth, taxonomyLabel } from "./helpers";

describe("parseNullableImpact", () => {
  it.each([["", null], ["0", 0], ["3", 3]])("convertit %j en %j", (input, expected) => {
    expect(parseNullableImpact(input as string)).toBe(expected);
  });
});

describe("taxonomyLabel", () => {
  it("traduit les catégories et sous-catégories connues en français", () => {
    expect(taxonomyLabel("ARMED_CONFLICT")).toBe("Conflit armé");
    expect(taxonomyLabel("KIDNAPPING")).toBe("Enlèvement");
  });
});

describe("contextLabel", () => {
  it.each([
    ["WAR", "Guerre"], ["REBELLION", "Rébellion"], ["SEPARATIST_CONFLICT", "Conflit séparatiste"],
    ["WORKPLACE", "Lieu de travail"], ["MARKET", "Marché"], ["RELIGIOUS", "Religieux"],
    ["PROTEST_CONTEXT", "Manifestation"], ["STRIKE_CONTEXT", "Grève"], ["UNKNOWN_CONTEXT", "Contexte non précisé"],
  ])("traduit %s", (value, label) => expect(contextLabel(value)).toBe(label));
});

describe("buildItemsQuery", () => {
  it("encode les filtres et la pagination attendus par l’API", () => {
    const query = buildItemsQuery("published", { q: "feu marché", region: "Littoral", eventType: "FIRE", geoIssue: true, limit: 50, offset: 100 });
    const params = new URLSearchParams(query);

    expect(Object.fromEntries(params)).toEqual({ tab: "published", q: "feu marché", region: "Littoral", event_type: "FIRE", geo_issue: "1", limit: "50", offset: "100" });
  });

  it("encode aussi l’onglet failed avec recherche seule", () => {
    const params = new URLSearchParams(buildItemsQuery("failed", { q: "OLLAMA_TIMEOUT", region: "", eventType: "", geoIssue: false, limit: 50, offset: 0 }));
    expect(params.get("tab")).toBe("failed");
    expect(params.get("q")).toBe("OLLAMA_TIMEOUT");
  });
});

describe("pipeline helpers", () => {
  it("formate proprement les durées", () => {
    expect(formatDuration(0)).toBe("0s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(3661)).toBe("1h 1m 1s");
    expect(formatDuration(null)).toBe("—");
  });

  it("calcule et borne les largeurs de progression", () => {
    expect(progressWidth(25, 50)).toBe(50);
    expect(progressWidth(80, 50)).toBe(100);
    expect(progressWidth(-2, 50)).toBe(0);
    expect(progressWidth(10, 0)).toBe(0);
  });
});
