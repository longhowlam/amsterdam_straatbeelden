"""Configuratie voor de Amsterdamse Wijken FastAPI-backend (via environment variables)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _default_data_dir(app_root: Path) -> Path:
    local_data = app_root / "data"
    if (local_data / "image_embeddings.npz").exists():
        return local_data
    parent_fallback = app_root.parent / "wijk_analyse_7500"
    if (parent_fallback / "image_embeddings.npz").exists():
        return parent_fallback
    return local_data


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    static_dir: Path
    model_id: str
    local_files_only: bool
    drop_vision_model: bool
    prompt_cache_size: int
    rate_limit_per_minute: int
    max_prompt_length: int
    cors_origins: tuple[str, ...]
    simplify_tolerance: float
    panorama_api_base: str


def load_settings() -> Settings:
    app_root = Path(__file__).resolve().parent.parent.parent

    data_dir_env = os.environ.get("DATA_DIR")
    if data_dir_env:
        data_dir = Path(data_dir_env)
        if not data_dir.is_absolute():
            data_dir = (app_root / data_dir).resolve()
    else:
        data_dir = _default_data_dir(app_root)

    static_dir_env = os.environ.get("STATIC_DIR")
    if static_dir_env:
        static_dir = Path(static_dir_env)
        if not static_dir.is_absolute():
            static_dir = (app_root / static_dir).resolve()
    else:
        static_dir = app_root / "frontend" / "dist"

    cors_raw = os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    cors_origins = tuple(o.strip() for o in cors_raw.split(",") if o.strip())

    return Settings(
        data_dir=data_dir,
        static_dir=static_dir,
        model_id=os.environ.get("MODEL_ID", "google/siglip2-base-patch16-naflex"),
        local_files_only=_as_bool(os.environ.get("LOCAL_FILES_ONLY"), False),
        drop_vision_model=_as_bool(os.environ.get("DROP_VISION_MODEL"), True),
        prompt_cache_size=max(16, int(os.environ.get("PROMPT_CACHE_SIZE", "256"))),
        rate_limit_per_minute=max(0, int(os.environ.get("RATE_LIMIT_PER_MINUTE", "30"))),
        max_prompt_length=max(20, int(os.environ.get("MAX_PROMPT_LENGTH", "200"))),
        cors_origins=cors_origins,
        simplify_tolerance=float(os.environ.get("SIMPLIFY_TOLERANCE", "0.00015")),
        panorama_api_base=os.environ.get(
            "PANORAMA_API_BASE", "https://api.data.amsterdam.nl/panorama"
        ).rstrip("/"),
    )
