"""Host, service, local controller, Pi-hole collectors, WoL/SSH actions, and sampler."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from wol_server.core.config import find_host, get_env_settings, load_config
from wol_server.services.alerts import (
    active_alerts,
    clear_alert,
    days_match,
    evaluate_alerts,
    set_alert,
)
from wol_server.storage.db import (
    ensure_db,
    host_bars,
    host_tail,
    host_uptime,
    list_schedules,
    mark_schedule_run,
    prune_samples,
    record_sample,
    service_uptime,
    set_expected_off,
)
from wol_server.storage.events import log_event

SLEEP_WIN = (
    'powershell -NoProfile -Command "Start-Process powershell '
    "-ArgumentList '-NoProfile','-WindowStyle','Hidden','-Command',"
    "'Start-Sleep -Seconds 3; Add-Type -AssemblyName System.Windows.Forms; "
    "[System.Windows.Forms.Application]::SetSuspendState([System.Windows.Forms.PowerState]::Suspend,$false,$false)' "
    '-WindowStyle Hidden"'
)
SLEEP_LINUX = "sudo systemctl --no-block suspend"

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

_cache: dict[str, tuple[float, Any]] = {}
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="probe")
_snapshot: dict[str, Any] = {}
_snapshot_lock = threading.Lock()
_sample_now = threading.Event()
_first_sample = threading.Event()
_stop_monitor = threading.Event()
_monitor_thread: threading.Thread | None = None
_last_prune = 0.0


def cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.monotonic(), val)
    return val


def sh(cmd: str | list[str], timeout: int = 6) -> str | None:
    try:
        r = subprocess.run(
            cmd,
            shell=isinstance(cmd, str),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def ping_rtt(ip: str, timeout: int = 1) -> float | None:
    try:
        r = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), ip],
            capture_output=True,
            text=True,
            timeout=timeout + 2,
        )
        if r.returncode != 0:
            return None
        match = re.search(r"time[=<]([\d.]+)\s*ms", r.stdout)
        return round(float(match.group(1)), 1) if match else 0.0
    except Exception:
        return None


def tcp_open(ip: str, port: int | None, timeout: float = 1.0) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def ssh_exec(host: dict[str, Any], cmd: str, timeout: int = 8) -> tuple[bool, str]:
    user = host.get("ssh_user")
    if not user:
        return False, "ssh_user kosong"
    ssh_key = get_env_settings()["ssh_key"]
    args = [
        "ssh",
        "-i",
        ssh_key,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "ConnectTimeout=4",
        "-o",
        "LogLevel=ERROR",
        "-p",
        str(host.get("ssh_port", 22)),
        f"{user}@{host['ip']}",
        cmd,
    ]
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


def send_magic_packet(mac: str, broadcasts: list[str]) -> int:
    payload = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16
    sent = 0
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for bcast in broadcasts:
            for port in (9, 7):
                try:
                    s.sendto(payload, (bcast, port))
                    sent += 1
                except Exception:
                    pass
    finally:
        s.close()
    return sent


def metrics_cmd(host: dict[str, Any]) -> str:
    if host.get("metrics_cmd"):
        return str(host["metrics_cmd"])
    if str(host.get("os", "")).lower().startswith("win"):
        return WIN_METRICS_CMD
    return LINUX_METRICS_CMD


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_metrics(host: dict[str, Any], raw: str) -> dict[str, Any] | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if str(host.get("os", "")).lower().startswith("win"):
        try:
            d = json.loads(raw)
        except Exception:
            return None
        m: dict[str, Any] = {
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
                    m["top"].append({"cpu": round(_num(parts[0]) or 0, 1), "name": parts[1].strip()[:40]})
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


def docker_containers() -> list[dict[str, Any]] | None:
    raw = sh("docker ps -a --format '{{json .}}'", timeout=6)
    if raw is None:
        return None
    out: list[dict[str, Any]] = []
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


def mmc_health() -> dict[str, Any] | None:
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

    def hexval(pattern: str) -> int | None:
        match = re.search(pattern, out)
        return int(match.group(1), 16) if match else None

    life_a = hexval(r"DEVICE_LIFE_TIME_EST_TYP_A\]:\s*0x([0-9a-fA-F]+)")
    life_b = hexval(r"DEVICE_LIFE_TIME_EST_TYP_B\]:\s*0x([0-9a-fA-F]+)")
    eol = hexval(r"PRE_EOL_INFO\]:\s*0x([0-9a-fA-F]+)")

    def life(n: int | None) -> str | None:
        if n is None or n == 0:
            return None
        if n >= 0x0B:
            return ">100%"
        return f"{(n - 1) * 10}-{n * 10}%"

    return {
        "device": dev,
        "life_a": life(life_a),
        "life_b": life(life_b),
        "eol_code": eol,
        "eol": {0x01: "normal", 0x02: "warning", 0x03: "urgent"}.get(eol),
    }


def local_stats(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    mods = cfg.get("modules") or {}
    docker_enabled = (mods.get("docker") or {}).get("enabled", True)
    mmc_enabled = (mods.get("mmc") or {}).get("enabled", True)

    load = os.getloadavg()
    mem: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for ln in fh:
                k, v = ln.split(":", 1)
                mem[k] = int(v.split()[0]) // 1024
    except Exception:
        pass
    st = os.statvfs("/")
    disk_total = round(st.f_blocks * st.f_frsize / (1024**3), 1)
    disk_free = round(st.f_bavail * st.f_frsize / (1024**3), 1)
    inode_pct = None
    if st.f_files:
        inode_pct = round(100 * (st.f_files - st.f_ffree) / st.f_files)
    temp = None
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", encoding="utf-8") as fh:
            temp = round(int(fh.read().strip()) / 1000, 1)
    except Exception:
        pass
    uptime_s = None
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:
            uptime_s = int(float(fh.read().split()[0]))
    except Exception:
        pass
    failed = sh("systemctl --failed --no-legend --plain 2>/dev/null | wc -l")
    io_errors = sh("dmesg --level=err,crit 2>/dev/null | grep -ciE 'mmc|i/o error'")
    containers = docker_containers() if docker_enabled else []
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
        "mem_used_pct": round(100 * (mem_total - mem_avail) / mem_total)
        if mem_total and mem_avail is not None
        else None,
        "disk_total_gb": disk_total,
        "disk_free_gb": disk_free,
        "disk_used_pct": round(100 * (disk_total - disk_free) / disk_total) if disk_total else None,
        "inode_used_pct": inode_pct,
        "temp_c": temp,
        "failed_units": int(failed.strip()) if failed and failed.strip().isdigit() else None,
        "reboot_required": os.path.exists("/var/run/reboot-required")
        or os.path.exists("/run/reboot-required"),
        "io_errors": int(io_errors.strip()) if io_errors and io_errors.strip().isdigit() else None,
        "mmc": mmc_health() if mmc_enabled else None,
        "docker_ok": (containers is not None) if docker_enabled else False,
        "containers": containers or [],
        "docker_running": str(sum(1 for c in (containers or []) if c.get("state") == "running")),
    }


def pihole_stats(cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    cfg = cfg or load_config()
    pihole_cfg = (cfg.get("modules") or {}).get("pihole") or {}
    if not pihole_cfg.get("enabled", True):
        return None
    api_url = str(pihole_cfg.get("api_url") or "http://127.0.0.1:8089/api").rstrip("/")

    def fetch() -> dict[str, Any] | None:
        raw = sh(["curl", "-s", "-m", "3", f"{api_url}/stats/summary"])
        if not raw:
            return None
        try:
            d = json.loads(raw)
        except Exception:
            return None
        q = d.get("queries", {})
        g = d.get("gravity", {})
        out: dict[str, Any] = {
            "total": q.get("total"),
            "blocked": q.get("blocked"),
            "percent": round(q.get("percent_blocked", 0), 2),
            "domains": q.get("unique_domains"),
            "cached": q.get("cached"),
            "forwarded": q.get("forwarded"),
            "clients_active": (d.get("clients") or {}).get("active"),
            "gravity_age_s": (
                int(time.time()) - int(g["last_update"]) if g.get("last_update") else None
            ),
        }
        top = sh(["curl", "-s", "-m", "3", f"{api_url}/stats/top_domains?blocked=true&count=5"])
        if top:
            try:
                items = json.loads(top).get("domains", [])
                out["top_blocked"] = [
                    {"domain": i.get("domain"), "count": i.get("count")} for i in items
                ][:5]
            except Exception:
                pass
        clients = sh(["curl", "-s", "-m", "3", f"{api_url}/stats/top_clients?count=5"])
        if clients:
            try:
                items = json.loads(clients).get("clients", [])
                out["top_clients"] = [
                    {"ip": i.get("ip"), "name": i.get("name"), "count": i.get("count")}
                    for i in items
                ][:5]
            except Exception:
                pass
        hist = sh(["curl", "-s", "-m", "3", f"{api_url}/history?length=144"])
        if hist:
            try:
                points = json.loads(hist).get("history", [])
                out["history"] = [
                    {
                        "ts": p.get("timestamp"),
                        "total": p.get("total", 0),
                        "blocked": p.get("blocked", 0),
                    }
                    for p in points
                ]
            except Exception:
                pass
        return out

    return cached(f"pihole:{api_url}", 20, fetch)


def fmt_age(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    sec = int(max(0, seconds))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m"
    if sec < 86400:
        return f"{sec // 3600}j {sec % 3600 // 60}m"
    return f"{sec // 86400}h {sec % 86400 // 3600}j"


def default_checks(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    pihole_url = str(
        (cfg.get("modules") or {}).get("pihole", {}).get("api_url") or "http://127.0.0.1:8089/api"
    ).rstrip("/")
    return [
        {"name": "Pi-hole API", "type": "http", "url": f"{pihole_url}/stats/summary"},
        {"name": "Docker", "type": "cmd", "cmd": "docker info --format '{{.ServerVersion}}'"},
        {"name": "Tailscale", "type": "tailscale"},
        {"name": "WAN", "type": "wan", "host": "1.1.1.1", "count": 5},
        {"name": "DNS", "type": "dns", "host": "cloudflare.com"},
    ]


def service_checks(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    mods = cfg.get("modules") or {}
    checks: dict[str, dict[str, Any]] = {c["name"]: dict(c) for c in default_checks(cfg)}
    if not (mods.get("pihole") or {}).get("enabled", True):
        checks.pop("Pi-hole API", None)
    if not (mods.get("docker") or {}).get("enabled", True):
        checks.pop("Docker", None)
    for c in cfg.get("checks") or []:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        name = c["name"]
        if c.get("enabled") is False:
            checks.pop(name, None)
            continue
        if name in checks:
            merged = dict(checks[name])
            merged.update(c)
            checks[name] = merged
        else:
            checks[name] = dict(c)
    return list(checks.values())


def _http_check(url: str, timeout: int = 4) -> tuple[bool, str, float]:
    start = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "wol-server/5"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code = r.status
            r.read(64)
        return code < 400, f"HTTP {code}", round((time.monotonic() - start) * 1000, 1)
    except Exception as e:
        return False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)


def _wan_check(host: str, count: int = 5) -> tuple[bool, str, float | None, float | None, float]:
    start = time.monotonic()
    try:
        r = subprocess.run(
            ["ping", "-c", str(count), "-i", "0.2", "-W", "1", host],
            capture_output=True,
            text=True,
            timeout=count + 4,
        )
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


def _dns_check(host: str, timeout: int = 3) -> tuple[bool, str, float]:
    start = time.monotonic()
    try:
        r = subprocess.run(["getent", "hosts", host], capture_output=True, text=True, timeout=timeout)
        lines = (r.stdout or "").strip().splitlines()
        ok = r.returncode == 0 and bool(lines)
        return ok, (lines[0][:120] if lines else "tidak resolve"), round((time.monotonic() - start) * 1000, 1)
    except Exception as e:
        return False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)


def _tailscale_check() -> tuple[bool, str, float]:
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


def run_check(c: dict[str, Any]) -> dict[str, Any]:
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
            ok, detail, rtt, _loss, ms = _wan_check(c.get("host", "1.1.1.1"), int(c.get("count", 5)))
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
            ok, detail, ms = False, f"tipe {typ} tidak dikenal", 0.0
    except Exception as e:
        ok, detail, ms = False, str(e)[:120], round((time.monotonic() - start) * 1000, 1)
    return {"name": name, "type": typ, "ok": bool(ok), "ms": ms, "rtt": rtt, "detail": detail}


def liveness_ports(host: dict[str, Any]) -> list[int]:
    ports: list[int] = []
    for key in ("tcp_port", "ssh_port"):
        try:
            port = int(host.get(key))
        except (TypeError, ValueError):
            continue
        if port and port not in ports:
            ports.append(port)
    return ports


def host_tcp_reachable(host: dict[str, Any]) -> bool:
    return any(tcp_open(host["ip"], port) for port in liveness_ports(host))


def is_online(host: dict[str, Any]) -> bool:
    if ping_rtt(host["ip"]) is not None:
        return True
    return host_tcp_reachable(host)


def probe_host(h: dict[str, Any]) -> dict[str, Any]:
    rtt = ping_rtt(h["ip"])
    online = rtt is not None
    if not online:
        online = host_tcp_reachable(h)
    info: dict[str, Any] = {
        "name": h["name"],
        "label": h.get("label", h["name"]),
        "ip": h["ip"],
        "mac": h["mac"],
        "online": online,
        "allow_power": h.get("allow_power", False),
        "rtt": rtt,
        "metrics": None,
        "metrics_ts": None,
        "ssh_ok": None,
        "ssh_error": None,
        "probe": None,
    }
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


def power_action(host: dict[str, Any], action: str, source: str = "") -> tuple[bool, str]:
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
        set_alert(
            f"power:{host['name']}:{action}",
            f"{action} {label} gagal: {detail or 'ssh gagal'}",
            "error",
        )
    trigger_sample()
    return ok, out


def run_due_schedules(cfg: dict[str, Any], now: datetime | None = None) -> None:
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
        host = find_host(s["host"], cfg)
        if not host:
            set_alert(f"sched:{s['id']}", f"Jadwal host {s['host']} tidak ada", "error")
            continue
        action = s["action"]
        if action == "wake":
            if not is_online(host):
                default_bcasts = get_env_settings()["default_broadcasts"]
                packets = send_magic_packet(
                    host["mac"], host.get("broadcasts") or default_bcasts
                )
                log_event("wake", host["name"], bool(packets), f"jadwal · {packets} paket")
                if packets:
                    clear_alert(f"wake:{host['name']}")
                    clear_alert(f"sched:{s['id']}")
                else:
                    set_alert(
                        f"wake:{host['name']}",
                        f"Wake {host.get('label', host['name'])} gagal (jadwal)",
                        "error",
                    )
                trigger_sample()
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
            trigger_sample()


def host_history_fields(h: dict[str, Any]) -> dict[str, Any]:
    name = h["name"]
    h["rtt_tail"] = host_tail(name)
    h["uptime24"] = host_uptime(name)
    h["bars24"] = host_bars(name)
    return h


def sample_once() -> dict[str, Any]:
    global _last_prune, _snapshot
    cfg = load_config()
    started = time.time()
    run_due_schedules(cfg)
    checks = service_checks(cfg)
    f_hosts = [(h, _pool.submit(probe_host, h)) for h in cfg["hosts"]]
    f_checks = [(c, _pool.submit(run_check, c)) for c in checks]
    f_local = _pool.submit(local_stats, cfg)
    f_pihole = _pool.submit(pihole_stats, cfg)

    hosts: list[dict[str, Any]] = []
    for h, fut in f_hosts:
        try:
            hosts.append(host_history_fields(fut.result()))
        except Exception as e:
            hosts.append({
                "name": h["name"],
                "label": h.get("label", h["name"]),
                "ip": h.get("ip"),
                "mac": h.get("mac"),
                "online": False,
                "allow_power": h.get("allow_power", False),
                "rtt": None,
                "metrics": None,
                "ssh_ok": None,
                "ssh_error": str(e)[:160],
                "probe": None,
                "metrics_ts": None,
                "rtt_tail": [],
                "uptime24": None,
                "bars24": [None] * 96,
            })

    services: list[dict[str, Any]] = []
    for c, fut in f_checks:
        try:
            s = fut.result()
        except Exception as e:
            s = {
                "name": c.get("name"),
                "type": c.get("type"),
                "ok": False,
                "ms": None,
                "rtt": None,
                "detail": str(e)[:120],
            }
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
        record_sample(
            "host",
            h["name"],
            h["online"],
            h.get("rtt"),
            {"metrics": h.get("metrics"), "ssh_ok": h.get("ssh_ok"), "ssh_error": h.get("ssh_error")},
        )
    for s in services:
        record_sample(
            "service",
            s["name"],
            s["ok"],
            s.get("rtt"),
            {"detail": s.get("detail"), "type": s.get("type")},
        )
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


def get_snapshot() -> dict[str, Any]:
    with _snapshot_lock:
        return dict(_snapshot) if _snapshot else {}


def wait_first_sample(timeout: float = 2.0) -> None:
    _first_sample.wait(timeout)


def trigger_sample() -> None:
    _sample_now.set()


def _monitor_loop() -> None:
    while not _stop_monitor.is_set():
        started = time.monotonic()
        try:
            sample_once()
        except Exception as e:
            print("monitor error:", str(e)[:200], flush=True)
        interval = get_env_settings()["sample_interval"]
        delay = max(5.0, interval - (time.monotonic() - started))
        _sample_now.wait(delay)
        _sample_now.clear()


def start_monitor() -> None:
    global _monitor_thread
    ensure_db()
    _stop_monitor.clear()
    if _monitor_thread and _monitor_thread.is_alive():
        return
    _monitor_thread = threading.Thread(target=_monitor_loop, daemon=True, name="monitor")
    _monitor_thread.start()


def stop_monitor() -> None:
    _stop_monitor.set()
    _sample_now.set()
