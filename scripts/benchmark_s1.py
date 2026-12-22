"""
Đo định lượng tự động 3 pha cho Kịch bản 1 <-> Phòng ngự 1:
  1_Baseline        (OFF, không tấn công)
  2_Under_Attack_S1 (OFF, High-Rate Distributed HTTP Flood nhiều bot IP)
  3_Mitigated_L1    (L1 , High-Rate Distributed HTTP Flood -> chặn bằng Rate Limit + Cache + Concurrency)
"""
import argparse
import asyncio

from app.config import PROXY_LOCAL_URL
from scripts.attack_s1_http_flood import run_attack_s1
from scripts.benchmark_common import (
    get_proxy_stats,
    read_pid,
    sample_resources,
    save_and_print_results,
    set_proxy_defense,
)
from scripts.legit_probe import run_probe


async def run_s1_suite(duration: int, legit_rps: float, attack_concurrency: int, num_bots: int = 6) -> None:
    origin_pid = read_pid("origin")
    proxy_pid = read_pid("proxy")

    phases = [
        ("1_Baseline", "off", False),
        ("2_Under_Attack_S1", "off", True),
        ("3_Mitigated_L1", "l1", True),
    ]

    rows = []
    for phase_name, mode, with_attack in phases:
        attack_desc = f"True ({num_bots} IP, C={attack_concurrency})" if with_attack else "False"
        print(f"\n=== Dang chay {phase_name} (Mode={mode.upper()}, Attack={attack_desc}, {duration}s) ===")
        await set_proxy_defense(mode)
        await asyncio.sleep(1.0)

        tasks = [
            asyncio.create_task(run_probe(PROXY_LOCAL_URL, duration, legit_rps, "10.0.1.10")),
            asyncio.create_task(sample_resources(duration, origin_pid, proxy_pid)),
        ]
        if with_attack:
            tasks.append(
                asyncio.create_task(
                    run_attack_s1(PROXY_LOCAL_URL, duration, attack_concurrency, num_bots=num_bots)
                )
            )

        done = await asyncio.gather(*tasks)
        legit_res, res_metrics = done[0], done[1]
        attack_res = done[2] if with_attack else None
        pstats = await get_proxy_stats()

        row = {
            "phase": phase_name,
            "defense_mode": mode.upper(),
            "legit_total": legit_res["total_requests"],
            "legit_ok_pct": legit_res["success_rate_pct"],
            "legit_search_ok_pct": legit_res["search_ok_pct"],
            "legit_p50_ms": legit_res["p50_ms"],
            "legit_p95_ms": legit_res["p95_ms"],
            "attack_sent": attack_res["total_sent"] if attack_res else 0,
            "attack_rps": attack_res["attack_rps"] if attack_res else 0.0,
            "proxy_200": pstats["status_counts"].get("200", 0),
            "proxy_429": pstats["status_counts"].get("429", 0),
            "proxy_503": pstats["status_counts"].get("503", 0),
            "proxy_403": pstats["status_counts"].get("403", 0),
            "proxy_504": pstats["status_counts"].get("504", 0),
            "proxy_cache_hit": pstats["action_counts"].get("cache_hit", 0),
            "origin_cpu_avg_pct": res_metrics["origin_cpu_avg_pct"],
            "origin_ram_avg_mb": res_metrics["origin_ram_avg_mb"],
            "proxy_cpu_avg_pct": res_metrics["proxy_cpu_avg_pct"],
        }
        rows.append(row)
        print(
            f"  -> Legit OK: {row['legit_ok_pct']}% | Search OK: {row['legit_search_ok_pct']}% | p95: {row['legit_p95_ms']}ms "
            f"| 429: {row['proxy_429']} | 503: {row['proxy_503']} | Cache: {row['proxy_cache_hit']} | Origin CPU: {row['origin_cpu_avg_pct']}%"
        )
        await asyncio.sleep(2.0)

    save_and_print_results(
        prefix="s1",
        title="KET QUA THUC NGHIEM KICH BAN 1 (HTTP FLOOD - PHONG NGU 1)",
        subtitle=f"High-Rate Distributed HTTP Flood | Duration={duration}s/pha | Legit={legit_rps} req/s | Botnet={num_bots} IP | Concurrency={attack_concurrency}",
        rows=rows,
    )


def main():
    parser = argparse.ArgumentParser(description="Chay do 3 pha Kich ban 1 (High-Rate Distributed HTTP Flood)")
    parser.add_argument("--duration", type=int, default=20)
    parser.add_argument("--legit-rps", type=float, default=3.0)
    parser.add_argument("--attack-concurrency", type=int, default=60)
    parser.add_argument("--bots", type=int, default=6, help="So nguon IP bot gia lap (dai 10.10.0.1..10.10.0.N)")
    args = parser.parse_args()
    if args.bots < 1:
        parser.error("--bots phai >= 1")
    asyncio.run(run_s1_suite(args.duration, args.legit_rps, args.attack_concurrency, args.bots))


if __name__ == "__main__":
    main()
