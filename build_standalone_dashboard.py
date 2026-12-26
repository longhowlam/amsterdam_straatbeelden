"""Bouwt een 100% standalone interactieve HTML-webapp voor de Amsterdamse wijkenanalyse.

Leest de voorberekende resultaten uit ``wijk_analyse_7500/``:
- ``wijken.geojson`` (110 actieve Amsterdamse wijken + stadsdelen)
- ``wijk_samenvatting.csv`` (gemiddelde SigLIP 2-scores per wijk)
- ``siglip_scores.csv`` (7.477 individueel gescoorde straatbeelden + thumbnail-URL's)

En genereert één zelfstandig HTML-bestand (``amsterdam_wijken_dashboard.html``) met:
- **Linker panel:** keuze voor kaarttype (4 basiskaarten zonder API-key), keuze voor
  SigLIP 2-kenmerk, weergave-opties (7.477 punten tonen/verbergen, transparantie,
  stadsdeel-filter), dynamische legenda en klikbare Top 5 wijken.
- **Rechter panel — Tab 1 (Kaart & Wijken):** interactieve Leaflet-kaart met wijk-choropleth
  én alle 7.477 subtiel getekende monsterpunten (60 FPS Canvas-renderer) inclusief
  hover-popup met live online Amsterdam Panorama-thumbnail en klik-popup met alle 8 scores.
- **Rechter panel — Tab 2 (README / Werkwijze):** heldere Nederlandstalige verantwoording
  van de datavergaring, gestratificeerde sampling, thumbnail-API en SigLIP 2-scoring.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from amsterdam_panorama import PANORAMA_API_BASE
from amsterdam_wijken_analyse import (
    DEFAULT_KENMERKEN,
    _KENMERK_COLORSCALES,
    _simplify_geometry,
    fetch_amsterdam_wijken,
)


def _prepare_payload(
    data_dir: Path,
    labels: list[str],
    simplify_tolerance: float = 0.00015,
) -> dict[str, Any]:
    """Bouw een compacte JSON-payload van wijken, samenvattingen en alle 7.477 punten."""
    wijken_features = fetch_amsterdam_wijken(cache_path=data_dir / "wijken.geojson")
    wijk_summary = pd.read_csv(
        data_dir / "wijk_samenvatting.csv",
        dtype={"wijk_code": str},
        keep_default_na=False,
    )
    scores_df = pd.read_csv(
        data_dir / "siglip_scores.csv",
        dtype={"wijk_code": str, "pano_id": str},
        keep_default_na=False,
    ).drop_duplicates(subset=["pano_id"], keep="last")

    summary_by_code: dict[str, dict[str, Any]] = {
        str(row["wijk_code"]): row.to_dict() for _, row in wijk_summary.iterrows()
    }

    # 1. Compacte GeoJSON (1x opgeslagen; client-side direct herkleurd bij kenmerkwissel)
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
            w_scores = [round(float(rec[k]), 4) if pd.notna(rec.get(k)) else None for k in labels]
        else:
            n_img = 0
            top_k = ""
            w_scores = [None] * len(labels)

        geojson_features.append(
            {
                "type": "Feature",
                "geometry": _simplify_geometry(feat["geometry"], simplify_tolerance),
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

    # 2. Percentielschalen (p5 - p95) + kleurenpaletten per kenmerk
    kenmerk_meta: list[dict[str, Any]] = []
    for k_idx, k in enumerate(labels):
        vals = wijk_summary[k].dropna().to_numpy(dtype=float)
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
                "mean": round(float(scores_df[k].mean()), 4),
                "colors": _KENMERK_COLORSCALES.get(
                    k, ["#ffffd9", "#c7e9b4", "#41b6c4", "#225ea8", "#081d58"]
                ),
            }
        )

    # 3. Compacte punten-array voor alle 7.477 foto's:
    # [lat, lon, wijk_idx, mission_year, pano_id, heading, s0_int..s7_int]
    # Scores worden als integers 0..1000 opgeslagen (~35% kleiner dan floats)
    points: list[list[Any]] = []
    for row in scores_df.itertuples(index=False):
        wcode = str(getattr(row, "wijk_code", ""))
        widx = code_to_idx.get(wcode, -1)
        year_raw = str(getattr(row, "mission_year", ""))
        year_val = int(year_raw) if year_raw.isdigit() else 0
        pt = [
            round(float(row.lat), 5),
            round(float(row.lon), 5),
            widx,
            year_val,
            str(row.pano_id),
            round(float(getattr(row, "heading", 0.0)), 1),
        ]
        row_dict = row._asdict()
        # itertuples hernoemt kolommen met spaties; gebruik directe indexering via DataFrame
        points.append(pt)

    # Voeg de 8 scores als compacte ints (0..1000) vectorised toe
    score_matrix = np.rint(scores_df[labels].to_numpy(dtype=float) * 1000.0).astype(int)
    for pt, s_row in zip(points, score_matrix.tolist()):
        pt.extend(s_row)

    # Statistieken voor Tab 2 (README)
    year_counts = (
        scores_df["mission_year"].astype(str).value_counts().sort_index().to_dict()
    )
    stadsdelen = sorted(wijk_summary["stadsdeel"].unique().tolist())

    return {
        "apiBase": PANORAMA_API_BASE,
        "stats": {
            "totalImages": len(scores_df),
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


def _render_html(payload: dict[str, Any]) -> str:
    """Genereer de volledige standalone HTML-pagina met ingebedde data, CSS en JS."""
    stats = payload["stats"]
    year_badges = "".join(
        f"<span class='stat-pill'><b>{yr}</b>: {cnt:,}</span>".replace(",", ".")
        for yr, cnt in stats["yearCounts"].items()
    )
    total_img_fmt = f"{stats['totalImages']:,}".replace(",", ".")

    # Veilige inbedding in <script type="application/json"> (voorkom </script>-collision)
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace(
        "</", "<\\/"
    )

    return f"""<!DOCTYPE html>
<html lang="nl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Amsterdamse Wijken in Beeld — SigLIP 2 Straatbeeldanalyse</title>
  <link
    rel="stylesheet"
    href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
    integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="
    crossorigin=""
  />
  <script
    src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
    integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="
    crossorigin=""
  ></script>
  <style>
    :root {{
      --bg: #f1f5f9;
      --surface: #ffffff;
      --surface-subtle: #f8fafc;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #475569;
      --muted-light: #64748b;
      --accent: #1d4ed8;
      --accent-soft: #eff6ff;
      --accent-border: #93c5fd;
      --radius: 10px;
      --shadow: 0 2px 10px rgba(15, 23, 42, 0.08);
    }}

    * {{
      box-sizing: border-box;
    }}

    html, body {{
      margin: 0;
      padding: 0;
      height: 100%;
      font-family: "Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif;
      color: var(--text);
      background: var(--bg);
      overflow: hidden;
    }}

    .app-shell {{
      display: flex;
      height: 100vh;
      width: 100vw;
    }}

    /* ---------- LINKER PANEL (SIDEBAR) ---------- */
    .sidebar {{
      width: 340px;
      min-width: 300px;
      max-width: 380px;
      height: 100%;
      background: var(--surface);
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      overflow-y: auto;
      z-index: 20;
      box-shadow: 2px 0 12px rgba(15, 23, 42, 0.05);
    }}

    .sidebar-header {{
      padding: 18px 18px 14px;
      border-bottom: 1px solid var(--border);
      background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
      color: #ffffff;
    }}

    .sidebar-header h1 {{
      margin: 0 0 4px;
      font-size: 18px;
      font-weight: 700;
      letter-spacing: -0.01em;
    }}

    .sidebar-header p {{
      margin: 0;
      font-size: 12px;
      color: #cbd5e1;
      line-height: 1.4;
    }}

    .sidebar-section {{
      padding: 14px 18px;
      border-bottom: 1px solid var(--border);
    }}

    .section-title {{
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted-light);
      margin: 0 0 10px;
    }}

    /* Kaarttype grid */
    .basemap-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 7px;
    }}

    .basemap-btn {{
      border: 1px solid var(--border);
      background: var(--surface-subtle);
      color: var(--text);
      padding: 8px 10px;
      border-radius: 8px;
      font-size: 12.5px;
      font-weight: 500;
      cursor: pointer;
      text-align: left;
      transition: all 0.14s ease;
    }}

    .basemap-btn:hover {{
      border-color: var(--accent-border);
      background: var(--accent-soft);
    }}

    .basemap-btn.active {{
      border-color: var(--accent);
      background: var(--accent-soft);
      color: var(--accent);
      font-weight: 600;
      box-shadow: inset 0 0 0 1px var(--accent);
    }}

    /* Kenmerken lijst */
    .kenmerk-list {{
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}

    .kenmerk-btn {{
      display: flex;
      align-items: center;
      gap: 9px;
      width: 100%;
      padding: 8px 10px;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--surface);
      color: var(--text);
      font-size: 12.5px;
      cursor: pointer;
      text-align: left;
      transition: all 0.14s ease;
    }}

    .kenmerk-btn:hover {{
      border-color: var(--accent-border);
      background: var(--surface-subtle);
    }}

    .kenmerk-btn.active {{
      border-color: var(--accent);
      background: var(--accent-soft);
      font-weight: 600;
      box-shadow: inset 0 0 0 1px var(--accent);
    }}

    .kenmerk-swatch {{
      width: 14px;
      height: 14px;
      border-radius: 4px;
      flex-shrink: 0;
      border: 1px solid rgba(15, 23, 42, 0.15);
    }}

    .kenmerk-name {{
      flex: 1;
      line-height: 1.25;
    }}

    /* Punten-modus segmented control */
    .mode-group {{
      display: grid;
      grid-template-columns: 1.2fr 1.1fr 0.65fr;
      gap: 5px;
      margin-bottom: 10px;
    }}

    .mode-btn {{
      border: 1px solid var(--border);
      background: var(--surface-subtle);
      color: var(--text);
      padding: 6px 6px;
      border-radius: 7px;
      font-size: 11.5px;
      font-weight: 500;
      cursor: pointer;
      text-align: center;
      transition: all 0.14s ease;
    }}

    .mode-btn:hover {{
      border-color: var(--accent-border);
      background: var(--accent-soft);
    }}

    .mode-btn.active {{
      border-color: var(--accent);
      background: var(--accent-soft);
      color: var(--accent);
      font-weight: 600;
      box-shadow: inset 0 0 0 1px var(--accent);
    }}

    .points-summary {{
      font-size: 11px;
      color: var(--muted);
      margin-top: -4px;
      margin-bottom: 10px;
    }}

    /* Controls */
    .control-row {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 10px;
      font-size: 12.5px;
    }}

    .control-row:last-child {{
      margin-bottom: 0;
    }}

    .control-row label {{
      color: var(--text);
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 8px;
    }}

    .control-row select {{
      flex: 1;
      max-width: 170px;
      padding: 5px 8px;
      border: 1px solid var(--border);
      border-radius: 6px;
      font-size: 12.5px;
      background: var(--surface);
      color: var(--text);
    }}

    .control-row input[type="range"] {{
      width: 130px;
      accent-color: var(--accent);
    }}

    /* Legenda */
    .legend-bar {{
      height: 12px;
      border-radius: 6px;
      border: 1px solid rgba(15, 23, 42, 0.15);
      margin-bottom: 5px;
    }}

    .legend-labels {{
      display: flex;
      justify-content: space-between;
      font-size: 11px;
      color: var(--muted);
      margin-bottom: 12px;
    }}

    .top5-list {{
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 5px;
    }}

    .top5-item {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 6px 8px;
      border-radius: 6px;
      background: var(--surface-subtle);
      border: 1px solid transparent;
      font-size: 12px;
      cursor: pointer;
      transition: all 0.12s ease;
    }}

    .top5-item:hover {{
      border-color: var(--accent-border);
      background: var(--accent-soft);
    }}

    .top5-rank {{
      font-weight: 700;
      color: var(--muted-light);
      width: 18px;
      flex-shrink: 0;
    }}

    .top5-name {{
      flex: 1;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    .top5-score {{
      font-weight: 700;
      color: var(--accent);
      font-variant-numeric: tabular-nums;
    }}

    /* ---------- RECHTER PANEL (TABS + CONTENT) ---------- */
    .main-panel {{
      flex: 1;
      display: flex;
      flex-direction: column;
      min-width: 0;
      height: 100%;
    }}

    .tab-bar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 18px;
      height: 48px;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      flex-shrink: 0;
    }}

    .tabs {{
      display: flex;
      gap: 6px;
      height: 100%;
      align-items: flex-end;
    }}

    .tab-btn {{
      border: none;
      background: transparent;
      padding: 12px 16px;
      font-size: 13.5px;
      font-weight: 600;
      color: var(--muted);
      cursor: pointer;
      border-bottom: 3px solid transparent;
      transition: all 0.14s ease;
    }}

    .tab-btn:hover {{
      color: var(--text);
    }}

    .tab-btn.active {{
      color: var(--accent);
      border-bottom-color: var(--accent);
    }}

    .tab-status {{
      font-size: 12px;
      color: var(--muted-light);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    .tab-pane {{
      flex: 1;
      position: relative;
      display: none;
      min-height: 0;
    }}

    .tab-pane.active {{
      display: block;
    }}

    #map {{
      width: 100%;
      height: 100%;
      background: #e2e8f0;
    }}

    /* Zwevende wijk-info badge op de kaart */
    .wijk-hover-badge {{
      position: absolute;
      top: 14px;
      right: 14px;
      z-index: 1000;
      background: rgba(255, 255, 255, 0.95);
      backdrop-filter: blur(6px);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px 14px;
      box-shadow: var(--shadow);
      min-width: 230px;
      max-width: 300px;
      pointer-events: none;
      font-size: 12.5px;
    }}

    .wijk-hover-badge .badge-title {{
      font-weight: 700;
      font-size: 14px;
      color: var(--text);
      margin-bottom: 2px;
    }}

    .wijk-hover-badge .badge-sub {{
      font-size: 11.5px;
      color: var(--muted);
      margin-bottom: 6px;
    }}

    .wijk-hover-badge .badge-score {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-top: 6px;
      border-top: 1px solid var(--border);
      font-size: 12px;
    }}

    .wijk-hover-badge .badge-score strong {{
      font-size: 14px;
      color: var(--accent);
    }}

    /* Popups (wijk & thumbnail) */
    .popup-card {{
      font-family: "Segoe UI", system-ui, Arial, sans-serif;
      font-size: 12px;
      color: var(--text);
    }}

    .popup-card.wijk-card {{
      min-width: 300px;
    }}

    .popup-card.point-card {{
      width: 286px;
    }}

    .popup-title {{
      font-size: 14px;
      font-weight: 700;
      margin-bottom: 2px;
    }}

    .popup-meta {{
      color: var(--muted);
      font-size: 11.5px;
      margin-bottom: 7px;
    }}

    .popup-thumb-wrap {{
      position: relative;
      width: 280px;
      height: 187px;
      border-radius: 6px;
      overflow: hidden;
      background: #e2e8f0;
      margin-bottom: 7px;
    }}

    .popup-thumb-wrap img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}

    .popup-thumb-loading {{
      position: absolute;
      inset: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 11px;
      color: var(--muted);
      pointer-events: none;
    }}

    .score-table {{
      width: 100%;
      border-collapse: collapse;
    }}

    .score-table td {{
      padding: 2px 0;
      font-size: 11.5px;
    }}

    .score-bar-track {{
      width: 88px;
      height: 9px;
      border-radius: 4px;
      background: #e2e8f0;
      overflow: hidden;
      margin: 0 6px;
    }}

    .score-bar-fill {{
      height: 100%;
      border-radius: 4px;
      background: #64748b;
    }}

    .score-bar-fill.active {{
      background: #1d4ed8;
    }}

    .popup-link {{
      display: inline-block;
      margin-top: 6px;
      font-size: 11.5px;
      color: var(--accent);
      text-decoration: none;
      font-weight: 600;
    }}

    .popup-link:hover {{
      text-decoration: underline;
    }}

    /* Voorkom knipperen bij hover-popups doordat de popup en alle child-elementen de muis niet onderscheppen */
    .hover-only-popup,
    .hover-only-popup * {{
      pointer-events: none !important;
    }}

    /* ---------- TAB 2: README / WERKWIJZE ---------- */
    .readme-pane {{
      height: 100%;
      overflow-y: auto;
      padding: 28px 36px 48px;
      background: var(--bg);
    }}

    .readme-container {{
      max-width: 920px;
      margin: 0 auto;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 30px 36px;
      box-shadow: var(--shadow);
      line-height: 1.65;
    }}

    .readme-container h2 {{
      margin-top: 0;
      font-size: 24px;
      color: var(--text);
      letter-spacing: -0.01em;
    }}

    .readme-container h3 {{
      margin-top: 26px;
      margin-bottom: 8px;
      font-size: 16.5px;
      color: #1e3a8a;
      border-bottom: 1px solid var(--border);
      padding-bottom: 4px;
    }}

    .readme-container p, .readme-container li {{
      font-size: 14px;
      color: #1e293b;
    }}

    .readme-container code {{
      background: #f1f5f9;
      padding: 2px 6px;
      border-radius: 4px;
      font-size: 12.5px;
      color: #0f172a;
    }}

    .pipeline-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 12px;
      margin: 18px 0 22px;
    }}

    .pipeline-step {{
      background: var(--surface-subtle);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px;
    }}

    .pipeline-step .step-num {{
      display: inline-block;
      background: var(--accent);
      color: #ffffff;
      font-weight: 700;
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 999px;
      margin-bottom: 6px;
    }}

    .pipeline-step h4 {{
      margin: 0 0 5px;
      font-size: 14px;
    }}

    .pipeline-step p {{
      margin: 0;
      font-size: 12.5px;
      color: var(--muted);
      line-height: 1.45;
    }}

    .stat-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin: 12px 0 18px;
    }}

    .stat-pill {{
      display: inline-block;
      background: var(--accent-soft);
      border: 1px solid var(--accent-border);
      color: #1e3a8a;
      border-radius: 999px;
      padding: 4px 11px;
      font-size: 12px;
    }}

    .callout {{
      background: #f8fafc;
      border-left: 4px solid var(--accent);
      padding: 12px 16px;
      border-radius: 0 8px 8px 0;
      margin: 14px 0;
      font-size: 13.5px;
    }}

    @media (max-width: 860px) {{
      .app-shell {{
        flex-direction: column;
      }}
      .sidebar {{
        width: 100%;
        max-width: none;
        height: 42vh;
        border-right: none;
        border-bottom: 1px solid var(--border);
      }}
      .main-panel {{
        height: 58vh;
      }}
    }}
  </style>
</head>
<body>
  <div class="app-shell">
    <!-- LINKER PANEL -->
    <aside class="sidebar">
      <div class="sidebar-header">
        <h1>Amsterdamse Wijken in Beeld</h1>
        <p>{total_img_fmt} straatbeelden &middot; {stats['totalWijken']} wijken &middot; Google SigLIP 2</p>
      </div>

      <div class="sidebar-section">
        <div class="section-title">1. Kaarttype</div>
        <div class="basemap-grid" id="basemap-controls">
          <button class="basemap-btn active" data-basemap="pdok_grijs">PDOK Grijs</button>
          <button class="basemap-btn" data-basemap="pdok_pastel">PDOK Pastel</button>
          <button class="basemap-btn" data-basemap="pdok_standaard">PDOK Standaard</button>
          <button class="basemap-btn" data-basemap="pdok_luchtfoto">PDOK Luchtfoto</button>
        </div>
      </div>

      <div class="sidebar-section">
        <div class="section-title">2. Straatbeeld-kenmerk (SigLIP 2)</div>
        <div class="kenmerk-list" id="kenmerk-controls"></div>
      </div>

      <div class="sidebar-section">
        <div class="section-title">3. Punten &amp; Weergave</div>
        <div class="mode-group" id="points-mode-controls">
          <button class="mode-btn active" data-mode="top">Top matches</button>
          <button class="mode-btn" data-mode="all">Alle ({total_img_fmt})</button>
          <button class="mode-btn" data-mode="none">Uit</button>
        </div>
        <div class="control-row" id="top-n-row">
          <span>Aantal top-punten</span>
          <input type="range" id="top-n-slider" min="25" max="1000" step="25" value="250" />
        </div>
        <div class="points-summary" id="points-summary"></div>
        <div class="control-row">
          <span>Wijk-dekking</span>
          <input type="range" id="opacity-slider" min="0" max="90" value="70" />
        </div>
        <div class="control-row">
          <span>Stadsdeel</span>
          <select id="stadsdeel-filter">
            <option value="ALL">Alle stadsdelen (9)</option>
          </select>
        </div>
      </div>

      <div class="sidebar-section">
        <div class="section-title">Legenda &amp; Top 5 wijken</div>
        <div class="legend-bar" id="legend-bar"></div>
        <div class="legend-labels">
          <span id="legend-min">0.00</span>
          <span>5e–95e percentiel</span>
          <span id="legend-max">1.00</span>
        </div>
        <ul class="top5-list" id="top5-list"></ul>
      </div>
    </aside>

    <!-- RECHTER PANEL -->
    <main class="main-panel">
      <header class="tab-bar">
        <div class="tabs">
          <button class="tab-btn active" data-tab="map-tab">Kaart &amp; Wijken</button>
          <button class="tab-btn" data-tab="readme-tab">README &amp; Werkwijze</button>
        </div>
        <div class="tab-status" id="tab-status">
          Hover op een punt voor de straat-thumbnail &middot; Klik op een wijk voor alle 8 scores
        </div>
      </header>

      <!-- TAB 1: KAART -->
      <section class="tab-pane active" id="map-tab">
        <div id="map"></div>
        <div class="wijk-hover-badge" id="wijk-hover-badge">
          <div class="badge-title">Beweeg over Amsterdam</div>
          <div class="badge-sub">Hover op een wijk voor gemiddelde score, of op een punt voor de straatfoto.</div>
        </div>
      </section>

      <!-- TAB 2: README -->
      <section class="tab-pane readme-pane" id="readme-tab">
        <article class="readme-container">
          <h2>Hoe deze kaart tot stand is gekomen</h2>
          <p>
            Deze standalone interactieve kaart brengt het straatbeeld van alle
            <b>{stats['totalWijken']} Amsterdamse wijken</b> (verdeeld over {stats['totalStadsdelen']} stadsdelen)
            in beeld. Hiervoor zijn <b>{total_img_fmt} willekeurig gesampelde straatfoto's</b> van
            Gemeente Amsterdam automatisch beoordeeld door <b>Google SigLIP 2</b> op 8 Nederlandse straatbeeldkenmerken.
          </p>

          <div class="stat-row">
            <span class="stat-pill"><b>{total_img_fmt}</b> gescoorde straatbeelden</span>
            <span class="stat-pill"><b>{stats['totalWijken']}</b> wijken</span>
            <span class="stat-pill"><b>8</b> Nederlandse SigLIP 2-kenmerken</span>
            {year_badges}
          </div>

          <div class="pipeline-grid">
            <div class="pipeline-step">
              <span class="step-num">Stap 1</span>
              <h4>Wijken &amp; Sampling</h4>
              <p>110 wijkpolygonen via Amsterdam GeoJSON API; ~68 random <em>point-in-polygon</em> locaties per wijk.</p>
            </div>
            <div class="pipeline-step">
              <span class="step-num">Stap 2</span>
              <h4>Thumbnails ophalen</h4>
              <p>512&times;341 perspectief-uitsnedes via de openbare Panorama Thumbnail API (~25 KB/foto).</p>
            </div>
            <div class="pipeline-step">
              <span class="step-num">Stap 3</span>
              <h4>SigLIP 2-scoring</h4>
              <p>Zero-shot multi-label scoring in het Nederlands met <code>google/siglip2-base-patch16-naflex</code>.</p>
            </div>
            <div class="pipeline-step">
              <span class="step-num">Stap 4</span>
              <h4>Aggregatie &amp; HTML</h4>
              <p>Gemiddelden per wijk + alle {total_img_fmt} punten op een snelle Leaflet Canvas-kaart met live hover-thumbnails.</p>
            </div>
          </div>

          <h3>Stap 1 — Wijkpolygonen &amp; gestratificeerde sampling</h3>
          <p>
            In plaats van willekeurige foto's uit een lijst te trekken (wat drukke hoofdwegen en centrumstraten
            oververtegenwoordigt), zijn eerst alle actieve wijken en stadsdelen opgehaald via de openbare
            <b>Gemeente Amsterdam Gebiedsindeling API</b> (<code>api.data.amsterdam.nl/v1/gebieden/wijken/</code>).
          </p>
          <ul>
            <li>Binnen elke wijkpolygoon zijn uniform willekeurige GPS-punten getrokken (<em>point-in-polygon</em>-check).</li>
            <li>Per punt is via <code>api.data.amsterdam.nl/panorama/panoramas/</code> gezocht naar recente land-opnames
              (<code>tags=surface-land</code>, <code>timestamp_after=2022-01-01</code>, straal 120 m).</li>
            <li>Om dubbele foto's van dezelfde plek te voorkomen is een minimale onderlinge afstand van <b>15 meter</b> aangehouden.</li>
            <li><b>Slimme kijkrichting:</b> de camera op de opnameauto kijkt standaard recht de weg op (veel asfalt).
              Daarom is waar mogelijk een kijkrichting <b>loodrecht op de rijrichting</b> (<code>camera_heading &plusmn; 90&deg;</code>)
              gekozen, recht richting gevels, stoep, fietsen, bomen en grachten.</li>
          </ul>

          <h3>Stap 2 — Perspectief-thumbnails downloaden</h3>
          <p>
            Volledige 360&deg;-panoramabeelden (<code>panorama_8000.jpg</code>) zijn ca. 2,5–3 MB groot en bevatten
            sterke sferische kromming, waardoor rechte gebouwen krom lopen. Via het openbare
            <b>Amsterdam Panorama Thumbnail-endpoint</b> (<code>/panorama/thumbnail/&lt;pano_id&gt;/</code>)
            zijn daarom vlakke perspectief-uitsnedes opgevraagd met <code>width=512</code>, <code>aspect=1.5</code>
            (<code>512&times;341 px</code>), <code>fov=90&deg;</code> en <code>horizon=0.3</code>.
          </p>
          <ul>
            <li>Geen lens-/bolvervorming — ideaal voor moderne vision-modellen.</li>
            <li>Slechts ~25 KB per afbeelding (~190 MB voor 7.500 foto's), parallel gedownload over 8 threads.</li>
            <li>In deze standalone HTML worden de 7.477 foto's <b>niet</b> lokaal meegestuurd: zodra je over een
              punt hovert, wordt de thumbnail direct en on-demand opgehaald bij de openbare API van Gemeente Amsterdam.</li>
          </ul>

          <h3>Stap 3 — Scoren met Google SigLIP 2 (<code>siglip2-base-patch16-naflex</code>)</h3>
          <p>
            Alle {total_img_fmt} thumbnails zijn geanalyseerd met <b>Google SigLIP 2</b>
            (<code>google/siglip2-base-patch16-naflex</code>), een meertalig vision-language model:
          </p>
          <ul>
            <li><b>Native Nederlands:</b> getraind op meertalige WebLI-data met de Gemma-tokenizer. Elk van de 8
              kenmerken is in kleine letters aangeboden met het sjabloon <code>"een straatfoto van &lt;kenmerk&gt;"</code>:
              <em>historische bakstenen gebouwen</em>, <em>moderne glazen kantoortorens</em>,
              <em>een gracht met water en boten</em>, <em>bomen en groen</em>, <em>geparkeerde fietsen op straat</em>,
              <em>auto's en wegverkeer</em>, <em>een bouwplaats of steigers</em> en <em>woonhuizen of appartementen</em>.</li>
            <li><b>NaFlex (Native Aspect Ratio):</b> verwerkt landschapsbeelden (<code>512&times;341</code>) in hun
              oorspronkelijke beeldverhouding zonder gebouwen plat te drukken naar een vierkant.</li>
            <li><b>Onafhankelijke sigmoid-scores:</b> in tegenstelling tot klassieke CLIP-modellen (softmax) geeft
              SigLIP elk kenmerk een <b>onafhankelijke waarschijnlijkheid tussen 0 en 1</b>. Een straat langs de
              Prinsengracht kan daardoor tegelijk hoog scoren op <em>gracht</em>, <em>bomen</em>, <em>fietsen</em> én
              <em>historische bakstenen gebouwen</em>.</li>
            <li><b>Snelle batch-verwerking:</b> de 8 tekstprompts zijn eenmalig gecodeerd (<code>get_text_features</code>);
              daarna zijn alle foto's in batches van 16 door de vision-encoder (<code>get_image_features</code>) gehaald
              met exacte <code>logit_scale</code> en <code>logit_bias</code>, inclusief tussentijdse atomische checkpoints
              en opslag van 768-dimensionale embeddings.</li>
          </ul>

          <h3>Stap 4 — Aggregatie &amp; kaartweergave</h3>
          <ul>
            <li>Per wijk is het rekenkundig gemiddelde van elk kenmerk berekend over alle gesampelde foto's in die wijk (~68 per wijk).</li>
            <li>De kleurenschaal op de kaart loopt per kenmerk van het <b>5e tot het 95e percentiel</b> over alle wijken,
              zodat verschillen binnen Amsterdam optimaal zichtbaar blijven (ook voor zeldzamere kenmerken zoals bouwplaatsen).</li>
            <li>Wijkpolygonen zijn vereenvoudigd (Douglas-Peucker, ~15 m tolerantie) en de {total_img_fmt} punten worden
              getekend op een <b>Leaflet Canvas-laag</b> voor vloeiende 60 FPS-interactie in één compact HTML-bestand (~1,2 MB).</li>
          </ul>

          <div class="callout">
            <b>Interpretatietip:</b> Een SigLIP 2-score is een relatieve visuele herkenningsscore (0–1), geen exacte
            objecttelling. Resultaten worden mede beïnvloed door het seizoen waarin de panorama-auto langsreed
            (bijv. bomen in zomer vs. winter) en de steekproefgrootte in kleine of waterrijke wijken.
          </div>
        </article>
      </section>
    </main>
  </div>

  <script id="dashboard-data" type="application/json">{payload_json}</script>
  <script>
    (function () {{
      const DATA = JSON.parse(document.getElementById("dashboard-data").textContent);
      const API_BASE = DATA.apiBase;
      const KENMERKEN = DATA.kenmerken;
      const WIJK_NAMES = DATA.wijkNames;
      const WIJK_SD = DATA.wijkStadsdelen;
      const POINTS = DATA.points;

      let activeKenmerkIdx = 3; // standaard: 'bomen en groen'
      let activeBasemap = "pdok_grijs";
      let activeStadsdeel = "ALL";
      let wijkOpacity = 0.70;
      let pointsMode = "top"; // 'top' | 'all' | 'none'
      let topPointsLimit = 250;

      // ---------- Kleurinterpolatie ----------
      function hexToRgb(hex) {{
        const h = hex.replace("#", "");
        return [
          parseInt(h.slice(0, 2), 16),
          parseInt(h.slice(2, 4), 16),
          parseInt(h.slice(4, 6), 16),
        ];
      }}

      function sampleColor(palette, t) {{
        const clamped = Math.max(0, Math.min(1, t));
        const pos = clamped * (palette.length - 1);
        const lo = Math.floor(pos);
        const hi = Math.min(palette.length - 1, lo + 1);
        const frac = pos - lo;
        const c1 = hexToRgb(palette[lo]);
        const c2 = hexToRgb(palette[hi]);
        const r = Math.round(c1[0] + (c2[0] - c1[0]) * frac);
        const g = Math.round(c1[1] + (c2[1] - c1[1]) * frac);
        const b = Math.round(c1[2] + (c2[2] - c1[2]) * frac);
        return `rgb(${{r}},${{g}},${{b}})`;
      }}

      function colorForValue(val, kMeta) {{
        if (val === null || val === undefined || Number.isNaN(val)) return "#e2e8f0";
        const t = (val - kMeta.vmin) / Math.max(1e-6, kMeta.vmax - kMeta.vmin);
        return sampleColor(kMeta.colors, t);
      }}

      // ---------- Leaflet kaart opzetten ----------
      // Met preferCanvas: true (zonder tweede L.canvas()) delen wijken en punten exact één <canvas>,
      // zodat Leaflet's hit-testing zowel hover/click op punten als op onderliggende wijken afhandelt.
      const map = L.map("map", {{
        center: [52.3676, 4.9041],
        zoom: 12,
        preferCanvas: true,
        zoomControl: true,
      }});
      L.control.scale({{ imperial: false }}).addTo(map);

      const BASEMAPS = {{
        pdok_grijs: L.tileLayer(
          "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/grijs/EPSG:3857/{{z}}/{{x}}/{{y}}.png",
          {{ attribution: "&copy; Kadaster / PDOK (BRT)", maxZoom: 19 }}
        ),
        pdok_pastel: L.tileLayer(
          "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/pastel/EPSG:3857/{{z}}/{{x}}/{{y}}.png",
          {{ attribution: "&copy; Kadaster / PDOK (BRT)", maxZoom: 19 }}
        ),
        pdok_standaard: L.tileLayer(
          "https://service.pdok.nl/brt/achtergrondkaart/wmts/v2_0/standaard/EPSG:3857/{{z}}/{{x}}/{{y}}.png",
          {{ attribution: "&copy; Kadaster / PDOK (BRT)", maxZoom: 19 }}
        ),
        pdok_luchtfoto: L.tileLayer(
          "https://service.pdok.nl/hwh/luchtfotorgb/wmts/v1_0/Actueel_orthoHR/EPSG:3857/{{z}}/{{x}}/{{y}}.jpeg",
          {{ attribution: "&copy; Beeldmateriaal / PDOK Luchtfoto", maxZoom: 19 }}
        ),
      }};
      BASEMAPS[activeBasemap].addTo(map);

      // ---------- Wijk popup & hover badge ----------
      const badgeEl = document.getElementById("wijk-hover-badge");

      function updateHoverBadge(props) {{
        const kMeta = KENMERKEN[activeKenmerkIdx];
        if (!props) {{
          badgeEl.innerHTML = `
            <div class="badge-title">${{kMeta.label}}</div>
            <div class="badge-sub">Hover op een wijk voor de wijkscore, of op een punt voor de straat-thumbnail.</div>
          `;
          return;
        }}
        const val = props.s[activeKenmerkIdx];
        const scoreTxt = val === null ? "n.v.t." : val.toFixed(3);
        badgeEl.innerHTML = `
          <div class="badge-title">${{props.naam}}</div>
          <div class="badge-sub">${{props.sd}} &middot; ${{props.n}} foto's &middot; top: <b>${{props.top || "-"}}</b></div>
          <div class="badge-score">
            <span>${{kMeta.label}}</span>
            <strong>${{scoreTxt}}</strong>
          </div>
        `;
      }}

      function buildWijkPopupHtml(props) {{
        const pairs = KENMERKEN.map((k, i) => ({{ name: k.name, val: props.s[i], idx: i }}))
          .filter((d) => d.val !== null)
          .sort((a, b) => b.val - a.val);

        const rows = pairs
          .map((d) => {{
            const pct = Math.max(0, Math.min(100, d.val * 100));
            const isAct = d.idx === activeKenmerkIdx;
            const fw = isAct ? "700" : "400";
            return `
              <tr>
                <td style="font-weight:${{fw}};padding-right:6px;white-space:nowrap;">${{d.name}}</td>
                <td><div class="score-bar-track"><div class="score-bar-fill ${{isAct ? "active" : ""}}" style="width:${{pct.toFixed(1)}}%;"></div></div></td>
                <td style="text-align:right;font-weight:${{fw}};font-variant-numeric:tabular-nums;">${{d.val.toFixed(2)}}</td>
              </tr>`;
          }})
          .join("");

        return `
          <div class="popup-card wijk-card">
            <div class="popup-title">${{props.naam}}</div>
            <div class="popup-meta">Stadsdeel: <b>${{props.sd}}</b> &middot; Aantal straatbeelden: <b>${{props.n}}</b></div>
            <table class="score-table">${{rows}}</table>
          </div>
        `;
      }}

      // ---------- Wijken GeoJSON-laag ----------
      const wijkLayersByCode = new Map();
      const wijkHoverPopup = L.popup({{
        closeButton: false,
        autoPan: false,
        offset: L.point(0, -10),
        maxWidth: 370,
        className: "hover-only-popup",
      }});
      let pinnedPopup = null;
      let isHoveringPoint = false;

      map.on("popupclose", (e) => {{
        if (e.popup === pinnedPopup) pinnedPopup = null;
      }});

      function styleWijk(feature) {{
        const props = feature.properties;
        const kMeta = KENMERKEN[activeKenmerkIdx];
        const visibleBySd = activeStadsdeel === "ALL" || props.sd === activeStadsdeel;
        if (!visibleBySd) {{
          return {{
            fillColor: "#cbd5e1",
            color: "#94a3b8",
            weight: 0.4,
            fillOpacity: 0.08,
          }};
        }}
        return {{
          fillColor: colorForValue(props.s[activeKenmerkIdx], kMeta),
          color: "#334155",
          weight: 0.9,
          fillOpacity: wijkOpacity,
        }};
      }}

      const wijkenLayer = L.geoJSON(DATA.wijkenGeoJson, {{
        style: styleWijk,
        onEachFeature: (feature, layer) => {{
          wijkLayersByCode.set(feature.properties.code, layer);
          layer.on("mouseover", (e) => {{
            const props = feature.properties;
            const visibleBySd = activeStadsdeel === "ALL" || props.sd === activeStadsdeel;
            if (!visibleBySd) return;
            layer.setStyle({{ weight: 2.3, color: "#0f172a" }});
            updateHoverBadge(props);
            if (!isHoveringPoint && !(pinnedPopup && map.hasLayer(pinnedPopup))) {{
              wijkHoverPopup
                .setLatLng(e.latlng)
                .setContent(buildWijkPopupHtml(props))
                .openOn(map);
            }}
          }});
          layer.on("mousemove", (e) => {{
            const props = feature.properties;
            const visibleBySd = activeStadsdeel === "ALL" || props.sd === activeStadsdeel;
            if (!visibleBySd || isHoveringPoint || (pinnedPopup && map.hasLayer(pinnedPopup))) return;
            if (map.hasLayer(wijkHoverPopup)) {{
              wijkHoverPopup.setLatLng(e.latlng);
            }} else {{
              wijkHoverPopup
                .setLatLng(e.latlng)
                .setContent(buildWijkPopupHtml(props))
                .openOn(map);
            }}
          }});
          layer.on("mouseout", () => {{
            wijkenLayer.resetStyle(layer);
            updateHoverBadge(null);
            if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
          }});
          layer.on("click", (e) => {{
            L.DomEvent.stopPropagation(e);
            if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
            pinnedPopup = L.popup({{ maxWidth: 370 }})
              .setLatLng(e.latlng)
              .setContent(buildWijkPopupHtml(feature.properties))
              .openOn(map);
          }});
        }},
      }}).addTo(map);

      // ---------- 7.477 Gesampelde punten (zelfde Canvas-renderer bovenop wijken + live online thumbnail hover) ----------
      const pointsLayerGroup = L.layerGroup().addTo(map);
      const hoverPointPopup = L.popup({{
        closeButton: false,
        autoPan: false,
        offset: L.point(0, -6),
        maxWidth: 320,
        className: "hover-only-popup",
      }});
      let hoverTimer = null;

      function buildPointPopupHtml(pt, isPinned) {{
        const wIdx = pt[2];
        const wijkNaam = wIdx >= 0 ? WIJK_NAMES[wIdx] : "Onbekend";
        const sdNaam = wIdx >= 0 ? WIJK_SD[wIdx] : "";
        const year = pt[3] || "-";
        const pid = pt[4];
        const hdg = pt[5];
        const kMeta = KENMERKEN[activeKenmerkIdx];
        const activeScore = pt[6 + activeKenmerkIdx] / 1000.0;

        const thumbUrl =
          `${{API_BASE}}/thumbnail/${{encodeURIComponent(pid)}}/?width=280&fov=90&heading=${{encodeURIComponent(hdg)}}&horizon=0.3&aspect=1.5`;
        const hiResUrl =
          `${{API_BASE}}/thumbnail/${{encodeURIComponent(pid)}}/?width=1200&fov=90&heading=${{encodeURIComponent(hdg)}}&horizon=0.3&aspect=1.5`;

        let scoreRowsHtml = "";
        if (isPinned) {{
          const allScores = KENMERKEN.map((k, i) => ({{ name: k.name, val: pt[6 + i] / 1000.0, idx: i }}))
            .sort((a, b) => b.val - a.val);
          scoreRowsHtml =
            `<table class="score-table">` +
            allScores
              .map((d) => {{
                const pct = Math.max(0, Math.min(100, d.val * 100));
                const isAct = d.idx === activeKenmerkIdx;
                const fw = isAct ? "700" : "400";
                return `
                  <tr>
                    <td style="font-weight:${{fw}};padding-right:4px;white-space:nowrap;">${{d.name}}</td>
                    <td><div class="score-bar-track"><div class="score-bar-fill ${{isAct ? "active" : ""}}" style="width:${{pct.toFixed(1)}}%;"></div></div></td>
                    <td style="text-align:right;font-weight:${{fw}};">${{d.val.toFixed(2)}}</td>
                  </tr>`;
              }})
              .join("") +
            `</table>` +
            `<a class="popup-link" href="${{hiResUrl}}" target="_blank" rel="noopener">Open hoge resolutie (1200px) &nearr;</a>`;
        }} else {{
          scoreRowsHtml = `
            <div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;">
              <span>${{kMeta.label}}</span>
              <strong style="color:#1d4ed8;">${{activeScore.toFixed(3)}}</strong>
            </div>
            <div style="font-size:10.5px;color:#64748b;margin-top:3px;">Klik op dit punt voor alle 8 scores &amp; hoge resolutie</div>
          `;
        }}

        return `
          <div class="popup-card point-card">
            <div class="popup-title">${{wijkNaam}}</div>
            <div class="popup-meta">${{sdNaam}} &middot; Jaar: ${{year}} &middot; heading: ${{hdg}}&deg;</div>
            <div class="popup-thumb-wrap">
              <div class="popup-thumb-loading">Thumbnail laden...</div>
              <img src="${{thumbUrl}}" alt="Straatbeeld ${{wijkNaam}}" onload="this.previousElementSibling.style.display='none';" />
            </div>
            ${{scoreRowsHtml}}
          </div>
        `;
      }}

      function getDefaultMarkerStyle() {{
        if (pointsMode === "top") {{
          const kMeta = KENMERKEN[activeKenmerkIdx];
          const accentCol = kMeta.colors[kMeta.colors.length - 1];
          return {{
            radius: 4.2,
            color: "#ffffff",
            weight: 1.0,
            opacity: 0.9,
            fillColor: accentCol,
            fillOpacity: 0.85,
          }};
        }}
        return {{
          radius: 2.3,
          color: "#0f172a",
          weight: 0.4,
          opacity: 0.35,
          fillColor: "#1e293b",
          fillOpacity: 0.28,
        }};
      }}

      const pointMarkers = [];
      for (let i = 0; i < POINTS.length; i++) {{
        const pt = POINTS[i];
        const marker = L.circleMarker([pt[0], pt[1]], {{
          ...getDefaultMarkerStyle(),
        }});

        marker.on("mouseover", () => {{
          isHoveringPoint = true;
          marker.setStyle({{ radius: 6.0, fillColor: "#f97316", color: "#ffffff", weight: 1.5, opacity: 1, fillOpacity: 0.95 }});
          if (pinnedPopup && map.hasLayer(pinnedPopup)) return;
          if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
          clearTimeout(hoverTimer);
          hoverTimer = setTimeout(() => {{
            if (!isHoveringPoint) return;
            hoverPointPopup
              .setLatLng([pt[0], pt[1]])
              .setContent(buildPointPopupHtml(pt, false))
              .openOn(map);
          }}, 85);
        }});

        marker.on("mouseout", () => {{
          isHoveringPoint = false;
          clearTimeout(hoverTimer);
          marker.setStyle(getDefaultMarkerStyle());
          if (map.hasLayer(hoverPointPopup)) map.closePopup(hoverPointPopup);
        }});

        marker.on("click", (e) => {{
          L.DomEvent.stopPropagation(e);
          clearTimeout(hoverTimer);
          if (map.hasLayer(hoverPointPopup)) map.closePopup(hoverPointPopup);
          if (map.hasLayer(wijkHoverPopup)) map.closePopup(wijkHoverPopup);
          pinnedPopup = L.popup({{ maxWidth: 340 }})
            .setLatLng([pt[0], pt[1]])
            .setContent(buildPointPopupHtml(pt, true))
            .openOn(map);
        }});

        pointMarkers.push({{ marker, pt, sd: pt[2] >= 0 ? WIJK_SD[pt[2]] : "" }});
      }}

      function syncPointsVisibility() {{
        pointsLayerGroup.clearLayers();
        const summaryEl = document.getElementById("points-summary");
        const topRow = document.getElementById("top-n-row");
        topRow.style.display = pointsMode === "top" ? "flex" : "none";

        if (pointsMode === "none") {{
          summaryEl.textContent = "Punten verborgen (alleen wijkvlakken).";
          return;
        }}

        const filtered = [];
        for (let i = 0; i < pointMarkers.length; i++) {{
          const item = pointMarkers[i];
          if (activeStadsdeel === "ALL" || item.sd === activeStadsdeel) {{
            filtered.push(item);
          }}
        }}

        const style = getDefaultMarkerStyle();
        if (pointsMode === "all") {{
          for (let i = 0; i < filtered.length; i++) {{
            filtered[i].marker.setStyle(style);
            filtered[i].marker.addTo(pointsLayerGroup);
          }}
          summaryEl.textContent = `Alle ${{filtered.length.toLocaleString("nl-NL")}} gesampelde punten zichtbaar.`;
          return;
        }}

        // pointsMode === "top": sorteer op hoogste SigLIP 2-score voor het actieve kenmerk
        const scoreCol = 6 + activeKenmerkIdx;
        filtered.sort((a, b) => b.pt[scoreCol] - a.pt[scoreCol]);
        const chosen = filtered.slice(0, Math.min(topPointsLimit, filtered.length));
        for (let i = 0; i < chosen.length; i++) {{
          chosen[i].marker.setStyle(style);
          chosen[i].marker.addTo(pointsLayerGroup);
        }}
        if (chosen.length > 0) {{
          const minScore = (chosen[chosen.length - 1].pt[scoreCol] / 1000.0).toFixed(2);
          const maxScore = (chosen[0].pt[scoreCol] / 1000.0).toFixed(2);
          summaryEl.textContent = `Top ${{chosen.length}} matches getoond (score ${{minScore}}–${{maxScore}}).`;
        }} else {{
          summaryEl.textContent = "Geen punten gevonden voor dit filter.";
        }}
      }}
      syncPointsVisibility();

      // ---------- UI bouwen & koppelen ----------
      const kenmerkContainer = document.getElementById("kenmerk-controls");
      KENMERKEN.forEach((k, idx) => {{
        const btn = document.createElement("button");
        btn.className = "kenmerk-btn" + (idx === activeKenmerkIdx ? " active" : "");
        btn.dataset.idx = String(idx);
        btn.innerHTML = `
          <span class="kenmerk-swatch" style="background:${{k.colors[k.colors.length - 1]}};"></span>
          <span class="kenmerk-name">${{k.label}}</span>
        `;
        btn.addEventListener("click", () => selectKenmerk(idx));
        kenmerkContainer.appendChild(btn);
      }});

      const sdSelect = document.getElementById("stadsdeel-filter");
      DATA.stadsdelen.forEach((sd) => {{
        const opt = document.createElement("option");
        opt.value = sd;
        opt.textContent = sd;
        sdSelect.appendChild(opt);
      }});

      function updateLegendAndTop5() {{
        const kMeta = KENMERKEN[activeKenmerkIdx];
        document.getElementById("legend-bar").style.background =
          `linear-gradient(90deg, ${{kMeta.colors.join(", ")}})`;
        document.getElementById("legend-min").textContent = kMeta.vmin.toFixed(2);
        document.getElementById("legend-max").textContent = kMeta.vmax.toFixed(2);

        const feats = DATA.wijkenGeoJson.features.filter(
          (f) =>
            (activeStadsdeel === "ALL" || f.properties.sd === activeStadsdeel) &&
            f.properties.s[activeKenmerkIdx] !== null
        );
        feats.sort((a, b) => b.properties.s[activeKenmerkIdx] - a.properties.s[activeKenmerkIdx]);

        const top5El = document.getElementById("top5-list");
        top5El.innerHTML = "";
        feats.slice(0, 5).forEach((f, i) => {{
          const li = document.createElement("li");
          li.className = "top5-item";
          li.title = `Zoom naar ${{f.properties.naam}} (${{f.properties.sd}})`;
          li.innerHTML = `
            <span class="top5-rank">#${{i + 1}}</span>
            <span class="top5-name">${{f.properties.naam}}</span>
            <span class="top5-score">${{f.properties.s[activeKenmerkIdx].toFixed(2)}}</span>
          `;
          li.addEventListener("click", () => {{
            switchTab("map-tab");
            const layer = wijkLayersByCode.get(f.properties.code);
            if (layer) {{
              map.fitBounds(layer.getBounds(), {{ padding: [50, 50], maxZoom: 15 }});
              pinnedPopup = L.popup({{ maxWidth: 370 }})
                .setLatLng(layer.getBounds().getCenter())
                .setContent(buildWijkPopupHtml(f.properties))
                .openOn(map);
            }}
          }});
          top5El.appendChild(li);
        }});
      }}

      function selectKenmerk(idx) {{
        activeKenmerkIdx = idx;
        document.querySelectorAll(".kenmerk-btn").forEach((b) => {{
          b.classList.toggle("active", Number(b.dataset.idx) === idx);
        }});
        wijkenLayer.setStyle(styleWijk);
        syncPointsVisibility();
        updateLegendAndTop5();
        updateHoverBadge(null);
      }}

      // Basemap buttons
      document.querySelectorAll(".basemap-btn").forEach((btn) => {{
        btn.addEventListener("click", () => {{
          const next = btn.dataset.basemap;
          if (next === activeBasemap) return;
          map.removeLayer(BASEMAPS[activeBasemap]);
          activeBasemap = next;
          BASEMAPS[activeBasemap].addTo(map);
          BASEMAPS[activeBasemap].bringToBack();
          document.querySelectorAll(".basemap-btn").forEach((b) => {{
            b.classList.toggle("active", b.dataset.basemap === next);
          }});
        }});
      }});

      // Punten-modus buttons ('top' | 'all' | 'none')
      document.querySelectorAll(".mode-btn").forEach((btn) => {{
        btn.addEventListener("click", () => {{
          pointsMode = btn.dataset.mode;
          document.querySelectorAll(".mode-btn").forEach((b) => {{
            b.classList.toggle("active", b.dataset.mode === pointsMode);
          }});
          syncPointsVisibility();
        }});
      }});

      // Top-N slider
      document.getElementById("top-n-slider").addEventListener("input", (e) => {{
        topPointsLimit = Number(e.target.value);
        syncPointsVisibility();
      }});

      // Opacity slider
      document.getElementById("opacity-slider").addEventListener("input", (e) => {{
        wijkOpacity = Number(e.target.value) / 100.0;
        wijkenLayer.setStyle(styleWijk);
      }});

      // Stadsdeel filter
      sdSelect.addEventListener("change", (e) => {{
        activeStadsdeel = e.target.value;
        wijkenLayer.setStyle(styleWijk);
        syncPointsVisibility();
        updateLegendAndTop5();

        // Zoom naar geselecteerd stadsdeel (of heel Amsterdam)
        const matchingBounds = [];
        wijkenLayer.eachLayer((layer) => {{
          const props = layer.feature.properties;
          if (activeStadsdeel === "ALL" || props.sd === activeStadsdeel) {{
            matchingBounds.push(layer.getBounds());
          }}
        }});
        if (matchingBounds.length > 0) {{
          const totalBounds = matchingBounds.reduce((acc, b) => acc.extend(b), L.latLngBounds(matchingBounds[0]));
          map.fitBounds(totalBounds, {{ padding: [24, 24] }});
        }}
      }});

      // Tabs
      function switchTab(tabId) {{
        document.querySelectorAll(".tab-btn").forEach((b) => {{
          b.classList.toggle("active", b.dataset.tab === tabId);
        }});
        document.querySelectorAll(".tab-pane").forEach((p) => {{
          p.classList.toggle("active", p.id === tabId);
        }});
        if (tabId === "map-tab") {{
          setTimeout(() => map.invalidateSize(), 60);
        }}
      }}

      document.querySelectorAll(".tab-btn").forEach((btn) => {{
        btn.addEventListener("click", () => switchTab(btn.dataset.tab));
      }});

      // Initieel renderen
      updateLegendAndTop5();
      updateHoverBadge(null);
    }})();
  </script>
</body>
</html>
"""


def build_standalone_dashboard(
    data_dir: str | Path = "wijk_analyse_7500",
    output_html: str | Path = "amsterdam_wijken_dashboard.html",
    *,
    labels: list[str] | None = None,
    simplify_tolerance: float = 0.00015,
) -> Path:
    """Bouw de standalone HTML-applicatie en sla deze op naar ``output_html``."""
    src = Path(data_dir)
    dest = Path(output_html)
    label_list = list(labels) if labels is not None else list(DEFAULT_KENMERKEN)

    payload = _prepare_payload(src, label_list, simplify_tolerance=simplify_tolerance)
    html = _render_html(payload)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(html, encoding="utf-8")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Bouw de standalone interactieve HTML-webapp voor de Amsterdamse wijkenanalyse."
    )
    parser.add_argument("--data-dir", default="wijk_analyse_7500", help="Map met siglip_scores.csv en wijken.geojson")
    parser.add_argument("-o", "--output", default="amsterdam_wijken_dashboard.html", help="Uitvoerbestand (.html)")
    args = parser.parse_args()

    out = build_standalone_dashboard(args.data_dir, args.output)
    size_kb = out.stat().st_size / 1024.0
    print(f"Standalone dashboard geschreven naar: {out.resolve()} ({size_kb:.1f} KB)")
