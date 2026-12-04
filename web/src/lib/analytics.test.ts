import { describe, expect, it } from "vitest";
import demoSnapshot from "../data/demo_snapshot.json";
import {
  DEFAULT_FILTERS,
  aggregateByField,
  buildComparisonGroups,
  buildTelegramUrl,
  eventsToCsv,
  eventsToGeoJson,
  eventsToMapGeoJson,
  filterEvents,
  formatKnownTotal,
  formatNullableCount,
  humanizeLabel,
  monthlySeries,
  normalizeTelegramUsername,
  regionRanking,
  sumKnown,
  withPublicationDateFallback,
} from "./analytics";
import type { WebEvent } from "../types";

const events = demoSnapshot.events as WebEvent[];

describe("web analytics helpers", () => {
  it("humanise les taxonomies inconnues", () => {
    expect(humanizeLabel("NEW_SECURITY_EVENT")).toBe("New security event");
    expect(humanizeLabel("UNKNOWN_CONTEXT")).toBe("Unknown context");
  });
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

  it("keeps only events with at least one reported death when requested", () => {
    const fatalEvents = filterEvents(events, { ...DEFAULT_FILTERS, fatalOnly: true });

    expect(fatalEvents.length).toBeGreaterThan(0);
    expect(fatalEvents.every((event) => event.death_count !== null && event.death_count > 0)).toBe(true);
  });

  it("builds a chronological monthly series without imputing unknown impacts", () => {
    const series = monthlySeries(events, "death_count");

    expect(series.months).toEqual([...series.months].sort());
    expect(series.totals).toHaveLength(series.months.length);
    expect(series.totals.every((total) => total >= 0)).toBe(true);
  });

  it("ranks Cameroon regions with event share, count, and known deaths", () => {
    const ranking = regionRanking(events);

    expect(ranking.length).toBeGreaterThan(0);
    expect(ranking[0].eventCount).toBeGreaterThanOrEqual(ranking.at(-1)?.eventCount ?? 0);
    expect(ranking.reduce((total, region) => total + region.share, 0)).toBeCloseTo(100);
    expect(ranking.some((region) => region.deaths.unknownCount > 0)).toBe(true);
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

  it("returns ten specified cities even when unspecified cities rank in the source data", () => {
    const cityEvents: WebEvent[] = [
      ...Array.from({ length: 20 }, (_, index) => ({
        ...events[0],
        event_id: 10_000 + index,
        city: null,
      })),
      ...Array.from({ length: 10 }, (_, index) => ({
        ...events[0],
        event_id: 20_000 + index,
        city: `Ville ${index + 1}`,
      })),
    ];

    const topCities = aggregateByField(cityEvents, "city", "events", 10);

    expect(topCities).toHaveLength(10);
    expect(topCities.every(({ name }) => name !== "Non précisé" && name.length > 0)).toBe(true);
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

  it("falls back to earliest mention published_at when event_date is null", () => {
    const undated = { ...events[0], event_id: 999, event_date: null, temporal_precision: "UNKNOWN" };
    const result = withPublicationDateFallback([undated], {
      "999": [{ published_at: "2023-08-22T17:07:00Z" }, { published_at: "2023-08-20T09:00:00Z" }],
    });
    expect(result[0].event_date).toBe("2023-08-20");
    expect(result[0].temporal_precision).toBe("PUBLICATION_DATE");
  });

  it("separates co-located map points deterministically without altering raw GeoJSON exports", () => {
    const colocated = [1, 2, 3].map((id) => ({
      ...events[0],
      event_id: id,
      location_precision: "CITY",
      latitude: 3.848,
      longitude: 11.5021,
    }));
    const raw = eventsToGeoJson(colocated);
    const mapFc = eventsToMapGeoJson(colocated);
    expect(raw.features.every((f) => f.geometry.coordinates[0] === 11.5021)).toBe(true);
    const uniqueCoords = new Set(mapFc.features.map((f) => f.geometry.coordinates.join(",")));
    expect(uniqueCoords.size).toBe(3);
  });

  it("normalizes Telegram usernames and builds public message URLs safely", () => {
    expect(normalizeTelegramUsername("@Mon_Canal_237")).toBe("Mon_Canal_237");
    expect(normalizeTelegramUsername("https://t.me/mon_canal/12")).toBe("mon_canal");
    expect(normalizeTelegramUsername("bad!handle")).toBeNull();
    expect(buildTelegramUrl("Mon_Canal_237", 32)).toBe("https://t.me/Mon_Canal_237/32");
  });

  it("filters by eventSubtype and contextTag and compares subtypes", () => {
    const sample: WebEvent[] = [
      { ...events[0], event_id: 1, event_type: "CRIME", event_subtype: "FEMICIDE", context_tags: ["GENDER_BASED"] },
      { ...events[0], event_id: 2, event_type: "CRIME", event_subtype: "HOMICIDE", context_tags: ["CHILD_INVOLVED"] },
    ];
    expect(filterEvents(sample, { ...DEFAULT_FILTERS, eventSubtype: "FEMICIDE" }).map((e) => e.event_id)).toEqual([1]);
    expect(filterEvents(sample, { ...DEFAULT_FILTERS, contextTag: "CHILD_INVOLVED" }).map((e) => e.event_id)).toEqual([2]);
    const groups = buildComparisonGroups(sample, "event_subtype", ["FEMICIDE", "HOMICIDE"]);
    expect(groups.map((g) => g.events.length)).toEqual([1, 1]);
  });
});
