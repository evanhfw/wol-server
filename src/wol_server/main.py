"""FastAPI application entrypoint, lifespan, middleware, and static mount."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from wol_server.api.routes import hosts, schedules, system
from wol_server.core.security import security_middleware
from wol_server.services.collectors import start_monitor, stop_monitor


@asynccontextmanager
async def lifespan(_app: FastAPI):
    start_monitor()
    try:
        yield
    finally:
        stop_monitor()


def create_app(static_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="Home Control", version="5.0.0", lifespan=lifespan)
    app.middleware("http")(security_middleware)
    app.include_router(system.router)
    app.include_router(hosts.router)
    app.include_router(schedules.router)

    resolved_static = static_dir or (Path(__file__).resolve().parents[2] / "static")
    if resolved_static.is_dir():
        app.mount("/", StaticFiles(directory=str(resolved_static), html=True), name="static")
    return app


app = create_app()
