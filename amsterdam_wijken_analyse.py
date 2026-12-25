"""Schaalbare pipeline voor gestratificeerde wijk-analyse van Amsterdamse straatbeelden met SigLIP 2.

Deze module combineert:
1. **Gemeente Amsterdam Gebiedsindeling API** (`wijken` + `stadsdelen`, 110 actieve wijken)
2. **Gemeente Amsterdam Panorama API** (random point-in-polygon sampling per wijk + parallelle thumbnail-download)
3. **Google SigLIP 2** (`google/siglip2-base-patch16-naflex`, snelle batch-inferentie met eenmalige tekstcodering)
4. **Kaartvisualisatie** (pure `matplotlib` choropleth-kaarten per wijk, zonder `geopandas`/`shapely`)

Alle stappen zijn **hervatbaar (resumable)** met tussentijdse checkpoints (`samples.csv`,
`thumbnails/<wijk>/`, `siglip_scores.csv`), zodat ook grote runs (bijv. 7.500 beelden)
betrouwbaar en onderbreekbaar kunnen draaien.
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np
import pandas as pd
from PIL import Image
from tqdm.auto import tqdm

from amsterdam_panorama import (
    PANORAMA_API_BASE,
    USER_AGENT,
    build_thumbnail_url,
    download_image,
    haversine_distance_m,
)

__all__ = [
    "DEFAULT_KENMERKEN",
    "fetch_amsterdam_wijken",
    "point_in_geometry",
    "sample_panoramas_across_wijken",
    "download_sampled_thumbnails",
    "score_thumbnails_with_siglip",
    "summarize_by_wijk",
    "plot_wijk_choropleth",
    "plot_samples_map",
    "build_folium_wijk_map",
    "build_folium_samples_map",
    "run_full_pipeline",
]

WIJKEN_GEOJSON_URL = "https://api.data.amsterdam.nl/v1/gebieden/wijken/?_format=geojson&_pageSize=200"
STADSDELEN_GEOJSON_URL = "https://api.data.amsterdam.nl/v1/gebieden/stadsdelen/?_format=geojson&_pageSize=50"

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


def _get_json(url: str, timeout: float = 20.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/geo+json, application/hal+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _atomic_replace(tmp: Path, target: Path, retries: int = 8) -> None:
    """Vervang `target` atomisch door `tmp`, met retry voor Windows/OneDrive file-locks."""
    for attempt in range(retries):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == retries - 1:
                # Laatste redmiddel als OneDrive een kort lees-slot vasthoudt
                target.write_bytes(tmp.read_bytes())
                tmp.unlink(missing_ok=True)
                return
            time.sleep(0.15 * (attempt + 1))


def _atomic_write_csv(df: pd.DataFrame, target: Path) -> None:
    """Schrijf een DataFrame atomisch weg via een tijdelijk bestand (crash-bestendig)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    df.to_csv(tmp, index=False)
    _atomic_replace(tmp, target)


def _atomic_write_npz(target: Path, **arrays: np.ndarray) -> None:
    """Schrijf numpy-arrays atomisch weg naar een .npz-bestand (crash-bestendig)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    with open(tmp, "wb") as fh:
        np.savez_compressed(fh, **arrays)
    _atomic_replace(tmp, target)


# ---------------------------------------------------------------------------
# 1. Wijken GeoJSON & pure-Python geometrie-hulpfuncties
# ---------------------------------------------------------------------------


def fetch_amsterdam_wijken(
    cache_path: str | Path | None = None,
    *,
    force_refresh: bool = False,
    timeout: float = 20.0,
) -> list[dict[str, Any]]:
    """Haal alle actieve Amsterdamse wijken (GeoJSON features) + stadsdeelnaam op.

    Slaat het resultaat optioneel op in ``cache_path`` zodat volgende runs en
    kaartvisualisaties direct vanaf schijf kunnen laden.
    """
    cache = Path(cache_path) if cache_path is not None else None
    if cache is not None and cache.exists() and not force_refresh:
        cached = json.loads(cache.read_text(encoding="utf-8"))
        return cached["features"]

    stadsdelen_fc = _get_json(STADSDELEN_GEOJSON_URL, timeout=timeout)
    stadsdeel_map = {
        f["properties"]["identificatie"]: f["properties"]["naam"]
        for f in stadsdelen_fc.get("features", [])
        if not f["properties"].get("eindGeldigheid")
    }

    wijken_fc = _get_json(WIJKEN_GEOJSON_URL, timeout=timeout)
    active_features: list[dict[str, Any]] = []
    for feat in wijken_fc.get("features", []):
        props = feat.get("properties", {})
        if props.get("eindGeldigheid"):
            continue
        sd_id = props.get("ligtInStadsdeelId")
        props["stadsdeel_naam"] = stadsdeel_map.get(sd_id, "Onbekend")
        active_features.append(feat)

    active_features.sort(key=lambda f: f["properties"].get("code", ""))

    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": active_features},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    return active_features


def _iter_polygons(geom: dict[str, Any]) -> list[list[list[list[float]]]]:
    """Normaliseer GeoJSON Polygon/MultiPolygon naar lijst van polygonen (rings)."""
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "Polygon":
        return [coords]
    if gtype == "MultiPolygon":
        return coords
    return []


def _geometry_bbox(geom: dict[str, Any]) -> tuple[float, float, float, float]:
    """Bereken `(min_lon, min_lat, max_lon, max_lat)` van een GeoJSON-geometrie."""
    lons: list[float] = []
    lats: list[float] = []
    for poly in _iter_polygons(geom):
        if not poly:
            continue
        for pt in poly[0]:
            lons.append(float(pt[0]))
            lats.append(float(pt[1]))
    return min(lons), min(lats), max(lons), max(lats)


def _point_in_ring(lon: float, lat: float, ring: Sequence[Sequence[float]]) -> bool:
    """Ray-casting point-in-ring test."""
    inside = False
    n = len(ring)
    if n < 3:
        return False
    x1, y1 = ring[-1][0], ring[-1][1]
    for pt in ring:
        x2, y2 = pt[0], pt[1]
        if ((y1 > lat) != (y2 > lat)) and (
            lon < (x2 - x1) * (lat - y1) / ((y2 - y1) + 1e-15) + x1
        ):
            inside = not inside
        x1, y1 = x2, y2
    return inside


def point_in_geometry(lon: float, lat: float, geom: dict[str, Any]) -> bool:
    """Controleer of `(lon, lat)` binnen een GeoJSON Polygon of MultiPolygon ligt (incl. gaten)."""
    for poly in _iter_polygons(geom):
        if not poly:
            continue
        outer = poly[0]
        if _point_in_ring(lon, lat, outer):
            in_hole = any(_point_in_ring(lon, lat, hole) for hole in poly[1:])
            if not in_hole:
                return True
    return False


def _sample_random_point_in_geometry(
    geom: dict[str, Any],
    bbox: tuple[float, float, float, float],
    rng: random.Random,
    max_tries: int = 200,
) -> tuple[float, float] | None:
    """Trek een uniform willekeurig `(lon, lat)`-punt binnen een wijk-polygoon."""
    min_lon, min_lat, max_lon, max_lat = bbox
    for _ in range(max_tries):
        lon = rng.uniform(min_lon, max_lon)
        lat = rng.uniform(min_lat, max_lat)
        if point_in_geometry(lon, lat, geom):
            return lon, lat
    return None


# ---------------------------------------------------------------------------
# 2. Gestratificeerde random panorama-sampling over alle Amsterdamse wijken
# ---------------------------------------------------------------------------


def _query_nearby_panos(
    lon: float,
    lat: float,
    *,
    radius: int,
    tags: Sequence[str],
    timestamp_after: str | None,
    timeout: float,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {
        "near": f"{lon:.6f},{lat:.6f}",
        "srid": 4326,
        "radius": radius,
        "page_size": 10,
        "limit_results": 10,
    }
    if tags:
        query["tags"] = ",".join(tags)
    if timestamp_after:
        query["timestamp_after"] = timestamp_after

    url = f"{PANORAMA_API_BASE}/panoramas/?{urllib.parse.urlencode(query)}"
    data = _get_json(url, timeout=timeout)
    return data.get("_embedded", {}).get("panoramas", [])


def _pick_facade_heading(camera_heading: float, rng: random.Random) -> float:
    """Kies een kijkrichting loodrecht op de rijrichting (richting gevels/stoep).

    Bij opnames waar `camera_heading == 0.0` (o.a. nieuwere 360geo-opnames) kiezen we
    een willekeurige kompasrichting zodat alle oriëntaties gelijk vertegenwoordigd zijn.
    """
    if abs(camera_heading) > 0.01:
        offset = rng.choice((-90.0, 90.0)) + rng.uniform(-15.0, 15.0)
        return round((camera_heading + offset) % 360.0, 1)
    return round(rng.uniform(0.0, 360.0), 1)


def _sample_single_wijk(
    wijk_feat: dict[str, Any],
    target_count: int,
    *,
    existing_ids: set[str],
    existing_coords: list[tuple[float, float]],
    radius: int,
    tags: Sequence[str],
    timestamp_after: str | None,
    min_spacing_m: float,
    seed: int,
    timeout: float,
) -> list[dict[str, Any]]:
    """Sample tot `target_count` unieke panoramabeelden binnen één wijk."""
    props = wijk_feat["properties"]
    geom = wijk_feat["geometry"]
    bbox = _geometry_bbox(geom)
    rng = random.Random(seed)

    found: list[dict[str, Any]] = []
    seen_ids = set(existing_ids)
    coords = list(existing_coords)

    # Begrens pogingen zodat water-/natuurwijken zonder wegen niet oneindig zoeken
    max_attempts = max(target_count * 4, 12)
    consecutive_misses = 0

    for _ in range(max_attempts):
        if len(found) >= target_count:
            break
        if consecutive_misses >= max(15, target_count * 2):
            break

        pt = _sample_random_point_in_geometry(geom, bbox, rng)
        if pt is None:
            break
        q_lon, q_lat = pt

        try:
            candidates = _query_nearby_panos(
                q_lon,
                q_lat,
                radius=radius,
                tags=tags,
                timestamp_after=timestamp_after,
                timeout=timeout,
            )
        except Exception:
            consecutive_misses += 1
            continue

        if not candidates:
            consecutive_misses += 1
            continue

        # Schud kandidaten en kies de eerste geldige binnen de wijk & buiten min_spacing_m
        rng.shuffle(candidates)
        picked = None
        for item in candidates:
            pid = item.get("pano_id")
            if not pid or pid in seen_ids:
                continue
            gcoords = item.get("geometry", {}).get("coordinates", [])
            if len(gcoords) < 2:
                continue
            p_lon, p_lat = float(gcoords[0]), float(gcoords[1])
            if not point_in_geometry(p_lon, p_lat, geom):
                continue
            if min_spacing_m > 0 and any(
                haversine_distance_m(p_lat, p_lon, clat, clon) < min_spacing_m
                for clat, clon in coords
            ):
                continue
            picked = (item, p_lon, p_lat)
            break

        if picked is None:
            consecutive_misses += 1
            continue

        item, p_lon, p_lat = picked
        consecutive_misses = 0
        pid = item["pano_id"]
        seen_ids.add(pid)
        coords.append((p_lat, p_lon))

        cam_hdg = float(item.get("heading", 0.0) or 0.0)
        view_hdg = _pick_facade_heading(cam_hdg, rng)

        found.append(
            {
                "pano_id": pid,
                "wijk_code": props.get("code", ""),
                "wijk_naam": props.get("naam", ""),
                "stadsdeel": props.get("stadsdeel_naam", ""),
                "lat": p_lat,
                "lon": p_lon,
                "timestamp": item.get("timestamp", ""),
                "mission_year": str(item.get("mission_year", "")),
                "camera_heading": cam_hdg,
                "heading": view_hdg,
            }
        )

    return found


def sample_panoramas_across_wijken(
    total_samples: int = 7500,
    output_dir: str | Path = "wijk_analyse_7500",
    *,
    radius: int = 120,
    timestamp_after: str | None = "2022-01-01",
    tags: Sequence[str] = ("surface-land",),
    min_spacing_m: float = 15.0,
    max_workers: int = 8,
    seed: int = 42,
    resume: bool = True,
    timeout: float = 20.0,
) -> pd.DataFrame:
    """Sample `total_samples` willekeurige panoramabeelden gestratificeerd over alle wijken.

    Slaat het resultaat op in ``<output_dir>/samples.csv`` en ``<output_dir>/wijken.geojson``.
    Bij ``resume=True`` wordt een bestaande ``samples.csv`` hergebruikt en eventueel aangevuld.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    samples_csv = out / "samples.csv"
    wijken_geojson = out / "wijken.geojson"

    wijken = fetch_amsterdam_wijken(cache_path=wijken_geojson, timeout=timeout)
    n_wijken = len(wijken)

    existing_rows: list[dict[str, Any]] = []
    if resume and samples_csv.exists():
        df_old = pd.read_csv(samples_csv, dtype={"wijk_code": str, "pano_id": str}, keep_default_na=False)
        existing_rows = df_old.to_dict(orient="records")
        if len(existing_rows) >= total_samples:
            return df_old.head(total_samples).copy()

    # Groepeer al verzamelde rijen per wijk
    by_wijk_ids: dict[str, set[str]] = {}
    by_wijk_coords: dict[str, list[tuple[float, float]]] = {}
    for row in existing_rows:
        wc = str(row["wijk_code"])
        by_wijk_ids.setdefault(wc, set()).add(str(row["pano_id"]))
        by_wijk_coords.setdefault(wc, []).append((float(row["lat"]), float(row["lon"])))

    rng = random.Random(seed)

    # Verdeel resterend aantal gelijkmatig over alle wijken
    base_per_wijk = total_samples // n_wijken
    remainder = total_samples % n_wijken
    wijk_order = list(range(n_wijken))
    rng.shuffle(wijk_order)
    targets: dict[str, int] = {}
    for rank, idx in enumerate(wijk_order):
        code = wijken[idx]["properties"]["code"]
        targets[code] = base_per_wijk + (1 if rank < remainder else 0)

    def _run_pass(pass_targets: dict[str, int], pass_seed: int, desc: str) -> None:
        tasks = [
            (w, pass_targets[w["properties"]["code"]], i)
            for i, w in enumerate(wijken)
            if pass_targets.get(w["properties"]["code"], 0) > 0
        ]
        if not tasks:
            return

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(
                    _sample_single_wijk,
                    w,
                    need,
                    existing_ids=by_wijk_ids.get(w["properties"]["code"], set()),
                    existing_coords=by_wijk_coords.get(w["properties"]["code"], []),
                    radius=radius,
                    tags=tags,
                    timestamp_after=timestamp_after,
                    min_spacing_m=min_spacing_m,
                    seed=pass_seed + i * 97,
                    timeout=timeout,
                ): w["properties"]["code"]
                for w, need, i in tasks
            }

            with tqdm(total=len(futures), desc=desc, unit="wijk") as pbar:
                completed_wijken = 0
                for fut in as_completed(futures):
                    code = futures[fut]
                    new_items = fut.result()
                    if new_items:
                        existing_rows.extend(new_items)
                        s_ids = by_wijk_ids.setdefault(code, set())
                        s_coords = by_wijk_coords.setdefault(code, [])
                        for item in new_items:
                            s_ids.add(item["pano_id"])
                            s_coords.append((item["lat"], item["lon"]))
                    completed_wijken += 1
                    if completed_wijken % 15 == 0 and existing_rows:
                        _atomic_write_csv(pd.DataFrame(existing_rows), samples_csv)
                    pbar.set_postfix(gevonden=len(existing_rows))
                    pbar.update(1)

        if existing_rows:
            _atomic_write_csv(pd.DataFrame(existing_rows), samples_csv)

    # Ronde 1: primaire gestratificeerde verdeling over alle wijken
    pass1_need = {
        w["properties"]["code"]: max(
            0, targets[w["properties"]["code"]] - len(by_wijk_ids.get(w["properties"]["code"], set()))
        )
        for w in wijken
    }
    _run_pass(pass1_need, seed, "1/3 Locaties samplen per wijk")

    # Ronde 2 (optioneel): vul tekort aan van water-/natuurwijken met weinig wegen
    shortfall = total_samples - len(existing_rows)
    if shortfall > 0:
        eligible = [
            w["properties"]["code"]
            for w in wijken
            if len(by_wijk_ids.get(w["properties"]["code"], set()))
            >= max(1, targets[w["properties"]["code"]])
        ]
        if not eligible:
            eligible = [w["properties"]["code"] for w in wijken]
        rng.shuffle(eligible)
        topup_need: dict[str, int] = {}
        for i in range(shortfall):
            code = eligible[i % len(eligible)]
            topup_need[code] = topup_need.get(code, 0) + 1
        _run_pass(topup_need, seed + 100_000, "1/3 Aanvullen tot doel-aantal")

    df = pd.DataFrame(existing_rows[:total_samples])
    _atomic_write_csv(df, samples_csv)
    return df


# ---------------------------------------------------------------------------
# 3. Parallelle & hervatbare thumbnail-download
# ---------------------------------------------------------------------------


def download_sampled_thumbnails(
    samples_df: pd.DataFrame | str | Path,
    output_dir: str | Path = "wijk_analyse_7500",
    *,
    width: int = 512,
    aspect: float = 1.5,
    fov: int = 90,
    horizon: float = 0.3,
    max_workers: int = 8,
    retries: int = 2,
    overwrite: bool = False,
    timeout: float = 25.0,
) -> pd.DataFrame:
    """Download thumbnails parallel voor alle gesampelde locaties (volledig hervatbaar).

    Slaat afbeeldingen op in ``<output_dir>/thumbnails/<wijk_code>/<pano_id>_h<deg>.jpg``
    en schrijft het overzicht weg naar ``<output_dir>/samples_downloaded.csv``.
    """
    out = Path(output_dir)
    thumbs_dir = out / "thumbnails"
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    df = (
        pd.read_csv(samples_df, dtype={"wijk_code": str, "pano_id": str}, keep_default_na=False)
        if isinstance(samples_df, (str, Path))
        else samples_df.copy()
    )
    records = df.to_dict(orient="records")

    def _fetch_one(row: dict[str, Any]) -> tuple[str, str, str]:
        pid = str(row["pano_id"])
        hdg = float(row["heading"])
        wijk_code = str(row.get("wijk_code", "unknown")) or "unknown"
        url = build_thumbnail_url(
            pid, width=width, fov=fov, heading=hdg, horizon=horizon, aspect=aspect
        )
        dest = thumbs_dir / wijk_code / f"{pid}_h{int(round(hdg)):03d}.jpg"

        if dest.exists() and dest.stat().st_size > 1000 and not overwrite:
            return str(dest), url, "skipped_exists"

        last_err = ""
        for attempt in range(retries + 1):
            try:
                saved, status = download_image(url, dest, overwrite=overwrite, timeout=timeout)
                if saved.stat().st_size < 500:
                    raise ValueError("Gedownload bestand is leeg/te klein")
                return str(saved), url, status
            except Exception as exc:
                last_err = str(exc)
                if attempt < retries:
                    time.sleep(0.4 * (attempt + 1))
        return "", url, f"error: {last_err}"

    image_paths: list[str] = [""] * len(records)
    source_urls: list[str] = [""] * len(records)
    statuses: list[str] = [""] * len(records)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_fetch_one, row): idx for idx, row in enumerate(records)}
        ok_count = 0
        err_count = 0
        with tqdm(total=len(futures), desc="2/3 Thumbnails downloaden", unit="img") as pbar:
            for fut in as_completed(futures):
                idx = futures[fut]
                path_str, url_str, st = fut.result()
                image_paths[idx] = path_str
                source_urls[idx] = url_str
                statuses[idx] = st
                if st in ("downloaded", "skipped_exists"):
                    ok_count += 1
                else:
                    err_count += 1
                pbar.set_postfix(ok=ok_count, fout=err_count)
                pbar.update(1)

    df["image_path"] = image_paths
    df["thumbnail_url"] = source_urls
    df["download_status"] = statuses
    _atomic_write_csv(df, out / "samples_downloaded.csv")
    return df


# ---------------------------------------------------------------------------
# 4. Snelle batched & hervatbare SigLIP 2-scoring
# ---------------------------------------------------------------------------


def _extract_pooler(out: Any) -> Any:
    return out.pooler_output if hasattr(out, "pooler_output") else out


def score_thumbnails_with_siglip(
    samples_df: pd.DataFrame | str | Path,
    output_dir: str | Path = "wijk_analyse_7500",
    *,
    labels: Sequence[str] = DEFAULT_KENMERKEN,
    model_id: str = "google/siglip2-base-patch16-naflex",
    prompt_template: str = "een straatfoto van {}",
    batch_size: int = 16,
    checkpoint_every: int = 100,
    save_embeddings: bool = True,
    resume: bool = True,
    local_files_only: bool = False,
) -> pd.DataFrame:
    """Haal alle gedownloade thumbnails in batches door Google SigLIP 2 (crash-bestendig & hervatbaar).

    Optimalisatie & crash-beveiliging:
    - De tekstlabels worden slechts **1 keer** gecodeerd (`get_text_features`).
    - Daarna draait alleen de vision-encoder in batches (`get_image_features`), met
      exacte `logit_scale` + `logit_bias` + `sigmoid` (identiek aan een volledige pass).
    - Schrijft elke ``checkpoint_every`` beelden (standaard 100, ~40s) én bij een
      eventuele onderbreking (`try/finally`) **atomisch** weg naar ``siglip_scores.csv``
      en ``image_embeddings.npz`` (via `.tmp` + `os.replace`), zodat een kernel-crash
      nooit eerder bewaarde resultaten kan beschadigen.
    """
    import torch
    import torch.nn.functional as F
    from transformers import AutoModel, AutoProcessor

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    scores_csv = out / "siglip_scores.csv"
    emb_npz = out / "image_embeddings.npz"

    df = (
        pd.read_csv(samples_df, dtype={"wijk_code": str, "pano_id": str}, keep_default_na=False)
        if isinstance(samples_df, (str, Path))
        else samples_df.copy()
    )
    valid_df = df[df["image_path"].fillna("").astype(str).map(lambda p: bool(p) and Path(p).exists())].copy()

    done_rows: list[dict[str, Any]] = []
    done_ids: set[str] = set()
    emb_ids: list[str] = []
    emb_chunks: list[np.ndarray] = []

    if resume and scores_csv.exists():
        prev_df = pd.read_csv(scores_csv, dtype={"wijk_code": str, "pano_id": str}, keep_default_na=False)
        if all(lbl in prev_df.columns for lbl in labels):
            prev_df = prev_df.drop_duplicates(subset=["pano_id"], keep="last")
            done_rows = prev_df.to_dict(orient="records")
            done_ids = set(prev_df["pano_id"].astype(str))
            if save_embeddings and emb_npz.exists():
                try:
                    loaded = np.load(emb_npz, allow_pickle=False)
                    emb_ids = list(loaded["pano_ids"].astype(str))
                    emb_chunks.append(loaded["embeddings"])
                except Exception:
                    emb_ids = []
                    emb_chunks = []

    todo_df = valid_df[~valid_df["pano_id"].astype(str).isin(done_ids)].reset_index(drop=True)
    if todo_df.empty:
        print(f"Alle {len(done_ids)} beelden zijn al gescoord in {scores_csv} (overgeslagen).")
        return (
            pd.read_csv(scores_csv, dtype={"wijk_code": str, "pano_id": str}, keep_default_na=False)
            if scores_csv.exists()
            else valid_df
        )

    if done_ids:
        print(
            f"Hervatten vanaf checkpoint: {len(done_ids)} beelden al gescoord in {scores_csv.name}, "
            f"nog {len(todo_df)} te gaan."
        )

    def _flush_checkpoint() -> None:
        if done_rows:
            _atomic_write_csv(pd.DataFrame(done_rows), scores_csv)
        if save_embeddings and emb_chunks:
            _atomic_write_npz(
                emb_npz,
                pano_ids=np.array(emb_ids),
                embeddings=np.vstack(emb_chunks),
            )

    device = "cuda" if torch.cuda.is_available() else "cpu"
    processor = AutoProcessor.from_pretrained(model_id, local_files_only=local_files_only)
    model = AutoModel.from_pretrained(model_id, local_files_only=local_files_only).to(device).eval()

    # Codeer alle tekstlabels eenmalig (kleine letters conform SigLIP 2)
    texts = [prompt_template.format(lbl).lower() for lbl in labels]
    with torch.no_grad():
        txt_inputs = processor(
            text=texts, padding="max_length", max_length=64, return_tensors="pt"
        ).to(device)
        txt_emb = F.normalize(_extract_pooler(model.get_text_features(**txt_inputs)), dim=-1)
        logit_scale = model.logit_scale.exp()
        logit_bias = model.logit_bias

    todo_records = todo_df.to_dict(orient="records")
    processed_since_save = 0

    try:
        with tqdm(total=len(todo_records), desc="3/3 SigLIP 2 scoring", unit="img") as pbar:
            for start in range(0, len(todo_records), batch_size):
                batch_rows = todo_records[start : start + batch_size]
                batch_imgs: list[Image.Image] = []
                ok_rows: list[dict[str, Any]] = []

                for row in batch_rows:
                    try:
                        with Image.open(row["image_path"]) as im:
                            batch_imgs.append(im.convert("RGB"))
                        ok_rows.append(row)
                    except Exception:
                        continue

                if not batch_imgs:
                    pbar.update(len(batch_rows))
                    continue

                with torch.no_grad():
                    img_inputs = processor(images=batch_imgs, return_tensors="pt").to(device)
                    img_emb = F.normalize(
                        _extract_pooler(model.get_image_features(**img_inputs)), dim=-1
                    )
                    logits = (img_emb @ txt_emb.T) * logit_scale + logit_bias
                    probs = torch.sigmoid(logits).cpu().numpy()
                    emb_fp16 = img_emb.cpu().numpy().astype(np.float16)

                for row, prob_vec in zip(ok_rows, probs):
                    scored = dict(row)
                    for lbl, score in zip(labels, prob_vec):
                        scored[lbl] = round(float(score), 5)
                    done_rows.append(scored)

                if save_embeddings:
                    emb_ids.extend(str(r["pano_id"]) for r in ok_rows)
                    emb_chunks.append(emb_fp16)

                processed_since_save += len(ok_rows)
                pbar.set_postfix(totaal_opgeslagen=len(done_rows) - processed_since_save)
                pbar.update(len(batch_rows))

                if processed_since_save >= checkpoint_every:
                    _flush_checkpoint()
                    processed_since_save = 0
                    pbar.set_postfix(totaal_opgeslagen=len(done_rows))
    finally:
        if processed_since_save > 0:
            _flush_checkpoint()

    return pd.DataFrame(done_rows)


# ---------------------------------------------------------------------------
# 5. Aggregatie per wijk & kaartvisualisatie (pure matplotlib)
# ---------------------------------------------------------------------------


def summarize_by_wijk(
    scores_df: pd.DataFrame,
    labels: Sequence[str] = DEFAULT_KENMERKEN,
) -> pd.DataFrame:
    """Bereken per Amsterdamse wijk het aantal foto's, gemiddelde scores en top-kenmerk."""
    label_list = [lbl for lbl in labels if lbl in scores_df.columns]
    grouped = (
        scores_df.groupby(["wijk_code", "wijk_naam", "stadsdeel"], as_index=False)
        .agg(n_images=("pano_id", "count"), **{lbl: (lbl, "mean") for lbl in label_list})
    )
    if label_list:
        grouped["top_kenmerk"] = grouped[label_list].idxmax(axis=1)
    return grouped.sort_values("wijk_naam").reset_index(drop=True)


def plot_wijk_choropleth(
    wijken_features: list[dict[str, Any]] | str | Path,
    wijk_summary: pd.DataFrame,
    kenmerk: str,
    *,
    ax: Any = None,
    cmap: str = "YlGnBu",
    title: str | None = None,
    vmin: float | None = None,
    vmax: float | None = None,
) -> Any:
    """Teken een choropleth-kaart van alle Amsterdamse wijken voor één SigLIP-kenmerk.

    Gebruikt uitsluitend `matplotlib` (geen `geopandas` vereist).
    """
    import matplotlib.pyplot as plt
    from matplotlib.collections import PatchCollection
    from matplotlib.patches import Polygon as MplPolygon

    if isinstance(wijken_features, (str, Path)):
        wijken_features = json.loads(Path(wijken_features).read_text(encoding="utf-8"))["features"]

    value_lookup = dict(zip(wijk_summary["wijk_code"].astype(str), wijk_summary[kenmerk]))

    if ax is None:
        _, ax = plt.subplots(figsize=(10, 8))

    patches_with_val: list[MplPolygon] = []
    values: list[float] = []
    patches_missing: list[MplPolygon] = []

    for feat in wijken_features:
        code = str(feat["properties"].get("code", ""))
        val = value_lookup.get(code, np.nan)
        for poly in _iter_polygons(feat["geometry"]):
            if not poly:
                continue
            mpl_poly = MplPolygon(poly[0], closed=True)
            if pd.notna(val):
                patches_with_val.append(mpl_poly)
                values.append(float(val))
            else:
                patches_missing.append(mpl_poly)

    if patches_missing:
        ax.add_collection(
            PatchCollection(
                patches_missing,
                facecolor="#eeeeee",
                edgecolor="#bbbbbb",
                linewidth=0.4,
            )
        )

    if patches_with_val:
        pc = PatchCollection(
            patches_with_val,
            cmap=cmap,
            edgecolor="#444444",
            linewidth=0.45,
        )
        arr = np.array(values)
        pc.set_array(arr)
        pc.set_clim(
            vmin=float(np.nanmin(arr)) if vmin is None else vmin,
            vmax=float(np.nanmax(arr)) if vmax is None else vmax,
        )
        ax.add_collection(pc)
        plt.colorbar(pc, ax=ax, shrink=0.75, label="Gem. SigLIP 2 score")

    ax.autoscale_view()
    # Aspect-ratio correctie voor Amsterdam (~52.37° NB: cos(52.37°) ≈ 0.61)
    ax.set_aspect(1.0 / np.cos(np.radians(52.37)))
    ax.set_axis_off()
    ax.set_title(title or f"Amsterdam per wijk — {kenmerk}", fontsize=12, pad=10)
    return ax


_KENMERK_COLORSCALES: dict[str, list[str]] = {
    "bomen en groen": ["#edf8e9", "#bae4b3", "#74c476", "#31a354", "#006d2c"],
    "een gracht met water en boten": ["#eff3ff", "#bdd7e7", "#6baed6", "#3182bd", "#08519c"],
    "historische bakstenen gebouwen": ["#fef0d9", "#fdcc8a", "#fc8d59", "#e34a33", "#b30000"],
    "moderne glazen kantoortorens": ["#f2f0f7", "#cbc9e2", "#9e9ac8", "#756bb1", "#54278f"],
    "geparkeerde fietsen op straat": ["#ffffcc", "#a1dab4", "#41b6c4", "#2c7fb8", "#253494"],
    "auto's en wegverkeer": ["#f7f7f7", "#cccccc", "#969696", "#636363", "#252525"],
    "een bouwplaats of steigers": ["#ffffd4", "#fed98e", "#fe9929", "#d95f0e", "#993404"],
    "woonhuizen of appartementen": ["#feebe2", "#fbb4b9", "#f768a1", "#c51b8a", "#7a0177"],
}
_DEFAULT_COLORS = ["#ffffd9", "#c7e9b4", "#41b6c4", "#225ea8", "#081d58"]


def _build_wijk_popup_html(
    wijk_naam: str,
    stadsdeel: str,
    n_images: int,
    scores: dict[str, float],
    active_kenmerk: str,
) -> str:
    """Genereer een nette interactieve HTML-popupkaart met staafgrafiek voor alle kenmerken."""
    rows_html: list[str] = []
    for lbl, val in sorted(scores.items(), key=lambda kv: kv[1], reverse=True):
        pct = max(0.0, min(100.0, val * 100.0))
        is_active = lbl == active_kenmerk
        bar_color = "#1d4ed8" if is_active else "#64748b"
        weight = "700" if is_active else "400"
        rows_html.append(
            f"<tr>"
            f"<td style='padding:2px 6px 2px 0;font-weight:{weight};white-space:nowrap;'>{lbl}</td>"
            f"<td style='width:95px;padding:2px 4px;'>"
            f"  <div style='background:#e2e8f0;border-radius:3px;height:10px;width:95px;'>"
            f"    <div style='background:{bar_color};border-radius:3px;height:10px;width:{pct:.1f}%;'></div>"
            f"  </div>"
            f"</td>"
            f"<td style='padding:2px 0 2px 4px;text-align:right;font-weight:{weight};'>{val:.2f}</td>"
            f"</tr>"
        )

    return (
        "<div style='font-family:Segoe UI,Arial,sans-serif;font-size:12px;min-width:300px;'>"
        f"<div style='font-size:14px;font-weight:700;margin-bottom:2px;'>{wijk_naam}</div>"
        f"<div style='color:#475569;margin-bottom:8px;'>Stadsdeel: <b>{stadsdeel}</b> &middot; "
        f"Aantal foto's: <b>{n_images}</b></div>"
        "<table style='border-collapse:collapse;width:100%;'>"
        + "".join(rows_html)
        + "</table></div>"
    )


def _dp_simplify_ring(ring: Sequence[Sequence[float]], tol: float) -> list[list[float]]:
    """Pure-Python Douglas-Peucker vereenvoudiging voor een GeoJSON-ring (in graden)."""
    pts = [[round(float(p[0]), 5), round(float(p[1]), 5)] for p in ring]
    if tol <= 0 or len(pts) <= 5:
        return pts

    def _perp_dist_sq(pt: list[float], a: list[float], b: list[float]) -> float:
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx == 0.0 and dy == 0.0:
            return (pt[0] - a[0]) ** 2 + (pt[1] - a[1]) ** 2
        t = ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        px, py = a[0] + t * dx, a[1] + t * dy
        return (pt[0] - px) ** 2 + (pt[1] - py) ** 2

    tol_sq = tol * tol
    keep = [False] * len(pts)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        s, e = stack.pop()
        max_d = -1.0
        idx = -1
        for i in range(s + 1, e):
            d = _perp_dist_sq(pts[i], pts[s], pts[e])
            if d > max_d:
                max_d = d
                idx = i
        if max_d > tol_sq and idx != -1:
            keep[idx] = True
            stack.append((s, idx))
            stack.append((idx, e))

    simplified = [p for p, k in zip(pts, keep) if k]
    if len(simplified) < 4:
        return pts[:4]
    if simplified[0] != simplified[-1]:
        simplified.append(simplified[0])
    return simplified


def _simplify_geometry(geom: dict[str, Any], tol: float) -> dict[str, Any]:
    """Vereenvoudig en rond GeoJSON Polygon/MultiPolygon af (verkleint Folium HTML ~10x)."""
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "Polygon":
        return {
            "type": "Polygon",
            "coordinates": [_dp_simplify_ring(r, tol) for r in coords],
        }
    if gtype == "MultiPolygon":
        return {
            "type": "MultiPolygon",
            "coordinates": [
                [_dp_simplify_ring(r, tol) for r in poly] for poly in coords
            ],
        }
    return geom


def build_folium_wijk_map(
    wijken_features: list[dict[str, Any]] | str | Path,
    wijk_summary: pd.DataFrame,
    labels: Sequence[str] = DEFAULT_KENMERKEN,
    *,
    default_kenmerk: str | None = None,
    output_html: str | Path | None = None,
    center: tuple[float, float] = (52.3676, 4.9041),
    zoom_start: int = 11,
    simplify_tolerance: float = 0.00015,
) -> Any:
    """Bouw een interactieve Folium-kaart van alle Amsterdamse wijken met laagkeuze per kenmerk.

    Functies:
    - Schakel rechtsboven via `LayerControl` tussen alle kenmerken (elke laag heeft een eigen
      kleurenschaal op het 5e–95e percentiel voor optimaal contrast tussen wijken).
    - **Hover** over een wijk voor naam, stadsdeel, aantal foto's en de score van de actieve laag.
    - **Klik** op een wijk voor een interactieve popup met een staafgrafiek van álle kenmerken.
    - Optioneel opgeslagen als zelfstandige HTML-kaart via ``output_html``.
    """
    import branca.colormap as cm
    import folium

    if isinstance(wijken_features, (str, Path)):
        wijken_features = json.loads(Path(wijken_features).read_text(encoding="utf-8"))["features"]

    label_list = [lbl for lbl in labels if lbl in wijk_summary.columns]
    if not label_list:
        raise ValueError("Geen geldige kenmerk-kolommen gevonden in wijk_summary.")

    active_default = default_kenmerk if default_kenmerk in label_list else label_list[0]

    # Maak snelle lookup per wijk_code
    summary_by_code: dict[str, dict[str, Any]] = {}
    for _, row in wijk_summary.iterrows():
        summary_by_code[str(row["wijk_code"])] = row.to_dict()

    fmap = folium.Map(
        location=list(center),
        zoom_start=zoom_start,
        tiles=None,
        control_scale=True,
    )
    folium.TileLayer(
        tiles="https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/grijs/EPSG:3857/{z}/{x}/{y}.png",
        attr="Kaartgegevens © Kadaster / PDOK (BRT-Achtergrondkaart)",
        name="PDOK Grijs (aanrader)",
        show=True,
    ).add_to(fmap)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", show=False).add_to(fmap)
    folium.TileLayer(
        tiles="https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/standaard/EPSG:3857/{z}/{x}/{y}.png",
        attr="Kaartgegevens © Kadaster / PDOK (BRT-Achtergrondkaart)",
        name="PDOK Standaard",
        show=False,
    ).add_to(fmap)

    # Vereenvoudig wijk-geometrie eenmalig voor snelle, compacte interactieve kaarten
    simplified_geoms = [
        _simplify_geometry(feat["geometry"], simplify_tolerance)
        for feat in wijken_features
    ]

    for kenmerk in label_list:
        vals = wijk_summary[kenmerk].dropna().to_numpy(dtype=float)
        if len(vals) == 0:
            continue
        vmin = float(np.percentile(vals, 5))
        vmax = float(np.percentile(vals, 95))
        if vmax <= vmin:
            vmin, vmax = float(vals.min()), float(vals.max() + 1e-6)

        palette = _KENMERK_COLORSCALES.get(kenmerk, _DEFAULT_COLORS)
        colormap = cm.LinearColormap(colors=palette, vmin=vmin, vmax=vmax)

        enriched_features: list[dict[str, Any]] = []
        for feat, simp_geom in zip(wijken_features, simplified_geoms):
            props = dict(feat.get("properties", {}))
            code = str(props.get("code", ""))
            naam = str(props.get("naam", code))
            stadsdeel = str(props.get("stadsdeel_naam", "Onbekend"))
            rec = summary_by_code.get(code)

            if rec is not None and pd.notna(rec.get(kenmerk)):
                val = float(rec[kenmerk])
                n_img = int(rec.get("n_images", 0))
                top_k = str(rec.get("top_kenmerk", "-"))
                all_scores = {lbl: float(rec[lbl]) for lbl in label_list if pd.notna(rec.get(lbl))}
                fill_color = colormap(max(vmin, min(vmax, val)))
                popup_html = _build_wijk_popup_html(naam, stadsdeel, n_img, all_scores, kenmerk)
                score_str = f"{val:.3f}"
            else:
                val = None
                n_img = 0
                top_k = "geen data"
                fill_color = "#e2e8f0"
                popup_html = (
                    f"<div style='font-family:Segoe UI,Arial,sans-serif;font-size:12px;'>"
                    f"<b>{naam}</b> ({stadsdeel})<br>Geen straatbeelden beschikbaar.</div>"
                )
                score_str = "n.v.t."

            enriched_features.append(
                {
                    "type": "Feature",
                    "geometry": simp_geom,
                    "properties": {
                        "_wijk": naam,
                        "_stadsdeel": stadsdeel,
                        "_n_images": n_img,
                        "_top_kenmerk": top_k,
                        "_score_str": score_str,
                        "_fill_color": fill_color,
                        "_popup_html": popup_html,
                    },
                }
            )

        layer_name = f"{kenmerk.capitalize()} ({vmin:.2f}–{vmax:.2f})"
        fg = folium.FeatureGroup(name=layer_name, show=(kenmerk == active_default))

        geojson_layer = folium.GeoJson(
            {"type": "FeatureCollection", "features": enriched_features},
            style_function=lambda f: {
                "fillColor": f["properties"]["_fill_color"],
                "color": "#334155",
                "weight": 0.9,
                "fillOpacity": 0.72,
            },
            highlight_function=lambda f: {
                "weight": 2.6,
                "color": "#0f172a",
                "fillOpacity": 0.88,
            },
            tooltip=folium.GeoJsonTooltip(
                fields=["_wijk", "_stadsdeel", "_n_images", "_score_str", "_top_kenmerk"],
                aliases=["Wijk:", "Stadsdeel:", "Foto's:", f"{kenmerk}:", "Top kenmerk:"],
                sticky=True,
                style=(
                    "background-color: white; color: #0f172a; font-family: Segoe UI, Arial; "
                    "font-size: 12px; padding: 8px; border-radius: 6px; "
                    "box-shadow: 0 2px 6px rgba(0,0,0,0.2);"
                ),
            ),
            popup=folium.GeoJsonPopup(
                fields=["_popup_html"],
                labels=False,
                max_width=380,
            ),
        )
        geojson_layer.add_to(fg)
        fg.add_to(fmap)

    folium.LayerControl(collapsed=False).add_to(fmap)

    if output_html is not None:
        html_path = Path(output_html)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        fmap.save(str(html_path))

    return fmap


_STADSDEEL_COLORS: dict[str, str] = {
    "Centrum": "#e11d48",
    "West": "#2563eb",
    "Zuid": "#7c3aed",
    "Oost": "#059669",
    "Noord": "#d97706",
    "Nieuw-West": "#0891b2",
    "Zuidoost": "#db2777",
    "Westpoort": "#475569",
    "Weesp": "#65a30d",
}


def plot_samples_map(
    wijken_features: list[dict[str, Any]] | str | Path,
    samples_df: pd.DataFrame,
    *,
    ax: Any = None,
    output_png: str | Path | None = None,
    title: str | None = None,
) -> Any:
    """Teken een statisch kaartplaatje van Amsterdam met alle wijkcontouren en gesampelde locaties."""
    import matplotlib.pyplot as plt
    from matplotlib.collections import PatchCollection
    from matplotlib.patches import Polygon as MplPolygon

    if isinstance(wijken_features, (str, Path)):
        wijken_features = json.loads(Path(wijken_features).read_text(encoding="utf-8"))["features"]

    if ax is None:
        fig, ax = plt.subplots(figsize=(11, 8.5))
    else:
        fig = ax.figure

    # Teken Amsterdamse wijkpolygonen als nette achtergrond
    wijk_patches: list[MplPolygon] = []
    for feat in wijken_features:
        for poly in _iter_polygons(feat["geometry"]):
            if poly:
                wijk_patches.append(MplPolygon(poly[0], closed=True))

    ax.add_collection(
        PatchCollection(
            wijk_patches,
            facecolor="#f8fafc",
            edgecolor="#94a3b8",
            linewidth=0.6,
            zorder=1,
        )
    )

    for sd, grp in samples_df.groupby("stadsdeel"):
        color = _STADSDEEL_COLORS.get(str(sd), "#2563eb")
        ax.scatter(
            grp["lon"],
            grp["lat"],
            s=4.5,
            alpha=0.65,
            color=color,
            label=f"{sd} ({len(grp)})",
            zorder=2,
            linewidths=0,
        )

    ax.autoscale_view()
    ax.set_aspect(1.0 / np.cos(np.radians(52.37)))
    ax.set_axis_off()
    n_wijken = samples_df["wijk_naam"].nunique() if "wijk_naam" in samples_df.columns else "?"
    ax.set_title(
        title or f"Amsterdam — {len(samples_df):,} gesampelde locaties over {n_wijken} wijken",
        fontsize=13,
        pad=10,
    )
    ax.legend(
        title="Stadsdeel",
        loc="upper left",
        bbox_to_anchor=(1.01, 1.0),
        frameon=True,
        markerscale=2.8,
        fontsize=9,
    )

    if output_png is not None:
        png_path = Path(output_png)
        png_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(png_path, dpi=150, bbox_inches="tight")

    return ax


def build_folium_samples_map(
    wijken_features: list[dict[str, Any]] | str | Path,
    samples_df: pd.DataFrame,
    *,
    output_html: str | Path | None = None,
    center: tuple[float, float] = (52.3676, 4.9041),
    zoom_start: int = 11,
    simplify_tolerance: float = 0.00015,
    thumb_width: int = 260,
) -> Any:
    """Bouw een snelle interactieve Folium-kaart (Canvas) met alle 7.500 punten + hover-thumbnail.

    Gebruikt Leaflet's Canvas-renderer zodat ook 7.500+ punten vloeiend (60 FPS) zoomen en
    pannen. Bij **hover** over een punt verschijnt direct een popup met de straat-thumbnail
    (laadt eerst het lokale bestand onder ``thumbnails/<wijk_code>/`` en valt anders
    automatisch terug op de live Amsterdam Panorama Thumbnail API). Klik op een punt om
    de popup vast te zetten.
    """
    import folium
    from branca.element import Element

    if isinstance(wijken_features, (str, Path)):
        wijken_features = json.loads(Path(wijken_features).read_text(encoding="utf-8"))["features"]

    fmap = folium.Map(
        location=list(center),
        zoom_start=zoom_start,
        tiles=None,
        prefer_canvas=True,
        control_scale=True,
    )
    folium.TileLayer(
        tiles="https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/grijs/EPSG:3857/{z}/{x}/{y}.png",
        attr="Kaartgegevens © Kadaster / PDOK (BRT-Achtergrondkaart)",
        name="PDOK Grijs",
        show=True,
    ).add_to(fmap)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", show=False).add_to(fmap)

    # Subtiele wijkcontouren als referentielaag
    wijk_outline = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": _simplify_geometry(f["geometry"], simplify_tolerance),
                "properties": {"naam": f["properties"].get("naam", "")},
            }
            for f in wijken_features
        ],
    }
    folium.GeoJson(
        wijk_outline,
        name="Wijkcontouren (110 wijken)",
        style_function=lambda _: {
            "fillColor": "transparent",
            "color": "#64748b",
            "weight": 0.9,
            "fillOpacity": 0.0,
        },
        interactive=False,
    ).add_to(fmap)

    # Compacte punt-data voor snelle Leaflet Canvas rendering:
    # [lat, lon, wijk_naam, stadsdeel, mission_year, pano_id, heading, wijk_code]
    points_payload: list[list[Any]] = []
    for row in samples_df.itertuples(index=False):
        points_payload.append(
            [
                round(float(row.lat), 5),
                round(float(row.lon), 5),
                str(getattr(row, "wijk_naam", "")),
                str(getattr(row, "stadsdeel", "")),
                str(getattr(row, "mission_year", "")),
                str(row.pano_id),
                round(float(getattr(row, "heading", 0.0)), 1),
                str(getattr(row, "wijk_code", "")),
            ]
        )

    map_var = fmap.get_name()
    points_json = json.dumps(points_payload, ensure_ascii=False, separators=(",", ":"))
    colors_json = json.dumps(_STADSDEEL_COLORS, ensure_ascii=False)

    legend_items = "".join(
        f"<div style='display:flex;align-items:center;gap:6px;margin:2px 0;'>"
        f"<span style='display:inline-block;width:10px;height:10px;border-radius:50%;background:{col};'></span>"
        f"<span>{sd}</span></div>"
        for sd, col in _STADSDEEL_COLORS.items()
    )

    js_script = f"""
    <style>
      .pano-hover-card {{
        font-family: Segoe UI, Arial, sans-serif;
        font-size: 12px;
        width: {thumb_width + 8}px;
      }}
      .pano-hover-card img {{
        width: {thumb_width}px;
        height: {int(round(thumb_width / 1.5))}px;
        object-fit: cover;
        border-radius: 4px;
        margin-top: 6px;
        background: #e2e8f0;
        display: block;
      }}
    </style>
    <div style="
      position: fixed; bottom: 26px; left: 14px; z-index: 9999;
      background: rgba(255,255,255,0.93); padding: 10px 12px; border-radius: 8px;
      box-shadow: 0 2px 8px rgba(0,0,0,0.2); font-family: Segoe UI, Arial, sans-serif;
      font-size: 11.5px; line-height: 1.3;
    ">
      <div style="font-weight:700;margin-bottom:4px;">Gesampelde locaties ({len(points_payload):,})</div>
      <div style="color:#475569;margin-bottom:6px;font-size:10.5px;">Hover voor thumbnail &middot; Klik om vast te zetten</div>
      {legend_items}
    </div>
    <script>
    (function() {{
      function initSamplesLayer() {{
        var map = window["{map_var}"];
        if (!map) {{
          setTimeout(initSamplesLayer, 100);
          return;
        }}
        var points = {points_json};
        var sdColors = {colors_json};
        var renderer = L.canvas({{ padding: 0.5 }});
        var layerGroup = L.layerGroup().addTo(map);
        var hoverPopup = L.popup({{
          closeButton: false,
          autoPan: false,
          offset: L.point(0, -6),
          maxWidth: {thumb_width + 30}
        }});
        var pinnedPopup = null;

        function buildHtml(p, isPinned) {{
          var lat = p[0], lon = p[1], wijk = p[2], sd = p[3], yr = p[4], pid = p[5], hdg = p[6], wcode = p[7];
          var hdgPad = String(Math.round(hdg)).padStart(3, '0');
          var localSrc = "thumbnails/" + encodeURIComponent(wcode) + "/" + encodeURIComponent(pid) + "_h" + hdgPad + ".jpg";
          var apiSrc = "{PANORAMA_API_BASE}/thumbnail/" + encodeURIComponent(pid) +
                       "/?width={thumb_width}&fov=90&heading=" + encodeURIComponent(hdg) + "&horizon=0.3&aspect=1.5";
          var hiResSrc = "{PANORAMA_API_BASE}/thumbnail/" + encodeURIComponent(pid) +
                         "/?width=1200&fov=90&heading=" + encodeURIComponent(hdg) + "&horizon=0.3&aspect=1.5";
          var linkHtml = isPinned
            ? "<div style='margin-top:5px;'><a href='" + hiResSrc + "' target='_blank' rel='noopener'>Open hoge resolutie (1200px) &nearr;</a></div>"
            : "";
          return "<div class='pano-hover-card'>" +
                 "<div><b>" + wijk + "</b> <span style='color:#475569;'>(" + sd + ")</span></div>" +
                 "<div style='color:#64748b;font-size:11px;'>Jaar: " + yr + " &middot; heading: " + hdg + "&deg;</div>" +
                 "<img src='" + localSrc + "' onerror=\\"this.onerror=null;this.src='" + apiSrc + "';\\" alt='thumbnail'/>" +
                 linkHtml +
                 "</div>";
        }}

        for (var i = 0; i < points.length; i++) {{
          (function(p) {{
            var col = sdColors[p[3]] || "#2563eb";
            var marker = L.circleMarker([p[0], p[1]], {{
              renderer: renderer,
              radius: 3.2,
              color: col,
              weight: 0.6,
              fillColor: col,
              fillOpacity: 0.78
            }});
            marker.on("mouseover", function() {{
              if (pinnedPopup && map.hasLayer(pinnedPopup)) return;
              hoverPopup.setLatLng([p[0], p[1]]).setContent(buildHtml(p, false)).openOn(map);
            }});
            marker.on("mouseout", function() {{
              if (map.hasLayer(hoverPopup)) map.closePopup(hoverPopup);
            }});
            marker.on("click", function() {{
              if (map.hasLayer(hoverPopup)) map.closePopup(hoverPopup);
              pinnedPopup = L.popup({{ maxWidth: {thumb_width + 30} }})
                .setLatLng([p[0], p[1]])
                .setContent(buildHtml(p, true))
                .openOn(map);
            }});
            marker.addTo(layerGroup);
          }})(points[i]);
        }}
      }}
      if (document.readyState === "complete") {{
        initSamplesLayer();
      }} else {{
        window.addEventListener("load", initSamplesLayer);
      }}
    }})();
    </script>
    """
    fmap.get_root().html.add_child(Element(js_script))
    folium.LayerControl(collapsed=True).add_to(fmap)

    if output_html is not None:
        html_path = Path(output_html)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        fmap.save(str(html_path))

    return fmap


def run_full_pipeline(
    total_samples: int = 7500,
    output_dir: str | Path = "wijk_analyse_7500",
    *,
    labels: Sequence[str] = DEFAULT_KENMERKEN,
    model_id: str = "google/siglip2-base-patch16-naflex",
    width: int = 512,
    aspect: float = 1.5,
    fov: int = 90,
    radius: int = 120,
    timestamp_after: str | None = "2022-01-01",
    max_workers: int = 8,
    batch_size: int = 16,
    seed: int = 42,
    resume: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Voer alle 3 stappen achter elkaar uit en retourneer `(scores_df, wijk_summary)`."""
    samples = sample_panoramas_across_wijken(
        total_samples=total_samples,
        output_dir=output_dir,
        radius=radius,
        timestamp_after=timestamp_after,
        max_workers=max_workers,
        seed=seed,
        resume=resume,
    )
    downloaded = download_sampled_thumbnails(
        samples,
        output_dir=output_dir,
        width=width,
        aspect=aspect,
        fov=fov,
        max_workers=max_workers,
        overwrite=not resume,
    )
    scores = score_thumbnails_with_siglip(
        downloaded,
        output_dir=output_dir,
        labels=labels,
        model_id=model_id,
        batch_size=batch_size,
        resume=resume,
    )
    summary = summarize_by_wijk(scores, labels=labels)
    summary.to_csv(Path(output_dir) / "wijk_samenvatting.csv", index=False)
    return scores, summary
