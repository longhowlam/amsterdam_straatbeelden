import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import L from "leaflet";
import type {
  ActiveMetric,
  BasemapId,
  BootstrapPayload,
  PointsMode,
  PointTuple,
  WijkFeature,
  WijkProperties,
} from "../types";
import { buildThumbnailUrl, colorForValue, escapeHtml } from "../utils/colors";
import { WijkHoverBadge } from "./WijkHoverBadge";

export interface MapViewHandle {
  flyToWijk: (wijkCode: string) => void;
  flyToPoint: (pointIdx: number) => void;
  invalidateSize: () => void;
}

interface MapViewProps {
  data: BootstrapPayload;
  activeMetric: ActiveMetric;
  activeBasemap: BasemapId;
  activeStadsdeel: string;
  pointsMode: PointsMode;
  topPointsLimit: number;
  wijkOpacity: number;
  visible: boolean;
}

interface MarkerRecord {
  idx: number;
  marker: L.CircleMarker;
  pt: PointTuple;
  sd: string;
}

const BASEMAP_SPECS: Record<BasemapId, { url: string; attribution: string }> = {
  pdok_grijs: {
    url: "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/grijs/EPSG:3857/{z}/{x}/{y}.png",
    attribution: "&copy; Kadaster / PDOK (BRT)",
  },
  pdok_pastel: {
    url: "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/pastel/EPSG:3857/{z}/{x}/{y}.png",
    attribution: "&copy; Kadaster / PDOK (BRT)",
  },
  pdok_standaard: {
    url: "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/standaard/EPSG:3857/{z}/{x}/{y}.png",
    attribution: "&copy; Kadaster / PDOK (BRT)",
  },
  pdok_luchtfoto: {
    url: "https://service.pdok.nl/hwh/luchtfotorgb/wmts/v1_0/Actueel_orthoHR/EPSG:3857/{z}/{x}/{y}.jpeg",
    attribution: "&copy; Beeldmateriaal / PDOK Luchtfoto",
  },
};

export const MapView = forwardRef<MapViewHandle, MapViewProps>(
  (
    {
      data,
      activeMetric,
      activeBasemap,
      activeStadsdeel,
      pointsMode,
      topPointsLimit,
      wijkOpacity,
      visible,
    },
    ref
  ) => {
    const mapContainerRef = useRef<HTMLDivElement | null>(null);
    const mapRef = useRef<L.Map | null>(null);
    const basemapLayersRef = useRef<Record<BasemapId, L.TileLayer> | null>(null);
    const activeBasemapRef = useRef<BasemapId>(activeBasemap);
    const wijkenLayerRef = useRef<L.GeoJSON | null>(null);
    const wijkLayersByCodeRef = useRef<Map<string, L.Layer>>(new Map());
    const pointsGroupRef = useRef<L.LayerGroup | null>(null);
    const markerRecordsRef = useRef<MarkerRecord[]>([]);
    const pinnedPopupRef = useRef<L.Popup | null>(null);

    const [hoveredWijk, setHoveredWijk] = useState<WijkProperties | null>(null);

    // Altijd actuele state voor Leaflet event-handlers zonder 7.477 markers opnieuw te maken
    const stateRef = useRef({
      activeMetric,
      activeStadsdeel,
      pointsMode,
      topPointsLimit,
      wijkOpacity,
    });
    stateRef.current = {
      activeMetric,
      activeStadsdeel,
      pointsMode,
      topPointsLimit,
      wijkOpacity,
    };

    const buildWijkPopupHtml = (props: WijkProperties): string => {
      const metric = stateRef.current.activeMetric;
      const promptRow =
        metric.kind === "prompt" && metric.wijkScores[props.i] !== null
          ? (() => {
              const val = metric.wijkScores[props.i] as number;
              const pct = Math.max(0, Math.min(100, val * 100));
              return `
                <tr class="prompt-highlight-row">
                  <td style="font-weight:700;padding-right:6px;white-space:nowrap;color:#6b21a8;">
                    Prompt: ${escapeHtml(metric.label)}
                  </td>
                  <td><div class="score-bar-track"><div class="score-bar-fill prompt-fill" style="width:${pct.toFixed(1)}%;"></div></div></td>
                  <td style="text-align:right;font-weight:700;color:#6b21a8;font-variant-numeric:tabular-nums;">${val.toFixed(2)}</td>
                </tr>`;
            })()
          : "";

      const pairs = data.kenmerken
        .map((k, i) => ({ name: k.name, val: props.s[i], idx: i }))
        .filter((d): d is { name: string; val: number; idx: number } => d.val !== null)
        .sort((a, b) => b.val - a.val);

      const rows = pairs
        .map((d) => {
          const pct = Math.max(0, Math.min(100, d.val * 100));
          const isAct = metric.kind === "kenmerk" && d.idx === metric.kenmerkIdx;
          const fw = isAct ? "700" : "400";
          return `
            <tr>
              <td style="font-weight:${fw};padding-right:6px;white-space:nowrap;">${escapeHtml(d.name)}</td>
              <td><div class="score-bar-track"><div class="score-bar-fill ${isAct ? "active" : ""}" style="width:${pct.toFixed(1)}%;"></div></div></td>
              <td style="text-align:right;font-weight:${fw};font-variant-numeric:tabular-nums;">${d.val.toFixed(2)}</td>
            </tr>`;
        })
        .join("");

      return `
        <div class="popup-card wijk-card">
          <div class="popup-title">${escapeHtml(props.naam)}</div>
          <div class="popup-meta">Stadsdeel: <b>${escapeHtml(props.sd)}</b> &middot; Aantal straatbeelden: <b>${props.n}</b></div>
          <table class="score-table">${promptRow}${rows}</table>
        </div>
      `;
    };

    const buildPointPopupHtml = (pointIdx: number, pt: PointTuple, isPinned: boolean): string => {
      const metric = stateRef.current.activeMetric;
      const wIdx = pt[2];
      const wijkNaam = wIdx >= 0 ? data.wijkNames[wIdx] : "Onbekend";
      const sdNaam = wIdx >= 0 ? data.wijkStadsdelen[wIdx] : "";
      const year = pt[3] || "-";
      const pid = pt[4];
      const hdg = pt[5];
      const activeScore = metric.getPointScoreInt(pointIdx, pt) / 1000.0;

      const thumbUrl = buildThumbnailUrl(data.apiBase, pid, hdg, 280);
      const hiResUrl = buildThumbnailUrl(data.apiBase, pid, hdg, 1200);

      let scoreRowsHtml = "";
      if (isPinned) {
        const promptRow =
          metric.kind === "prompt"
            ? (() => {
                const pct = Math.max(0, Math.min(100, activeScore * 100));
                return `
                  <tr class="prompt-highlight-row">
                    <td style="font-weight:700;padding-right:4px;white-space:nowrap;color:#6b21a8;">
                      Prompt: ${escapeHtml(metric.label)}
                    </td>
                    <td><div class="score-bar-track"><div class="score-bar-fill prompt-fill" style="width:${pct.toFixed(1)}%;"></div></div></td>
                    <td style="text-align:right;font-weight:700;color:#6b21a8;">${activeScore.toFixed(2)}</td>
                  </tr>`;
              })()
            : "";

        const allScores = data.kenmerken
          .map((k, i) => ({ name: k.name, val: Number(pt[6 + i] ?? 0) / 1000.0, idx: i }))
          .sort((a, b) => b.val - a.val);

        scoreRowsHtml =
          `<table class="score-table">` +
          promptRow +
          allScores
            .map((d) => {
              const pct = Math.max(0, Math.min(100, d.val * 100));
              const isAct = metric.kind === "kenmerk" && d.idx === metric.kenmerkIdx;
              const fw = isAct ? "700" : "400";
              return `
                <tr>
                  <td style="font-weight:${fw};padding-right:4px;white-space:nowrap;">${escapeHtml(d.name)}</td>
                  <td><div class="score-bar-track"><div class="score-bar-fill ${isAct ? "active" : ""}" style="width:${pct.toFixed(1)}%;"></div></div></td>
                  <td style="text-align:right;font-weight:${fw};">${d.val.toFixed(2)}</td>
                </tr>`;
            })
            .join("") +
          `</table>` +
          `<a class="popup-link" href="${hiResUrl}" target="_blank" rel="noopener noreferrer">Open hoge resolutie (1200px) &nearr;</a>`;
      } else {
        const accentColor = metric.kind === "prompt" ? "#7e22ce" : "#1d4ed8";
        scoreRowsHtml = `
          <div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;gap:8px;">
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(metric.label)}</span>
            <strong style="color:${accentColor};">${activeScore.toFixed(3)}</strong>
          </div>
          <div style="font-size:10.5px;color:#64748b;margin-top:3px;">Klik op dit punt voor alle scores &amp; hoge resolutie</div>
        `;
      }

      return `
        <div class="popup-card point-card">
          <div class="popup-title">${escapeHtml(wijkNaam)}</div>
          <div class="popup-meta">${escapeHtml(sdNaam)} &middot; Jaar: ${year} &middot; heading: ${hdg}&deg;</div>
          <div class="popup-thumb-wrap">
            <div class="popup-thumb-loading">Thumbnail laden...</div>
            <img src="${thumbUrl}" alt="Straatbeeld ${escapeHtml(wijkNaam)}" onload="this.previousElementSibling.style.display='none';" />
          </div>
          ${scoreRowsHtml}
        </div>
      `;
    };

    const getDefaultMarkerStyle = (): L.CircleMarkerOptions => {
      const { pointsMode: mode, activeMetric: metric } = stateRef.current;
      if (mode === "top") {
        const accentCol = metric.colors[metric.colors.length - 1];
        return {
          radius: 4.3,
          color: "#ffffff",
          weight: 1.0,
          opacity: 0.92,
          fillColor: accentCol,
          fillOpacity: 0.86,
        };
      }
      return {
        radius: 2.3,
        color: "#0f172a",
        weight: 0.4,
        opacity: 0.35,
        fillColor: "#1e293b",
        fillOpacity: 0.28,
      };
    };

    const styleWijk = (feature?: GeoJSON.Feature): L.PathOptions => {
      if (!feature || !feature.properties) return {};
      const props = feature.properties as WijkProperties;
      const { activeMetric: metric, activeStadsdeel: sd, wijkOpacity: op } = stateRef.current;
      const visibleBySd = sd === "ALL" || props.sd === sd;
      if (!visibleBySd) {
        return {
          fillColor: "#cbd5e1",
          color: "#94a3b8",
          weight: 0.4,
          fillOpacity: 0.08,
        };
      }
      const val = metric.wijkScores[props.i];
      return {
        fillColor: colorForValue(val, metric.vmin, metric.vmax, metric.colors),
        color: "#334155",
        weight: 0.9,
        fillOpacity: op,
      };
    };

    // Eenmalige Leaflet kaartinitialisatie (1 gedeelde Canvas-renderer via preferCanvas: true)
    useEffect(() => {
      if (!mapContainerRef.current || mapRef.current) return;

      const map = L.map(mapContainerRef.current, {
        center: [52.3676, 4.9041],
        zoom: 12,
        preferCanvas: true,
        zoomControl: true,
      });
      L.control.scale({ imperial: false }).addTo(map);
      mapRef.current = map;

      const basemaps = {} as Record<BasemapId, L.TileLayer>;
      (Object.keys(BASEMAP_SPECS) as BasemapId[]).forEach((id) => {
        basemaps[id] = L.tileLayer(BASEMAP_SPECS[id].url, {
          attribution: BASEMAP_SPECS[id].attribution,
          maxZoom: 19,
        });
      });
      basemaps[activeBasemapRef.current].addTo(map);
      basemapLayersRef.current = basemaps;

      const wijkHoverPopup = L.popup({
        closeButton: false,
        autoPan: false,
        offset: L.point(0, -10),
        maxWidth: 380,
        className: "hover-only-popup",
      });
      const hoverPointPopup = L.popup({
        closeButton: false,
        autoPan: false,
        offset: L.point(0, -6),
        maxWidth: 320,
        className: "hover-only-popup",
      });

      let isHoveringPoint = false;
      let hoverTimer: number | null = null;

      map.on("popupclose", (e) => {
        if (e.popup === pinnedPopupRef.current) {
          pinnedPopupRef.current = null;
        }
      });

      const wijkLayersMap = new Map<string, L.Layer>();
      const wijkenLayer = L.geoJSON(data.wijkenGeoJson as unknown as GeoJSON.GeoJsonObject, {
        style: styleWijk,
        onEachFeature: (feature, layer) => {
          const props = feature.properties as WijkProperties;
          wijkLayersMap.set(props.code, layer);

          layer.on("mouseover", (e: L.LeafletMouseEvent) => {
            const visibleBySd =
              stateRef.current.activeStadsdeel === "ALL" ||
              props.sd === stateRef.current.activeStadsdeel;
            if (!visibleBySd) return;
            (layer as L.Path).setStyle({ weight: 2.3, color: "#0f172a" });
            setHoveredWijk(props);
            if (!isHoveringPoint && !(pinnedPopupRef.current && map.hasLayer(pinnedPopupRef.current))) {
              wijkHoverPopup
                .setLatLng(e.latlng)
                .setContent(buildWijkPopupHtml(props))
                .openOn(map);
            }
          });

          layer.on("mousemove", (e: L.LeafletMouseEvent) => {
            const visibleBySd =
              stateRef.current.activeStadsdeel === "ALL" ||
              props.sd === stateRef.current.activeStadsdeel;
            if (
              !visibleBySd ||
              isHoveringPoint ||
              (pinnedPopupRef.current && map.hasLayer(pinnedPopupRef.current))
            ) {
              return;
            }
            if (map.hasLayer(wijkHoverPopup)) {
              wijkHoverPopup.setLatLng(e.latlng);
            } else {
              wijkHoverPopup
                .setLatLng(e.latlng)
                .setContent(buildWijkPopupHtml(props))
                .openOn(map);
            }
          });

          layer.on("mouseout", () => {
            wijkenLayer.resetStyle(layer);
            setHoveredWijk(null);
            if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
          });

          layer.on("click", (e: L.LeafletMouseEvent) => {
            L.DomEvent.stopPropagation(e);
            if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
            pinnedPopupRef.current = L.popup({ maxWidth: 380 })
              .setLatLng(e.latlng)
              .setContent(buildWijkPopupHtml(props))
              .openOn(map);
          });
        },
      }).addTo(map);

      wijkenLayerRef.current = wijkenLayer;
      wijkLayersByCodeRef.current = wijkLayersMap;

      // Puntenlaag op dezelfde gedeelde Canvas-renderer
      const pointsGroup = L.layerGroup().addTo(map);
      pointsGroupRef.current = pointsGroup;

      const records: MarkerRecord[] = [];
      for (let i = 0; i < data.points.length; i++) {
        const pt = data.points[i];
        const marker = L.circleMarker([pt[0], pt[1]], getDefaultMarkerStyle());

        marker.on("mouseover", () => {
          isHoveringPoint = true;
          marker.setStyle({
            radius: 6.2,
            fillColor: "#f97316",
            color: "#ffffff",
            weight: 1.5,
            opacity: 1,
            fillOpacity: 0.96,
          });
          if (pinnedPopupRef.current && map.hasLayer(pinnedPopupRef.current)) return;
          if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
          if (hoverTimer !== null) window.clearTimeout(hoverTimer);
          hoverTimer = window.setTimeout(() => {
            if (!isHoveringPoint) return;
            hoverPointPopup
              .setLatLng([pt[0], pt[1]])
              .setContent(buildPointPopupHtml(i, pt, false))
              .openOn(map);
          }, 85);
        });

        marker.on("mouseout", () => {
          isHoveringPoint = false;
          if (hoverTimer !== null) {
            window.clearTimeout(hoverTimer);
            hoverTimer = null;
          }
          marker.setStyle(getDefaultMarkerStyle());
          if (map.hasLayer(hoverPointPopup)) map.closePopup(hoverPointPopup);
        });

        marker.on("click", (e: L.LeafletMouseEvent) => {
          L.DomEvent.stopPropagation(e);
          if (hoverTimer !== null) {
            window.clearTimeout(hoverTimer);
            hoverTimer = null;
          }
          if (map.hasLayer(hoverPointPopup)) map.closePopup(hoverPointPopup);
          if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
          pinnedPopupRef.current = L.popup({ maxWidth: 350 })
            .setLatLng([pt[0], pt[1]])
            .setContent(buildPointPopupHtml(i, pt, true))
            .openOn(map);
        });

        records.push({
          idx: i,
          marker,
          pt,
          sd: pt[2] >= 0 ? data.wijkStadsdelen[pt[2]] : "",
        });
      }
      markerRecordsRef.current = records;

      return () => {
        if (hoverTimer !== null) window.clearTimeout(hoverTimer);
        map.remove();
        mapRef.current = null;
        wijkenLayerRef.current = null;
        pointsGroupRef.current = null;
        markerRecordsRef.current = [];
      };
    }, [data]);

    // Basiskaart wisselen
    useEffect(() => {
      const map = mapRef.current;
      const basemaps = basemapLayersRef.current;
      if (!map || !basemaps) return;
      if (activeBasemapRef.current === activeBasemap) return;

      map.removeLayer(basemaps[activeBasemapRef.current]);
      activeBasemapRef.current = activeBasemap;
      basemaps[activeBasemap].addTo(map);
      basemaps[activeBasemap].bringToBack();
    }, [activeBasemap]);

    // Wijkstijl updaten bij wijziging van kenmerk/prompt, dekking of stadsdeel
    useEffect(() => {
      if (wijkenLayerRef.current) {
        wijkenLayerRef.current.setStyle(styleWijk);
      }
    }, [activeMetric, activeStadsdeel, wijkOpacity]);

    // Stadsdeel-zoom bij wijziging van stadsdeel-filter
    const prevStadsdeelRef = useRef<string>(activeStadsdeel);
    useEffect(() => {
      if (prevStadsdeelRef.current === activeStadsdeel) return;
      prevStadsdeelRef.current = activeStadsdeel;

      const map = mapRef.current;
      const wijkenLayer = wijkenLayerRef.current;
      if (!map || !wijkenLayer) return;

      const boundsList: L.LatLngBounds[] = [];
      wijkenLayer.eachLayer((layer) => {
        const feat = (layer as L.GeoJSON & { feature?: WijkFeature }).feature;
        if (!feat) return;
        if (activeStadsdeel === "ALL" || feat.properties.sd === activeStadsdeel) {
          boundsList.push((layer as L.Polygon).getBounds());
        }
      });
      if (boundsList.length > 0) {
        const total = boundsList.reduce(
          (acc, b) => acc.extend(b),
          L.latLngBounds(boundsList[0].getSouthWest(), boundsList[0].getNorthEast())
        );
        map.fitBounds(total, { padding: [24, 24] });
      }
    }, [activeStadsdeel]);

    // Punten synchroniseren (Top matches / Alle / Uit)
    useEffect(() => {
      const group = pointsGroupRef.current;
      const records = markerRecordsRef.current;
      if (!group || records.length === 0) return;

      group.clearLayers();
      if (pointsMode === "none") return;

      const filtered =
        activeStadsdeel === "ALL"
          ? records.slice()
          : records.filter((r) => r.sd === activeStadsdeel);

      const style = getDefaultMarkerStyle();
      if (pointsMode === "all") {
        for (let i = 0; i < filtered.length; i++) {
          filtered[i].marker.setStyle(style);
          filtered[i].marker.addTo(group);
        }
        return;
      }

      // Top matches op actieve kenmerk- of prompt-score
      filtered.sort(
        (a, b) =>
          activeMetric.getPointScoreInt(b.idx, b.pt) -
          activeMetric.getPointScoreInt(a.idx, a.pt)
      );
      const chosen = filtered.slice(0, Math.min(topPointsLimit, filtered.length));
      for (let i = 0; i < chosen.length; i++) {
        chosen[i].marker.setStyle(style);
        chosen[i].marker.addTo(group);
      }
    }, [activeMetric, activeStadsdeel, pointsMode, topPointsLimit]);

    // Zorg dat Leaflet goed schaalt wanneer teruggeschakeld wordt naar de kaarttab
    useEffect(() => {
      if (visible && mapRef.current) {
        const id = window.setTimeout(() => mapRef.current?.invalidateSize(), 60);
        return () => window.clearTimeout(id);
      }
    }, [visible]);

    useImperativeHandle(ref, () => ({
      flyToWijk(wijkCode: string) {
        const map = mapRef.current;
        const layer = wijkLayersByCodeRef.current.get(wijkCode) as
          | (L.Polygon & { feature?: WijkFeature })
          | undefined;
        if (!map || !layer || !layer.feature) return;
        map.fitBounds(layer.getBounds(), { padding: [50, 50], maxZoom: 15 });
        pinnedPopupRef.current = L.popup({ maxWidth: 380 })
          .setLatLng(layer.getBounds().getCenter())
          .setContent(buildWijkPopupHtml(layer.feature.properties))
          .openOn(map);
      },
      flyToPoint(pointIdx: number) {
        const map = mapRef.current;
        const pt = data.points[pointIdx];
        if (!map || !pt) return;
        map.setView([pt[0], pt[1]], Math.max(map.getZoom(), 16), { animate: true });
        pinnedPopupRef.current = L.popup({ maxWidth: 350 })
          .setLatLng([pt[0], pt[1]])
          .setContent(buildPointPopupHtml(pointIdx, pt, true))
          .openOn(map);
      },
      invalidateSize() {
        mapRef.current?.invalidateSize();
      },
    }));

    return (
      <div className="map-wrapper">
        <div ref={mapContainerRef} className="leaflet-map-host" />
        <WijkHoverBadge hoveredWijk={hoveredWijk} activeMetric={activeMetric} />
      </div>
    );
  }
);

MapView.displayName = "MapView";
