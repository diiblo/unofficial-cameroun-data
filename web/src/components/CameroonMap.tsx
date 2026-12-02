import { useEffect, useMemo, useRef } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import cameroonRegions from "../data/cameroon_regions.json";
import { EVENT_TYPE_COLORS, METRIC_LABELS, aggregateByField, eventsToGeoJson } from "../lib/analytics";
import type { ImpactMetric, WebEvent } from "../types";

interface CameroonMapProps {
  events: WebEvent[];
  metric: ImpactMetric;
  selectedRegion: string;
  onSelectRegion: (region: string) => void;
  onSelectEvent: (event: WebEvent) => void;
}

export function CameroonMap({
  events,
  metric,
  selectedRegion,
  onSelectRegion,
  onSelectEvent,
}: CameroonMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const eventsRef = useRef<WebEvent[]>(events);
  eventsRef.current = events;
  const metricRef = useRef(metric);
  metricRef.current = metric;
  const selectedRegionRef = useRef(selectedRegion);
  selectedRegionRef.current = selectedRegion;
  const onSelectRegionRef = useRef(onSelectRegion);
  onSelectRegionRef.current = onSelectRegion;
  const onSelectEventRef = useRef(onSelectEvent);
  onSelectEventRef.current = onSelectEvent;

  const regionStats = useMemo(() => {
    const agg = aggregateByField(events, "region", metric, 20);
    const byRegion = new Map(agg.map((item) => [item.name, item]));
    const maxVal = Math.max(1, ...agg.filter((i) => i.name !== "Non précisé").map((i) => i.value));
    const features = (cameroonRegions as GeoJSON.FeatureCollection).features.map((feat) => {
      const name = String(feat.properties?.name ?? feat.properties?.region ?? "");
      const stats = byRegion.get(name);
      return {
        ...feat,
        properties: {
          ...feat.properties,
          metric_value: stats?.value ?? 0,
          event_count: stats?.eventCount ?? 0,
          intensity: (stats?.value ?? 0) / maxVal,
          selected: selectedRegion === name ? 1 : 0,
        },
      };
    });
    return { fc: { type: "FeatureCollection" as const, features }, maxVal };
  }, [events, metric, selectedRegion]);

  const pointsFc = useMemo(() => eventsToGeoJson(events), [events]);
  const regionOnlyCount = events.length - pointsFc.features.length;

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: {
        version: 8,
        sources: {},
        layers: [
          {
            id: "background",
            type: "background",
            paint: { "background-color": "#0b1220" },
          },
        ],
      },
      bounds: [
        [8.35, 1.55],
        [16.25, 13.15],
      ],
      fitBoundsOptions: {
        padding: { top: 36, right: 52, bottom: 36, left: 52 },
      },
      minZoom: 4.3,
      maxZoom: 12,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");

    map.on("load", () => {
      map.addSource("cm-regions", { type: "geojson", data: regionStats.fc });
      map.addLayer({
        id: "cm-regions-fill",
        type: "fill",
        source: "cm-regions",
        paint: {
          "fill-color": [
            "interpolate",
            ["linear"],
            ["get", "intensity"],
            0, "#152238",
            0.25, "#1e3a5f",
            0.55, "#b45309",
            0.85, "#ea580c",
            1, "#dc2626",
          ],
          "fill-opacity": 0.85,
        },
      });
      map.addLayer({
        id: "cm-regions-border",
        type: "line",
        source: "cm-regions",
        paint: {
          "line-color": ["case", ["==", ["get", "selected"], 1], "#fbbf24", "#475569"],
          "line-width": ["case", ["==", ["get", "selected"], 1], 3, 1.2],
        },
      });

      map.addSource("cm-events", {
        type: "geojson",
        data: pointsFc,
        cluster: true,
        clusterMaxZoom: 9,
        clusterRadius: 36,
      });
      map.addLayer({
        id: "cm-clusters",
        type: "circle",
        source: "cm-events",
        filter: ["has", "point_count"],
        paint: {
          "circle-color": "#f59e0b",
          "circle-radius": ["step", ["get", "point_count"], 15, 5, 20, 15, 25],
          "circle-stroke-width": 2,
          "circle-stroke-color": "#0b1220",
        },
      });
      map.addLayer({
        id: "cm-points",
        type: "circle",
        source: "cm-events",
        filter: ["!", ["has", "point_count"]],
        paint: {
          "circle-radius": 6.5,
          "circle-color": [
            "match",
            ["get", "event_type"],
            "CRIME",
            EVENT_TYPE_COLORS.CRIME,
            "ARMED_CONFLICT",
            EVENT_TYPE_COLORS.ARMED_CONFLICT,
            "CIVIL_UNREST",
            EVENT_TYPE_COLORS.CIVIL_UNREST,
            "SECURITY_OPERATION",
            EVENT_TYPE_COLORS.SECURITY_OPERATION,
            "ACCIDENT",
            EVENT_TYPE_COLORS.ACCIDENT,
            "DISASTER",
            EVENT_TYPE_COLORS.DISASTER,
            "DISAPPEARANCE",
            EVENT_TYPE_COLORS.DISAPPEARANCE,
            "OTHER_PUBLIC_SAFETY",
            EVENT_TYPE_COLORS.OTHER_PUBLIC_SAFETY,
            "#94a3b8",
          ],
          "circle-stroke-width": 1.8,
          "circle-stroke-color": "#ffffff",
        },
      });

      const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 });

      map.on("mousemove", "cm-regions-fill", (e) => {
        const feat = e.features?.[0];
        if (!feat) return;
        map.getCanvas().style.cursor = "pointer";
        const rName = String(feat.properties?.region ?? "");
        const val = Number(feat.properties?.metric_value ?? 0);
        const cnt = Number(feat.properties?.event_count ?? 0);
        popup
          .setLngLat(e.lngLat)
          .setHTML(
            `<div class="map-tooltip"><strong>${rName}</strong><div>${METRIC_LABELS[metricRef.current]} : <b>${val}</b></div><div>Événements : ${cnt}</div></div>`,
          )
          .addTo(map);
      });
      map.on("mouseleave", "cm-regions-fill", () => {
        map.getCanvas().style.cursor = "";
        popup.remove();
      });
      map.on("click", "cm-points", (e) => {
        const feat = e.features?.[0];
        const evId = Number(feat?.properties?.event_id);
        const found = eventsRef.current.find((item) => item.event_id === evId);
        if (found) onSelectEventRef.current(found);
      });
      map.on("click", "cm-clusters", async (e) => {
        const feat = e.features?.[0];
        const clusterId = feat?.properties?.cluster_id;
        const source = map.getSource("cm-events") as maplibregl.GeoJSONSource | undefined;
        if (!source || clusterId === undefined) return;
        const zoom = await source.getClusterExpansionZoom(clusterId);
        const coords = (feat?.geometry as GeoJSON.Point).coordinates as [number, number];
        map.easeTo({ center: coords, zoom });
      });
      map.on("click", "cm-regions-fill", (e) => {
        const pointHits = map.queryRenderedFeatures(e.point, { layers: ["cm-points", "cm-clusters"] });
        if (pointHits.length > 0) return;
        const rName = String(e.features?.[0]?.properties?.region ?? "");
        if (rName) onSelectRegionRef.current(selectedRegionRef.current === rName ? "" : rName);
      });
    });

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !map.isStyleLoaded()) return;
    const regionSrc = map.getSource("cm-regions") as maplibregl.GeoJSONSource | undefined;
    if (regionSrc) regionSrc.setData(regionStats.fc);
    const eventSrc = map.getSource("cm-events") as maplibregl.GeoJSONSource | undefined;
    if (eventSrc) eventSrc.setData(pointsFc);
  }, [regionStats, pointsFc]);

  return (
    <div className="map-wrap">
      <div ref={containerRef} className="map-canvas" />
      <div className="map-legend" aria-label="Légende de la carte">
        <div className="legend-title">{METRIC_LABELS[metric]} (par région)</div>
        <div className="legend-classes" aria-label="Échelle de couleurs de la carte">
          <div className="legend-class"><i className="legend-swatch legend-zero" /><span>0 événement signalé</span></div>
          <div className="legend-class"><i className="legend-swatch legend-low" /><span>Faible</span></div>
          <div className="legend-class"><i className="legend-swatch legend-medium" /><span>Intermédiaire</span></div>
          <div className="legend-class"><i className="legend-swatch legend-high" /><span>Élevé · max. {regionStats.maxVal}</span></div>
          <div className="legend-class"><i className="legend-swatch legend-uncovered" /><span>Zone non couverte</span></div>
        </div>
        <div className="legend-note legend-coverage-note">
          Les 10 régions sont couvertes par la géographie administrative ; aucune zone non couverte actuellement.
        </div>
        <div className="legend-note legend-region-note">
          <strong>{pointsFc.features.length}</strong> point(s) affiché(s), uniquement avec une précision Ville/Quartier.
          {regionOnlyCount > 0
            ? ` ${regionOnlyCount} fait(s) à précision Région restent sans point et sont comptabilisé(s) uniquement dans la couleur régionale.`
            : ""}
        </div>
      </div>
    </div>
  );
}
