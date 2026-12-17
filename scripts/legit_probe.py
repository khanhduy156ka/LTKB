"""
Legitimate User Probe: Mô phỏng hành vi người dùng hợp lệ duyệt web bình thường
(vào trang chủ /, xem chi tiết sản phẩm /api/products/{id}, tìm kiếm từ khóa phổ biến).
"""
import argparse
import asyncio
import math
import random
import time
from collections import Counter
from typing import List

import httpx

USER_ACTIONS = [
    "/",
    "/api/products/100",
    "/api/products/1250",
    "/api/search?q=Laptop&sort=relevance",
    "/api/search?q=Samsung&sort=price_asc",
    "/api/search?q=Router&sort=price_desc",
]


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(math.ceil((p / 100.0) * len(s))) - 1))
    return round(s[idx], 2)


async def run_probe(target_url: str, duration: int, rps: float, user_ip: str = "10.0.1.10") -> dict:
    latencies_ms: List[float] = []
    search_latencies_ms: List[float] = []
    status_counts: Counter = Counter()
    search_status_counts: Counter = Counter()
    interval = 1.0 / max(0.5, rps)
    end_time = time.monotonic() + duration
    rng = random.Random(42)

    async with httpx.AsyncClient(timeout=httpx.Timeout(4.0)) as client:
        # Bước khởi đầu giống trình duyệt thật: truy cập trang chủ trước khi tìm kiếm
        try:
            await client.get(f"{target_url.rstrip('/')}/", headers={"X-Simulated-IP": user_ip})
        except Exception:
            pass

        tasks = []

        async def send_one(path: str):
            is_search = path.startswith("/api/search")
            t0 = time.perf_counter()
            try:
                resp = await client.get(f"{target_url.rstrip('/')}{path}", headers={"X-Simulated-IP": user_ip})
                dt_ms = (time.perf_counter() - t0) * 1000
                code = str(resp.status_code)
                status_counts[code] += 1
                if is_search:
                    search_status_counts[code] += 1
                if resp.status_code == 200:
                    latencies_ms.append(dt_ms)
                    if is_search:
                        search_latencies_ms.append(dt_ms)
            except httpx.TimeoutException:
                status_counts["timeout"] += 1
                if is_search:
                    search_status_counts["timeout"] += 1
            except httpx.RequestError:
                status_counts["error"] += 1
                if is_search:
                    search_status_counts["error"] += 1

        step = 0
        while time.monotonic() < end_time:
            # Đảm bảo người dùng thật xen kẽ đều đặn giữa xem trang/chi tiết và tìm kiếm
            path = USER_ACTIONS[step % len(USER_ACTIONS)] if step < 6 else rng.choice(USER_ACTIONS)
            step += 1
            tasks.append(asyncio.create_task(send_one(path)))
            await asyncio.sleep(interval)

        await asyncio.gather(*tasks, return_exceptions=True)

    total = sum(status_counts.values())
    ok = status_counts.get("200", 0)
    search_total = sum(search_status_counts.values())
    search_ok = search_status_counts.get("200", 0)

    return {
        "user_ip": user_ip,
        "total_requests": total,
        "ok_200": ok,
        "success_rate_pct": round((ok / total) * 100, 2) if total else 0.0,
        "search_ok_pct": round((search_ok / search_total) * 100, 2) if search_total else 0.0,
        "p50_ms": percentile(latencies_ms, 50),
        "p95_ms": percentile(latencies_ms, 95),
        "search_p95_ms": percentile(search_latencies_ms, 95),
        "status_counts": dict(status_counts),
        "search_status_counts": dict(search_status_counts),
    }


def main():
    parser = argparse.ArgumentParser(description="Mo phong nguoi dung hop le (Legitimate Probe)")
    parser.add_argument("--target", default="http://127.0.0.1:8080")
    parser.add_argument("--duration", type=int, default=20)
    parser.add_argument("--rps", type=float, default=3.0)
    parser.add_argument("--ip", default="10.0.1.10")
    args = parser.parse_args()

    res = asyncio.run(run_probe(args.target, args.duration, args.rps, args.ip))
    print(
        f"[LEGIT] Tong={res['total_requests']} | OK={res['success_rate_pct']}% "
        f"(Search OK={res['search_ok_pct']}%) | p50={res['p50_ms']}ms | p95={res['p95_ms']}ms | Status={res['status_counts']}"
    )


if __name__ == "__main__":
    main()
