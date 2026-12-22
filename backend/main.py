"""FastAPI application entrypoint for RKS Digital Vault v0.2."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import get_active_db_path  # noqa: E402
from backend.routers import files, gdrive, groups, license as license_router, media, onedrive, quarantine, scans  # noqa: E402


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Ensure SQLite WAL database and thumbnail cache exist on startup
    get_active_db_path()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="RKS Digital Vault v0.2 API",
        description="Local-First Photo Deduplication, Safe Quarantine, and Cloud Storage Optimizer API.",
        version="0.2.0",
        lifespan=lifespan,
    )

    # Local-first CORS for desktop localhost and same-Wi-Fi mobile PWA clients
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_origin_regex=r"^http://(192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(scans.router)
    app.include_router(groups.router)
    app.include_router(files.router)
    app.include_router(quarantine.router)
    app.include_router(gdrive.router)
    app.include_router(onedrive.router)
    app.include_router(license_router.router)
    app.include_router(media.router)

    @app.get("/api/health", tags=["health"])
    def health_check() -> dict[str, str]:
        return {"status": "ok", "version": "0.2.0"}

    return app


app = create_app()
