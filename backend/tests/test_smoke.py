"""Smoke tests for wol-server FastAPI backend."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from wol_server.core.config import load_config
from wol_server.main import create_app
from wol_server.services import collectors
from wol_server.services.alerts import reset_alert_state


@pytest.fixture()
def env_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        """
server:
  bind: "127.0.0.1"
  port: 5000
  token: "secret-token"
ui:
  title: "Test Control"
  refresh_s: 5
  default_history: "24h"
modules:
  pihole:
    enabled: false
  docker:
    enabled: false
  mmc:
    enabled: false
hosts:
  - name: "pc1"
    label: "Workstation"
    ip: "192.168.18.10"
    mac: "aa:bb:cc:dd:ee:ff"
    os: "linux"
    allow_power: true
    ssh_user: "evan"
  - name: "locked"
    label: "Locked Host"
    ip: "192.168.18.11"
    mac: "aa:bb:cc:dd:ee:00"
    os: "linux"
    allow_power: false
checks:
  - name: "Pi-hole API"
    enabled: false
  - name: "Docker"
    enabled: false
  - name: "Tailscale"
    enabled: false
  - name: "WAN"
    enabled: false
  - name: "DNS"
    enabled: false
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("WOL_CONFIG", str(cfg_path))
    monkeypatch.setenv("WOL_DB", str(tmp_path / "metrics.db"))
    monkeypatch.setenv("WOL_EVENTS", str(tmp_path / "events.jsonl"))
    monkeypatch.setenv("WOL_WAKE_TIMEOUT", "1")
    reset_alert_state()
    yield tmp_path


@pytest.fixture()
def client(env_setup: Path, monkeypatch: pytest.MonkeyPatch):
    # Prevent background monitor from running real network probes during tests.
    monkeypatch.setattr(collectors, "start_monitor", lambda: None)
    monkeypatch.setattr("wol_server.main.start_monitor", lambda: None)
    with collectors._snapshot_lock:
        collectors._snapshot = {
            "ts": 1700000000,
            "sample_ms": 12,
            "local": {
                "hostname": "armbian-test",
                "load": [0.1, 0.2, 0.3],
                "mem_used_pct": 25,
                "disk_used_pct": 30,
                "inode_used_pct": 10,
                "temp_c": 45.0,
                "uptime_s": 3600,
                "containers": [],
            },
            "hosts": [
                {
                    "name": "pc1",
                    "label": "Workstation",
                    "ip": "192.168.18.10",
                    "mac": "aa:bb:cc:dd:ee:ff",
                    "online": True,
                    "allow_power": True,
                    "rtt": 1.2,
                    "metrics": {"cpu_pct": 12.5, "mem_used_pct": 40.0, "load": [0.5, 0.4, 0.3]},
                }
            ],
            "services": [{"name": "WAN", "type": "wan", "ok": True, "ms": 10.0, "rtt": 9.5, "detail": "0% loss"}],
            "pihole": None,
            "alerts": [],
        }
    app = create_app()
    with TestClient(app) as tc:
        yield tc


def test_healthz_and_docs_open(client: TestClient):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True}

    docs = client.get("/docs")
    assert docs.status_code == 200


def test_auth_and_csrf_guards(client: TestClient):
    unauth = client.get("/api/v1/overview")
    assert unauth.status_code == 401
    assert unauth.headers.get("www-authenticate") == "Bearer"
    assert client.get("/metrics").status_code == 401

    headers = {"Authorization": "Bearer secret-token"}
    r = client.get("/api/v1/overview", headers=headers)
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store"
    body = r.json()
    assert body["ui"]["title"] == "Test Control"
    assert body["modules"] == {"pihole": False, "docker": False, "mmc": False}
    assert "schedules" in body and "events" in body

    # Cross-origin write should be rejected with 403.
    csrf = client.post(
        "/api/v1/schedules",
        headers={**headers, "Origin": "https://evil.example"},
        json={"host": "pc1", "action": "wake", "at": "08:00", "days": "*"},
    )
    assert csrf.status_code == 403


def test_metrics_and_history(client: TestClient):
    headers = {"Authorization": "Bearer secret-token"}
    m = client.get("/metrics", headers=headers)
    assert m.status_code == 200
    assert m.headers.get("content-type", "").startswith("text/plain; version=0.0.4")
    assert m.headers.get("cache-control") == "no-store"
    assert 'wol_host_online{host="pc1"} 1' in m.text
    assert "wol_active_alerts 0" in m.text

    h = client.get("/api/v1/history?hours=24", headers=headers)
    assert h.status_code == 200
    assert h.json()["hours"] == 24
    assert client.get("/api/v1/history?hours=999", headers=headers).status_code == 422


def test_schedules_crud(client: TestClient):
    headers = {"Authorization": "Bearer secret-token"}
    created = client.post(
        "/api/v1/schedules",
        headers=headers,
        json={"host": "pc1", "action": "wake", "at": "07:30", "days": "mon-fri"},
    )
    assert created.status_code == 201
    sid = created.json()["id"]

    listed = client.get("/api/v1/schedules", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()["schedules"]) == 1

    toggled = client.post(f"/api/v1/schedules/{sid}/toggle", headers=headers)
    assert toggled.status_code == 200
    assert toggled.json()["schedule"]["enabled"] == 0

    deleted = client.delete(f"/api/v1/schedules/{sid}", headers=headers)
    assert deleted.status_code == 200
    assert client.delete(f"/api/v1/schedules/{sid}", headers=headers).status_code == 404


def test_host_wake_and_power_actions(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = {"Authorization": "Bearer secret-token"}

    # Wake when already online
    monkeypatch.setattr("wol_server.api.routes.hosts.is_online", lambda _h: True)
    r = client.post("/api/v1/hosts/pc1/wake", headers=headers)
    assert r.status_code == 200
    assert r.json()["already_online"] is True

    # Wake from offline -> online
    states = iter([False, True])
    monkeypatch.setattr("wol_server.api.routes.hosts.is_online", lambda _h: next(states, True))
    monkeypatch.setattr("wol_server.api.routes.hosts.send_magic_packet", lambda _m, _b: 2)
    monkeypatch.setattr("wol_server.api.routes.hosts.time.sleep", lambda _s: None)
    r2 = client.post("/api/v1/hosts/pc1/wake", headers=headers)
    assert r2.status_code == 200
    assert r2.json()["packets"] == 2

    # Locked host rejects sleep
    r3 = client.post("/api/v1/hosts/locked/sleep", headers=headers)
    assert r3.status_code == 403

    # Allowed host sleep via mocked power_action
    monkeypatch.setattr("wol_server.api.routes.hosts.is_online", lambda _h: True)
    monkeypatch.setattr("wol_server.api.routes.hosts.power_action", lambda _h, _a: (True, "ok"))
    r4 = client.post("/api/v1/hosts/pc1/sleep", headers=headers)
    assert r4.status_code == 200
    assert r4.json()["ok"] is True


def test_legacy_json_config_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    json_cfg = tmp_path / "config.json"
    json_cfg.write_text(
        json.dumps({"token": "legacy-tok", "hosts": [{"name": "box", "ip": "1.2.3.4", "mac": "00:11:22:33:44:55"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("WOL_CONFIG", str(json_cfg))
    cfg = load_config()
    assert cfg["server"]["token"] == "legacy-tok"
    assert len(cfg["hosts"]) == 1


def test_config_api_masks_and_preserves_secrets(client: TestClient):
    headers = {"Authorization": "Bearer secret-token"}
    r = client.get("/api/v1/config", headers=headers)
    assert r.status_code == 200
    cfg = r.json()["config"]
    assert cfg["server"]["token"] == "***"
    assert cfg["runtime"]["wake_poll_s"] == 3

    cfg["ui"]["title"] = "Updated Lab"
    cfg["runtime"]["max_schedules"] = 30
    u = client.put("/api/v1/config", headers=headers, json={"config": cfg})
    assert u.status_code == 200
    assert u.json()["config"]["ui"]["title"] == "Updated Lab"
    assert u.json()["config"]["runtime"]["max_schedules"] == 30
    assert u.json()["config"]["server"]["token"] == "***"

    # Original token must still be preserved for auth.
    assert client.get("/api/v1/overview", headers=headers).status_code == 200
