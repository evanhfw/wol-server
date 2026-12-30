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
    "runtime": {
        "ssh_key": "/root/.ssh/id_ed25519",
        "wake_timeout": 60,
        "wake_poll_s": 3,
        "sample_interval": 60,
        "retention_days": 14,
        "max_schedules": 20,
        "default_broadcasts": ["255.255.255.255", "192.168.18.255"],
        "db_path": "/var/lib/wol-server/metrics.db",
        "events_path": "/var/lib/wol-server/events.jsonl",
    },
    "modules": {
        "pihole": {
            "enabled": True,
            "api_url": "http://127.0.0.1:8089/api",
        },
        "docker": {"enabled": False},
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

SECRET_MASK = "***"


def get_env_settings() -> dict[str, Any]:
    """Read runtime settings from config.yaml with environment variable overrides."""
    rt = load_config().get("runtime") or {}
    defaults = DEFAULT_CONFIG["runtime"]
    return {
        "ssh_key": os.environ.get("WOL_SSH_KEY", str(rt.get("ssh_key") or defaults["ssh_key"])),
        "wake_timeout": int(os.environ.get("WOL_WAKE_TIMEOUT", str(rt.get("wake_timeout") or defaults["wake_timeout"]))),
        "wake_poll_s": max(1, int(os.environ.get("WOL_WAKE_POLL_S", str(rt.get("wake_poll_s") or defaults["wake_poll_s"])))),
        "events_path": os.environ.get("WOL_EVENTS", str(rt.get("events_path") or defaults["events_path"])),
        "db_path": os.environ.get("WOL_DB", str(rt.get("db_path") or defaults["db_path"])),
        "sample_interval": max(5, int(os.environ.get("WOL_SAMPLE_INTERVAL", str(rt.get("sample_interval") or defaults["sample_interval"])))),
        "retention_days": max(1, int(os.environ.get("WOL_RETENTION_DAYS", str(rt.get("retention_days") or defaults["retention_days"])))),
        "max_schedules": max(1, int(os.environ.get("WOL_MAX_SCHEDULES", str(rt.get("max_schedules") or defaults["max_schedules"])))),
        "default_broadcasts": list(rt.get("default_broadcasts") or defaults["default_broadcasts"]),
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


_config_cache: tuple[str, int, int, dict[str, Any]] | None = None


def load_config() -> dict[str, Any]:
    """Load and normalize configuration from YAML or JSON (cached by mtime/size)."""
    global _config_cache
    path = resolve_config_path()
    if not path.exists():
        _config_cache = None
        return _normalize_config({})
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _config_cache and _config_cache[:3] == key:
        return _config_cache[3]
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        raw = json.loads(text)
    else:
        raw = yaml.safe_load(text)
    cfg = _normalize_config(raw)
    _config_cache = (*key, cfg)
    return cfg


def mask_secrets(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of cfg with secret tokens replaced by SECRET_MASK when set."""
    out = deepcopy(cfg)
    if out.get("server", {}).get("token"):
        out["server"]["token"] = SECRET_MASK
    if out.get("alerts", {}).get("telegram", {}).get("token"):
        out["alerts"]["telegram"]["token"] = SECRET_MASK
    return out


def save_config(new_cfg: dict[str, Any]) -> dict[str, Any]:
    """Normalize, preserve masked secrets, and write config atomically (mode 0600)."""
    global _config_cache
    current = load_config()
    merged = _normalize_config(new_cfg)

    if merged["server"].get("token") == SECRET_MASK:
        merged["server"]["token"] = current["server"].get("token", "")
    if merged["alerts"]["telegram"].get("token") == SECRET_MASK:
        merged["alerts"]["telegram"]["token"] = current["alerts"]["telegram"].get("token", "")

    path = resolve_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if path.suffix.lower() == ".json":
        content = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
    else:
        content = yaml.safe_dump(merged, sort_keys=False, allow_unicode=True)

    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(str(tmp), str(path))
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise

    _config_cache = None
    return merged


def find_host(name: str, cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Find a configured host by case-insensitive name."""
    cfg = cfg or load_config()
    target = name.lower()
    for h in cfg.get("hosts", []):
        if str(h.get("name", "")).lower() == target:
            return h
    return None
