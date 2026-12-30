"""System routes: /healthz, /metrics, /api/v1/overview, /api/v1/history."""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import JSONResponse, PlainTextResponse

from wol_server.api.deps import get_config, require_auth
from wol_server.api.schemas import HealthResponse
from wol_server.core.config import mask_secrets, resolve_config_path, save_config
from wol_server.services.collectors import get_snapshot, trigger_sample, wait_first_sample
from wol_server.services.metrics import prometheus_metrics
from wol_server.storage.db import history_buckets, list_schedules
from wol_server.storage.events import read_events

router = APIRouter()


@router.get("/healthz", response_model=HealthResponse, tags=["system"])
def healthz() -> dict[str, bool]:
    return {"ok": True}


@router.get("/metrics", dependencies=[Depends(require_auth)], tags=["system"])
def metrics() -> PlainTextResponse:
    return PlainTextResponse(
        prometheus_metrics(get_snapshot()),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.get("/api/v1/overview", dependencies=[Depends(require_auth)], tags=["system"])
def api_overview(cfg: dict[str, Any] = Depends(get_config)) -> dict[str, Any]:
    snap = get_snapshot()
    if not snap:
        wait_first_sample(2.0)
        snap = get_snapshot()
    now = int(time.time())
    base: dict[str, Any] = (
        dict(snap)
        if snap
        else {
            "ts": now,
            "sample_ms": 0,
            "local": None,
            "hosts": [],
            "services": [],
            "pihole": None,
            "alerts": [],
            "loading": True,
        }
    )
    mods = cfg.get("modules") or {}
    base["ui"] = cfg.get("ui") or {}
    base["modules"] = {
        "pihole": bool((mods.get("pihole") or {}).get("enabled", True)),
        "docker": bool((mods.get("docker") or {}).get("enabled", True)),
        "mmc": bool((mods.get("mmc") or {}).get("enabled", True)),
    }
    base["server_time"] = now
    base["server_tz"] = datetime.now().astimezone().tzname() or ""
    base["sample_age_s"] = max(0, now - int(base.get("ts") or now))
    base["events"] = read_events()
    base["schedules"] = list_schedules()
    return base


@router.get("/api/v1/history", dependencies=[Depends(require_auth)], tags=["system"])
def api_history(hours: int = Query(default=24, ge=1, le=168)) -> dict[str, Any]:
    return history_buckets(hours)


@router.get("/api/v1/config", dependencies=[Depends(require_auth)], tags=["config"])
def api_get_config(cfg: dict[str, Any] = Depends(get_config)) -> dict[str, Any]:
    path = resolve_config_path()
    return {
        "config": mask_secrets(cfg),
        "path": str(path),
        "format": "json" if path.suffix.lower() == ".json" else "yaml",
    }


@router.put("/api/v1/config", dependencies=[Depends(require_auth)], tags=["config"])
def api_update_config(payload: dict[str, Any] = Body(...)):
    data = payload.get("config", payload) if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return JSONResponse({"error": "payload config harus berupa object"}, status_code=400)
    if "hosts" in data and not isinstance(data["hosts"], list):
        return JSONResponse({"error": "hosts harus berupa list"}, status_code=400)
    if "checks" in data and not isinstance(data["checks"], list):
        return JSONResponse({"error": "checks harus berupa list"}, status_code=400)
    try:
        saved = save_config(data)
    except (OSError, ValueError, TypeError) as exc:
        return JSONResponse({"error": f"gagal menyimpan config: {exc}"}, status_code=500)
    trigger_sample()
    path = resolve_config_path()
    return {
        "ok": True,
        "config": mask_secrets(saved),
        "path": str(path),
        "format": "json" if path.suffix.lower() == ".json" else "yaml",
    }
