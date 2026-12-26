"""Pydantic request- en response-modellen voor de REST API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    model_id: str
    model_loaded: bool
    n_images: int
    n_wijken: int
    uptime_seconds: float


class SearchRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=200, description="Vrije zoektekst in Nederlands of Engels")
    use_template: bool = Field(
        default=True,
        description="Wikkel korte termen in het sjabloon 'een straatfoto van <prompt>'",
    )


class SearchResponse(BaseModel):
    prompt: str
    effective_text: str
    use_template: bool
    query_time_ms: float
    cached: bool
    vmin: float
    vmax: float
    point_min: float
    point_max: float
    mean_score: float
    wijk_scores: list[float | None]
    point_scores: list[int]
