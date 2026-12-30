"""Configuration loader with YAML primary and legacy JSON fallback."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

DEFAULT_YAML_CONFIG = "/etc/wol-server/config.yaml"
DEFAULT_JSON_CONFIG = "/etc/wol-server/config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "server": {
        "bind": "0.0.0.0",
        "port": 5000,
        "token": "",
    },
    "ui": {
        "title": "Home Control",
        "refresh_s": 5,
        "default_history": "24h",
    },
    "modules": {
        "pihole": {
            "enabled": True,
            "api_url": "http://127.0.0.1:8089/api",
        },
        "docker": {"enabled": True},
        "mmc": {"enabled": True},
    },
    "hosts": [],
    "checks": [],
    "alerts": {
        "ntfy": "",
        "telegram": {"token": "", "chat_id": ""},
        "cooldown_s": 900,
        "disk_pct": 85,
        "temp_c": 75,
    },
}


def get_env_settings() -> dict[str, Any]:
    """Read runtime environment overrides."""
    return {
        "ssh_key": os.environ.get("WOL_SSH_KEY", "/root/.ssh/id_ed25519"),
        "wake_timeout": int(os.environ.get("WOL_WAKE_TIMEOUT", "60")),
        "events_path": os.environ.get("WOL_EVENTS", "/var/lib/wol-server/events.jsonl"),
        "db_path": os.environ.get("WOL_DB", "/var/lib/wol-server/metrics.db"),
        "sample_interval": int(os.environ.get("WOL_SAMPLE_INTERVAL", "60")),
        "retention_days": int(os.environ.get("WOL_RETENTION_DAYS", "14")),
    }


def resolve_config_path() -> Path:
    """Return config path from WOL_CONFIG, config.yaml, or fallback config.json."""
    env_path = os.environ.get("WOL_CONFIG")
    if env_path:
        return Path(env_path)
    yaml_path = Path(DEFAULT_YAML_CONFIG)
    if yaml_path.exists():
        return yaml_path
    json_path = Path(DEFAULT_JSON_CONFIG)
    if json_path.exists():
        return json_path
    return yaml_path


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    cfg = _deep_merge(DEFAULT_CONFIG, data)
    # Support legacy top-level token from config.json.
    if not cfg["server"].get("token") and data.get("token"):
        cfg["server"]["token"] = str(data["token"])
    # Support legacy flat telegram keys in alerts.
    alerts = cfg["alerts"]
    tg = alerts.get("telegram") or {}
    if not tg.get("token") and alerts.get("telegram_token"):
        tg["token"] = alerts["telegram_token"]
    if not tg.get("chat_id") and alerts.get("telegram_chat"):
        tg["chat_id"] = alerts["telegram_chat"]
    alerts["telegram"] = tg
    cfg["hosts"] = list(cfg.get("hosts") or [])
    cfg["checks"] = list(cfg.get("checks") or [])
    return cfg


def load_config() -> dict[str, Any]:
    """Load and normalize configuration from YAML or JSON."""
    path = resolve_config_path()
    if not path.exists():
        return _normalize_config({})
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        raw = json.loads(text)
    else:
        raw = yaml.safe_load(text)
    return _normalize_config(raw)


def find_host(name: str, cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Find a configured host by case-insensitive name."""
    cfg = cfg or load_config()
    target = name.lower()
    for h in cfg.get("hosts", []):
        if str(h.get("name", "")).lower() == target:
            return h
    return None
