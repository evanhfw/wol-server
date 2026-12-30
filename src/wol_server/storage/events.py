"""Append-only JSONL activity event log."""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from typing import Any

from wol_server.core.config import get_env_settings

_ev_lock = threading.Lock()


def log_event(action: str, host: str, ok: bool, detail: str = "") -> None:
    """Append an action event to events.jsonl, rotating at 512KB."""
    path = get_env_settings()["events_path"]
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    rec = {
        "ts": int(time.time()),
        "action": action,
        "host": host,
        "ok": bool(ok),
        "detail": detail[:200],
    }
    with _ev_lock:
        try:
            if os.path.getsize(path) > 512_000:
                with open(path, encoding="utf-8") as fh:
                    keep = deque(fh, maxlen=1000)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.writelines(keep)
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")


def read_events(limit: int = 12) -> list[dict[str, Any]]:
    """Return the most recent events in reverse chronological order."""
    path = get_env_settings()["events_path"]
    try:
        with open(path, encoding="utf-8") as fh:
            lines = deque(fh, maxlen=limit)
        out: list[dict[str, Any]] = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except Exception:
                pass
        return list(reversed(out))
    except Exception:
        return []
