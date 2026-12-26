"""End-to-end API- en SigLIP 2-pariteitstests voor de Amsterdamse Wijken backend."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture(scope="module")
def client():
    app_root = Path(__file__).resolve().parent.parent.parent
    data_dir = app_root / "data"
    settings = Settings(
        data_dir=data_dir,
        static_dir=app_root / "frontend" / "dist",
        model_id="google/siglip2-base-patch16-naflex",
        local_files_only=True,
        drop_vision_model=True,
        prompt_cache_size=32,
        rate_limit_per_minute=0,
        max_prompt_length=200,
        cors_origins=("http://localhost:5173",),
        simplify_tolerance=0.00015,
        panorama_api_base="https://api.data.amsterdam.nl/panorama",
    )
    app = create_app(settings)
    with TestClient(app) as tc:
        yield tc


def test_health(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["model_loaded"] is True
    assert body["n_images"] == 7477
    assert body["n_wijken"] == 110


def test_bootstrap(client: TestClient) -> None:
    resp = client.get("/api/bootstrap")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["wijkenGeoJson"]["features"]) == 110
    assert len(data["points"]) == 7477
    assert len(data["kenmerken"]) == 8
    assert len(data["points"][0]) == 14


def test_siglip2_search_parity_and_cache(client: TestClient) -> None:
    """Controleer dat live SigLIP 2-scoring exact aansluit op siglip_scores.csv (bomen en groen)."""
    resp1 = client.post("/api/search", json={"prompt": "bomen en groen", "use_template": True})
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["cached"] is False
    assert body1["effective_text"] == "een straatfoto van bomen en groen"
    assert len(body1["point_scores"]) == 7477
    assert len(body1["wijk_scores"]) == 110

    # Vergelijk met voorberekende scores uit siglip_scores.csv
    app_root = Path(__file__).resolve().parent.parent.parent
    scores_df = pd.read_csv(
        app_root / "data" / "siglip_scores.csv",
        dtype={"wijk_code": str, "pano_id": str},
        keep_default_na=False,
    ).drop_duplicates(subset=["pano_id"], keep="last")
    expected = scores_df["bomen en groen"].to_numpy(dtype=float)
    actual = np.array(body1["point_scores"], dtype=float) / 1000.0
    max_abs_diff = float(np.max(np.abs(expected - actual)))
    corr = float(np.corrcoef(expected, actual)[0, 1])
    assert corr > 0.9999, f"Correlatie te laag: {corr}"
    assert max_abs_diff < 0.015, f"Max afwijking te groot: {max_abs_diff}"

    # 2e aanroep moet uit LRU-cache komen (< 5 ms)
    resp2 = client.post("/api/search", json={"prompt": "  Bomen en groen ", "use_template": True})
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["cached"] is True
    assert body2["point_scores"] == body1["point_scores"]


def test_custom_natural_language_prompt(client: TestClient) -> None:
    resp = client.post(
        "/api/search",
        json={"prompt": "een brug over een gracht", "use_template": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["point_max"] > 0.9
    assert body["vmax"] > body["vmin"]


def test_empty_prompt_rejected(client: TestClient) -> None:
    resp = client.post("/api/search", json={"prompt": "   ", "use_template": True})
    assert resp.status_code == 400


def test_spa_serving_when_built(client: TestClient) -> None:
    app_root = Path(__file__).resolve().parent.parent.parent
    if (app_root / "frontend" / "dist" / "index.html").exists():
        resp = client.get("/")
        assert resp.status_code == 200
        assert '<div id="root"></div>' in resp.text

