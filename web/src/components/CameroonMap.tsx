import { useEffect, useMemo, useRef } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import cameroonRegions from "../data/cameroon_regions.json";
import { EVENT_TYPE_COLORS, EVENT_TYPE_LABELS, METRIC_LABELS, aggregateByField, eventsToMapGeoJson, humanizeLabel } from "../lib/analytics";
import type { ImpactMetric, Theme, WebEvent } from "../types";

const COMPACT_LAYOUT = "(max-width: 1024px)";
const CAMEROON_BOUNDS: maplibregl.LngLatBoundsLike = [[8.35, 1.55], [16.25, 13.15]];
const COMPACT_PADDING = { top: 20, right: 56, bottom: 20, left: 20 };

function escapeHtml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

interface CameroonMapProps {
  events: WebEvent[];
  metric: ImpactMetric;
  selectedRegion: string;
  selectedRegions?: string[];
  theme: Theme;
  panelOpen: boolean;
  panelWidth?: number;
  onSelectRegion: (region: string) => void;
  onSelectEvent: (event: WebEvent) => void;
}

export function CameroonMap({
  events,
  metric,
  selectedRegion,
  selectedRegions = [],
  theme,
  panelOpen,
  panelWidth = 410,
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
          selected: selectedRegion === name || selectedRegions.includes(name) ? 1 : 0,
        },
      };
    });
    return { fc: { type: "FeatureCollection" as const, features }, maxVal };
  }, [events, metric, selectedRegion, selectedRegions]);

  const pointsFc = useMemo(() => eventsToMapGeoJson(events), [events]);
  const regionOnlyCount = events.length - pointsFc.features.length;
  const latestDataRef = useRef({ regionStats, pointsFc });
  latestDataRef.current = { regionStats, pointsFc };

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const compact = window.matchMedia(COMPACT_LAYOUT).matches;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: {
        version: 8,
        sources: {},
        layers: [
          {
            id: "background",
            type: "background",
            paint: { "background-color": theme === "dark" ? "#07121f" : "#f4f6fa" },
          },
        ],
      },
      bounds: CAMEROON_BOUNDS,
      fitBoundsOptions: {
        padding: compact ? COMPACT_PADDING : { top: 84, right: panelOpen ? 440 : 32, bottom: 92, left: 32 },
      },
      minZoom: compact ? 3 : 4.3,
      maxZoom: 12,
      cooperativeGestures: compact,
      locale: {
        "CooperativeGesturesHandler.MobileHelpText": "Utilisez deux doigts pour déplacer la carte",
        "CooperativeGesturesHandler.WindowsHelpText": "Utilisez Ctrl + défilement pour zoomer sur la carte",
        "CooperativeGesturesHandler.MacHelpText": "Utilisez ⌘ + défilement pour zoomer sur la carte",
      },
      attributionControl: false,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new maplibregl.AttributionControl({ compact: true }), "top-left");

    map.on("load", () => {
      map.addSource("cm-regions", { type: "geojson", data: latestDataRef.current.regionStats.fc });
      map.addLayer({
        id: "cm-regions-fill",
        type: "fill",
        source: "cm-regions",
        paint: {
          "fill-color": [
            "interpolate",
            ["linear"],
            ["get", "intensity"],
            0, theme === "dark" ? "#18293a" : "#e2e8ee",
            0.25, theme === "dark" ? "#164e63" : "#a7d8d1",
            0.55, theme === "dark" ? "#0e7490" : "#49aaa0",
            0.85, theme === "dark" ? "#0891b2" : "#147d77",
            1, theme === "dark" ? "#22d3ee" : "#075e59",
          ],
          "fill-opacity": 0.92,
        },
      });
      map.addLayer({
        id: "cm-regions-border",
        type: "line",
        source: "cm-regions",
        paint: {
          "line-color": ["case", ["==", ["get", "selected"], 1], "#f59e0b", theme === "dark" ? "#547087" : "#ffffff"],
          "line-width": ["case", ["==", ["get", "selected"], 1], 3, 1.2],
        },
      });

      map.addSource("cm-events", {
        type: "geojson",
        data: latestDataRef.current.pointsFc,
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
          "circle-color": "#ef7f1a",
          "circle-radius": ["step", ["get", "point_count"], 15, 5, 20, 15, 25],
          "circle-stroke-width": 2,
          "circle-stroke-color": theme === "dark" ? "#07121f" : "#ffffff",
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
          "circle-stroke-color": theme === "dark" ? "#07121f" : "#ffffff",
        },
      });

      const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 });

      map.on("mousemove", "cm-regions-fill", (e) => {
        if (map.queryRenderedFeatures(e.point, { layers: ["cm-points", "cm-clusters"] }).length > 0) return;
        const feat = e.features?.[0];
        if (!feat) return;
        map.getCanvas().style.cursor = "pointer";
        const rName = escapeHtml(String(feat.properties?.region ?? ""));
        const val = Number(feat.properties?.metric_value ?? 0);
        const cnt = Number(feat.properties?.event_count ?? 0);
        const metricLine =
          metricRef.current === "events"
            ? `<div>Événements : <b>${cnt}</b></div>`
            : `<div>${METRIC_LABELS[metricRef.current]} : <b>${val}</b></div><div>Événements : ${cnt}</div>`;
        popup
          .setLngLat(e.lngLat)
          .setHTML(`<div class="map-tooltip"><strong>${rName}</strong>${metricLine}</div>`)
          .addTo(map);
      });
      map.on("mouseleave", "cm-regions-fill", () => {
        map.getCanvas().style.cursor = "";
        popup.remove();
      });
      map.on("mousemove", "cm-points", (e) => {
        const props = e.features?.[0]?.properties;
        if (!props) return;
        map.getCanvas().style.cursor = "pointer";
        const rawType = String(props.event_type ?? "");
        const cat = escapeHtml(EVENT_TYPE_LABELS[rawType] ?? humanizeLabel(rawType));
        const loc = escapeHtml([props.city, props.region].filter(Boolean).join(", ") || "Lieu non précisé");
        const date = escapeHtml(String(props.event_date || "Date non précisée"));
        const rawSummary = String(props.factual_summary ?? "").trim();
        const summary = rawSummary.length > 90 ? `${rawSummary.slice(0, 89)}…` : rawSummary;
        popup
          .setLngLat(e.lngLat)
          .setHTML(
            `<div class="map-tooltip"><strong>${cat}</strong>${summary ? `<div>${escapeHtml(summary)}</div>` : ""}<div>${loc} · ${date}</div></div>`,
          )
          .addTo(map);
      });
      map.on("mouseleave", "cm-points", () => {
        map.getCanvas().style.cursor = "";
        popup.remove();
      });
      map.on("mousemove", "cm-clusters", (e) => {
        const pointCount = Number(e.features?.[0]?.properties?.point_count ?? 0);
        map.getCanvas().style.cursor = "pointer";
        popup
          .setLngLat(e.lngLat)
          .setHTML(`<div class="map-tooltip"><strong>Agrégat local</strong><div><b>${pointCount}</b> événements · cliquer pour zoomer</div></div>`)
          .addTo(map);
      });
      map.on("mouseleave", "cm-clusters", () => {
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
    const dark = theme === "dark";
    map.setPaintProperty("background", "background-color", dark ? "#07121f" : "#f4f6fa");
    map.setPaintProperty("cm-regions-fill", "fill-color", [
      "interpolate", ["linear"], ["get", "intensity"],
      0, dark ? "#18293a" : "#e2e8ee",
      0.25, dark ? "#164e63" : "#a7d8d1",
      0.55, dark ? "#0e7490" : "#49aaa0",
      0.85, dark ? "#0891b2" : "#147d77",
      1, dark ? "#22d3ee" : "#075e59",
    ]);
    map.setPaintProperty("cm-regions-border", "line-color", ["case", ["==", ["get", "selected"], 1], "#f59e0b", dark ? "#547087" : "#ffffff"]);
    map.setPaintProperty("cm-clusters", "circle-stroke-color", dark ? "#07121f" : "#ffffff");
    map.setPaintProperty("cm-points", "circle-stroke-color", dark ? "#07121f" : "#ffffff");
  }, [theme]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const layout = window.matchMedia(COMPACT_LAYOUT);
    const fitDesktop = () => map.fitBounds(CAMEROON_BOUNDS, {
      padding: { top: 84, right: panelOpen ? panelWidth + 32 : 32, bottom: 92, left: 32 },
      duration: 350,
    });
    const fitLayout = ({ matches }: MediaQueryListEvent) => {
      map.resize();
      map.setMinZoom(matches ? 3 : 4.3);
      if (matches) {
        map.cooperativeGestures.enable();
        map.fitBounds(CAMEROON_BOUNDS, { padding: COMPACT_PADDING, duration: 0 });
      } else {
        map.cooperativeGestures.disable();
        fitDesktop();
      }
    };
    if (!layout.matches) fitDesktop();
    layout.addEventListener("change", fitLayout);
    return () => layout.removeEventListener("change", fitLayout);
  }, [panelOpen, panelWidth]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const regionSrc = map.getSource("cm-regions") as maplibregl.GeoJSONSource | undefined;
    if (regionSrc) regionSrc.setData(regionStats.fc);
    const eventSrc = map.getSource("cm-events") as maplibregl.GeoJSONSource | undefined;
    if (eventSrc) eventSrc.setData(pointsFc);
  }, [regionStats, pointsFc]);

  return (
    <div className="map-wrap">
      <div ref={containerRef} className="map-canvas" />
      <div className="map-legend" aria-label="Légende de la carte">
        <div className="legend-title">{METRIC_LABELS[metric]} · par région</div>
        <div className="legend-classes" aria-label="Échelle de couleurs de la carte">
          <div className="legend-class"><i className="legend-swatch legend-zero" /><span>Aucun signalement</span></div>
          <div className="legend-class"><i className="legend-swatch legend-low" /><span>Faible</span></div>
          <div className="legend-class"><i className="legend-swatch legend-medium" /><span>Intermédiaire</span></div>
          <div className="legend-class"><i className="legend-swatch legend-high" /><span>Élevé · max. {regionStats.maxVal}</span></div>
        </div>
        <div className="legend-symbols" aria-label="Symboles ponctuels de la carte">
          <span><i className="legend-dot legend-cluster" />Agrégat (cluster)</span>
          <span><i className="legend-dot legend-event" />Fait géolocalisé (couleur par catégorie)</span>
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
