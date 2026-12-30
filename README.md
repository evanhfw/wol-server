# Home Control — wol-server v5.0

FastAPI + `uv` backend (`backend/`) and SvelteKit static UI (`frontend/` → `static/`).
Legacy single-file Flask v4 is kept in `legacy/wol_server.py` while `armbian:5000`
still runs v4. See [DESIGN_BRIEF.md](DESIGN_BRIEF.md) for architecture and API contract.

> Do not run `/root/wol-deploy.sh`: it still copies the old v2 source over the live file.

## Quick start (v5)

```bash
# Backend
cd backend
uv sync
WOL_CONFIG=../config.example.yaml uv run uvicorn wol_server.main:app --host 0.0.0.0 --port 5050
uv run pytest

# Frontend (builds static files into ../static)
cd frontend
npm install
npm run build
```

## Endpoints (v5)

| Route | Purpose |
|---|---|
| `GET /` | Static dashboard (`static/index.html`) |
| `GET /docs` | OpenAPI interactive docs |
| `GET /healthz` | Liveness, no auth |
| `GET /api/v1/overview` | Snapshot: UI config, modules, hosts, services, local, Pi-hole, alerts, schedules, events |
| `GET /api/v1/history?hours=24` | 1–168h uptime/latency buckets |
| `GET/POST /api/v1/schedules` | List / create schedules |
| `DELETE /api/v1/schedules/{id}` | Delete schedule |
| `POST /api/v1/schedules/{id}/toggle` | Enable/disable schedule |
| `GET /metrics` | Prometheus text format (`version=0.0.4`) |
| `POST /api/v1/hosts/{name}/wake` | Magic packet + wait up to `WOL_WAKE_TIMEOUT` (default 60s) |
| `POST /api/v1/hosts/{name}/sleep` | Suspend via SSH |
| `POST /api/v1/hosts/{name}/reboot` | Reboot via SSH |
| `POST /api/v1/hosts/{name}/shutdown` | Shutdown via SSH |

If `server.token` in the config is non-empty, every `/api/v1/*` route and `/metrics`
require `Authorization: Bearer <token>` (or `?token=<token>` / `wol_token` cookie).
`/`, `/docs`, and `/healthz` stay open. Cross-origin mutations are rejected (Origin check).

## Config

`/etc/wol-server/config.yaml` (mode `600`, template: `config.example.yaml`).
Falls back to `/etc/wol-server/config.json` during v4 → v5 migration.
Override path via `WOL_CONFIG`. Changes are picked up automatically (cached by mtime/size).

Key sections: `server`, `ui`, `modules` (`pihole`, `docker`, `mmc`), `hosts`, `checks`,
and `alerts` (`ntfy`, `telegram`, `cooldown_s`, `disk_pct`, `temp_c`).

- Built-in checks: Pi-hole API, Docker, Tailscale, WAN ping (loss/latency), DNS.
- Config checks override a built-in with the same `name`; otherwise they are appended.
- Types: `http`, `tcp`, `cmd` (exit 0 = up), `tailscale`, `wan`/`ping`, `dns`,
  `age` (file mtime newer than `max_age_s`; useful for backups).
- Active alerts always appear on the dashboard. ntfy/Telegram are used only when set.
- Offline alerts only fire for hosts seen online in the last 7 days. A Sleep/Shutdown
  issued from the dashboard (or a schedule) marks the host as expected offline, so the
  subsequent offline state does not alert.

## Schedules

Use the **Jadwal** section in the UI. Times are the server's local timezone (shown in the
section header). Each schedule runs once per day inside a 5-minute catch-up window; missed
runs while the controller was down are executed if still inside the window. Power actions
honour `allow_power`. Schedules are stored in SQLite.

## Sampling / storage

- Sample interval: 60s (`WOL_SAMPLE_INTERVAL`), one SSH call per online host per sample.
- Host metrics: Linux reads `/proc`, `df`, thermal zones, top processes; Windows uses one
  PowerShell/CIM command.
- SQLite: `/var/lib/wol-server/metrics.db`, 14-day retention (`WOL_RETENTION_DAYS`).
- Controller: load/RAM/disk/inodes/temp, systemd failed units, eMMC life/pre-EOL from
  `mmc extcsd`, Docker containers, Pi-hole summary/top/history, Tailscale, WAN/DNS.
- Activity log remains `/var/lib/wol-server/events.jsonl`.

## Prometheus

```yaml
scrape_configs:
  - job_name: home-control
    authorization:
      credentials: "<token>"     # omit when token is empty
    static_configs:
      - targets: ["192.168.18.106:5000"]
```

Metrics include `wol_host_online`, `wol_host_rtt_ms`, `wol_host_metric`,
`wol_service_up`, `wol_service_latency_ms`, `wol_local_metric`, `wol_active_alerts`,
and Pi-hole counters.

## Notes

- Wake-on-LAN only works if the NIC/BIOS allow it (S3/S5, ErP disabled).
- Windows sleep uses a detached `SetSuspendState(Suspend)` process; Linux uses
  `sudo systemctl --no-block suspend`, which needs the matching passwordless sudoers rule.
- Windows metrics/power need the controller's SSH key (`/root/.ssh/id_ed25519`) authorized
  on Windows. For an administrator account, append `/root/.ssh/id_ed25519.pub` to
  `C:\ProgramData\ssh\administrators_authorized_keys` (not the user profile file), then:
  `icacls ... /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"` and
  `Restart-Service sshd`. Non-admin users use `%USERPROFILE%\.ssh\authorized_keys`.
  Liveness alone still works when SSH accepts the TCP connection but rejects the key;
  the card will show online with an `SSH gagal` reason.
- The dashboard is open when `token` is empty; set one if the port is reachable beyond
  the trusted network.
