"""Alert evaluation, streak tracking, notifications, and schedule day matching."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import datetime
from typing import Any

from wol_server.core.config import load_config
from wol_server.storage.db import clear_expected_off, expected_off, has_been_online

DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SCHEDULE_ACTIONS = ("wake", "sleep", "reboot", "shutdown")

_alerts: dict[str, dict[str, Any]] = {}
_alert_streaks: dict[str, int] = {}
_online_streak: dict[str, int] = {}
_last_notify: dict[str, float] = {}
_alert_lock = threading.Lock()


def reset_alert_state() -> None:
    """Clear in-memory alert state (primarily for tests)."""
    with _alert_lock:
        _alerts.clear()
        _alert_streaks.clear()
        _online_streak.clear()
        _last_notify.clear()


def _notify(key: str, text: str, level: str = "warning") -> None:
    try:
        cfg = load_config().get("alerts") or {}
    except Exception:
        return
    try:
        cooldown = int(cfg.get("cooldown_s", 900))
    except Exception:
        cooldown = 900
    with _alert_lock:
        if time.time() - _last_notify.get(key, 0) < cooldown:
            return
        _last_notify[key] = time.time()
    title = "Home Control"
    msg = f"{title}: {text}"
    ntfy = cfg.get("ntfy")
    tg = cfg.get("telegram") or {}
    token = tg.get("token") or cfg.get("telegram_token")
    chat = tg.get("chat_id") or cfg.get("telegram_chat")
    try:
        if ntfy:
            req = urllib.request.Request(
                ntfy,
                data=msg.encode("utf-8"),
                headers={
                    "Title": title,
                    "Tags": "rotating_light" if level == "error" else "warning",
                },
            )
            urllib.request.urlopen(req, timeout=5).close()
        if token and chat:
            data = json.dumps(
                {"chat_id": chat, "text": msg, "disable_web_page_preview": True}
            ).encode("utf-8")
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=data,
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=5).close()
    except Exception:
        print("notify error: pengiriman gagal", flush=True)


def set_alert(key: str, text: str, level: str = "warning") -> None:
    with _alert_lock:
        cur = _alerts.get(key)
        if cur and cur["text"] == text:
            return
        _alerts[key] = {"key": key, "text": text, "level": level, "since": int(time.time())}
    _notify(key, text, level)


def clear_alert(key: str) -> None:
    with _alert_lock:
        cur = _alerts.pop(key, None)
    if cur:
        _notify(key, f"pulih: {cur['text']}", "info")


def track_alert(key: str, bad: bool, text: str, level: str = "warning", need: int = 2) -> None:
    if bad:
        n = _alert_streaks.get(key, 0) + 1
        _alert_streaks[key] = n
        if n >= need:
            set_alert(key, text, level)
    else:
        _alert_streaks.pop(key, None)
        clear_alert(key)


def active_alerts() -> list[dict[str, Any]]:
    with _alert_lock:
        return sorted((dict(a) for a in _alerts.values()), key=lambda a: a["since"])


def evaluate_alerts(
    hosts: list[dict[str, Any]],
    services: list[dict[str, Any]],
    local: dict[str, Any] | None,
    pihole: dict[str, Any] | None,
    containers: list[dict[str, Any]] | None,
    cfg: dict[str, Any],
) -> None:
    acfg = cfg.get("alerts") or {}
    try:
        disk_lim = float(acfg.get("disk_pct", 85))
        temp_lim = float(acfg.get("temp_c", 75))
    except Exception:
        disk_lim, temp_lim = 85.0, 75.0

    for h in hosts:
        name, label = h["name"], h.get("label", h["name"])
        if h["online"]:
            _online_streak[name] = _online_streak.get(name, 0) + 1
        else:
            _online_streak[name] = 0
        exp = expected_off(name)
        # Only clear expected_off once the host stays online across 3 consecutive samples.
        if h["online"] and exp and _online_streak[name] >= 3:
            clear_expected_off(name)
            exp = False
        track_alert(
            f"host-offline:{name}",
            (not h["online"]) and (not exp) and has_been_online(name),
            f"{label} offline",
            "error",
            need=2,
        )
        m = h.get("metrics") or {}
        disk = m.get("disk_used_pct")
        if disk is not None:
            track_alert(
                f"host-disk:{name}",
                disk >= disk_lim,
                f"Disk {label} {disk:.0f}%",
                "warning",
                need=2,
            )
        temp = m.get("temp_c")
        if temp is not None:
            track_alert(
                f"host-temp:{name}",
                temp >= temp_lim,
                f"Suhu {label} {temp:.0f}°C",
                "warning",
                need=2,
            )
        ssh_err = " ".join((h.get("ssh_error") or "").split())[:80]
        track_alert(
            f"host-ssh:{name}",
            h["online"] and h.get("ssh_ok") is False,
            f"SSH {label} gagal: {ssh_err or 'tidak bisa login'}",
            "warning",
            need=2,
        )

    for s in services:
        detail = " ".join((s.get("detail") or "").split())[:80]
        track_alert(
            f"svc:{s['name']}",
            not s["ok"],
            f"Service {s['name']} down: {detail}",
            "error",
            need=2,
        )

    pihole_enabled = cfg.get("modules", {}).get("pihole", {}).get("enabled", True)
    if pihole_enabled:
        track_alert("pihole", pihole is None, "Pi-hole API tidak merespons", "error", need=2)
    else:
        clear_alert("pihole")

    if local:
        disk = local.get("disk_used_pct")
        if disk is not None:
            track_alert("local-disk", disk >= disk_lim, f"Disk controller {disk}%", "warning", need=2)
        inode = local.get("inode_used_pct")
        if inode is not None:
            track_alert("local-inode", inode >= 90, f"Inode controller {inode}%", "warning", need=2)
        temp = local.get("temp_c")
        if temp is not None:
            track_alert("local-temp", temp >= temp_lim, f"Suhu controller {temp:.0f}°C", "warning", need=2)
        failed = local.get("failed_units") or 0
        track_alert("local-systemd", failed > 0, f"{failed} unit systemd gagal", "warning", need=1)
        mmc = local.get("mmc") or {}
        track_alert(
            "local-mmc",
            (mmc.get("eol_code") or 0) >= 2,
            f"eMMC controller {mmc.get('eol', 'warning')}",
            "error",
            need=1,
        )

    for c in containers or []:
        bad = "unhealthy" in (c.get("status") or "").lower()
        track_alert(
            f"docker:{c.get('name')}",
            bad,
            f"Container {c.get('name')} unhealthy",
            "warning",
            need=2,
        )


def valid_days(spec: str) -> bool:
    if spec in ("*", "mon-fri", "sat-sun"):
        return True
    parts = [p.strip() for p in str(spec).split(",") if p.strip()]
    return bool(parts) and all(p in DAY_KEYS for p in parts)


def days_match(spec: str, dt: datetime) -> bool:
    day = DAY_KEYS[dt.weekday()]
    spec = str(spec or "*").strip().lower()
    if spec in ("", "*"):
        return True
    if "-" in spec:
        a, b = spec.split("-", 1)
        if a in DAY_KEYS and b in DAY_KEYS:
            ia, ib, i = DAY_KEYS.index(a), DAY_KEYS.index(b), DAY_KEYS.index(day)
            return ia <= i <= ib if ia <= ib else (i >= ia or i <= ib)
    return day in [p.strip() for p in spec.split(",")]
