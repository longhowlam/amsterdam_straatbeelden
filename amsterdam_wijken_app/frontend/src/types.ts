export type BasemapId = "pdok_grijs" | "pdok_pastel" | "pdok_standaard" | "pdok_luchtfoto";
export type PointsMode = "top" | "all" | "none";
export type ActiveTab = "map" | "gallery" | "readme";

export interface KenmerkMeta {
  id: number;
  name: string;
  label: string;
  vmin: number;
  vmax: number;
  mean: number;
  colors: string[];
}

export interface WijkProperties {
  i: number;
  code: string;
  naam: string;
  sd: string;
  n: number;
  top: string;
  s: Array<number | null>;
}

export interface WijkFeature {
  type: "Feature";
  geometry: GeoJSON.Geometry;
  properties: WijkProperties;
}

export interface WijkenFeatureCollection {
  type: "FeatureCollection";
  features: WijkFeature[];
}

/**
 * Compact punt-tuple van de backend:
 * [lat, lon, wijk_idx, mission_year, pano_id, heading, s0, s1, s2, s3, s4, s5, s6, s7]
 * waarbij s0..s7 integers 0..1000 zijn.
 */
export type PointTuple = [
  number,
  number,
  number,
  number,
  string,
  number,
  ...number[]
];

export interface BootstrapPayload {
  apiBase: string;
  promptColors: string[];
  stats: {
    totalImages: number;
    totalWijken: number;
    totalStadsdelen: number;
    yearCounts: Record<string, number>;
  };
  stadsdelen: string[];
  kenmerken: KenmerkMeta[];
  wijkNames: string[];
  wijkStadsdelen: string[];
  wijkenGeoJson: WijkenFeatureCollection;
  points: PointTuple[];
}

export interface PromptSearchResult {
  prompt: string;
  effective_text: string;
  use_template: boolean;
  query_time_ms: number;
  cached: boolean;
  vmin: number;
  vmax: number;
  point_min: number;
  point_max: number;
  mean_score: number;
  wijk_scores: Array<number | null>;
  point_scores: number[];
}

export interface ActiveMetric {
  kind: "kenmerk" | "prompt";
  label: string;
  subtitle?: string;
  vmin: number;
  vmax: number;
  colors: string[];
  kenmerkIdx: number | null;
  wijkScores: Array<number | null>;
  /** 0..1000 int score per punt (index gelijk aan payload.points) */
  getPointScoreInt: (pointIdx: number, pt: PointTuple) => number;
}
