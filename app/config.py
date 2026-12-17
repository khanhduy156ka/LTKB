"""Cấu hình trung tâm cho hệ thống thực nghiệm DDoS_Lab (Đầy đủ Kịch bản 1 & 2)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"
RESULTS_DIR = BASE_DIR / "results"

DB_PATH = DATA_DIR / "eshop.db"
PROXY_LOG_PATH = LOGS_DIR / "proxy_events.jsonl"
BASELINE_PATH = DATA_DIR / "baseline_profile.json"

# Số lượng sản phẩm SQLite (25.000 dòng ~ 6 MB, đủ tạo tải tìm kiếm thực tế)
PRODUCT_COUNT = int(os.getenv("PRODUCT_COUNT", "25000"))

# Origin Server (Web bán lẻ TechMart, ẩn sau Reverse Proxy)
ORIGIN_HOST = os.getenv("ORIGIN_HOST", "127.0.0.1")
ORIGIN_PORT = int(os.getenv("ORIGIN_PORT", "8000"))
ORIGIN_URL = f"http://{ORIGIN_HOST}:{ORIGIN_PORT}"
ORIGIN_DB_WORKERS = int(os.getenv("ORIGIN_DB_WORKERS", "4"))

# Edge Reverse Proxy - Data Plane (cổng công cộng cho người dùng/bot)
PROXY_HOST = os.getenv("PROXY_HOST", "0.0.0.0")
PROXY_PORT = int(os.getenv("PROXY_PORT", "8080"))
PROXY_LOCAL_URL = f"http://127.0.0.1:{PROXY_PORT}"

# SOC Console - Management Plane (cổng quản trị nội bộ tách biệt hoàn toàn)
ADMIN_HOST = os.getenv("ADMIN_HOST", "127.0.0.1")
ADMIN_PORT = int(os.getenv("ADMIN_PORT", "9090"))
ADMIN_LOCAL_URL = f"http://{ADMIN_HOST}:{ADMIN_PORT}"

# Chế độ phòng thủ mặc định: "off" | "l1" | "l2" | "l1_l2"
DEFAULT_DEFENSE_MODE = os.getenv("DEFENSE_MODE", "off").lower()
if DEFAULT_DEFENSE_MODE not in {"off", "l1", "l2", "l1_l2"}:
    DEFAULT_DEFENSE_MODE = "off"

ALLOW_SIMULATED_IP = os.getenv("ALLOW_SIMULATED_IP", "true").lower() == "true"

# --- PHÒNG NGỰ 1 (L1): Kiểm soát tốc độ và bảo vệ tài nguyên ---
RATE_LIMIT_RPS = float(os.getenv("RATE_LIMIT_RPS", "8.0"))
RATE_LIMIT_BURST = float(os.getenv("RATE_LIMIT_BURST", "15.0"))
MAX_SEARCH_CONCURRENCY = int(os.getenv("MAX_SEARCH_CONCURRENCY", "3"))
CONCURRENCY_ACQUIRE_TIMEOUT = float(os.getenv("CONCURRENCY_ACQUIRE_TIMEOUT", "0.12"))
SEARCH_CACHE_TTL_SEC = float(os.getenv("SEARCH_CACHE_TTL_SEC", "10.0"))
SEARCH_CACHE_MAX_ENTRIES = int(os.getenv("SEARCH_CACHE_MAX_ENTRIES", "500"))

# --- PHÒNG NGỰ 2 (L2): Giám sát bất thường theo Baseline & Lọc lưu lượng động ---
ANOMALY_WINDOW_SEC = float(os.getenv("ANOMALY_WINDOW_SEC", "5.0"))
IP_PROFILE_WINDOW_SEC = float(os.getenv("IP_PROFILE_WINDOW_SEC", "15.0"))
QUARANTINE_TTL_SEC = float(os.getenv("QUARANTINE_TTL_SEC", "20.0"))

# Giá trị Baseline mặc định (có thể cập nhật động từ pha Baseline thực đo)
DEFAULT_BASELINE_SEARCH_RPS = float(os.getenv("BASELINE_SEARCH_RPS", "2.5"))
DEFAULT_BASELINE_UNIQUE_SEARCH_IPS = int(os.getenv("BASELINE_UNIQUE_SEARCH_IPS", "3"))

# Thời gian chờ tối đa khi Proxy gọi Origin
UPSTREAM_TIMEOUT_SEC = float(os.getenv("UPSTREAM_TIMEOUT_SEC", "5.0"))
