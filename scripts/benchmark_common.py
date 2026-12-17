"""Hàm dùng chung cho chạy đo tự động Kịch bản 1 và Kịch bản 2."""
import asyncio
import csv
import json
import time
from datetime import datetime
from typing import List, Optional

import httpx
import psutil

from app.config import ADMIN_LOCAL_URL, LOGS_DIR, RESULTS_DIR
from scripts.report_builder import build_html_report


def read_pid(name: str) -> Optional[int]:
    p = LOGS_DIR / f"{name}.pid"
    if not p.exists():
        return None
    try:
        return int(p.read_text(encoding="utf-8").strip())
    except ValueError:
        return None


def _collect_process_tree(pid: Optional[int]) -> List[psutil.Process]:
    if not pid or not psutil.pid_exists(pid):
        return []
    try:
        root = psutil.Process(pid)
        tree = [root] + root.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return []
    for p in tree:
        try:
            p.cpu_percent(interval=None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return tree


async def sample_resources(duration: int, origin_pid: Optional[int], proxy_pid: Optional[int]) -> dict:
    procs = {}
    for label, pid in [("origin", origin_pid), ("proxy", proxy_pid)]:
        tree = _collect_process_tree(pid)
        if tree:
            procs[label] = tree

    cpu_samples = {k: [] for k in procs}
    ram_samples = {k: [] for k in procs}
    logical_cpus = psutil.cpu_count(logical=True) or 1

    end_time = time.monotonic() + duration
    while time.monotonic() < end_time:
        await asyncio.sleep(1.0)
        for k, tree in procs.items():
            total_cpu = 0.0
            total_ram = 0.0
            for p in tree:
                try:
                    total_cpu += p.cpu_percent(interval=None)
                    total_ram += p.memory_info().rss / (1024 * 1024)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            cpu_samples[k].append(total_cpu / logical_cpus)
            ram_samples[k].append(total_ram)

    out = {}
    for k in ["origin", "proxy"]:
        c_list = cpu_samples.get(k, [])
        r_list = ram_samples.get(k, [])
        out[f"{k}_cpu_avg_pct"] = round(sum(c_list) / len(c_list), 2) if c_list else 0.0
        out[f"{k}_cpu_max_pct"] = round(max(c_list), 2) if c_list else 0.0
        out[f"{k}_ram_avg_mb"] = round(sum(r_list) / len(r_list), 1) if r_list else 0.0
    return out


async def set_proxy_defense(mode: str) -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.post(f"{ADMIN_LOCAL_URL}/_admin/defense?mode={mode}")
        r.raise_for_status()
        await client.post(f"{ADMIN_LOCAL_URL}/_admin/reset-stats")


async def calibrate_proxy_baseline(search_rps: float, unique_ips: int) -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.post(
            f"{ADMIN_LOCAL_URL}/_admin/baseline",
            params={"search_rps": search_rps, "unique_search_ips": unique_ips},
        )
        r.raise_for_status()


async def get_proxy_stats() -> dict:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(f"{ADMIN_LOCAL_URL}/_admin/stats")
        r.raise_for_status()
        return r.json()


def save_and_print_results(prefix: str, title: str, subtitle: str, rows: List[dict]) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = RESULTS_DIR / f"{prefix}_benchmark_{ts}.json"
    csv_path = RESULTS_DIR / f"{prefix}_summary_{ts}.csv"
    html_path = RESULTS_DIR / f"{prefix}_report_{ts}.html"

    json_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    build_html_report(title, subtitle, rows, html_path)

    print(f"\n================ {title} ================")
    header = (
        f"{'Pha':<20} | {'OK%':>6} | {'SrchOK':>6} | {'p50ms':>6} | {'p95ms':>7} "
        f"| {'429':>5} | {'503':>5} | {'403':>5} | {'Cache':>5} | {'CPU Orig':>8}"
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['phase']:<20} | {r['legit_ok_pct']:>6.1f} | {r['legit_search_ok_pct']:>6.1f} "
            f"| {r['legit_p50_ms']:>6.1f} | {r['legit_p95_ms']:>7.1f} "
            f"| {r['proxy_429']:>5} | {r['proxy_503']:>5} | {r['proxy_403']:>5} "
            f"| {r['proxy_cache_hit']:>5} | {r['origin_cpu_avg_pct']:>7.1f}%"
        )
    print(f"\n[SAVED] CSV  : {csv_path}")
    print(f"[SAVED] JSON : {json_path}")
    print(f"[SAVED] HTML : {html_path}  (mo bang trinh duyet de xem bieu do)")
