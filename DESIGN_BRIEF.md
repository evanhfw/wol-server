# Home Control (`wol-server`) — Agent Brief

Dokumen ini menjadi acuan tunggal untuk agent baru (backend rework maupun UI/UX designer) dalam mengerjakan ulang `wol-server` dari single-file Flask (`wol_server.py`) ke **FastAPI + `uv` + `config.yaml` + static UI**.

---

## 1. Konteks Sistem & Lingkungan Target

- **Target Host**: `aml-s9xx-box` (Armbian, `aarch64`), SSH alias `armbian`.
- **Live Path & Service**:
  - Source aplikasi: `/opt/wol-server/` (`wol-server.service`)
  - Config: `/etc/wol-server/config.yaml` (mode `600`, fallback baca `config.json` saat migrasi)
  - Data persisten: `/var/lib/wol-server/metrics.db` (SQLite, retensi 14 hari) dan `/var/lib/wol-server/events.jsonl`
  - **Penting**: Jangan jalankan `/root/wol-deploy.sh` (masih menimpa dengan v2 lama).
- **Package Manager**: `uv` (`pyproject.toml` + `uv.lock`), menjalankan `uvicorn wol_server.main:app`.
- **Frontend Delivery**: Static files (`index.html`, CSS, JS) di folder `static/` yang di-serve langsung oleh FastAPI. **Tidak ada Node.js runtime** di Armbian (jika memakai bundler seperti Vite/Tailwind, hasil akhirnya tetap harus static build di `static/`).

---

## 2. Struktur Folder Target (`uv` + `src/` layout)

```text
wol-server/
├── pyproject.toml              # dependencies (fastapi, uvicorn, pyyaml, pydantic)
├── uv.lock                     # lockfile
├── config.example.yaml         # template untuk /etc/wol-server/config.yaml
├── README.md
├── DESIGN_BRIEF.md
├── src/
│   └── wol_server/
│       ├── __init__.py
│       ├── main.py             # FastAPI app, lifespan (sampler + scheduler), mount static/
│       ├── core/
│       │   ├── config.py       # loader config.yaml (+ fallback config.json) & defaults
│       │   └── security.py     # Bearer token + Origin CSRF guard
│       ├── api/
│       │   ├── deps.py         # FastAPI dependencies (auth, config)
│       │   ├── schemas.py      # Pydantic request/response models
│       │   └── routes/
│       │       ├── system.py   # /healthz, /metrics, /api/v1/overview, /api/v1/history
│       │       ├── hosts.py    # /api/v1/hosts/{name}/{wake,sleep,reboot,shutdown}
│       │       └── schedules.py# /api/v1/schedules CRUD + toggle
│       ├── services/
│       │   ├── collectors.py   # ping/TCP/SSH/WoL, local, mmc, docker, pihole, checks
│       │   ├── alerts.py       # evaluasi alert + ntfy / Telegram
│       │   └── metrics.py      # formatter Prometheus /metrics
│       └── storage/
│           ├── db.py           # SQLite (metrics.db, schedules, state)
│           └── events.py       # events.jsonl reader/writer
├── static/                     # output UI dari agent designer
└── tests/
    └── test_smoke.py
```

---

## 3. Konfigurasi (`config.yaml`)

Semua pengaturan aplikasi dikelola lewat `/etc/wol-server/config.yaml` (tanpa tab Settings di UI):

```yaml
server:
  bind: "0.0.0.0"
  port: 5000
  token: ""                     # jika diisi, semua /api/* dan /metrics wajib Bearer token

ui:
  title: "Home Control"
  refresh_s: 5
  default_history: "24h"        # "24h" | "7d"

modules:
  pihole:
    enabled: true
    api_url: "http://127.0.0.1:8089/api"
  docker:
    enabled: true
  mmc:
    enabled: true

hosts:
  - name: "windows"
    label: "Windows 11 — DESKTOP-VNS2G87"
    ip: "192.168.18.x"
    mac: "xx:xx:xx:xx:xx:xx"
    os: "windows"
    allow_power: true

checks:
  - name: "Pi-hole API"
    enabled: true
  - name: "Backup"
    type: "age"
    path: "/mnt/backup/last-success"
    max_age_s: 90000

alerts:
  ntfy: ""
  telegram:
    token: ""
    chat_id: ""
  cooldown_s: 900
  disk_pct: 85
  temp_c: 75
```

---

## 4. Kontrak API Backend (`/api/v1/*`)

FastAPI otomatis menyediakan OpenAPI docs di `/docs`. Semua route `/api/v1/*` dan `/metrics` menggunakan header `Authorization: Bearer <token>` jika `server.token` tidak kosong. `/`, `/healthz`, dan `/docs` tetap dapat diakses.

### Endpoints
- `GET /healthz` -> `{ "ok": true }`
- `GET /metrics` -> Prometheus text format (`wol_host_online`, `wol_host_rtt_ms`, `wol_host_metric`, `wol_service_up`, `wol_service_latency_ms`, `wol_local_metric`, `wol_active_alerts`, dan counter Pi-hole).
- `GET /api/v1/overview` -> Snapshot lengkap dashboard:
  - `ui`: `{ title, refresh_s, default_history }`
  - `modules`: `{ pihole, docker, mmc }` (boolean enabled flags)
  - `ts`, `sample_age_s`, `sample_ms`, `server_time`, `server_tz`
  - `alerts`: `[{ key, level ("error"|"warning"), since, text }]`
  - `hosts`: `[{ name, label, ip, mac, online, rtt, rtt_tail, uptime24, bars24, probe, allow_power, ssh_ok, ssh_error, metrics_ts, metrics }]`
    - `metrics` (jika `ssh_ok === true`): `{ hostname, os, uptime_s, cpu_pct, cores, load, mem_total_mb, mem_avail_mb, mem_used_mb, mem_used_pct, disk_total_gb, disk_free_gb, disk_used_pct, temp_c, top: [{ cpu, name }] }`
  - `services`: `[{ name, type, ok, rtt, ms, detail, uptime24 }]`
  - `local`: `{ hostname, kernel, uptime_s, load, mem_total_mb, mem_avail_mb, mem_used_mb, mem_used_pct, disk_total_gb, disk_free_gb, disk_used_pct, inode_used_pct, temp_c, failed_units, reboot_required, io_errors, mmc: { device, life_a, life_b, eol_code, eol }, docker_ok, docker_running, containers: [{ id, name, image, state, status }] }`
  - `pihole`: `null` atau `{ total, blocked, percent, domains, cached, forwarded, clients_active, gravity_age_s, top_blocked: [{ domain, count }], top_clients: [{ ip, name, count }], history: [{ ts, total, blocked }] }`
  - `schedules`: `[{ id, host, action, at, days, enabled, last_run }]`
  - `events`: `[{ ts, action, host, ok, detail }]`
- `GET /api/v1/history?hours=24|168` -> histori bucket uptime & latency host (1–168 jam).
- `POST /api/v1/hosts/{name}/wake` -> kirim magic packet & tunggu online (maks 60s).
- `POST /api/v1/hosts/{name}/sleep` | `/reboot` | `/shutdown` -> aksi power via SSH (menghormati `allow_power`, menandai host expected offline agar tidak memicu alert offline).
- `GET /api/v1/schedules`, `POST /api/v1/schedules`, `DELETE /api/v1/schedules/{id}`, `POST /api/v1/schedules/{id}/toggle`.

---

## 5. Panduan UI/UX (Untuk Agent Designer)

- **Prinsip**: *Action-first, detail-on-demand*. Mobile-first (sering dibuka dari HP), Bahasa Indonesia yang ringkas.
- **Sticky Header**: `ui.title`, `sample_age_s`, host online (`x/y`), dan badge jumlah `alerts` (klik -> lompat ke sumber alert).
- **4 Tab Utama**:
  1. **Control (Default Landing)**:
     - Alert banner (tampil hanya saat `alerts.length > 0`).
     - **Host Cards**: status online/offline, IP/MAC, RTT, tombol `Wake` (saat offline) atau `Sleep` / `Reboot` / `Shutdown` (saat online & `allow_power: true`), metrik inti (`CPU/Load`, `RAM`, `Disk`, `Temp`, `Uptime`). Detail (`top` processes, `bars24`, `rtt_tail` sparkline, `ssh_error`) diletakkan di drawer/expandable per host.
     - **Summary Strip**: ringkasan 1 baris Armbian (Load/Temp/Disk), WAN/DNS, Pi-hole %, Docker running.
  2. **Network**:
     - Daftar **Services**.
     - **Pi-hole** (disembunyikan jika `modules.pihole` nonaktif).
     - **Docker** (disembunyikan jika `modules.docker` nonaktif; tangani `docker_ok: false` secara ringkas).
  3. **Node**:
     - Metrik lengkap controller (`local`), termasuk `mmc` eMMC wear, `failed_units`, `io_errors`, `reboot_required`.
  4. **Automation**:
     - **Jadwal** (form tambah + daftar dengan toggle & hapus).
     - **Riwayat** (`24 jam` / `7 hari`).
     - **Aktivitas** (tabel `events`).
- **Interaksi & Edge States Wajib**:
  - Auth gate (input token saat `401`, simpan di `localStorage`, tombol ganti/keluar token).
  - Konfirmasi inline atau modal untuk `Sleep`, `Reboot`, `Shutdown` (jangan pakai `window.confirm()`).
  - Progress/countdown 60 detik langsung di card saat `Wake` berjalan.
  - Handle rapi: host `online: true` tapi `ssh_ok: false` (tampilkan `ssh_error` ringkas), `docker_ok: false`, `pihole: null`, serta list kosong.
