"""Host power routes: /api/v1/hosts/{name}/{wake,sleep,reboot,shutdown}."""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from wol_server.api.deps import get_config, require_auth
from wol_server.core.config import find_host, get_env_settings
from wol_server.services.alerts import clear_alert, set_alert
from wol_server.services.collectors import (
    is_online,
    power_action,
    send_magic_packet,
    trigger_sample,
)
from wol_server.storage.db import clear_expected_off
from wol_server.storage.events import log_event

router = APIRouter(prefix="/api/v1/hosts", dependencies=[Depends(require_auth)], tags=["hosts"])


@router.post("/{name}/wake")
def api_wake(name: str, cfg: dict[str, Any] = Depends(get_config)):
    host = find_host(name, cfg)
    if not host:
        return JSONResponse({"error": "host tidak dikenal"}, status_code=404)
    label = host.get("label", host["name"])
    if is_online(host):
        clear_expected_off(host["name"])
        clear_alert(f"wake:{host['name']}")
        trigger_sample()
        return {"ok": True, "already_online": True, "host": host["name"]}

    env = get_env_settings()
    bcasts = host.get("broadcasts") or env["default_broadcasts"]
    packets = send_magic_packet(host["mac"], bcasts)
    if not packets:
        log_event("wake", host["name"], False, "gagal mengirim magic packet")
        set_alert(f"wake:{host['name']}", f"Wake {label} gagal: magic packet", "error")
        trigger_sample()
        return JSONResponse(
            {"ok": False, "host": host["name"], "error": "gagal mengirim magic packet"},
            status_code=502,
        )

    wake_timeout = env["wake_timeout"]
    wake_poll_s = env["wake_poll_s"]
    started = time.time()
    while time.time() - started < wake_timeout:
        time.sleep(wake_poll_s)
        if is_online(host):
            took = int(time.time() - started)
            log_event("wake", host["name"], True, f"online dalam {took}s")
            clear_expected_off(host["name"])
            clear_alert(f"wake:{host['name']}")
            trigger_sample()
            return {"ok": True, "host": host["name"], "online_after_s": took, "packets": packets}

    log_event("wake", host["name"], False, f"timeout {wake_timeout}s")
    set_alert(
        f"wake:{host['name']}",
        f"Wake {label} gagal: masih offline setelah {wake_timeout}s",
        "error",
    )
    trigger_sample()
    return JSONResponse(
        {
            "ok": False,
            "host": host["name"],
            "packets": packets,
            "error": f"masih offline setelah {wake_timeout}s",
        },
        status_code=504,
    )


def _power(name: str, action: str, cfg: dict[str, Any]):
    host = find_host(name, cfg)
    if not host:
        return JSONResponse({"error": "host tidak dikenal"}, status_code=404)
    if not host.get("allow_power"):
        return JSONResponse({"error": "power action dimatikan untuk host ini"}, status_code=403)
    if not host.get("ssh_user"):
        return JSONResponse({"error": "host tidak punya ssh_user"}, status_code=400)
    if not is_online(host):
        return JSONResponse({"error": "host offline"}, status_code=409)
    ok, out = power_action(host, action)
    payload: dict[str, Any] = {"ok": ok, "host": host["name"], "output": out}
    if not ok:
        payload["error"] = "ssh gagal — cek key/sudo di host"
    return JSONResponse(payload, status_code=200 if ok else 502)


@router.post("/{name}/sleep")
def api_sleep(name: str, cfg: dict[str, Any] = Depends(get_config)):
    return _power(name, "sleep", cfg)


@router.post("/{name}/reboot")
def api_reboot(name: str, cfg: dict[str, Any] = Depends(get_config)):
    return _power(name, "reboot", cfg)


@router.post("/{name}/shutdown")
def api_shutdown(name: str, cfg: dict[str, Any] = Depends(get_config)):
    return _power(name, "shutdown", cfg)
