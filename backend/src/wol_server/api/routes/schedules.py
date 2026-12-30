"""Schedule routes: /api/v1/schedules CRUD + toggle."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from wol_server.api.deps import get_config, require_auth
from wol_server.api.schemas import ScheduleCreate
from wol_server.core.config import find_host, get_env_settings
from wol_server.services.alerts import clear_alert, valid_days
from wol_server.storage.db import (
    add_schedule,
    delete_schedule,
    list_schedules,
    toggle_schedule,
)

router = APIRouter(
    prefix="/api/v1/schedules",
    dependencies=[Depends(require_auth)],
    tags=["schedules"],
)


@router.get("")
def api_schedules() -> dict[str, Any]:
    return {"schedules": list_schedules()}


@router.post("", status_code=201)
def api_add_schedule(body: ScheduleCreate, cfg: dict[str, Any] = Depends(get_config)):
    host = find_host(body.host, cfg)
    if not host:
        return JSONResponse({"error": "host tidak dikenal"}, status_code=400)
    if body.action != "wake" and not host.get("allow_power"):
        return JSONResponse({"error": "power action dimatikan untuk host ini"}, status_code=403)
    days = body.days.lower().strip() or "*"
    if not valid_days(days):
        return JSONResponse({"error": "hari tidak valid"}, status_code=400)
    max_schedules = get_env_settings()["max_schedules"]
    if len(list_schedules()) >= max_schedules:
        return JSONResponse({"error": f"maksimal {max_schedules} jadwal"}, status_code=409)
    sid = add_schedule(host["name"], body.action, body.at, days)
    return {"ok": True, "id": sid}


@router.delete("/{sid}")
def api_delete_schedule(sid: int):
    if not delete_schedule(sid):
        return JSONResponse({"error": "jadwal tidak ditemukan"}, status_code=404)
    clear_alert(f"sched:{sid}")
    return {"ok": True}


@router.post("/{sid}/toggle")
def api_toggle_schedule(sid: int):
    row = toggle_schedule(sid)
    if not row:
        return JSONResponse({"error": "jadwal tidak ditemukan"}, status_code=404)
    if not row.get("enabled"):
        clear_alert(f"sched:{sid}")
    return {"ok": True, "schedule": row}
