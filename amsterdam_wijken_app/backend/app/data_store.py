"""In-memory laad- en uitlijnlaag voor wijkpolygonen, scores en SigLIP 2-embeddings.

Zelfstandige module (geen imports uit de bovenliggende projectmap) voor maximale
portabiliteit op elke Linux VPS.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_KENMERKEN: list[str] = [
    "historische bakstenen gebouwen",
    "moderne glazen kantoortorens",
    "een gracht met water en boten",
    "bomen en groen",
    "geparkeerde fietsen op straat",
    "auto's en wegverkeer",
    "een bouwplaats of steigers",
    "woonhuizen of appartementen",
]

KENMERK_COLORSCALES: dict[str, list[str]] = {
    "historische bakstenen gebouwen": ["#fff7ec", "#fee8c8", "#fdbb84", "#e34a33", "#7f0000"],
    "moderne glazen kantoortorens": ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"],
    "een gracht met water en boten": ["#f0f9e8", "#bae4bc", "#7bccc4", "#2b8cbe", "#08589e"],
    "bomen en groen": ["#f7fcf5", "#c7e9c0", "#74c476", "#238b45", "#00441b"],
    "geparkeerde fietsen op straat": ["#fcfbfd", "#dadaeb", "#9e9ac8", "#6a51a3", "#3f007d"],
    "auto's en wegverkeer": ["#fff5f0", "#fcbba1", "#fb6a4a", "#cb181d", "#67000d"],
    "een bouwplaats of steigers": ["#ffffe5", "#fee391", "#fe9929", "#cc4c02", "#662506"],
    "woonhuizen of appartementen": ["#f7f4f9", "#d4b9da", "#df65b0", "#ce1256", "#67001f"],
}

PROMPT_COLORSCALE: list[str] = ["#faf5ff", "#e9d5ff", "#c084fc", "#7e22ce", "#3b0764"]


def _perp_dist_sq(pt: list[float], a: list[float], b: list[float]) -> float:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    if dx == 0.0 and dy == 0.0:
        return (pt[0] - a[0]) ** 2 + (pt[1] - a[1]) ** 2
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    px = a[0] + t * dx
    py = a[1] + t * dy
    return (pt[0] - px) ** 2 + (pt[1] - py) ** 2


def _rdp_simplify(coords: list[list[float]], tol_sq: float) -> list[list[float]]:
    if len(coords) <= 2:
        return coords
    stack: list[tuple[int, int]] = [(0, len(coords) - 1)]
    keep = [False] * len(coords)
    keep[0] = True
    keep[-1] = True
    while stack:
        lo, hi = stack.pop()
        max_d = -1.0
        max_i = -1
        a, b = coords[lo], coords[hi]
        for i in range(lo + 1, hi):
            d = _perp_dist_sq(coords[i], a, b)
            if d > max_d:
                max_d = d
                max_i = i
        if max_d > tol_sq and max_i != -1:
            keep[max_i] = True
            stack.append((lo, max_i))
            stack.append((max_i, hi))
    return [pt for pt, k in zip(coords, keep) if k]


def _simplify_ring(ring: list[list[float]], tol: float) -> list[list[float]]:
    if len(ring) <= 4:
        return [[round(p[0], 5), round(p[1], 5)] for p in ring]
    simplified = _rdp_simplify(ring, tol * tol)
    if len(simplified) < 4:
        simplified = ring[:4]
    out = [[round(p[0], 5), round(p[1], 5)] for p in simplified]
    if out[0] != out[-1]:
        out.append(out[0])
    return out


def simplify_geometry(geometry: dict[str, Any], tolerance: float = 0.00015) -> dict[str, Any]:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates", [])
    if gtype == "Polygon":
        return {"type": "Polygon", "coordinates": [_simplify_ring(r, tolerance) for r in coords]}
    if gtype == "MultiPolygon":
        return {
            "type": "MultiPolygon",
            "coordinates": [[_simplify_ring(r, tolerance) for r in poly] for poly in coords],
        }
    return geometry


class DataStore:
    """Houdt alle geografie, metadata en L2-genormaliseerde embeddings in RAM."""

    def __init__(
        self,
        data_dir: Path,
        *,
        panorama_api_base: str = "https://api.data.amsterdam.nl/panorama",
        simplify_tolerance: float = 0.00015,
        labels: list[str] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.panorama_api_base = panorama_api_base
        self.labels = list(labels) if labels is not None else list(DEFAULT_KENMERKEN)

        wijken_path = self.data_dir / "wijken.geojson"
        summary_path = self.data_dir / "wijk_samenvatting.csv"
        scores_path = self.data_dir / "siglip_scores.csv"
        emb_path = self.data_dir / "image_embeddings.npz"

        for req_path in (wijken_path, summary_path, scores_path, emb_path):
            if not req_path.exists():
                raise FileNotFoundError(
                    f"Vereist databestand niet gevonden: {req_path}. "
                    "Draai eerst scripts/prepare_data.py of stel DATA_DIR in."
                )

        wijken_raw = json.loads(wijken_path.read_text(encoding="utf-8"))
        wijken_features: list[dict[str, Any]] = wijken_raw.get("features", [])

        wijk_summary = pd.read_csv(
            summary_path,
            dtype={"wijk_code": str},
            keep_default_na=False,
        )
        scores_df = pd.read_csv(
            scores_path,
            dtype={"wijk_code": str, "pano_id": str},
            keep_default_na=False,
        ).drop_duplicates(subset=["pano_id"], keep="last")

        # Laad embeddings en lijn strikt uit op pano_id zodat index i altijd identiek is
        emb_npz = np.load(emb_path, allow_pickle=False)
        raw_pano_ids = emb_npz["pano_ids"].astype(str)
        raw_embeds = emb_npz["embeddings"].astype(np.float32)

        # Dedupliceer pano_ids (behoud laatste, gelijk aan scores_df)
        emb_index_by_id: dict[str, int] = {pid: idx for idx, pid in enumerate(raw_pano_ids)}
        valid_mask = scores_df["pano_id"].isin(emb_index_by_id)
        aligned_df = scores_df[valid_mask].reset_index(drop=True)

        aligned_emb_indices = [emb_index_by_id[pid] for pid in aligned_df["pano_id"].tolist()]
        embeddings = raw_embeds[aligned_emb_indices]
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        norms = np.where(norms == 0.0, 1.0, norms)
        self.embeddings: np.ndarray = np.ascontiguousarray(embeddings / norms, dtype=np.float32)
        self.pano_ids: list[str] = aligned_df["pano_id"].tolist()

        # 1. Wijk GeoJSON & samenvatting opbouwen
        summary_by_code: dict[str, dict[str, Any]] = {
            str(row["wijk_code"]): row.to_dict() for _, row in wijk_summary.iterrows()
        }
        code_to_idx: dict[str, int] = {}
        geojson_features: list[dict[str, Any]] = []
        wijk_names: list[str] = []
        wijk_stadsdelen: list[str] = []

        for idx, feat in enumerate(wijken_features):
            props = feat.get("properties", {})
            code = str(props.get("code", ""))
            naam = str(props.get("naam", code))
            stadsdeel = str(props.get("stadsdeel_naam", "Onbekend"))
            rec = summary_by_code.get(code)

            code_to_idx[code] = idx
            wijk_names.append(naam)
            wijk_stadsdelen.append(stadsdeel)

            if rec is not None:
                n_img = int(rec.get("n_images", 0))
                top_k = str(rec.get("top_kenmerk", ""))
                w_scores = [
                    round(float(rec[k]), 4) if rec.get(k) not in ("", None) else None
                    for k in self.labels
                ]
            else:
                n_img = 0
                top_k = ""
                w_scores = [None] * len(self.labels)

            geojson_features.append(
                {
                    "type": "Feature",
                    "geometry": simplify_geometry(feat["geometry"], simplify_tolerance),
                    "properties": {
                        "i": idx,
                        "code": code,
                        "naam": naam,
                        "sd": stadsdeel,
                        "n": n_img,
                        "top": top_k,
                        "s": w_scores,
                    },
                }
            )

        self.n_wijken = len(geojson_features)
        self.n_images = len(aligned_df)

        # 2. Percentielschalen + kleurenpaletten voor de 8 voorberekende kenmerken
        kenmerk_meta: list[dict[str, Any]] = []
        for k_idx, k in enumerate(self.labels):
            vals = pd.to_numeric(wijk_summary[k], errors="coerce").dropna().to_numpy(dtype=float)
            vmin = float(np.percentile(vals, 5)) if len(vals) else 0.0
            vmax = float(np.percentile(vals, 95)) if len(vals) else 1.0
            if vmax <= vmin:
                vmax = vmin + 0.01
            kenmerk_meta.append(
                {
                    "id": k_idx,
                    "name": k,
                    "label": k[0].upper() + k[1:],
                    "vmin": round(vmin, 4),
                    "vmax": round(vmax, 4),
                    "mean": round(float(pd.to_numeric(aligned_df[k], errors="coerce").mean()), 4),
                    "colors": KENMERK_COLORSCALES.get(
                        k, ["#ffffd9", "#c7e9b4", "#41b6c4", "#225ea8", "#081d58"]
                    ),
                }
            )

        # 3. Compacte punten-array: [lat, lon, wijk_idx, year, pano_id, heading, s0..s7]
        points: list[list[Any]] = []
        wijk_indices = np.full(self.n_images, -1, dtype=np.int32)
        score_matrix = np.rint(
            aligned_df[self.labels].apply(pd.to_numeric, errors="coerce").fillna(0.0).to_numpy(dtype=float)
            * 1000.0
        ).astype(int)

        for i, row in enumerate(aligned_df.itertuples(index=False)):
            wcode = str(getattr(row, "wijk_code", ""))
            widx = code_to_idx.get(wcode, -1)
            wijk_indices[i] = widx
            year_raw = str(getattr(row, "mission_year", ""))
            year_val = int(year_raw) if year_raw.isdigit() else 0
            pt: list[Any] = [
                round(float(row.lat), 5),
                round(float(row.lon), 5),
                widx,
                year_val,
                str(row.pano_id),
                round(float(getattr(row, "heading", 0.0)), 1),
            ]
            pt.extend(score_matrix[i].tolist())
            points.append(pt)

        self._point_wijk_idx = wijk_indices
        valid_wijk_mask = wijk_indices >= 0
        self._valid_point_mask = valid_wijk_mask
        self._valid_wijk_indices = wijk_indices[valid_wijk_mask]
        self._wijk_counts = np.bincount(self._valid_wijk_indices, minlength=self.n_wijken).astype(np.float64)

        year_counts = aligned_df["mission_year"].astype(str).value_counts().sort_index().to_dict()
        stadsdelen = sorted(wijk_summary["stadsdeel"].unique().tolist())

        self.bootstrap_payload: dict[str, Any] = {
            "apiBase": self.panorama_api_base,
            "promptColors": PROMPT_COLORSCALE,
            "stats": {
                "totalImages": self.n_images,
                "totalWijken": len(wijk_summary),
                "totalStadsdelen": len(stadsdelen),
                "yearCounts": year_counts,
            },
            "stadsdelen": stadsdelen,
            "kenmerken": kenmerk_meta,
            "wijkNames": wijk_names,
            "wijkStadsdelen": wijk_stadsdelen,
            "wijkenGeoJson": {
                "type": "FeatureCollection",
                "features": geojson_features,
            },
            "points": points,
        }

    def aggregate_prompt_scores(self, probs: np.ndarray) -> tuple[list[float | None], float, float]:
        """Bereken razendsnel (<0.2 ms) het gemiddelde per wijk + p5/p95 voor de kleurenschaal."""
        sums = np.bincount(
            self._valid_wijk_indices,
            weights=probs[self._valid_point_mask].astype(np.float64),
            minlength=self.n_wijken,
        )
        wijk_scores: list[float | None] = []
        valid_vals: list[float] = []
        for idx in range(self.n_wijken):
            cnt = self._wijk_counts[idx]
            if cnt > 0:
                val = float(sums[idx] / cnt)
                if math.isfinite(val):
                    wijk_scores.append(round(val, 4))
                    valid_vals.append(val)
                else:
                    wijk_scores.append(None)
            else:
                wijk_scores.append(None)

        if valid_vals:
            arr = np.array(valid_vals, dtype=np.float64)
            vmin = float(np.percentile(arr, 5))
            vmax = float(np.percentile(arr, 95))
            if vmax <= vmin:
                vmax = vmin + 0.01
        else:
            vmin, vmax = 0.0, 1.0

        return wijk_scores, round(vmin, 4), round(vmax, 4)
