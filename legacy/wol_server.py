#!/usr/bin/env python3
"""wol-server v4.0 — dashboard Wake-on-LAN + monitoring.

Endpoint:
  GET  /                  dashboard (token via localStorage / ?token=)
  GET  /healthz           plain ok, tanpa auth
  GET  /api/overview      snapshot dashboard (host, service, alert, schedule)
  GET  /api/status        status host saja (kompatibel v2)
  GET  /api/history       uptime/latency host 1-168 jam
  GET  /api/schedules     daftar jadwal
  POST /api/schedules     tambah jadwal
  DELETE /api/schedules/<id>  hapus jadwal
  POST /api/schedules/<id>/toggle  aktif/nonaktif
  GET  /metrics           Prometheus text format
  POST /api/wake/<name>   magic packet + tunggu online (maks 60s)
  POST /api/sleep/<name>  suspend via SSH
  POST /api/reboot/<name> reboot via SSH
  POST /api/shutdown/<name> matikan via SSH

Config: /etc/wol-server/config.json (600)
Data:   /var/lib/wol-server/metrics.db (14 hari) + events.jsonl
"""
import hmac
import json
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request

CONFIG_PATH = os.environ.get("WOL_CONFIG", "/etc/wol-server/config.json")
SSH_KEY = os.environ.get("WOL_SSH_KEY", "/root/.ssh/id_ed25519")
WAKE_TIMEOUT = int(os.environ.get("WOL_WAKE_TIMEOUT", "60"))
EVENTS_PATH = os.environ.get("WOL_EVENTS", "/var/lib/wol-server/events.jsonl")
PIHOLE_API = "http://127.0.0.1:8089/api"

# Suspend blocks until resume, so a direct SSH command would die with the
# channel and be reported as a false failure. On Windows, hand off to a
# detached process that sleeps the host 3s later; on Linux, --no-block does
# the same for systemd.
SLEEP_WIN = (
    'powershell -NoProfile -Command "Start-Process powershell '
    "-ArgumentList '-NoProfile','-WindowStyle','Hidden','-Command',"
    "'Start-Sleep -Seconds 3; Add-Type -AssemblyName System.Windows.Forms; "
    "[System.Windows.Forms.Application]::SetSuspendState([System.Windows.Forms.PowerState]::Suspend,$false,$false)' "
    '-WindowStyle Hidden"'
)
SLEEP_LINUX = "sudo systemctl --no-block suspend"

# ------------------------------------------------------------------ monitoring
DB_PATH = os.environ.get("WOL_DB", "/var/lib/wol-server/metrics.db")
SAMPLE_INTERVAL = int(os.environ.get("WOL_SAMPLE_INTERVAL", "60"))
RETENTION_DAYS = int(os.environ.get("WOL_RETENTION_DAYS", "14"))

# One SSH call per host per sample. Markers keep parsing independent of locale.
LINUX_METRICS_CMD = r"""
echo "H=$(hostname)"
echo "U=$(cut -d. -f1 /proc/uptime)"
echo "C=$(nproc 2>/dev/null || echo 1)"
echo "L=$(cut -d' ' -f1-3 /proc/loadavg)"
awk '/MemTotal/{print "MT="$2} /MemAvailable/{print "MA="$2}' /proc/meminfo
echo "DS=$(df -P / | awk 'NR==2{print $2","$3","$4","$5}')"
T=$(for f in /sys/class/thermal/thermal_zone*/temp; do cat "$f" 2>/dev/null; done | sort -n | tail -1)
echo "T=${T:-}"
ps -eo pcpu,comm --sort=-pcpu 2>/dev/null | sed -n '2,4p' | awk '{print "P="$1","$2}'
"""
WIN_METRICS_CMD = (
    'powershell -NoProfile -Command "'
    '$os=Get-CimInstance Win32_OperatingSystem; '
    '$cs=Get-CimInstance Win32_ComputerSystem; '
    '$p=Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average; '
    '$d=Get-PSDrive C; '
    '[pscustomobject]@{'
    'hostname=$env:COMPUTERNAME; '
    'uptime_s=[int]((Get-Date)-$os.LastBootUpTime).TotalSeconds; '
    'cpu_pct=if($p.Average -ne $null){[math]::Round($p.Average,1)}else{$null}; '
    'mem_total_mb=[int]($cs.TotalPhysicalMemory/1MB); '
    'mem_avail_mb=[int]($os.FreePhysicalMemory/1KB); '
    'disk_total_gb=[math]::Round(($d.Used+$d.Free)/1GB,1); '
    'disk_free_gb=[math]::Round($d.Free/1GB,1); '
    'temp_c=$null; load=@(); top=@(); cores=$cs.NumberOfLogicalProcessors'
    '} | ConvertTo-Json -Compress"'
)

DEFAULT_CHECKS = [
    {"name": "Pi-hole API", "type": "http", "url": f"{PIHOLE_API}/stats/summary"},
    {"name": "Docker", "type": "cmd", "cmd": "docker info --format '{{.ServerVersion}}'"},
    {"name": "Tailscale", "type": "tailscale"},
    {"name": "WAN", "type": "wan", "host": "1.1.1.1", "count": 5},
    {"name": "DNS", "type": "dns", "host": "cloudflare.com"},
]

DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SCHEDULE_ACTIONS = ("wake", "sleep", "reboot", "shutdown")

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
  ts INTEGER NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  ok INTEGER NOT NULL,
  rtt REAL,
  data TEXT
);
CREATE INDEX IF NOT EXISTS idx_samples_lookup ON samples(kind, name, ts);
CREATE TABLE IF NOT EXISTS state (
  k TEXT PRIMARY KEY,
  v TEXT,
  updated INTEGER
);
CREATE TABLE IF NOT EXISTS schedules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  host TEXT NOT NULL,
  action TEXT NOT NULL,
  at TEXT NOT NULL,
  days TEXT NOT NULL DEFAULT '*',
  enabled INTEGER NOT NULL DEFAULT 1,
  last_run TEXT
);
"""


app = Flask(__name__)
_cache = {}
_ev_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="probe")


# ------------------------------------------------------------------ config
def load_config():
    with open(CONFIG_PATH) as fh:
        return json.load(fh)


def find_host(name):
    for h in load_config()["hosts"]:
        if h["name"].lower() == name.lower():
            return h
    return None


# ------------------------------------------------------------------ util
def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = fn()
    # TTL counts from completion: a 2s probe must not expire 3s later.
    _cache[key] = (time.monotonic(), val)
    return val


def sh(cmd, timeout=6):
    try:
        r = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True,
                           text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def ping_rtt(ip, timeout=1):
    """Kembalikan latency ms, atau None kalau tidak menjawab."""
    try:
        r = subprocess.run(["ping", "-c", "1", "-W", str(timeout), ip],
                           capture_output=True, text=True, timeout=timeout + 2)
        if r.returncode != 0:
            return None
        m = re.search(r"time=([\d.]+)", r.stdout)
        return float(m.group(1)) if m else 0.0
    except Exception:
        return None


def tcp_open(ip, port, timeout=1.0):
    if not port:
        return False
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def ssh_exec(host, cmd, timeout=8):
    user = host.get("ssh_user")
    if not user:
        return False, "ssh_user kosong"
    args = ["ssh", "-i", SSH_KEY, "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=4",
            "-o", "LogLevel=ERROR",
            "-p", str(host.get("ssh_port", 22)), f"{user}@{host['ip']}", cmd]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if r.returncode == 0:
            return True, r.stdout.strip()
        msg = (r.stderr or r.stdout or "ssh gagal").strip()
        return False, msg[-240:]
    except subprocess.TimeoutExpired:
        return False, "ssh timeout"
    except Exception as e:
        return False, str(e)[:240]


def send_magic_packet(mac, broadcasts):
    payload = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16
    sent = 0
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    for bcast in broadcasts:
        for port in (9, 7):
            try:
                s.sendto(payload, (bcast, port))
                sent += 1
            except Exception:
                pass
    s.close()
    return sent


# ------------------------------------------------------------------ events
def log_event(action, host, ok, detail=""):
    os.makedirs(os.path.dirname(EVENTS_PATH), exist_ok=True)
    rec = {"ts": int(time.time()), "action": action, "host": host,
           "ok": bool(ok), "detail": detail[:200]}
    with _ev_lock:
        try:
            if os.path.getsize(EVENTS_PATH) > 512_000:
                with open(EVENTS_PATH) as fh:
                    keep = deque(fh, maxlen=1000)
                with open(EVENTS_PATH, "w") as fh:
                    fh.writelines(keep)
        except OSError:
            pass
        with open(EVENTS_PATH, "a") as fh:
            fh.write(json.dumps(rec) + "\n")


def read_events(limit=12):
    try:
        with open(EVENTS_PATH) as fh:
            lines = deque(fh, maxlen=limit)
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except Exception:
                pass
        return list(reversed(out))
    except Exception:
        return []


# ------------------------------------------------------------------ storage
_db_lock = threading.Lock()
_db_ready = False


def ensure_db():
    global _db_ready
    if _db_ready:
        return
    with _db_lock:
        if _db_ready:
            return
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=5)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.chmod(DB_PATH + suffix, 0o600)
            except OSError:
                pass
        _db_ready = True


@contextmanager
def db_conn():
    ensure_db()
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def record_sample(kind, name, ok, rtt=None, data=None):
    with db_conn() as c:
        c.execute("INSERT INTO samples(ts,kind,name,ok,rtt,data) VALUES(?,?,?,?,?,?)",
                  (int(time.time()), kind, name, 1 if ok else 0, rtt,
                   json.dumps(data, separators=(",", ":")) if data is not None else None))


def prune_samples():
    cutoff = int(time.time()) - RETENTION_DAYS * 86400
    with db_conn() as c:
        c.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))


def host_tail(name, limit=30):
    with db_conn() as c:
        rows = c.execute(
            "SELECT rtt FROM samples WHERE kind='host' AND name=? AND rtt IS NOT NULL "
            "ORDER BY ts DESC LIMIT ?", (name, limit)).fetchall()
    return [round(r["rtt"], 1) for r in reversed(rows)]


def host_uptime(name, hours=24):
    since = int(time.time()) - hours * 3600
    with db_conn() as c:
        row = c.execute(
            "SELECT AVG(ok) a FROM samples WHERE kind='host' AND name=? AND ts>=?",
            (name, since)).fetchone()
    return round(row["a"] * 100, 1) if row and row["a"] is not None else None


def service_uptime(name, hours=24):
    since = int(time.time()) - hours * 3600
    with db_conn() as c:
        row = c.execute(
            "SELECT AVG(ok) a FROM samples WHERE kind='service' AND name=? AND ts>=?",
            (name, since)).fetchone()
    return round(row["a"] * 100, 1) if row and row["a"] is not None else None


def host_bars(name, hours=24, buckets=96):
    bucket = max(60, (hours * 3600) // buckets)
    end = (int(time.time()) // bucket) * bucket
    since = end - (buckets - 1) * bucket
    with db_conn() as c:
        rows = c.execute(
            "SELECT (ts/?)*? b, AVG(ok) a FROM samples "
            "WHERE kind='host' AND name=? AND ts>=? GROUP BY b ORDER BY b",
            (bucket, bucket, name, since)).fetchall()
    out = [None] * buckets
    for r in rows:
        idx = int((r["b"] - since) // bucket)
        if 0 <= idx < buckets:
            out[idx] = round(r["a"], 2)
    return out


def has_been_online(name, hours=168):
    with db_conn() as c:
        row = c.execute(
            "SELECT 1 FROM samples WHERE kind='host' AND name=? AND ok=1 AND ts>=? LIMIT 1",
            (name, int(time.time()) - hours * 3600)).fetchone()
    return bool(row)


def history_buckets(hours=24):
    hours = max(1, min(168, int(hours)))
    bucket = 300 if hours <= 24 else 1800
    since = int(time.time()) - hours * 3600
    out = {}
    with db_conn() as c:
        rows = c.execute(
            "SELECT name, (ts/?)*? b, AVG(ok) up, AVG(rtt) rtt, COUNT(*) n "
            "FROM samples WHERE kind='host' AND ts>=? GROUP BY name, b ORDER BY b",
            (bucket, bucket, since)).fetchall()
    for r in rows:
        out.setdefault(r["name"], []).append({
            "ts": r["b"],
            "up": round(r["up"], 2),
            "rtt": round(r["rtt"], 1) if r["rtt"] is not None else None,
            "n": r["n"],
        })
    return {"hours": hours, "bucket": bucket, "hosts": out}


def list_schedules():
    with db_conn() as c:
        rows = c.execute("SELECT * FROM schedules ORDER BY at, id").fetchall()
    return [dict(r) for r in rows]


def add_schedule(host, action, at, days):
    with db_conn() as c:
        cur = c.execute(
            "INSERT INTO schedules(host,action,at,days,enabled) VALUES(?,?,?,?,1)",
            (host, action, at, days))
        return cur.lastrowid


def delete_schedule(sid):
    with db_conn() as c:
        return c.execute("DELETE FROM schedules WHERE id=?", (sid,)).rowcount


def toggle_schedule(sid):
    with db_conn() as c:
        c.execute("UPDATE schedules SET enabled=1-enabled WHERE id=?", (sid,))
        row = c.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
    return dict(row) if row else None


def mark_schedule_run(sid, day):
    with db_conn() as c:
        cur = c.execute(
            "UPDATE schedules SET last_run=? WHERE id=? AND (last_run IS NULL OR last_run<>?)",
            (day, sid, day))
        return cur.rowcount == 1


def set_state(key, value):
    with db_conn() as c:
        c.execute(
            "INSERT INTO state(k,v,updated) VALUES(?,?,?) "
            "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
            (key, str(value), int(time.time())))


def get_state(key):
    with db_conn() as c:
        row = c.execute("SELECT v FROM state WHERE k=?", (key,)).fetchone()
    return row["v"] if row else None


def del_state(key):
    with db_conn() as c:
        c.execute("DELETE FROM state WHERE k=?", (key,))


def set_expected_off(name, seconds=None):
    set_state(f"off:{name}", "inf" if seconds is None else str(int(time.time()) + seconds))


def expected_off(name):
    v = get_state(f"off:{name}")
    if v == "inf":
        return True
    return v is not None and v.isdigit() and int(v) > time.time()


def clear_expected_off(name):
    del_state(f"off:{name}")


# ------------------------------------------------------------------ host metrics
def metrics_cmd(host):
    if host.get("metrics_cmd"):
        return host["metrics_cmd"]
    if str(host.get("os", "")).lower().startswith("win"):
        return WIN_METRICS_CMD
    return LINUX_METRICS_CMD


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_metrics(host, raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    if str(host.get("os", "")).lower().startswith("win"):
        try:
            d = json.loads(raw)
        except Exception:
            return None
        m = {
            "hostname": d.get("hostname") or host.get("label"),
            "os": "windows",
            "uptime_s": _num(d.get("uptime_s")),
            "cpu_pct": _num(d.get("cpu_pct")),
            "cores": _num(d.get("cores")),
            "load": [],
            "mem_total_mb": _num(d.get("mem_total_mb")),
            "mem_avail_mb": _num(d.get("mem_avail_mb")),
            "disk_total_gb": _num(d.get("disk_total_gb")),
            "disk_free_gb": _num(d.get("disk_free_gb")),
            "disk_used_pct": None,
            "temp_c": _num(d.get("temp_c")),
            "top": [],
        }
    else:
        m = {"hostname": None, "os": "linux", "load": [], "top": []}
        for ln in raw.splitlines():
            ln = ln.strip()
            if ln.startswith("H="):
                m["hostname"] = ln[2:].strip() or None
            elif ln.startswith("U="):
                m["uptime_s"] = _num(ln[2:])
            elif ln.startswith("C="):
                m["cores"] = _num(ln[2:])
            elif ln.startswith("L="):
                m["load"] = [x for x in (_num(p) for p in ln[2:].split()) if x is not None][:3]
            elif ln.startswith("MT="):
                v = _num(ln[3:])
                m["mem_total_mb"] = round(v / 1024) if v is not None else None
            elif ln.startswith("MA="):
                v = _num(ln[3:])
                m["mem_avail_mb"] = round(v / 1024) if v is not None else None
            elif ln.startswith("DS="):
                parts = ln[3:].split(",")
                if len(parts) >= 4:
                    total, avail = _num(parts[0]), _num(parts[2])
                    m["disk_total_gb"] = round(total / 1048576, 1) if total else None
                    m["disk_free_gb"] = round(avail / 1048576, 1) if avail is not None else None
                    m["disk_used_pct"] = _num(parts[3].rstrip("%"))
            elif ln.startswith("T="):
                v = _num(ln[2:])
                if v is not None:
                    m["temp_c"] = round(v / 1000 if v > 200 else v, 1)
            elif ln.startswith("P="):
                parts = ln[2:].split(",", 1)
                if len(parts) == 2:
                    m["top"].append({"cpu": round(_num(parts[0]) or 0, 1),
                                     "name": parts[1].strip()[:40]})
        if m.get("load") and m.get("cores"):
            m["cpu_pct"] = round(m["load"][0] / m["cores"] * 100, 1)

    if not m.get("hostname") and m.get("mem_total_mb") is None:
        return None
    mem_total, mem_avail = m.get("mem_total_mb"), m.get("mem_avail_mb")
    if mem_total and mem_avail is not None:
        m["mem_used_mb"] = int(max(0, mem_total - mem_avail))
        m["mem_used_pct"] = round(100 * (mem_total - mem_avail) / mem_total, 1)
    else:
        m["mem_used_mb"] = None
        m["mem_used_pct"] = None
    total, free = m.get("disk_total_gb"), m.get("disk_free_gb")
    if total and free is not None and m.get("disk_used_pct") is None:
        m["disk_used_pct"] = round(100 * (total - free) / total, 1)
    m["ts"] = int(time.time())
    return m


def docker_containers():
    raw = sh("docker ps -a --format '{{json .}}'", timeout=6)
    if raw is None:
        return None
    out = []
    for ln in raw.splitlines():
        try:
            d = json.loads(ln)
        except Exception:
            continue
        out.append({
            "name": d.get("Names") or (d.get("ID") or "")[:12],
            "image": d.get("Image"),
            "state": (d.get("State") or "").lower(),
            "status": d.get("Status"),
            "id": (d.get("ID") or "")[:12],
        })
    return out


def mmc_health():
    src = (sh("findmnt -n -o SOURCE /") or "").strip()
    if not src.startswith("/dev/"):
        return None
    pk = (sh(["lsblk", "-no", "PKNAME", src]) or "").strip()
    if pk:
        dev = f"/dev/{pk}"
    else:
        match = re.match(r"(/dev/mmcblk\d+)", src)
        dev = match.group(1) if match else src
    if not re.search(r"mmcblk\d+$", dev):
        return None
    out = sh(["mmc", "extcsd", "read", dev], timeout=6)
    if not out:
        return None

    def hexval(pattern):
        match = re.search(pattern, out)
        return int(match.group(1), 16) if match else None

    life_a = hexval(r"DEVICE_LIFE_TIME_EST_TYP_A\]:\s*0x([0-9a-fA-F]+)")
    life_b = hexval(r"DEVICE_LIFE_TIME_EST_TYP_B\]:\s*0x([0-9a-fA-F]+)")
    eol = hexval(r"PRE_EOL_INFO\]:\s*0x([0-9a-fA-F]+)")

    def life(n):
        if n is None or n == 0:
            return None
        if n >= 0x0B:
            return ">100%"
        return f"{(n - 1) * 10}-{n * 10}%"

    return {"device": dev, "life_a": life(life_a), "life_b": life(life_b),
            "eol_code": eol, "eol": {0x01: "normal", 0x02: "warning", 0x03: "urgent"}.get(eol)}


def local_stats():
    load = os.getloadavg()
    mem = {}
    try:
        with open("/proc/meminfo") as fh:
            for ln in fh:
                k, v = ln.split(":", 1)
                mem[k] = int(v.split()[0]) // 1024
    except Exception:
        pass
    st = os.statvfs("/")
    disk_total = round(st.f_blocks * st.f_frsize / (1024 ** 3), 1)
    disk_free = round(st.f_bavail * st.f_frsize / (1024 ** 3), 1)
    inode_pct = None
    if st.f_files:
        inode_pct = round(100 * (st.f_files - st.f_ffree) / st.f_files)
    temp = None
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as fh:
            temp = round(int(fh.read().strip()) / 1000, 1)
    except Exception:
        pass
    uptime_s = None
    try:
        with open("/proc/uptime") as fh:
            uptime_s = int(float(fh.read().split()[0]))
    except Exception:
        pass
    failed = sh("systemctl --failed --no-legend --plain 2>/dev/null | wc -l")
    io_errors = sh("dmesg --level=err,crit 2>/dev/null | grep -ciE 'mmc|i/o error'")
    containers = docker_containers()
    mem_total = mem.get("MemTotal")
    mem_avail = mem.get("MemAvailable")
    return {
        "hostname": socket.gethostname(),
        "kernel": os.uname().release,
        "uptime_s": uptime_s,
        "load": [round(x, 2) for x in load],
        "mem_total_mb": mem_total,
        "mem_avail_mb": mem_avail,
        "mem_used_mb": (mem_total - mem_avail) if mem_total and mem_avail is not None else None,
        "mem_used_pct": round(100 * (mem_total - mem_avail) / mem_total) if mem_total and mem_avail is not None else None,
        "disk_total_gb": disk_total,
        "disk_free_gb": disk_free,
        "disk_used_pct": round(100 * (disk_total - disk_free) / disk_total) if disk_total else None,
        "inode_used_pct": inode_pct,
        "temp_c": temp,
        "failed_units": int(failed) if failed and failed.isdigit() else None,
        "reboot_required": os.path.exists("/var/run/reboot-required") or os.path.exists("/run/reboot-required"),
        "io_errors": int(io_errors) if io_errors and io_errors.isdigit() else None,
        "mmc": mmc_health(),
        "docker_ok": containers is not None,
        "containers": containers or [],
        "docker_running": str(sum(1 for c in (containers or []) if c.get("state") == "running")),
    }


def pihole_stats():
    def fetch():
        raw = sh(["curl", "-s", "-m", "3", f"{PIHOLE_API}/stats/summary"])
        if not raw:
            return None
        try:
            d = json.loads(raw)
        except Exception:
            return None
        q = d.get("queries", {})
        g = d.get("gravity", {})
        out = {
            "total": q.get("total"),
            "blocked": q.get("blocked"),
            "percent": round(q.get("percent_blocked", 0), 2),
            "domains": q.get("unique_domains"),
            "cached": q.get("cached"),
            "forwarded": q.get("forwarded"),
            "clients_active": (d.get("clients") or {}).get("active"),
            "gravity_age_s": (int(time.time()) - int(g["last_update"])
                              if g.get("last_update") else None),
        }
        top = sh(["curl", "-s", "-m", "3",
                  f"{PIHOLE_API}/stats/top_domains?blocked=true&count=5"])
        if top:
            try:
                items = json.loads(top).get("domains", [])
                out["top_blocked"] = [{"domain": i.get("domain"), "count": i.get("count")}
                                      for i in items][:5]
            except Exception:
                pass
        clients = sh(["curl", "-s", "-m", "3",
                      f"{PIHOLE_API}/stats/top_clients?count=5"])
        if clients:
            try:
                items = json.loads(clients).get("clients", [])
                out["top_clients"] = [{"ip": i.get("ip"), "name": i.get("name"),
                                       "count": i.get("count")} for i in items][:5]
            except Exception:
                pass
        hist = sh(["curl", "-s", "-m", "3", f"{PIHOLE_API}/history?length=144"])
        if hist:
            try:
                points = json.loads(hist).get("history", [])
                out["history"] = [{"ts": p.get("timestamp"), "total": p.get("total", 0),
                                   "blocked": p.get("blocked", 0)} for p in points]
            except Exception:
                pass
        return out
    return cached("pihole", 20, fetch)


# ------------------------------------------------------------------ service checks
def fmt_age(seconds):
    if seconds is None:
        return "—"
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}j {seconds % 3600 // 60}m"
    return f"{seconds // 86400}h {seconds % 86400 // 3600}j"


def service_checks(cfg):
    checks = {c["name"]: dict(c) for c in DEFAULT_CHECKS}
    for c in cfg.get("checks") or []:
        if isinstance(c, dict) and c.get("name"):
            checks[c["name"]] = c
    return list(checks.values())


def _http_check(url, timeout=4):
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "wol-server/4"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code = r.status
            r.read(64)
        return code < 400, f"HTTP {code}", round((time.monotonic() - start) * 1000, 1)
    except Exception as e:
        return False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)


def _wan_check(host, count=5):
    start = time.monotonic()
    try:
        r = subprocess.run(["ping", "-c", str(count), "-i", "0.2", "-W", "1", host],
                           capture_output=True, text=True, timeout=count + 4)
        out = r.stdout or ""
        loss_m = re.search(r"(\d+(?:\.\d+)?)% packet loss", out)
        loss = float(loss_m.group(1)) if loss_m else (0.0 if r.returncode == 0 else 100.0)
        avg_m = re.search(r"(?:rtt|round-trip) min/avg/max(?:/mdev)? = [\d.]+/([\d.]+)/", out)
        avg = float(avg_m.group(1)) if avg_m else None
        ok = r.returncode == 0 and loss < 100
        detail = f"{loss:g}% loss" + (f" · {avg:.1f} ms" if avg is not None else "")
        return ok, detail, avg, loss, round((time.monotonic() - start) * 1000, 1)
    except Exception as e:
        return False, str(e)[:120], None, None, round((time.monotonic() - start) * 1000, 1)


def _dns_check(host, timeout=3):
    start = time.monotonic()
    try:
        r = subprocess.run(["getent", "hosts", host], capture_output=True,
                           text=True, timeout=timeout)
        lines = (r.stdout or "").strip().splitlines()
        ok = r.returncode == 0 and bool(lines)
        return ok, (lines[0][:120] if lines else "tidak resolve"), round((time.monotonic() - start) * 1000, 1)
    except Exception as e:
        return False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)


def _tailscale_check():
    start = time.monotonic()
    raw = sh("tailscale status --json", timeout=5)
    if not raw:
        return False, "tidak tersedia", round((time.monotonic() - start) * 1000, 1)
    try:
        d = json.loads(raw)
        state = d.get("BackendState") or "?"
        ips = (d.get("Self") or {}).get("TailscaleIPs") or []
        health = d.get("Health") or []
        detail = state + (f" · {ips[0]}" if ips else "")
        if health:
            detail += f" · {str(health[0])[:60]}"
        return state == "Running", detail, round((time.monotonic() - start) * 1000, 1)
    except Exception as e:
        return False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)


def run_check(c):
    name = c.get("name", "?")
    typ = c.get("type", "tcp")
    timeout = int(c.get("timeout", 4))
    start = time.monotonic()
    rtt = None
    try:
        if typ == "http":
            ok, detail, ms = _http_check(c["url"], timeout)
        elif typ == "tcp":
            ok = tcp_open(c["host"], c.get("port"), timeout)
            ms = round((time.monotonic() - start) * 1000, 1)
            detail = f"tcp/{c.get('port')} {'open' if ok else 'closed'}"
        elif typ == "cmd":
            out = sh(c["cmd"], timeout=timeout)
            ok = out is not None
            detail = (out or "").strip()[:120] or ("ok" if ok else "gagal")
            ms = round((time.monotonic() - start) * 1000, 1)
        elif typ == "tailscale":
            ok, detail, ms = _tailscale_check()
        elif typ in ("wan", "ping"):
            ok, detail, rtt, _loss, ms = _wan_check(c.get("host", "1.1.1.1"),
                                                    int(c.get("count", 5)))
        elif typ == "dns":
            ok, detail, ms = _dns_check(c.get("host", "cloudflare.com"), timeout)
        elif typ == "age":
            path = c.get("path", "")
            max_age = int(c.get("max_age_s", 86400))
            try:
                age = time.time() - os.path.getmtime(path)
                ok = age <= max_age
                detail = f"{fmt_age(age)} lalu"
            except Exception:
                ok = False
                detail = "file tidak ada"
            ms = round((time.monotonic() - start) * 1000, 1)
        else:
            ok, detail, ms = False, f"tipe {typ} tidak dikenal", 0
    except Exception as e:
        ok, detail, ms = False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)
    return {"name": name, "type": typ, "ok": bool(ok), "ms": ms, "rtt": rtt, "detail": detail}


# ------------------------------------------------------------------ hosts
def liveness_ports(host):
    ports = []
    for key in ("tcp_port", "ssh_port"):
        try:
            port = int(host.get(key))
        except (TypeError, ValueError):
            continue
        if port and port not in ports:
            ports.append(port)
    return ports


def host_tcp_reachable(host):
    return any(tcp_open(host["ip"], port) for port in liveness_ports(host))


def is_online(host):
    """ICMP first; Windows usually drops echo, so fall back to TCP liveness ports."""
    if ping_rtt(host["ip"]) is not None:
        return True
    return host_tcp_reachable(host)


def probe_host(h):
    rtt = ping_rtt(h["ip"])
    online = rtt is not None
    if not online:
        online = host_tcp_reachable(h)
    info = {"name": h["name"], "label": h.get("label", h["name"]),
            "ip": h["ip"], "mac": h["mac"], "online": online,
            "allow_power": h.get("allow_power", False), "rtt": rtt,
            "metrics": None, "metrics_ts": None,
            "ssh_ok": None, "ssh_error": None, "probe": None}
    if online and h.get("ssh_user"):
        ok, out = ssh_exec(h, metrics_cmd(h), timeout=15)
        info["ssh_ok"] = ok
        info["metrics_ts"] = int(time.time())
        if ok:
            m = parse_metrics(h, out)
            if m:
                info["metrics"] = m
                if m.get("hostname"):
                    info["probe"] = [m["hostname"]]
            else:
                info["ssh_error"] = "output metrik tidak dikenali"
        else:
            info["ssh_error"] = out
    return info


# ------------------------------------------------------------------ alerts
_alerts = {}
_alert_streaks = {}
_online_streak = {}
_last_notify = {}
_alert_lock = threading.Lock()
_snapshot = {}
_snapshot_lock = threading.Lock()
_sample_now = threading.Event()
_first_sample = threading.Event()
_last_prune = 0


def _notify(key, text, level="warning"):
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
                ntfy, data=msg.encode(),
                headers={"Title": title, "Tags": "rotating_light" if level == "error" else "warning"})
            urllib.request.urlopen(req, timeout=5).close()
        if token and chat:
            data = json.dumps({"chat_id": chat, "text": msg,
                               "disable_web_page_preview": True}).encode()
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=data, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).close()
    except Exception:
        print("notify error: pengiriman gagal", flush=True)


def set_alert(key, text, level="warning"):
    with _alert_lock:
        cur = _alerts.get(key)
        if cur and cur["text"] == text:
            return
        _alerts[key] = {"key": key, "text": text, "level": level, "since": int(time.time())}
    _notify(key, text, level)


def clear_alert(key):
    with _alert_lock:
        cur = _alerts.pop(key, None)
    if cur:
        _notify(key, f"pulih: {cur['text']}", "info")


def track_alert(key, bad, text, level="warning", need=2):
    if bad:
        n = _alert_streaks.get(key, 0) + 1
        _alert_streaks[key] = n
        if n >= need:
            set_alert(key, text, level)
    else:
        _alert_streaks.pop(key, None)
        clear_alert(key)


def active_alerts():
    with _alert_lock:
        return sorted((dict(a) for a in _alerts.values()), key=lambda a: a["since"])


def evaluate_alerts(hosts, services, local, pihole, containers, cfg):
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
        # A sleep/shutdown command can leave the host online for a few samples.
        # Only clear the expectation once it has clearly failed to go down.
        if h["online"] and exp and _online_streak[name] >= 3:
            clear_expected_off(name)
            exp = False
        track_alert(f"host-offline:{name}",
                    (not h["online"]) and (not exp) and has_been_online(name),
                    f"{label} offline", "error", need=2)
        m = h.get("metrics") or {}
        disk = m.get("disk_used_pct")
        if disk is not None:
            track_alert(f"host-disk:{name}", disk >= disk_lim,
                        f"Disk {label} {disk:.0f}%", "warning", need=2)
        temp = m.get("temp_c")
        if temp is not None:
            track_alert(f"host-temp:{name}", temp >= temp_lim,
                        f"Suhu {label} {temp:.0f}°C", "warning", need=2)
        ssh_err = " ".join((h.get("ssh_error") or "").split())[:80]
        track_alert(f"host-ssh:{name}",
                    h["online"] and h.get("ssh_ok") is False,
                    f"SSH {label} gagal: {ssh_err or 'tidak bisa login'}", "warning", need=2)

    for s in services:
        detail = " ".join((s.get("detail") or "").split())[:80]
        track_alert(f"svc:{s['name']}", not s["ok"],
                    f"Service {s['name']} down: {detail}", "error", need=2)

    track_alert("pihole", pihole is None, "Pi-hole API tidak merespons", "error", need=2)

    if local:
        disk = local.get("disk_used_pct")
        if disk is not None:
            track_alert("local-disk", disk >= disk_lim,
                        f"Disk controller {disk}%", "warning", need=2)
        inode = local.get("inode_used_pct")
        if inode is not None:
            track_alert("local-inode", inode >= 90,
                        f"Inode controller {inode}%", "warning", need=2)
        temp = local.get("temp_c")
        if temp is not None:
            track_alert("local-temp", temp >= temp_lim,
                        f"Suhu controller {temp:.0f}°C", "warning", need=2)
        failed = local.get("failed_units") or 0
        track_alert("local-systemd", failed > 0,
                    f"{failed} unit systemd gagal", "warning", need=1)
        mmc = local.get("mmc") or {}
        track_alert("local-mmc", (mmc.get("eol_code") or 0) >= 2,
                    f"eMMC controller {mmc.get('eol', 'warning')}", "error", need=1)

    for c in containers or []:
        bad = "unhealthy" in (c.get("status") or "").lower()
        track_alert(f"docker:{c.get('name')}", bad,
                    f"Container {c.get('name')} unhealthy", "warning", need=2)


# ------------------------------------------------------------------ schedules
def valid_days(spec):
    if spec in ("*", "mon-fri", "sat-sun"):
        return True
    parts = [p.strip() for p in str(spec).split(",") if p.strip()]
    return bool(parts) and all(p in DAY_KEYS for p in parts)


def days_match(spec, dt):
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


def run_due_schedules(cfg, now=None):
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    for s in list_schedules():
        if not s["enabled"] or not days_match(s["days"], now):
            continue
        try:
            hh, mm = [int(x) for x in s["at"].split(":")]
        except Exception:
            continue
        due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        delta = (now - due).total_seconds()
        if not (0 <= delta <= 300):
            continue
        if not mark_schedule_run(s["id"], today):
            continue
        host = find_host(s["host"])
        if not host:
            set_alert(f"sched:{s['id']}", f"Jadwal host {s['host']} tidak ada", "error")
            continue
        action = s["action"]
        if action == "wake":
            if not is_online(host):
                packets = send_magic_packet(
                    host["mac"], host.get("broadcasts") or ["255.255.255.255", "192.168.18.255"])
                log_event("wake", host["name"], bool(packets), f"jadwal · {packets} paket")
                if packets:
                    clear_alert(f"wake:{host['name']}")
                    clear_alert(f"sched:{s['id']}")
                else:
                    set_alert(f"wake:{host['name']}",
                              f"Wake {host.get('label', host['name'])} gagal (jadwal)", "error")
                _sample_now.set()
            else:
                clear_alert(f"sched:{s['id']}")
        elif action in ("sleep", "reboot", "shutdown"):
            label = host.get("label", host["name"])
            if not host.get("allow_power"):
                set_alert(f"sched:{s['id']}", f"Jadwal {action} {label} ditolak", "warning")
                continue
            if not is_online(host):
                log_event(action, host["name"], False, "jadwal · host offline")
                set_alert(f"sched:{s['id']}", f"Jadwal {action} {label} gagal: offline", "error")
                continue
            ok, _out = power_action(host, action, source="jadwal")
            if not ok:
                set_alert(f"sched:{s['id']}", f"Jadwal {action} {label} gagal", "error")
            else:
                clear_alert(f"sched:{s['id']}")
            _sample_now.set()


# ------------------------------------------------------------------ sampler
def host_history_fields(h):
    name = h["name"]
    h["rtt_tail"] = host_tail(name)
    h["uptime24"] = host_uptime(name)
    h["bars24"] = host_bars(name)
    return h


def sample_once():
    global _last_prune, _snapshot
    cfg = load_config()
    started = time.time()
    run_due_schedules(cfg)
    checks = service_checks(cfg)
    f_hosts = [(h, _pool.submit(probe_host, h)) for h in cfg["hosts"]]
    f_checks = [(c, _pool.submit(run_check, c)) for c in checks]
    f_local = _pool.submit(local_stats)
    f_pihole = _pool.submit(pihole_stats)

    hosts = []
    for h, fut in f_hosts:
        try:
            hosts.append(host_history_fields(fut.result()))
        except Exception as e:
            hosts.append({"name": h["name"], "label": h.get("label", h["name"]),
                          "ip": h.get("ip"), "mac": h.get("mac"), "online": False,
                          "allow_power": h.get("allow_power", False), "rtt": None,
                          "metrics": None, "ssh_ok": None, "ssh_error": str(e)[:160],
                          "probe": None, "metrics_ts": None,
                          "rtt_tail": [], "uptime24": None, "bars24": [None] * 96})
    services = []
    for c, fut in f_checks:
        try:
            s = fut.result()
        except Exception as e:
            s = {"name": c.get("name"), "type": c.get("type"), "ok": False,
                 "ms": None, "rtt": None, "detail": str(e)[:120]}
        try:
            s["uptime24"] = service_uptime(s["name"])
        except Exception:
            s["uptime24"] = None
        services.append(s)
    try:
        local = f_local.result()
    except Exception as e:
        local = {"hostname": socket.gethostname(), "error": str(e)[:160]}
    try:
        pihole = f_pihole.result()
    except Exception:
        pihole = None

    for h in hosts:
        record_sample("host", h["name"], h["online"], h.get("rtt"),
                      {"metrics": h.get("metrics"), "ssh_ok": h.get("ssh_ok"),
                       "ssh_error": h.get("ssh_error")})
    for s in services:
        record_sample("service", s["name"], s["ok"], s.get("rtt"),
                      {"detail": s.get("detail"), "type": s.get("type")})
    record_sample("local", "controller", True, None, local)

    evaluate_alerts(hosts, services, local, pihole, local.get("containers"), cfg)
    snap = {
        "ts": int(time.time()),
        "sample_ms": int((time.time() - started) * 1000),
        "local": local,
        "hosts": hosts,
        "services": services,
        "pihole": pihole,
        "alerts": active_alerts(),
    }
    with _snapshot_lock:
        _snapshot = snap
    _first_sample.set()
    if time.time() - _last_prune > 3600:
        try:
            prune_samples()
            _last_prune = time.time()
        except Exception as e:
            print("prune error:", str(e)[:120], flush=True)
    return snap


def get_snapshot():
    with _snapshot_lock:
        return _snapshot


def monitor_loop():
    while True:
        started = time.monotonic()
        try:
            sample_once()
        except Exception as e:
            print("monitor error:", str(e)[:200], flush=True)
        delay = max(5, SAMPLE_INTERVAL - (time.monotonic() - started))
        _sample_now.wait(delay)
        _sample_now.clear()


def start_monitor():
    ensure_db()
    threading.Thread(target=monitor_loop, daemon=True, name="monitor").start()


def auth_ok():
    token = load_config().get("token", "")
    if not token:
        return True  # mode terbuka (tanpa token)
    given = request.headers.get("Authorization", "")
    if given.startswith("Bearer "):
        given = given[7:]
    given = given or request.args.get("token", "") or request.cookies.get("wol_token", "")
    return bool(token) and hmac.compare_digest(given.encode(), token.encode())


def require_auth(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not auth_ok():
            return jsonify({"error": "unauthorized"}), 401
        return fn(*a, **kw)
    return wrapper


def origin_ok():
    """CSRF guard for mutation routes. Requests without Origin (curl) still work."""
    origin = request.headers.get("Origin")
    return not origin or urlparse(origin).netloc == request.host


@app.before_request
def reject_cross_origin_writes():
    if request.method not in ("GET", "HEAD", "OPTIONS") and not origin_ok():
        return jsonify({"error": "cross-origin request ditolak"}), 403


@app.after_request
def security_headers(resp):
    if request.path == "/" or request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# ------------------------------------------------------------------ routes
@app.get("/healthz")
def healthz():
    return Response("ok\n", mimetype="text/plain")


@app.get("/api/overview")
@require_auth
def api_overview():
    snap = get_snapshot()
    if not snap:
        _first_sample.wait(2.0)
        snap = get_snapshot()
    base = dict(snap) if snap else {
        "ts": int(time.time()), "local": None, "hosts": [], "services": [],
        "pihole": None, "alerts": [], "loading": True,
    }
    base["server_time"] = int(time.time())
    base["server_tz"] = datetime.now().astimezone().tzname() or ""
    base["sample_age_s"] = max(0, int(time.time()) - int(base.get("ts") or time.time()))
    base["events"] = read_events()
    base["schedules"] = list_schedules()
    return jsonify(base)


@app.get("/api/status")
@require_auth
def api_status():
    snap = get_snapshot()
    return jsonify({"ts": int(time.time()), "hosts": snap.get("hosts", []) if snap else []})


@app.get("/api/history")
@require_auth
def api_history():
    try:
        hours = int(request.args.get("hours", 24))
    except Exception:
        hours = 24
    return jsonify(history_buckets(hours))


@app.get("/api/schedules")
@require_auth
def api_schedules():
    return jsonify({"schedules": list_schedules()})


@app.post("/api/schedules")
@require_auth
def api_add_schedule():
    body = request.get_json(silent=True) or {}
    host = find_host(str(body.get("host", "")))
    action = str(body.get("action", ""))
    at = str(body.get("at", ""))
    days = str(body.get("days", "*")).lower().strip() or "*"
    if not host:
        return jsonify({"error": "host tidak dikenal"}), 400
    if action not in SCHEDULE_ACTIONS:
        return jsonify({"error": "aksi tidak valid"}), 400
    if action != "wake" and not host.get("allow_power"):
        return jsonify({"error": "power action dimatikan untuk host ini"}), 403
    if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", at):
        return jsonify({"error": "format jam harus HH:MM"}), 400
    if not valid_days(days):
        return jsonify({"error": "hari tidak valid"}), 400
    if len(list_schedules()) >= 20:
        return jsonify({"error": "maksimal 20 jadwal"}), 409
    sid = add_schedule(host["name"], action, at, days)
    return jsonify({"ok": True, "id": sid}), 201


@app.delete("/api/schedules/<int:sid>")
@require_auth
def api_delete_schedule(sid):
    if not delete_schedule(sid):
        return jsonify({"error": "jadwal tidak ditemukan"}), 404
    clear_alert(f"sched:{sid}")
    return jsonify({"ok": True})


@app.post("/api/schedules/<int:sid>/toggle")
@require_auth
def api_toggle_schedule(sid):
    row = toggle_schedule(sid)
    if not row:
        return jsonify({"error": "jadwal tidak ditemukan"}), 404
    if not row.get("enabled"):
        clear_alert(f"sched:{sid}")
    return jsonify({"ok": True, "schedule": row})


@app.get("/metrics")
@require_auth
def prometheus():
    return Response(prometheus_metrics(), mimetype="text/plain")


def prometheus_metrics():
    snap = get_snapshot() or {}
    lines = []

    def add(name, typ, help_text):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {typ}")

    def label(v):
        return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    hosts = snap.get("hosts", [])
    add("wol_host_online", "gauge", "Host reachable via ICMP or TCP")
    for h in hosts:
        lines.append(f'wol_host_online{{host="{label(h.get("name", ""))}"}} {1 if h.get("online") else 0}')
    add("wol_host_rtt_ms", "gauge", "ICMP round-trip time in milliseconds")
    for h in hosts:
        if h.get("rtt") is not None:
            lines.append(f'wol_host_rtt_ms{{host="{label(h.get("name", ""))}"}} {h["rtt"]}')
    add("wol_host_metric", "gauge", "Host metric by name (load1,cpu_pct,mem_used_pct,disk_used_pct,temp_c,uptime_s)")
    for h in hosts:
        m = h.get("metrics") or {}
        hn = label(h.get("name", ""))
        for key in ("cpu_pct", "mem_used_pct", "disk_used_pct", "temp_c", "uptime_s"):
            v = m.get(key)
            if v is not None:
                lines.append(f'wol_host_metric{{host="{hn}",metric="{key}"}} {v}')
        if m.get("load"):
            lines.append(f'wol_host_metric{{host="{hn}",metric="load1"}} {m["load"][0]}')

    add("wol_service_up", "gauge", "Service check status")
    for s in snap.get("services", []):
        lines.append(f'wol_service_up{{service="{label(s.get("name", ""))}"}} {1 if s.get("ok") else 0}')
    add("wol_service_latency_ms", "gauge", "Service latency in milliseconds")
    for s in snap.get("services", []):
        v = s.get("rtt") if s.get("rtt") is not None else s.get("ms")
        if v is not None:
            lines.append(f'wol_service_latency_ms{{service="{label(s.get("name", ""))}"}} {v}')

    add("wol_active_alerts", "gauge", "Number of active alerts")
    lines.append(f'wol_active_alerts {len(snap.get("alerts", []))}')

    loc = snap.get("local") or {}
    add("wol_local_metric", "gauge", "Controller metric by name")
    for key, v in (("load1", (loc.get("load") or [None])[0]),
                   ("mem_used_pct", loc.get("mem_used_pct")),
                   ("disk_used_pct", loc.get("disk_used_pct")),
                   ("inode_used_pct", loc.get("inode_used_pct")),
                   ("temp_c", loc.get("temp_c")),
                   ("uptime_s", loc.get("uptime_s"))):
        if v is not None:
            lines.append(f'wol_local_metric{{metric="{key}"}} {v}')

    pi = snap.get("pihole") or {}
    if pi:
        add("wol_pihole_queries_total", "gauge", "Pi-hole queries today")
        lines.append(f'wol_pihole_queries_total {pi.get("total") or 0}')
        add("wol_pihole_blocked_total", "gauge", "Pi-hole blocked queries today")
        lines.append(f'wol_pihole_blocked_total {pi.get("blocked") or 0}')
        add("wol_pihole_block_percent", "gauge", "Pi-hole blocked percentage")
        lines.append(f'wol_pihole_block_percent {pi.get("percent") or 0}')

    return "\n".join(lines) + "\n"


@app.post("/api/wake/<name>")
@require_auth
def api_wake(name):
    host = find_host(name)
    if not host:
        return jsonify({"error": "host tidak dikenal"}), 404
    label = host.get("label", host["name"])
    if is_online(host):
        clear_expected_off(host["name"])
        clear_alert(f"wake:{host['name']}")
        _sample_now.set()
        return jsonify({"ok": True, "already_online": True, "host": host["name"]})
    bcasts = host.get("broadcasts") or ["255.255.255.255", "192.168.18.255"]
    packets = send_magic_packet(host["mac"], bcasts)
    if not packets:
        log_event("wake", host["name"], False, "gagal mengirim magic packet")
        set_alert(f"wake:{host['name']}", f"Wake {label} gagal: magic packet", "error")
        _sample_now.set()
        return jsonify({"ok": False, "host": host["name"],
                        "error": "gagal mengirim magic packet"}), 502
    started = time.time()
    while time.time() - started < WAKE_TIMEOUT:
        time.sleep(3)
        if is_online(host):
            took = int(time.time() - started)
            log_event("wake", host["name"], True, f"online dalam {took}s")
            clear_expected_off(host["name"])
            clear_alert(f"wake:{host['name']}")
            _sample_now.set()
            return jsonify({"ok": True, "host": host["name"],
                            "online_after_s": took, "packets": packets})
    log_event("wake", host["name"], False, f"timeout {WAKE_TIMEOUT}s")
    set_alert(f"wake:{host['name']}",
              f"Wake {label} gagal: masih offline setelah {WAKE_TIMEOUT}s", "error")
    _sample_now.set()
    return jsonify({"ok": False, "host": host["name"], "packets": packets,
                    "error": f"masih offline setelah {WAKE_TIMEOUT}s"}), 504


def power_action(host, action, source=""):
    win = str(host.get("os", "")).lower().startswith("win")
    cmds = {
        "sleep": (SLEEP_WIN, SLEEP_LINUX),
        "reboot": ("shutdown /r /t 0", "sudo reboot"),
        "shutdown": ("shutdown /s /t 0", "sudo poweroff"),
    }
    pair = cmds.get(action)
    if not pair:
        return False, "aksi tidak dikenal"
    ok, out = ssh_exec(host, pair[0] if win else pair[1], timeout=10)
    detail = " ".join((out or "").split())[:120]
    if source:
        detail = f"{source} · {detail}" if detail else source
    log_event(action, host["name"], ok, detail)
    label = host.get("label", host["name"])
    if ok:
        if action == "reboot":
            set_expected_off(host["name"], 600)
        else:
            set_expected_off(host["name"], None)
        clear_alert(f"power:{host['name']}:{action}")
    else:
        set_alert(f"power:{host['name']}:{action}",
                  f"{action} {label} gagal: {detail or 'ssh gagal'}", "error")
    _sample_now.set()
    return ok, out


def _power(name, action):
    host = find_host(name)
    if not host:
        return jsonify({"error": "host tidak dikenal"}), 404
    if not host.get("allow_power"):
        return jsonify({"error": "power action dimatikan untuk host ini"}), 403
    if not host.get("ssh_user"):
        return jsonify({"error": "host tidak punya ssh_user"}), 400
    if not is_online(host):
        return jsonify({"error": "host offline"}), 409
    ok, out = power_action(host, action)
    payload = {"ok": ok, "host": host["name"], "output": out}
    if not ok:
        payload["error"] = "ssh gagal — cek key/sudo di host"
    return jsonify(payload), (200 if ok else 502)


@app.post("/api/sleep/<name>")
@require_auth
def api_sleep(name):
    return _power(name, "sleep")

@app.post("/api/reboot/<name>")
@require_auth
def api_reboot(name):
    return _power(name, "reboot")


@app.post("/api/shutdown/<name>")
@require_auth
def api_shutdown(name):
    return _power(name, "shutdown")


# ------------------------------------------------------------------ UI
PAGE = r"""<!doctype html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Home Control</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%232f81f7' d='M13 2 4 14h6l-1 8 9-12h-6z'/%3E%3C/svg%3E">
<style>
:root{
 --bg:#0a0e13;--panel:#111821;--panel2:#151d27;--line:#1f2b39;--txt:#e6edf3;
 --dim:#8b9bb0;--ok:#3fb950;--off:#f85149;--warn:#d29922;--acc:#2f81f7;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);
 font:15px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:18px}
a{color:var(--acc)}
.wrap{max-width:1080px;margin:0 auto}
header{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:18px}
h1{font-size:19px;margin:0;letter-spacing:.2px}
.pill{font-size:12px;color:var(--dim);border:1px solid var(--line);border-radius:999px;padding:3px 10px}
.pill b{color:var(--txt);font-weight:600}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.12em;color:var(--dim);
 margin:22px 0 10px;font-weight:600}
.grid{display:grid;gap:12px}
.g4{grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.g2{grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr))}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px}
.k{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:var(--dim)}
.v{font-size:22px;font-weight:650;margin-top:2px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.v small{font-size:12px;color:var(--dim);font-weight:400}
.bar{height:5px;border-radius:99px;background:#1b2532;margin-top:9px;overflow:hidden}
.bar>i{display:block;height:100%;background:var(--acc);border-radius:99px}
.bar>i.warn{background:var(--warn)}.bar>i.bad{background:var(--off)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--off);flex:none}
.dot.on{background:var(--ok);box-shadow:0 0 0 4px rgba(63,185,80,.14)}
.row{display:flex;align-items:center;gap:9px}
.host .name{font-weight:650;overflow-wrap:anywhere}
.host .row .pill{flex:none}
.meta{color:var(--dim);font-size:12px;margin:6px 0 10px;overflow-wrap:anywhere;line-height:1.6}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
.chip{font-size:11px;color:var(--dim);background:var(--panel2);border:1px solid var(--line);
 border-radius:7px;padding:3px 7px;font-variant-numeric:tabular-nums;max-width:100%;overflow-wrap:anywhere}
.spark{display:flex;align-items:flex-end;gap:2px;height:26px;margin:2px 0 10px}
.spark i{flex:1;background:#24384d;border-radius:2px;min-height:2px}
.spark i.hi{background:var(--acc)}
.btn{border:1px solid var(--line);background:#17202b;color:var(--txt);padding:8px 13px;
 border-radius:9px;font-size:13px;cursor:pointer;font-weight:500}
.btn:hover{border-color:#2b4a6b}
.btn.primary{background:var(--acc);border-color:var(--acc);color:#fff}
.btn.ghost{background:transparent}
.btn.warn{color:var(--warn);border-color:rgba(210,153,34,.4)}
.btn.warn:hover{border-color:var(--warn)}
.btn.danger{color:var(--off);border-color:rgba(248,81,73,.4)}
.btn.danger:hover{border-color:var(--off)}
.btn:disabled{opacity:.4;cursor:not-allowed}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:2px}
.msg{font-size:12px;color:var(--dim);margin-top:9px;min-height:15px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:8px 6px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-weight:500;font-size:11px;text-transform:uppercase;letter-spacing:.08em}
td.num{color:var(--dim);font-variant-numeric:tabular-nums;white-space:nowrap}
td.detail{color:var(--dim);font-size:12px;max-width:280px;word-break:break-word}
.tablewrap{overflow-x:auto}
.tag{font-size:11px;padding:2px 7px;border-radius:999px;border:1px solid var(--line)}
.tag.ok{color:var(--ok);border-color:rgba(63,185,80,.4)}
.tag.bad{color:var(--off);border-color:rgba(248,81,73,.4)}
#login{max-width:340px}
input{width:100%;padding:10px;border-radius:9px;border:1px solid var(--line);
 background:#0d131a;color:var(--txt);font-size:14px}
.foot{color:#5d6b7d;font-size:11px;margin:26px 0 8px;text-align:center}
.hidden{display:none !important}
.hint{font-size:12px;color:var(--dim);text-transform:none;letter-spacing:0;font-weight:400}
.alerts{display:grid;gap:8px;margin:0 0 14px}
.alert{display:flex;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:12px;
 border:1px solid rgba(248,81,73,.4);background:rgba(248,81,73,.08);font-size:13px}
.alert.warn{border-color:rgba(210,153,34,.4);background:rgba(210,153,34,.08)}
.alert span{color:var(--dim);flex:none}
.htiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(78px,1fr));gap:6px;margin:10px 0}
.htiles>div{background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:7px 8px;min-width:0}
.htiles span{display:block;font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--dim)}
.htiles b{display:block;font-size:15px;font-variant-numeric:tabular-nums;margin-top:2px}
.htiles small{display:block;font-size:10px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.uptime{display:flex;gap:1px;height:7px;margin:6px 0 2px}
.uptime i{flex:1;border-radius:1px;background:#2a3441}
.uptime i.on{background:var(--ok)}.uptime i.warn{background:var(--warn)}.uptime i.off{background:var(--off)}
.hist .uptime{gap:0}
.metricline{display:flex;justify-content:space-between;font-size:11px;color:var(--dim);margin-top:8px}
.svc .row{margin-bottom:4px}
.svc .meta{margin:0}
.svc .sfoot{display:flex;justify-content:space-between;align-items:center;margin-top:8px}
.tag{font-size:11px;padding:2px 7px;border-radius:999px;border:1px solid var(--line);display:inline-block}
.tag.ok{color:var(--ok);border-color:rgba(63,185,80,.4)}
.tag.bad{color:var(--off);border-color:rgba(248,81,73,.4)}
.qbars{display:flex;align-items:flex-end;gap:1px;height:70px;margin-top:10px}
.qbars i{flex:1;background:var(--acc);border-radius:1px 1px 0 0;position:relative;min-height:1px;opacity:.85}
.qbars i b{position:absolute;left:0;right:0;bottom:0;background:var(--off);border-radius:1px 1px 0 0}
.chart{width:100%;height:110px;display:block;margin-top:8px}
.hist .meta{margin:4px 0}
.btn.active{background:var(--panel2);border-color:var(--acc);color:var(--txt)}
.schform{display:grid;grid-template-columns:1.2fr 1fr .8fr 1fr auto;gap:8px;align-items:center;margin-bottom:10px}
.schform select,.schform input{background:var(--panel2);border:1px solid var(--line);color:var(--txt);
 border-radius:9px;padding:8px 9px;font:inherit;min-width:0}
.schrow{display:grid;grid-template-columns:58px 92px 1fr 1fr auto auto auto;gap:8px;align-items:center;
 padding:8px 0;border-top:1px solid var(--line);font-size:13px}
.schrow.off{opacity:.5}
.schrow .tags{color:var(--dim);font-size:11px}
.btn.sm{padding:5px 8px;font-size:12px}
@media(max-width:720px){
 .schform{grid-template-columns:1fr 1fr}
 .schrow{grid-template-columns:52px 1fr 1fr;gap:6px}
 .schrow .tags{display:none}
}
</style></head><body><div class="wrap">

<header>
  <h1>Home Control</h1>
  <span class="pill" id="pNow">—</span>
  <span class="pill" id="pAge">—</span>
  <span class="pill" id="pUp">—</span>
  <span class="pill" id="pHosts">—</span>
  <span class="pill hidden" id="pAlerts">—</span>
</header>

<div id="alertBox" class="alerts" style="display:none"></div>

<div id="login" class="card" style="display:none">
  <div class="k">Token akses</div>
  <div class="meta">Ambil dari <code>/etc/wol-server/config.json</code> di armbian</div>
  <input id="tok" type="password" placeholder="token" autocomplete="off" aria-label="Token akses"
         onkeydown="if(event.key==='Enter')saveToken()">
  <div style="margin-top:10px"><button class="btn primary" onclick="saveToken()">Masuk</button></div>
</div>

<div id="app" style="display:none">
  <h2>Node ini — <span id="nodeName">armbian</span></h2>
  <div class="grid g4" id="tiles"></div>

  <h2>Host</h2>
  <div class="grid g2" id="hosts"></div>

  <h2>Services</h2>
  <div class="grid g4" id="services"></div>

  <h2>Docker</h2>
  <div class="card tablewrap" id="docker"></div>

  <h2>Pi-hole <span id="phMeta" class="hint"></span></h2>
  <div class="grid g4" id="pihole"></div>
  <div class="grid g2" id="phExtra"></div>

  <h2>Riwayat <span class="hint" id="histRangeLabel">24 jam</span></h2>
  <div class="row" style="margin-bottom:10px;flex-wrap:wrap">
    <button class="btn ghost active" id="hist24">24 jam</button>
    <button class="btn ghost" id="hist7d">7 hari</button>
    <span class="meta" id="histMsg"></span>
  </div>
  <div class="grid g2" id="history"></div>

  <h2>Jadwal <span class="hint" id="schTz">waktu server</span></h2>
  <div class="card">
    <div class="schform">
      <select id="schHost" aria-label="Host"></select>
      <select id="schAction" aria-label="Aksi">
        <option value="wake">Bangunkan</option>
        <option value="sleep">Tidurkan</option>
        <option value="reboot">Reboot</option>
        <option value="shutdown">Matikan</option>
      </select>
      <input id="schTime" type="time" value="07:00" aria-label="Jam">
      <select id="schDays" aria-label="Hari">
        <option value="*">Setiap hari</option>
        <option value="mon-fri">Senin–Jumat</option>
        <option value="sat-sun">Sabtu–Minggu</option>
        <option value="mon,wed,fri">Senin, Rabu, Jumat</option>
        <option value="tue,thu">Selasa, Kamis</option>
      </select>
      <button class="btn primary" id="schAdd">Tambah</button>
    </div>
    <div id="schList" class="schlist"><div class="num">belum ada jadwal</div></div>
    <div id="schMsg" class="msg"></div>
  </div>

  <h2>Aktivitas</h2>
  <div class="card tablewrap" style="padding:6px 12px">
    <table><thead><tr><th>Waktu</th><th>Aksi</th><th>Host</th><th>Hasil</th><th>Detail</th></tr></thead>
    <tbody id="events"><tr><td colspan="5" class="num">belum ada aktivitas</td></tr></tbody></table>
  </div>
  <div class="foot">wol-server v4.0 · sampling 60s · refresh 5s</div>
</div>

<script>
const $ = s => document.querySelector(s);
const params = new URLSearchParams(location.search);
let token = params.get('token') || localStorage.getItem('wol_token') || '';
if (params.get('token')) { localStorage.setItem('wol_token', token); history.replaceState(null, '', location.pathname); }
const H = () => token ? {'Authorization':'Bearer '+token} : {};
const HJSON = () => Object.assign({}, H(), {'Content-Type':'application/json'});
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

let timer = null, loading = false, stopped = false, historyLoaded = false, loadingHistory = false;
let historyHours = 24, lastSnap = null, lastSchedules = '';
const busy = new Map(), notices = new Map();

function saveToken(){
  const v = $('#tok').value.trim();
  if (!v) { $('#pNow').textContent = 'token kosong'; return; }
  token = v; localStorage.setItem('wol_token', token);
  stopped = false; historyLoaded = false; lastSchedules = '';
  boot();
}
function showLogin(msg='butuh token'){
  $('#login').style.display='block'; $('#app').style.display='none';
  $('#pNow').textContent = msg; $('#tok').focus();
}

const fmtUp = s => { if(s==null) return '—'; const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);
  return d? `${d}h ${h}j` : (h? `${h}j ${m}m` : `${m}m`); };
const fmtAge = s => { if(s==null) return '—'; s=Math.max(0,Math.round(s));
  if(s<60) return s+'s'; if(s<3600) return Math.floor(s/60)+'m';
  if(s<86400) return Math.floor(s/3600)+'j '+Math.floor(s%3600/60)+'m';
  return Math.floor(s/86400)+'h '+Math.floor(s%86400/3600)+'j'; };
const fmtTime = ts => new Date(ts*1000).toLocaleTimeString('id-ID',{hour:'2-digit',minute:'2-digit',second:'2-digit'});
const barCls = p => p>=90?'bad':(p>=75?'warn':'');
const actionLabel = a => ({wake:'Bangunkan',sleep:'Tidurkan',reboot:'Reboot',shutdown:'Matikan'}[a]||a);
const daysLabel = d => ({'*':'Setiap hari','mon-fri':'Senin–Jumat','sat-sun':'Sabtu–Minggu',
  'mon,wed,fri':'Senin, Rabu, Jumat','tue,thu':'Selasa, Kamis'}[d]||d);

function tile(k, v, sub, pct){
  const num = pct==null?null:Math.min(100,Math.max(0,Number(pct)||0));
  const p = num==null?'':`<div class="bar"><i class="${barCls(num)}" style="width:${num}%"></i></div>`;
  return `<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}${sub?` <small>${esc(sub)}</small>`:''}</div>${p}</div>`;
}

function spark(hist){
  if(!hist || !hist.length) return '<div class="spark"></div>';
  const nums = hist.map(Number).filter(Number.isFinite);
  const mx = Math.max(...nums, 1);
  return '<div class="spark">' + hist.map(v=>{
    const n = Number(v);
    const h = Math.max(2, Math.round(n/mx*26));
    return `<i class="${n>mx*0.6?'hi':''}" style="height:${h}px" title="${esc(n)}ms"></i>`;
  }).join('') + '</div>';
}

function uptimeBar(bars, per=15){
  if(!bars || !bars.length) return '<div class="uptime"></div>';
  return '<div class="uptime">' + bars.map((v,i)=>{
    const n = v==null?null:Number(v);
    const cls = n==null?'':(n>=0.99?'on':(n>0?'warn':'off'));
    return `<i class="${cls}" title="${i*per}-${i*per+per}m: ${n==null?'tanpa sampel':Math.round(n*100)+'% online'}"></i>`;
  }).join('') + '</div>';
}

function chips(items){
  if(!items || !items.length) return '';
  return '<div class="chips">' + items.map(x=>`<span class="chip">${esc(x)}</span>`).join('') + '</div>';
}

function hostCard(h){
  const el = document.createElement('div');
  el.className = 'card host';
  const m = h.metrics || {};
  const online = !!h.online;
  const ssh = h.ssh_ok === true ? '<span class="tag ok">SSH OK</span>'
    : (h.ssh_ok === false ? `<span class="tag bad" title="${esc(h.ssh_error||'')}">SSH gagal</span>` : '');
  const cpu = m.os === 'windows' && m.cpu_pct != null ? m.cpu_pct+'%'
    : ((m.load&&m.load.length)?Number(m.load[0]).toFixed(2):'—');
  const cpuLabel = m.os === 'windows' ? 'CPU' : 'Load 1m';
  const mem = m.mem_used_pct != null ? m.mem_used_pct+'%' : '—';
  const disk = m.disk_used_pct != null ? m.disk_used_pct+'%' : '—';
  const temp = m.temp_c != null ? m.temp_c+'°C' : '—';
  const up = m.uptime_s != null ? fmtUp(m.uptime_s) : '—';
  const note = !online ? '<div class="meta">host offline</div>'
    : (h.ssh_ok === false ? `<div class="meta">metrik tidak tersedia: ${esc(h.ssh_error||'SSH gagal')}</div>`
    : (h.ssh_ok === null ? '<div class="meta">SSH belum dikonfigurasi</div>' : ''));
  const top = (m.top||[]).map(t=>`${t.name} ${t.cpu}%`);
  el.innerHTML = `
    <div class="row"><span class="dot ${online?'on':''}"></span>
      <span class="name">${esc(h.label)}</span>
      <span class="pill" style="margin-left:auto">${online?(h.rtt!=null?esc(h.rtt)+' ms':'online'):'offline'}</span></div>
    <div class="meta">${esc(h.ip)} · ${esc(h.mac)} ${ssh}</div>
    <div class="htiles">
      <div><span>${cpuLabel}</span><b>${esc(cpu)}</b></div>
      <div><span>RAM</span><b>${esc(mem)}</b>${m.mem_used_mb!=null?`<small>${esc(m.mem_used_mb)}/${esc(m.mem_total_mb)} MB</small>`:''}</div>
      <div><span>Disk</span><b>${esc(disk)}</b>${m.disk_free_gb!=null?`<small>${esc(m.disk_free_gb)} GB free</small>`:''}</div>
      <div><span>Suhu</span><b>${esc(temp)}</b></div>
      <div><span>Uptime</span><b>${esc(up)}</b></div>
    </div>
    ${note}
    <div class="metricline"><span>24 jam · ${h.uptime24!=null?esc(h.uptime24)+'%':'—'}</span><span>RTT ${h.rtt_tail&&h.rtt_tail.length?esc(h.rtt_tail[h.rtt_tail.length-1])+' ms':'—'}</span></div>
    ${uptimeBar(h.bars24)}
    ${spark(h.rtt_tail)}
    ${chips(top)}
    ${h.probe?chips(h.probe):''}
    <div class="actions">
      <button class="btn primary" data-a="wake" ${online?'disabled':''}>Wake</button>
      ${h.allow_power?`<button class="btn ghost warn" data-a="sleep" ${online?'':'disabled'}>Sleep</button>
      <button class="btn ghost" data-a="reboot" ${online?'':'disabled'}>Reboot</button>
      <button class="btn ghost danger" data-a="shutdown" ${online?'':'disabled'}>Shutdown</button>`:''}
    </div>
    <div class="msg"></div>`;
  const msg = el.querySelector('.msg');
  const buttons = [...el.querySelectorAll('button[data-a]')];
  if (busy.get(h.name)) buttons.forEach(x => x.disabled = true);
  const notice = notices.get(h.name);
  if (notice && notice.until > Date.now()) msg.textContent = notice.text;
  else if (notice) notices.delete(h.name);
  buttons.forEach(b => b.onclick = async () => {
    const a = b.dataset.a;
    if (busy.get(h.name)) return;
    if (a !== 'wake' && !confirm(({sleep:'Tidurkan ', reboot:'Reboot ', shutdown:'Matikan '}[a])+h.label+'?')) return;
    const before = buttons.map(x => x.disabled);
    busy.set(h.name, true);
    const pending = a==='wake' ? 'mengirim magic packet…' : 'mengirim perintah…';
    notices.set(h.name, {text: pending, until: Infinity});
    buttons.forEach(x => x.disabled = true);
    msg.textContent = pending;
    try{
      const r = await fetch('/api/'+a+'/'+encodeURIComponent(h.name), {method:'POST', headers:H()});
      const j = await r.json().catch(()=>({}));
      if (r.status === 401) {
        busy.delete(h.name); notices.delete(h.name);
        localStorage.removeItem('wol_token'); token=''; stopped=true; clearTimeout(timer);
        showLogin('sesi berakhir — masukkan token'); return;
      }
      const text = a==='wake'
        ? (!j.ok ? 'gagal: '+(j.error || 'HTTP '+r.status)
           : j.already_online ? 'sudah online'
           : 'online setelah '+j.online_after_s+'s')
        : (j.ok ? 'perintah terkirim' : 'gagal: '+(j.error || 'HTTP '+r.status));
      notices.set(h.name, {text, until: Date.now()+30000});
      msg.textContent = text;
    }catch(e){
      const text = 'gagal: '+e.message;
      notices.set(h.name, {text, until: Date.now()+30000});
      msg.textContent = text;
    }finally{
      busy.delete(h.name);
      if (el.isConnected) buttons.forEach((x,i)=>x.disabled = before[i]);
      setTimeout(refresh, 1000);
    }
  });
  return el;
}

function syncHostOptions(hosts){
  const sel = $('#schHost');
  const key = hosts.map(h=>h.name+'='+h.label).join('|');
  if (sel.dataset.key === key) return;
  const cur = sel.value;
  sel.dataset.key = key;
  sel.innerHTML = hosts.map(h=>`<option value="${esc(h.name)}">${esc(h.label)}</option>`).join('');
  if (hosts.some(h=>h.name===cur)) sel.value = cur;
}

function renderSchedules(d){
  const scheds = d.schedules || [];
  const key = JSON.stringify(scheds);
  if (key === lastSchedules) return;
  lastSchedules = key;
  const hosts = d.hosts || [];
  const hostName = name => { const h = hosts.find(x=>x.name===name); return h ? h.label : name; };
  const box = $('#schList');
  if (!scheds.length) { box.innerHTML = '<div class="num">belum ada jadwal</div>'; return; }
  box.innerHTML = scheds.map(s=>`<div class="schrow ${s.enabled?'':'off'}">
    <b>${esc(s.at)}</b><span>${esc(actionLabel(s.action))}</span>
    <span>${esc(hostName(s.host))}</span><span class="num">${esc(daysLabel(s.days))}</span>
    <span class="tags">${s.enabled?'aktif':'nonaktif'}</span>
    <button class="btn ghost sm" data-toggle="${Number(s.id)}">${s.enabled?'Matikan':'Aktifkan'}</button>
    <button class="btn ghost danger sm" data-del="${Number(s.id)}">Hapus</button></div>`).join('');
  box.querySelectorAll('[data-toggle]').forEach(b=>b.onclick=()=>toggleSchedule(Number(b.dataset.toggle)));
  box.querySelectorAll('[data-del]').forEach(b=>b.onclick=()=>deleteSchedule(Number(b.dataset.del)));
}

async function toggleSchedule(id){
  try{
    const r = await fetch('/api/schedules/'+id+'/toggle', {method:'POST', headers:H()});
    if (r.status === 401) { stopped=true; showLogin('sesi berakhir'); return; }
    const j = await r.json().catch(()=>({}));
    $('#schMsg').textContent = j.ok ? 'jadwal diperbarui' : 'gagal: '+(j.error||('HTTP '+r.status));
    lastSchedules = ''; refresh();
  }catch(e){ $('#schMsg').textContent = 'gagal: '+e.message; }
}

async function deleteSchedule(id){
  if (!confirm('Hapus jadwal ini?')) return;
  try{
    const r = await fetch('/api/schedules/'+id, {method:'DELETE', headers:H()});
    if (r.status === 401) { stopped=true; showLogin('sesi berakhir'); return; }
    const j = await r.json().catch(()=>({}));
    $('#schMsg').textContent = j.ok ? 'jadwal dihapus' : 'gagal: '+(j.error||('HTTP '+r.status));
    lastSchedules = ''; refresh();
  }catch(e){ $('#schMsg').textContent = 'gagal: '+e.message; }
}

async function addSchedule(){
  const host = $('#schHost').value, action = $('#schAction').value;
  const at = $('#schTime').value, days = $('#schDays').value;
  if (!host || !at) { $('#schMsg').textContent = 'pilih host dan jam'; return; }
  const hLabel = (lastSnap?.hosts||[]).find(h=>h.name===host)?.label || host;
  if (!confirm(`Tambah jadwal ${actionLabel(action)} untuk ${hLabel} pukul ${at} (${daysLabel(days)})?`)) return;
  try{
    const r = await fetch('/api/schedules', {method:'POST', headers:HJSON(),
      body: JSON.stringify({host, action, at, days})});
    if (r.status === 401) { stopped=true; showLogin('sesi berakhir'); return; }
    const j = await r.json().catch(()=>({}));
    $('#schMsg').textContent = j.ok ? 'jadwal ditambahkan' : 'gagal: '+(j.error||('HTTP '+r.status));
    if (j.ok) { lastSchedules = ''; refresh(); }
  }catch(e){ $('#schMsg').textContent = 'gagal: '+e.message; }
}

function rttChart(series){
  const vals = series.map(p=>p.rtt).filter(v=>v!=null);
  if (!vals.length) return '<div class="num">belum ada RTT</div>';
  const max = Math.max(...vals, 1);
  const w = 600, h = 110, pad = 8;
  const x = i => series.length > 1 ? pad + i/(series.length-1)*(w-2*pad) : w/2;
  const y = v => h-pad - (v/max)*(h-2*pad);
  let path = '', pen = false;
  series.forEach((p,i)=>{
    if (p.rtt == null) { pen = false; return; }
    path += (pen?'L':'M') + x(i).toFixed(1) + ' ' + y(p.rtt).toFixed(1) + ' ';
    pen = true;
  });
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <line x1="${pad}" y1="${h-pad}" x2="${w-pad}" y2="${h-pad}" stroke="var(--line)" stroke-width="1"/>
    <path d="${path}" fill="none" stroke="var(--acc)" stroke-width="2" vector-effect="non-scaling-stroke"/>
  </svg>`;
}

function renderHistory(data){
  const hosts = (lastSnap?.hosts)||[];
  const parts = hosts.map(h=>{
    const series = (data.hosts||{})[h.name] || [];
    if (!series.length) return `<div class="card hist"><div class="row"><span class="dot ${h.online?'on':''}"></span><span class="name">${esc(h.label)}</span></div><div class="meta">belum ada sampel</div></div>`;
    const total = series.reduce((a,p)=>a+(p.n||1),0);
    const up = total ? series.reduce((a,p)=>a+(p.up||0)*(p.n||1),0)/total*100 : 0;
    const rtts = series.map(p=>p.rtt).filter(v=>v!=null);
    const avg = rtts.length ? rtts.reduce((a,b)=>a+b,0)/rtts.length : null;
    const bar = series.map(p=>{
      const n = p.up==null?null:Number(p.up);
      const cls = n==null?'':(n>=0.99?'on':(n>0?'warn':'off'));
      return `<i class="${cls}" title="${fmtTime(p.ts)}: ${n==null?'tanpa sampel':Math.round(n*100)+'% online'}"></i>`;
    }).join('');
    return `<div class="card hist">
      <div class="row"><span class="dot ${h.online?'on':''}"></span><span class="name">${esc(h.label)}</span>
        <span class="pill" style="margin-left:auto">${up.toFixed(1)}% up</span></div>
      <div class="meta">RTT rata-rata ${avg!=null?avg.toFixed(1)+' ms':'—'} · ${Math.round((data.bucket||0)/60)} menit/bucket</div>
      ${rttChart(series)}
      <div class="uptime">${bar}</div>
    </div>`;
  });
  $('#history').innerHTML = parts.join('') || '<div class="card num">belum ada sampel</div>';
  $('#histMsg').textContent = `${data.hours} jam · ${Math.round((data.bucket||0)/60)} menit/bucket`;
  $('#histRangeLabel').textContent = data.hours > 24 ? '7 hari' : '24 jam';
}

async function loadHistory(){
  if (loadingHistory || stopped) return;
  loadingHistory = true;
  $('#histMsg').textContent = 'memuat…';
  try{
    const r = await fetch('/api/history?hours='+historyHours, {headers:H()});
    if (r.status === 401) {
      localStorage.removeItem('wol_token'); token=''; stopped=true; clearTimeout(timer);
      showLogin('sesi berakhir'); return;
    }
    if (!r.ok) throw new Error('HTTP '+r.status);
    renderHistory(await r.json());
  }catch(e){
    $('#histMsg').textContent = 'gagal: '+e.message;
  }finally{
    loadingHistory = false;
  }
}

function render(d){
  lastSnap = d;
  const alerts = d.alerts || [];
  $('#pAlerts').classList.toggle('hidden', !alerts.length);
  $('#pAlerts').textContent = alerts.length ? alerts.length+' alert' : '';
  $('#alertBox').style.display = alerts.length ? 'grid' : 'none';
  $('#alertBox').innerHTML = alerts.map(a=>`<div class="alert ${a.level==='warning'?'warn':''}">
    <b>${esc(a.text)}</b><span>${fmtAge((d.server_time||Date.now()/1000)-a.since)}</span></div>`).join('');

  if (!d.local) {
    $('#login').style.display='none'; $('#app').style.display='block';
    $('#pNow').textContent = 'sampling pertama…'; $('#pAge').textContent = '';
    return;
  }
  $('#login').style.display='none'; $('#app').style.display='block';
  const L = d.local, hosts = d.hosts || [], services = d.services || [], P = d.pihole;
  const online = hosts.filter(h=>h.online).length;
  $('#nodeName').textContent = L.hostname || 'armbian';
  $('#pNow').textContent = fmtTime(d.ts);
  $('#pAge').textContent = 'sampel '+fmtAge(d.sample_age_s)+' lalu';
  $('#schTz').textContent = 'waktu server' + (d.server_tz ? ' ('+d.server_tz+')' : '');
  $('#pUp').innerHTML = 'uptime <b>'+esc(fmtUp(L.uptime_s))+'</b>';
  $('#pHosts').innerHTML = 'host online <b>'+online+'/'+hosts.length+'</b>';

  $('#tiles').innerHTML = [
    tile('Load', (L.load||[]).map(x=>Number(x).toFixed(2)).join(' / ') || '—', '1/5/15m'),
    tile('RAM', L.mem_used_mb!=null?L.mem_used_mb+' MB':'—', 'dari '+(L.mem_total_mb??'—')+' MB', L.mem_used_pct),
    tile('Disk', (L.disk_free_gb??'—')+' GB', 'sisa dari '+(L.disk_total_gb??'—')+' GB', L.disk_used_pct),
    tile('Inode', (L.inode_used_pct??'—')+'%', 'terpakai', L.inode_used_pct),
    tile('Suhu', L.temp_c!=null?L.temp_c+'°C':'—', 'thermal'),
    tile('Systemd', L.failed_units??'—', L.reboot_required?'reboot tertunda':'unit gagal'),
    tile('Docker', L.docker_running??'—', ((L.containers||[]).length)+' container'),
    tile('eMMC', L.mmc?.life_a || '—', (L.mmc?('terpakai · pre-EOL '+(L.mmc.eol||'?')):'') + (L.io_errors!=null?' · I/O err '+L.io_errors:'')),
  ].join('');

  const gh = $('#hosts'); gh.innerHTML=''; hosts.forEach(h=>gh.appendChild(hostCard(h)));

  $('#services').innerHTML = services.map(s=>`<div class="card svc">
    <div class="row"><span class="dot ${s.ok?'on':''}"></span><span class="name">${esc(s.name)}</span>
      <span class="pill" style="margin-left:auto">${s.rtt!=null?Number(s.rtt).toFixed(1)+' ms':(s.ms!=null?Number(s.ms).toFixed(0)+' ms':'')}</span></div>
    <div class="meta">${esc(s.detail||'')}</div>
    <div class="sfoot"><span class="tag ${s.ok?'ok':'bad'}">${s.ok?'up':'down'}</span>
      <span class="num">${s.uptime24!=null?s.uptime24+'% 24h':''}</span></div>
  </div>`).join('') || '<div class="card num">belum ada check</div>';

  const cs = L.containers || [];
  if (!L.docker_ok) $('#docker').innerHTML = '<div class="num">Docker tidak tersedia</div>';
  else if (!cs.length) $('#docker').innerHTML = '<div class="num">tidak ada container</div>';
  else $('#docker').innerHTML = `<table><thead><tr><th>Nama</th><th>State</th><th>Status</th><th>Image</th></tr></thead><tbody>
    ${cs.map(c=>`<tr><td>${esc(c.name)}</td><td><span class="tag ${c.state==='running'?'ok':'bad'}">${esc(c.state)}</span></td>
      <td class="detail">${esc(c.status||'')}</td><td class="detail">${esc(c.image||'')}</td></tr>`).join('')}
  </tbody></table>`;

  if (P) {
    $('#phMeta').textContent = ' · hari ini' + (P.gravity_age_s!=null?' · gravity '+fmtAge(P.gravity_age_s)+' lalu':'');
    $('#pihole').innerHTML = [
      tile('Query', P.total ?? '—', 'hari ini'),
      tile('Diblokir', P.blocked ?? '—', (P.percent!=null?P.percent+'%':''), P.percent),
      tile('Domain unik', P.domains ?? '—', ''),
      tile('Cached / forward', (P.cached ?? '—')+' / '+(P.forwarded ?? '—'), ''),
      tile('Clients aktif', P.clients_active ?? '—', ''),
      tile('Gravity', fmtAge(P.gravity_age_s), 'blocklist'),
    ].join('');
    const hist = P.history || [];
    const mx = Math.max(...hist.map(p=>Number(p.total)||0), 1);
    const qb = hist.map(p=>{
      const total = Number(p.total)||0, blocked = Number(p.blocked)||0;
      const h = Math.max(1, total/mx*100);
      const b = total ? blocked/total*100 : 0;
      return `<i style="height:${h}%" title="${fmtTime(p.ts)} · ${total} query · ${blocked} blocked"><b style="height:${b}%"></b></i>`;
    }).join('');
    $('#phExtra').innerHTML = `
      <div class="card"><div class="k">Query 24 jam</div><div class="qbars">${qb || '<span class="num">—</span>'}</div>
        <div class="metricline"><span>${hist.length?fmtTime(hist[0].ts)+' → '+fmtTime(hist[hist.length-1].ts):'—'}</span><span>${hist.reduce((a,p)=>a+(Number(p.total)||0),0)} query</span></div></div>
      <div class="card"><div class="k">Top diblokir / klien</div>
        <div class="k" style="margin-top:8px">Diblokir</div>
        <div class="meta" style="margin:4px 0 0">
          ${(P.top_blocked||[]).map(t=>`<div>${esc(t.domain)} <span class="chip">${esc(t.count)}</span></div>`).join('') || '<span class="num">—</span>'}
        </div>
        <div class="k" style="margin-top:10px">Klien</div>
        <div class="meta" style="margin:4px 0 0">
          ${(P.top_clients||[]).map(t=>`<div>${esc(t.name||t.ip)} <span class="chip">${esc(t.count)}</span></div>`).join('') || '<span class="num">—</span>'}
        </div></div>`;
  } else {
    $('#phMeta').textContent = '';
    $('#pihole').innerHTML = tile('Pi-hole', 'tidak tersedia', '');
    $('#phExtra').innerHTML = '';
  }

  syncHostOptions(hosts);
  renderSchedules(d);

  const tb = $('#events');
  tb.innerHTML = (d.events||[]).length
    ? d.events.map(e=>`<tr><td class="num">${fmtTime(e.ts)}</td><td>${esc(e.action)}</td>
        <td>${esc(e.host)}</td><td><span class="tag ${e.ok?'ok':'bad'}">${e.ok?'ok':'gagal'}</span></td>
        <td class="detail">${esc(e.detail||'')}</td></tr>`).join('')
    : '<tr><td colspan="5" class="num">belum ada aktivitas</td></tr>';

  if (!historyLoaded) { historyLoaded = true; loadHistory(); }
}

async function refresh(){
  if (loading || stopped) return;
  loading = true;
  const ctl = new AbortController();
  const abort = setTimeout(()=>ctl.abort(), 15000);
  try{
    const r = await fetch('/api/overview', {headers:H(), signal:ctl.signal});
    if (r.status === 401) {
      const had = !!token;
      localStorage.removeItem('wol_token'); token=''; stopped=true; clearTimeout(timer);
      showLogin(had ? 'token salah' : 'butuh token');
      return;
    }
    if (!r.ok) throw new Error('HTTP '+r.status);
    render(await r.json());
  }catch(e){
    if (e.name !== 'AbortError') $('#pNow').textContent = 'error: '+e.message;
  }finally{
    clearTimeout(abort);
    loading = false;
    if (!stopped) {
      clearTimeout(timer);
      timer = setTimeout(refresh, document.hidden ? 15000 : 5000);
    }
  }
}

function boot(){
  stopped = false;
  clearTimeout(timer);
  refresh();
}

$('#schAdd').onclick = addSchedule;
$('#hist24').onclick = () => { historyHours=24; $('#hist24').classList.add('active'); $('#hist7d').classList.remove('active'); loadHistory(); };
$('#hist7d').onclick = () => { historyHours=168; $('#hist7d').classList.add('active'); $('#hist24').classList.remove('active'); loadHistory(); };
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !stopped) { clearTimeout(timer); timer = setTimeout(refresh, 0); }
});
setInterval(() => { if (!stopped && !document.hidden && historyLoaded) loadHistory(); }, 60000);

boot();
</script></div></body></html>
"""


@app.get("/")
def index():
    return Response(PAGE, mimetype="text/html")


if __name__ == "__main__":
    cfg = load_config()
    ensure_db()
    start_monitor()
    app.logger.info("wol-server v4.0 on %s:%s", cfg.get("bind", "0.0.0.0"), cfg.get("port", 5000))
    app.run(host=cfg.get("bind", "0.0.0.0"), port=int(cfg.get("port", 5000)), threaded=True)
