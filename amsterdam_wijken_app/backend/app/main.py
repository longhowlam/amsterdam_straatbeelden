"""FastAPI-applicatie voor de Amsterdamse Wijken SigLIP 2 Webapp.

Serveert:
- `GET /api/health`     — statuscheck voor Docker/monitoring
- `GET /api/bootstrap`  — 110 wijken + 8 kenmerken + 7.477 punten (GZip-gecomprimeerd)
- `POST /api/search`    — live natural-language zoeken via Google SigLIP 2
- `/*`                  — gebouwde React/Vite SPA uit `frontend/dist` (indien aanwezig)
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, load_settings
from .data_store import DataStore
from .schemas import HealthResponse, SearchRequest, SearchResponse
from .siglip_service import SigLIPSearchService


class _SlidingWindowRateLimiter:
    """Eenvoudige in-memory rate-limiter per IP-adres voor publieke VPS-deployments."""

    def __init__(self, max_requests_per_minute: int) -> None:
        self.limit = max_requests_per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, client_ip: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - 60.0
        bucket = self._hits[client_ip]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        return True


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    state: dict[str, Any] = {
        "started_at": time.monotonic(),
        "data_store": None,
        "search_service": None,
        "rate_limiter": _SlidingWindowRateLimiter(cfg.rate_limit_per_minute),
    }

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store = DataStore(
            cfg.data_dir,
            panorama_api_base=cfg.panorama_api_base,
            simplify_tolerance=cfg.simplify_tolerance,
        )
        service = SigLIPSearchService(
            store,
            model_id=cfg.model_id,
            local_files_only=cfg.local_files_only,
            drop_vision_model=cfg.drop_vision_model,
            cache_size=cfg.prompt_cache_size,
        )
        # Laad model in worker-thread zodat event loop schoon blijft
        await asyncio.to_thread(service.load)
        state["data_store"] = store
        state["search_service"] = service
        state["started_at"] = time.monotonic()
        yield

    app = FastAPI(
        title="Amsterdamse Wijken SigLIP 2 API",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    if cfg.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
        )

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        store: DataStore | None = state["data_store"]
        service: SigLIPSearchService | None = state["search_service"]
        return HealthResponse(
            status="ok" if (store is not None and service is not None and service.is_loaded) else "starting",
            model_id=cfg.model_id,
            model_loaded=bool(service and service.is_loaded),
            n_images=store.n_images if store else 0,
            n_wijken=store.n_wijken if store else 0,
            uptime_seconds=round(time.monotonic() - state["started_at"], 1),
        )

    @app.get("/api/bootstrap")
    async def bootstrap() -> dict[str, Any]:
        store: DataStore | None = state["data_store"]
        if store is None:
            raise HTTPException(status_code=503, detail="Dataset wordt nog geladen.")
        return store.bootstrap_payload

    @app.post("/api/search", response_model=SearchResponse)
    async def search(payload: SearchRequest, request: Request) -> SearchResponse:
        service: SigLIPSearchService | None = state["search_service"]
        if service is None or not service.is_loaded:
            raise HTTPException(status_code=503, detail="SigLIP 2-model wordt nog geladen.")

        prompt = payload.prompt.strip()
        if not prompt:
            raise HTTPException(status_code=400, detail="Vul een zoekprompt in.")
        if len(prompt) > cfg.max_prompt_length:
            raise HTTPException(
                status_code=400,
                detail=f"Prompt is te lang (max {cfg.max_prompt_length} tekens).",
            )

        client_ip = _extract_client_ip(request)
        if not state["rate_limiter"].check(client_ip):
            raise HTTPException(
                status_code=429,
                detail="Te veel zoekopdrachten achter elkaar. Probeer het over een minuut opnieuw.",
            )

        try:
            result = await asyncio.to_thread(
                service.search, prompt, use_template=payload.use_template
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return SearchResponse(**result)

    # Serveer gebouwde React SPA in productie (of na `npm run build`)
    static_dir: Path = cfg.static_dir
    index_html = static_dir / "index.html"
    assets_dir = static_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    if index_html.exists():
        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Endpoint niet gevonden.")
            candidate = (static_dir / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and static_dir.resolve() in candidate.parents
            ):
                return FileResponse(str(candidate))
            return FileResponse(str(index_html))

    return app


app = create_app()
