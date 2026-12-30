"""Prometheus text exposition formatter."""
from __future__ import annotations

from typing import Any


def prometheus_metrics(snap: dict[str, Any] | None) -> str:
    snap = snap or {}
    lines: list[str] = []

    def add(name: str, typ: str, help_text: str) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {typ}")

    def label(v: Any) -> str:
        return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    hosts = snap.get("hosts", [])
    add("wol_host_online", "gauge", "Host reachable via ICMP or TCP")
    for h in hosts:
        lines.append(
            f'wol_host_online{{host="{label(h.get("name", ""))}"}} {1 if h.get("online") else 0}'
        )
    add("wol_host_rtt_ms", "gauge", "ICMP round-trip time in milliseconds")
    for h in hosts:
        if h.get("rtt") is not None:
            lines.append(f'wol_host_rtt_ms{{host="{label(h.get("name", ""))}"}} {h["rtt"]}')
    add(
        "wol_host_metric",
        "gauge",
        "Host metric by name (load1,cpu_pct,mem_used_pct,disk_used_pct,temp_c,uptime_s)",
    )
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
        lines.append(
            f'wol_service_up{{service="{label(s.get("name", ""))}"}} {1 if s.get("ok") else 0}'
        )
    add("wol_service_latency_ms", "gauge", "Service latency in milliseconds")
    for s in snap.get("services", []):
        v = s.get("rtt") if s.get("rtt") is not None else s.get("ms")
        if v is not None:
            lines.append(f'wol_service_latency_ms{{service="{label(s.get("name", ""))}"}} {v}')

    add("wol_active_alerts", "gauge", "Number of active alerts")
    lines.append(f'wol_active_alerts {len(snap.get("alerts", []))}')

    loc = snap.get("local") or {}
    add("wol_local_metric", "gauge", "Controller metric by name")
    for key, v in (
        ("load1", (loc.get("load") or [None])[0]),
        ("mem_used_pct", loc.get("mem_used_pct")),
        ("disk_used_pct", loc.get("disk_used_pct")),
        ("inode_used_pct", loc.get("inode_used_pct")),
        ("temp_c", loc.get("temp_c")),
        ("uptime_s", loc.get("uptime_s")),
    ):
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
