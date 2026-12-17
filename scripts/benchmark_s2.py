"""
Đo định lượng tự động 4 pha cho Kịch bản 2 <-> Phòng ngự 2:
  1_Baseline          (OFF  , không tấn công -> hiệu chuẩn Baseline cho L2)
  2_Under_Attack_S2   (OFF  , 45 bot phân tán x 3 req/s + truy vấn ngẫu nhiên)
  3_L1_Only_Bypassed  (L1   , chứng minh Rate Limit & Cache bị qua mặt -> 503 ảnh hưởng người dùng thật)
  4_Mitigated_L1_L2   (L1_L2, Giám sát Baseline phát hiện bất thường + cách ly động bot bằng 403)
"""
import argparse
import asyncio

from app.config import PROXY_LOCAL_URL
from scripts.attack_s2_low_rate_distributed import run_attack_s2
from scripts.benchmark_common import (
    calibrate_proxy_baseline,
    get_proxy_stats,
    read_pid,
    sample_resources,
    save_and_print_results,
    set_proxy_defense,
)
from scripts.legit_probe import run_probe


async def run_s2_suite(duration: int, legit_rps: float, num_bots: int, rps_per_bot: float) -> None:
    origin_pid = read_pid("origin")
    proxy_pid = read_pid("proxy")

    phases = [
        ("1_Baseline", "off", False),
        ("2_Under_Attack_S2", "off", True),
        ("3_L1_Only_Bypassed", "l1", True),
        ("4_Mitigated_L1_L2", "l1_l2", True),
    ]

    rows = []
    for phase_name, mode, with_attack in phases:
        print(f"\n=== Dang chay {phase_name} (Mode={mode.upper()}, Attack={with_attack}, {duration}s) ===")
        await set_proxy_defense(mode)
        await asyncio.sleep(1.0)

        tasks = [
            asyncio.create_task(run_probe(PROXY_LOCAL_URL, duration, legit_rps, "10.0.1.10")),
            asyncio.create_task(sample_resources(duration, origin_pid, proxy_pid)),
        ]
        if with_attack:
            tasks.append(asyncio.create_task(run_attack_s2(PROXY_LOCAL_URL, duration, num_bots, rps_per_bot)))

        done = await asyncio.gather(*tasks)
        legit_res, res_metrics = done[0], done[1]
        attack_res = done[2] if with_attack else None
        pstats = await get_proxy_stats()

        # Tự động lưu Baseline đo được từ Pha 1 để Phòng ngự 2 (L2) đối chiếu
        if phase_name == "1_Baseline":
            search_total_base = sum(legit_res["search_status_counts"].values())
            measured_search_rps = max(1.5, search_total_base / max(1, duration))
            await calibrate_proxy_baseline(measured_search_rps, 2)
            print(f"  [CALIBRATED] Baseline Search RPS = {measured_search_rps:.2f} req/s, Unique Search IPs = 2")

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
            f"  -> Legit OK: {row['legit_ok_pct']}% (Search OK: {row['legit_search_ok_pct']}%) | p95: {row['legit_p95_ms']}ms "
            f"| 429: {row['proxy_429']} | 503: {row['proxy_503']} | 403(L2): {row['proxy_403']} | Origin CPU: {row['origin_cpu_avg_pct']}%"
        )
        await asyncio.sleep(2.0)

    save_and_print_results(
        prefix="s2",
        title="KET QUA THUC NGHIEM KICH BAN 2 (LOW-RATE DISTRIBUTED - PHONG NGU 2)",
        subtitle=f"Duration={duration}s/pha | Legit={legit_rps} req/s | Botnet={num_bots} IP x {rps_per_bot} req/s",
        rows=rows,
    )


def main():
    parser = argparse.ArgumentParser(description="Chay do 4 pha Kich ban 2")
    parser.add_argument("--duration", type=int, default=22)
    parser.add_argument("--legit-rps", type=float, default=3.0)
    parser.add_argument("--bots", type=int, default=45)
    parser.add_argument("--rps-per-bot", type=float, default=3.0)
    args = parser.parse_args()
    asyncio.run(run_s2_suite(args.duration, args.legit_rps, args.bots, args.rps_per_bot))


if __name__ == "__main__":
    main()
