"""
Bộ máy phòng thủ 2 tầng (Defense Engine):
- PHÒNG NGỰ 1 (L1 - đối ứng Kịch bản 1 HTTP Flood):
  + TokenBucketLimiter: Giới hạn tốc độ yêu cầu theo từng IP (429 Too Many Requests).
  + TTLCache: Bộ nhớ đệm ngắn hạn cho truy vấn tìm kiếm lặp lại (giảm tải DB).
  + (Kết hợp asyncio.Semaphore Concurrency Limiting trong proxy_server -> 503 sớm).

- PHÒNG NGỰ 2 (L2 - đối ứng Kịch bản 2 Low-Rate Distributed):
  + BaselineAnomalyShield:
    1) Theo dõi cửa sổ trượt toàn cục (5s) đối chiếu với đường cơ sở (Baseline):
       - Tốc độ truy vấn nặng (/api/search RPS) tăng đột biến so với Baseline.
       - Số lượng nguồn IP độc lập cùng bắn vào /api/search tăng bất thường.
       - Tỷ lệ truy vấn duy nhất (cache-busting / tham số ngẫu nhiên) tăng vọt.
       -> Tính Anomaly Score (0-100) và chuyển trạng thái NORMAL / ELEVATED / UNDER_ATTACK.
    2) Khi hệ thống ở trạng thái UNDER_ATTACK, tự động đánh giá hồ sơ hành vi từng IP:
       - Bot phân tán tốc độ thấp thường: chỉ gọi /api/search (không duyệt trang chủ / chi tiết),
         tỷ lệ truy vấn biến đổi/ngẫu nhiên cao (né cache), gửi liên tục.
       - Người dùng hợp lệ: có duyệt trang chủ / xem chi tiết sản phẩm, tìm từ khóa bình thường.
       -> Đưa IP nghi vấn vào danh sách cách ly động (Dynamic Quarantine -> 403 Forbidden) trong 20s,
          bảo vệ trọn vẹn tài nguyên cho người dùng hợp lệ.
"""
import json
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Deque, Dict, Optional, Tuple


class TokenBucketLimiter:
    """Phòng ngự 1 - Lớp 1: Rate Limiting theo IP dùng thuật toán Token Bucket."""

    def __init__(self, rps: float, burst: float):
        self.rps = rps
        self.burst = burst
        self._buckets: Dict[str, Tuple[float, float]] = {}

    def allow(self, client_ip: str) -> bool:
        now = time.monotonic()
        # Giới hạn kích thước bảng bucket tránh tích lũy bộ nhớ khi chạy lâu
        if len(self._buckets) > 5000:
            cutoff = now - max(60.0, self.burst / max(0.1, self.rps) * 2)
            stale = [ip for ip, (_, ts) in self._buckets.items() if ts < cutoff]
            for ip in stale:
                self._buckets.pop(ip, None)
        tokens, last_ts = self._buckets.get(client_ip, (self.burst, now))
        elapsed = max(0.0, now - last_ts)
        tokens = min(self.burst, tokens + elapsed * self.rps)
        if tokens >= 1.0:
            self._buckets[client_ip] = (tokens - 1.0, now)
            return True
        self._buckets[client_ip] = (tokens, now)
        return False

    def reset(self) -> None:
        self._buckets.clear()


class TTLCache:
    """Phòng ngự 1 - Lớp 3: Short-TTL LRU Cache cho truy vấn tìm kiếm lặp lại."""

    def __init__(self, ttl_sec: float, max_entries: int):
        self.ttl_sec = ttl_sec
        self.max_entries = max_entries
        self._store: "OrderedDict[str, Tuple[float, bytes, str]]" = OrderedDict()

    def get(self, key: str) -> Optional[Tuple[bytes, str]]:
        item = self._store.get(key)
        if not item:
            return None
        expires_at, body, content_type = item
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return body, content_type

    def set(self, key: str, body: bytes, content_type: str) -> None:
        if len(self._store) >= self.max_entries:
            self._store.popitem(last=False)
        self._store[key] = (time.monotonic() + self.ttl_sec, body, content_type)

    def clear(self) -> None:
        self._store.clear()


class BaselineAnomalyShield:
    """Phòng ngự 2: Giám sát bất thường theo Baseline và lọc lưu lượng động."""

    def __init__(
        self,
        window_sec: float = 5.0,
        ip_window_sec: float = 15.0,
        quarantine_ttl_sec: float = 20.0,
        baseline_search_rps: float = 2.5,
        baseline_unique_search_ips: int = 3,
        baseline_path: Optional[Path] = None,
    ):
        self.window_sec = window_sec
        self.ip_window_sec = ip_window_sec
        self.quarantine_ttl_sec = quarantine_ttl_sec
        self.baseline_search_rps = baseline_search_rps
        self.baseline_unique_search_ips = baseline_unique_search_ips
        self.baseline_path = baseline_path

        # Sự kiện trong cửa sổ trượt toàn cục: (monotonic_ts, ip, is_search, query_str)
        self._global_events: Deque[Tuple[float, str, bool, str]] = deque()
        # Hồ sơ hành vi theo từng IP: ip -> deque[(monotonic_ts, is_search, query_str)]
        self._ip_events: Dict[str, Deque[Tuple[float, bool, str]]] = {}
        # Thời điểm gần nhất mỗi IP có hành vi duyệt trang thông thường (tránh chặn nhầm người dùng thật)
        self._last_non_search: Dict[str, float] = {}
        # Danh sách cách ly động: ip -> (expires_monotonic, reason)
        self._quarantine: Dict[str, Tuple[float, str]] = {}
        # Nhật ký cảnh báo gần nhất để hiển thị trên Dashboard
        self._alerts: Deque[dict] = deque(maxlen=25)

        self.status: str = "NORMAL"
        self.anomaly_score: int = 0
        self.last_metrics: dict = {}

        if self.baseline_path and self.baseline_path.exists():
            self.load_baseline()

    def load_baseline(self) -> None:
        if not self.baseline_path or not self.baseline_path.exists():
            return
        try:
            data = json.loads(self.baseline_path.read_text(encoding="utf-8"))
            self.baseline_search_rps = float(data.get("baseline_search_rps", self.baseline_search_rps))
            self.baseline_unique_search_ips = int(data.get("baseline_unique_search_ips", self.baseline_unique_search_ips))
        except Exception:
            pass

    def update_baseline(self, search_rps: float, unique_search_ips: int) -> dict:
        self.baseline_search_rps = max(1.5, round(search_rps, 2))
        self.baseline_unique_search_ips = max(2, int(unique_search_ips))
        payload = {
            "baseline_search_rps": self.baseline_search_rps,
            "baseline_unique_search_ips": self.baseline_unique_search_ips,
            "updated_at": round(time.time(), 2),
        }
        if self.baseline_path:
            self.baseline_path.parent.mkdir(parents=True, exist_ok=True)
            self.baseline_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    def reset_runtime(self) -> None:
        self._global_events.clear()
        self._ip_events.clear()
        self._last_non_search.clear()
        self._quarantine.clear()
        self._alerts.clear()
        self.status = "NORMAL"
        self.anomaly_score = 0
        self.last_metrics = {}

    def _prune(self, now: float) -> None:
        g_cutoff = now - self.window_sec
        while self._global_events and self._global_events[0][0] < g_cutoff:
            self._global_events.popleft()

        expired_ips = [ip for ip, (exp, _) in self._quarantine.items() if now >= exp]
        for ip in expired_ips:
            self._quarantine.pop(ip, None)

        # Dọn các hồ sơ IP đã hết hạn để tránh rò rỉ bộ nhớ
        ip_cutoff = now - self.ip_window_sec
        stale_ips = [ip for ip, dq in self._ip_events.items() if not dq or dq[-1][0] < ip_cutoff]
        for ip in stale_ips:
            self._ip_events.pop(ip, None)

        browse_cutoff = now - 60.0
        stale_browse = [ip for ip, ts in self._last_non_search.items() if ts < browse_cutoff]
        for ip in stale_browse:
            self._last_non_search.pop(ip, None)

    def _prune_ip(self, ip: str, now: float) -> Deque[Tuple[float, bool, str]]:
        dq = self._ip_events.get(ip)
        if dq is None:
            dq = deque()
            self._ip_events[ip] = dq
        cutoff = now - self.ip_window_sec
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        return dq

    def _evaluate_global(self, now: float) -> None:
        self._prune(now)
        search_events = [ev for ev in self._global_events if ev[2]]
        search_count = len(search_events)
        search_rps = search_count / self.window_sec
        unique_search_ips = len({ev[1] for ev in search_events})
        unique_queries = len({ev[3] for ev in search_events})
        unique_query_ratio = (unique_queries / search_count) if search_count > 0 else 0.0

        # Tính điểm bất thường (Anomaly Score 0..100) đối chiếu trực tiếp với Baseline
        rps_threshold = max(10.0, self.baseline_search_rps * 3.5)
        ip_threshold = max(8, self.baseline_unique_search_ips * 3)

        score = 0
        if search_rps >= rps_threshold:
            score += min(45, int(25 + (search_rps / rps_threshold) * 15))
        elif search_rps >= rps_threshold * 0.6:
            score += 15

        if unique_search_ips >= ip_threshold:
            score += min(35, int(20 + (unique_search_ips / ip_threshold) * 10))
        elif unique_search_ips >= ip_threshold * 0.6:
            score += 10

        if search_count >= 15 and unique_query_ratio >= 0.75:
            score += 20

        self.anomaly_score = min(100, score)
        prev_status = self.status
        if self.anomaly_score >= 60:
            self.status = "UNDER_ATTACK"
        elif self.anomaly_score >= 30:
            self.status = "ELEVATED"
        else:
            self.status = "NORMAL"

        self.last_metrics = {
            "window_sec": self.window_sec,
            "current_search_rps": round(search_rps, 2),
            "baseline_search_rps": self.baseline_search_rps,
            "unique_search_ips": unique_search_ips,
            "baseline_unique_search_ips": self.baseline_unique_search_ips,
            "unique_query_ratio": round(unique_query_ratio, 2),
            "anomaly_score": self.anomaly_score,
            "status": self.status,
            "quarantined_count": len(self._quarantine),
        }

        if prev_status != "UNDER_ATTACK" and self.status == "UNDER_ATTACK":
            self._alerts.appendleft(
                {
                    "ts": round(time.time(), 2),
                    "level": "CRITICAL",
                    "msg": (
                        f"Phát hiện tấn công phân tán bất thường! "
                        f"Search RPS={search_rps:.1f} (Baseline={self.baseline_search_rps}), "
                        f"Unique IPs={unique_search_ips}, Query-Uniq={unique_query_ratio:.0%}"
                    ),
                }
            )

    def inspect_and_decide(self, client_ip: str, path: str, query_str: str, enforce: bool) -> Tuple[bool, Optional[str]]:
        """
        Ghi nhận sự kiện vào cửa sổ giám sát Baseline và quyết định có chặn động hay không.
        Trả về (allowed: bool, reason: Optional[str]).
        - Khi enforce=False (chế độ off hoặc l1): chỉ giám sát thụ động, không chặn.
        - Khi enforce=True (chế độ l2 hoặc l1_l2): nếu đang UNDER_ATTACK, cách ly động các IP mang
          dấu hiệu bot phân tán tốc độ thấp (chỉ đánh /api/search, không duyệt web bình thường).
        """
        now = time.monotonic()
        is_search = path == "/api/search"

        # 1. Nếu IP đang trong danh sách cách ly động
        if enforce and client_ip in self._quarantine:
            exp, reason = self._quarantine[client_ip]
            if now < exp:
                return False, reason
            self._quarantine.pop(client_ip, None)

        # 2. Ghi nhận vào cửa sổ toàn cục & hồ sơ IP
        self._global_events.append((now, client_ip, is_search, query_str))
        ip_dq = self._prune_ip(client_ip, now)
        ip_dq.append((now, is_search, query_str))
        if not is_search:
            self._last_non_search[client_ip] = now

        # 3. Đánh giá bất thường toàn cục so với Baseline
        self._evaluate_global(now)

        # 4. Lọc lưu lượng động theo hành vi (chỉ kích hoạt khi enforce=True và UNDER_ATTACK)
        if enforce and self.status == "UNDER_ATTACK" and is_search:
            total_ip_reqs = len(ip_dq)
            if total_ip_reqs >= 3:
                search_reqs = [e for e in ip_dq if e[1]]
                non_search_reqs = total_ip_reqs - len(search_reqs)
                search_ratio = len(search_reqs) / total_ip_reqs
                distinct_queries = len({e[2] for e in search_reqs})
                query_randomness = distinct_queries / max(1, len(search_reqs))
                last_browse = self._last_non_search.get(client_ip)
                has_recent_browsing = last_browse is not None and (now - last_browse) <= 60.0

                # Dấu hiệu Bot phân tán tốc độ thấp (Low-Rate Distributed Bot):
                # - Chỉ tập trung đánh vào /api/search (không có phiên duyệt trang chủ/chi tiết trong 60s)
                # - Hoặc liên tục đổi tham số truy vấn (cache-busting) với tần suất cao
                is_bot_behavior = (
                    (not has_recent_browsing and non_search_reqs == 0 and search_ratio >= 0.95 and total_ip_reqs >= 3)
                    or (search_ratio >= 0.85 and query_randomness >= 0.85 and total_ip_reqs >= 6)
                )
                if is_bot_behavior:
                    reason = (
                        f"behavioral_quarantine(search_ratio={search_ratio:.0%},"
                        f"non_search={non_search_reqs},uniq_q={query_randomness:.0%})"
                    )
                    self._quarantine[client_ip] = (now + self.quarantine_ttl_sec, reason)
                    return False, reason

        return True, None

    def snapshot(self) -> dict:
        now = time.monotonic()
        self._evaluate_global(now)
        return {
            "metrics": self.last_metrics,
            "quarantined_ips": [
                {"ip": ip, "remaining_sec": round(max(0.0, exp - now), 1), "reason": reason}
                for ip, (exp, reason) in list(self._quarantine.items())[:15]
            ],
            "recent_alerts": list(self._alerts)[:10],
        }
