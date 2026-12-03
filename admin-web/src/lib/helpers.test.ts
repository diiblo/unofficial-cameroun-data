import { describe, expect, it } from "vitest";
import { buildItemsQuery } from "./api";
import { parseNullableImpact, taxonomyLabel } from "./helpers";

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

describe("buildItemsQuery", () => {
  it("encode les filtres et la pagination attendus par l’API", () => {
    const query = buildItemsQuery("published", { q: "feu marché", region: "Littoral", eventType: "FIRE", geoIssue: true, limit: 50, offset: 100 });
    const params = new URLSearchParams(query);

    expect(Object.fromEntries(params)).toEqual({ tab: "published", q: "feu marché", region: "Littoral", event_type: "FIRE", geo_issue: "1", limit: "50", offset: "100" });
  });
});
