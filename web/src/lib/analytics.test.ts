import { describe, expect, it } from "vitest";
import demoSnapshot from "../data/demo_snapshot.json";
import {
  DEFAULT_FILTERS,
  aggregateByField,
  buildComparisonGroups,
  eventsToCsv,
  eventsToGeoJson,
  filterEvents,
  formatKnownTotal,
  formatNullableCount,
  sumKnown,
} from "./analytics";
import type { WebEvent } from "../types";

const events = demoSnapshot.events as WebEvent[];

describe("web analytics helpers", () => {
  it("preserves null counts as unknown instead of imputing zero", () => {
    const stats = sumKnown(events, "death_count");
    expect(stats.knownCount).toBeGreaterThan(0);
    expect(stats.unknownCount).toBeGreaterThan(0);
    expect(formatNullableCount(null)).toBe("Non précisé");
    expect(formatNullableCount(0)).toBe("0");
    expect(formatKnownTotal({ total: 0, knownCount: 0 })).toBe("Non précisé");
    expect(formatKnownTotal({ total: 0, knownCount: 2 })).toBe("0");
  });

  it("filters events by region, type, and date range", () => {
    const littoralAccidents = filterEvents(events, {
      ...DEFAULT_FILTERS,
      region: "Littoral",
      eventType: "ACCIDENT",
    });
    expect(littoralAccidents.length).toBe(1);
    expect(littoralAccidents[0].city).toBe("Douala");
  });

  it("excludes REGION-only events from GeoJSON point features", () => {
    const geojson = eventsToGeoJson(events);
    const regionOnly = events.filter((e) => e.location_precision === "REGION");
    expect(regionOnly.length).toBe(1);
    expect(geojson.features.length).toBe(events.length - regionOnly.length);
  });

  it("aggregates top cities and produces RFC4180 CSV without turning null into 0", () => {
    const topCities = aggregateByField(events, "city", "death_count", 5);
    expect(topCities[0].name).toBe("Yaoundé");
    const csv = eventsToCsv([events[1]]);
    expect(csv).toContain("Yaoundé");
    // death_count is null on event 1002 -> empty CSV cell, not 0
    expect(csv.split("\n")[1]).toContain(",NEIGHBORHOOD,,1,");
  });

  it("builds an unrestricted comparison for three cities", () => {
    const cities = ["Douala", "Yaoundé", "Bamenda"];
    const groups = buildComparisonGroups(events, "city", cities);

    expect(groups.map((group) => group.key)).toEqual(cities);
    expect(groups.every((group) => group.stats.events.total === group.events.length)).toBe(true);
    expect(groups.find((group) => group.key === "Yaoundé")?.stats.death_count.unknownCount).toBeGreaterThan(0);
  });

  it("compares two or more categories without imputing unknown impacts", () => {
    const groups = buildComparisonGroups(events, "event_type", ["CRIME", "ACCIDENT"]);

    expect(groups).toHaveLength(2);
    expect(groups[0].events.every((event) => event.event_type === "CRIME")).toBe(true);
    expect(formatKnownTotal(groups[0].stats.missing_count)).toBe("Non précisé");
  });
});
