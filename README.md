# DDoS_Lab — Hệ Thống Thực Nghiệm Tấn Công & Phòng Chống DDoS Tầng Ứng Dụng (L7)

Hệ thống phòng lab cục bộ khép kín trên Windows (chạy trực tiếp bằng Python `.venv`, **không cần Docker hay máy ảo VM**), mô phỏng chân thực website thương mại điện tử **TechMart** đứng sau **Edge Reverse Proxy Dual-Plane** với 2 tầng phòng thủ độc lập (**L1** và **L2**), kèm **SOC Monitoring Console** thời gian thực và bộ kịch bản tấn công / đo định lượng tự động (**S1** và **S2**).

---

## 1. Tổng Quan Kiến Trúc Dual-Plane & Cơ Chế Phòng Thủ L1 / L2

```text
                    +---------------------------------------------------+
  Người dùng / Bot  |     Edge Reverse Proxy & SOC (app/proxy_server.py)|
  ----------------->|                                                   |
  Data Plane        |  [L2] BaselineAnomalyShield (403 Quarantine)      |     Origin Server
  0.0.0.0:8080      |  [L1] TokenBucket (429) -> TTLCache (HIT)         |---> 127.0.0.1:8000
                    |       -> Search Semaphore (503)                   |     (app/origin_server.py)
                    |                                                   |     Pool 4 luồng DB
  Quản trị viên SOC |  Management Plane (127.0.0.1:9090 - Cô lập)       |     SQLite: data/eshop.db
  ----------------->|  Dashboard SOC + API điều khiển nóng 4 chế độ     |     (25.000 sản phẩm)
                    +---------------------------------------------------+
```

### Ba vùng độc lập trong hệ thống

1. **Origin Server (`127.0.0.1:8000`)** — `app/origin_server.py` + `app/seed_db.py`:
   - Giao diện bán lẻ **TechMart** (tắt `/docs`, `/redoc`, `/openapi.json`), tích hợp tìm kiếm toàn văn, lọc 6 danh mục (`Laptop`, `Dien thoai`, `Man hinh`, `Thiet bi mang`, `Linh kien`, `Phu kien`), sắp xếp giá, phân trang (`2.084` trang × `12` sản phẩm), xem chi tiết sản phẩm và giỏ hàng.
   - Cơ sở dữ liệu SQLite `data/eshop.db` gồm **25.000 sản phẩm** công nghệ tiếng Việt có dấu (tự động khởi tạo khi chạy `scripts/setup_env.ps1` hoặc lần chạy đầu của Origin).
   - Pool cố định **4 luồng truy vấn DB** (`ORIGIN_DB_WORKERS=4`); endpoint tìm kiếm nặng `GET /api/search?q=...` quét toàn bảng (`LIKE '%...%'`), chấm điểm, sắp xếp và phân trang.
2. **Edge Reverse Proxy — Data Plane (`0.0.0.0:8080`)** — `app/proxy_server.py` + `app/defense_engine.py`:
   - Cổng công cộng tiếp nhận toàn bộ lưu lượng người dùng và bot, che giấu Origin nội bộ `127.0.0.1:8000`.
   - Chặn cứng các đường dẫn nội bộ `/_admin`, `/_admin/*`, `/docs`, `/docs/*`, `/redoc`, `/openapi.json` bằng `404 Not Found` và tắt header `Server`.
   - Ghi nhật ký sự kiện JSONL tại `logs/proxy_events.jsonl`.
3. **SOC Console — Management Plane (`127.0.0.1:9090`)** — chạy dual-plane cùng tiến trình Proxy:
   - Cô lập hoàn toàn trên loopback nội bộ `127.0.0.1:9090`.
   - Dashboard trực quan (`/`, `/monitor`, `/_admin/monitor`) và API quản trị (`/_admin/stats`, `/_admin/defense`, `/_admin/baseline`, `/_admin/reset-stats`).
   - Hỗ trợ chuyển nóng **4 chế độ phòng thủ độc lập**: `off` | `l1` | `l2` | `l1_l2`.

### Cơ chế 4 chế độ & 2 tầng phòng thủ

| Chế độ | Tên trên SOC Console | Cơ chế hoạt động |
| :--- | :--- | :--- |
| `off` | **BYPASS (OFF)** | Truyền thẳng yêu cầu về Origin; không chặn `429`/`503`/`403`, không bật cache. |
| `l1` | **CHỈ L1** | **Phòng ngự 1**: (1) Token Bucket Rate Limiting theo IP (`8 req/s`, burst `15`) → trả `429`; (2) Short-TTL LRU Cache `10s` (tối đa `500` mục) cho `/api/search` → trả `200` kèm `X-Cache: HIT`; (3) Concurrency Limiting Semaphore (`MAX_SEARCH_CONCURRENCY=3`, timeout `0.12s`) → ngắt tải sớm trả `503`. L2 chỉ giám sát thụ động. |
| `l2` | **CHỈ L2** | **Phòng ngự 2**: `BaselineAnomalyShield` theo dõi cửa sổ trượt `5s` so với Baseline (`data/baseline_profile.json`: Search RPS, Unique Search IPs, tỷ lệ truy vấn ngẫu nhiên) để tính `Anomaly Score` (0–100) và chuyển trạng thái `NORMAL` / `ELEVATED` / `UNDER_ATTACK`. Khi `UNDER_ATTACK`, phân tích hồ sơ hành vi IP trong cửa sổ `15s` (kèm grace-window `60s` bảo vệ phiên duyệt web hợp lệ) → cách ly động IP bot trong `20s` bằng `403 Forbidden`. Không kích hoạt `429`/`503`/Cache. |
| `l1_l2` | **ĐA LỚP L1 + L2** | Kích hoạt đồng thời cả L1 và L2 — chặn trọn vẹn cả tấn công cường độ cao (S1) lẫn tấn công phân tán tốc độ thấp né cache (S2). |

### Cấu trúc thư mục chính

```text
LTKB/
├── app/
│   ├── config.py                     # Cấu hình trung tâm (cổng, ngưỡng L1/L2, đường dẫn động)
│   ├── defense_engine.py             # TokenBucketLimiter, TTLCache, BaselineAnomalyShield
│   ├── origin_server.py              # Origin Server TechMart (127.0.0.1:8000)
│   ├── proxy_server.py               # Edge Reverse Proxy (0.0.0.0:8080) + SOC Console (127.0.0.1:9090)
│   └── seed_db.py                    # Script sinh CSDL SQLite 25.000 sản phẩm tiếng Việt có dấu
├── data/
│   └── baseline_profile.json         # Hồ sơ Baseline tham chiếu cho L2 (eshop.db tự sinh khi setup)
├── scripts/
│   ├── setup_env.ps1                 # Tự tạo .venv, cài thư viện và khởi tạo data/eshop.db
│   ├── start_lab.ps1                 # Khởi chạy Origin + Edge Proxy Dual-Plane
│   ├── stop_lab.ps1                  # Dừng trọn vẹn tiến trình Origin & Proxy, giải phóng cổng
│   ├── attack_s1.ps1                 # Gọi tấn công thủ công Kịch bản 1 (HTTP Flood)
│   ├── attack_s1_http_flood.py       # Script sinh lưu lượng Kịch bản 1
│   ├── attack_s2.ps1                 # Gọi tấn công thủ công Kịch bản 2 (Low-Rate Distributed)
│   ├── attack_s2_low_rate_distributed.py # Script sinh lưu lượng Kịch bản 2 (+ tham số nhiễu &r=...)
│   ├── legit_probe.py                # Mô phỏng người dùng hợp lệ duyệt web & tìm kiếm
│   ├── benchmark_common.py           # Hàm dùng chung đo CPU/RAM, điều khiển Proxy, lưu kết quả
│   ├── benchmark_s1.py               # Đo định lượng tự động 3 pha Kịch bản 1
│   ├── benchmark_s2.py               # Đo định lượng tự động 4 pha Kịch bản 2
│   ├── report_builder.py             # Xuất báo cáo HTML kèm biểu đồ SVG từ kết quả đo
│   ├── run_s1_benchmark.ps1          # Chạy trọn bộ benchmark Kịch bản 1
│   └── run_s2_benchmark.ps1          # Chạy trọn bộ benchmark Kịch bản 2
├── requirements.txt                  # Danh sách thư viện Python cố định phiên bản
└── README.md
```

---

## 2. Yêu Cầu Môi Trường

- **Hệ điều hành**: Windows 10 hoặc Windows 11 (64-bit).
- **Python**: Phiên bản **3.10 trở lên** (khuyến nghị Python 3.11–3.13). Khi cài Python từ [python.org](https://www.python.org/downloads/windows/), **bắt buộc tích chọn `"Add python.exe to PATH"`**.
- **Git**: Đã cài [Git for Windows](https://git-scm.com/download/win).
- **PowerShell**: Windows PowerShell 5.1 trở lên (cài sẵn trên Windows).
- **Cổng mạng cục bộ còn trống**: `8000`, `8080` và `9090`.

Kiểm tra nhanh trong PowerShell trước khi cài:

```powershell
python --version
git --version
Get-NetTCPConnection -LocalPort 8000,8080,9090 -ErrorAction SilentlyContinue
```

> Nếu lệnh thứ 3 không in ra dòng nào nghĩa là cả 3 cổng `8000`, `8080`, `9090` đều đang trống.

---

## 3. Hướng Dẫn Cài Đặt Từ Đầu Trên Máy Windows Sạch

Mở **Windows PowerShell** tại thư mục bất kỳ (ổ `C:`, `D:`, `E:` đều chạy được vì toàn bộ đường dẫn là đường dẫn động tương đối):

### Bước 1: Clone mã nguồn và cấp quyền chạy script trong phiên hiện tại

```powershell
git clone https://github.com/khanhduy156ka/LTKB.git
cd LTKB
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

> Lệnh `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` chỉ áp dụng cho cửa sổ PowerShell đang mở, không thay đổi thiết lập bảo mật toàn máy.

### Bước 2: Cài đặt môi trường ảo `.venv` và khởi tạo CSDL 25.000 sản phẩm

**Cách 1 — Chạy script tự động (Khuyến nghị):**

```powershell
.\scripts\setup_env.ps1
```

Script `scripts\setup_env.ps1` sẽ tự động thực hiện 4 bước:
1. Tạo môi trường ảo cô lập tại `.venv\`.
2. Cài đặt toàn bộ thư viện trong `requirements.txt` (cache pip nằm gọn trong `.cache\pip\`).
3. Chạy `python -m app.seed_db` để tạo đầy đủ `data\eshop.db` gồm **25.000 sản phẩm** tiếng Việt có dấu (~9 MB, mất chưa tới 1 giây).
4. Thông báo hoàn tất sẵn sàng khởi chạy.

**Cách 2 — Tạo `.venv` thủ công (nếu không muốn chạy `setup_env.ps1`):**

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m app.seed_db
```

---

## 4. Hướng Dẫn Khởi Chạy, Chia Đôi Màn Hình & Kiểm Tra Bảo Mật

### 4.1. Khởi chạy hệ thống

Từ thư mục gốc dự án (trong cửa sổ PowerShell đã chạy `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`):

```powershell
# Khởi chạy ở chế độ mặc định (OFF - chưa bật phòng thủ)
.\scripts\start_lab.ps1

# Hoặc chọn sẵn chế độ phòng thủ ngay khi khởi chạy: off | l1 | l2 | l1_l2
.\scripts\start_lab.ps1 -DefenseMode l1
.\scripts\start_lab.ps1 -DefenseMode l2
.\scripts\start_lab.ps1 -DefenseMode l1_l2
```

Khi thấy dòng `================ HE THONG DA SAN SANG ================` là hệ thống đã sẵn sàng.

### 4.2. Mở chia đôi màn hình trình duyệt để quan sát trực quan

Mở 2 cửa sổ trình duyệt song song trái – phải (nhấn `Win + ←` và `Win + →`):

- **Màn hình trái — Web TechMart (Public Data Plane)**: `http://127.0.0.1:8080/`
  - Thử tìm kiếm sản phẩm (ví dụ `Laptop`, `Samsung`, `Router`), lọc danh mục, chuyển trang, xem chi tiết và thêm vào giỏ hàng.
  - (Tùy chọn) Nếu muốn mở thử trên điện thoại cùng mạng Wi-Fi, truy cập địa chỉ `Demo LAN` hiển thị trên màn hình khi khởi chạy (ví dụ `http://192.168.1.10:8080/`).
- **Màn hình phải — SOC Console (Management Plane)**: `http://127.0.0.1:9090/`
  - Quan sát realtime các bộ đếm `200`, `429` (Rate Limit L1), `503` (Ngắt tải L1), `403` (Cách ly L2), `Edge Cache Hit`, điểm `Anomaly Score`, Top IP và danh sách IP bị cách ly.
  - Bấm trực tiếp 4 nút **BYPASS (OFF)**, **CHỈ L1**, **CHỈ L2**, **ĐA LỚP L1 + L2** để chuyển nóng chế độ phòng thủ mà không cần khởi động lại server.

### 4.3. Kiểm tra nhanh trạng thái hoạt động và lớp bảo mật cổng công cộng

Chạy các lệnh sau trong PowerShell để xác nhận Data Plane (`:8080`) và Management Plane (`:9090`) đều trả `200`, còn `/docs` và `/_admin` trên cổng công cộng `:8080` bị chặn cứng bằng `404`:

```powershell
# 1. Kiểm tra TechMart (:8080) và SOC Console (:9090) trả về 200 OK
(Invoke-WebRequest -Uri "http://127.0.0.1:8080/" -UseBasicParsing).StatusCode
(Invoke-WebRequest -Uri "http://127.0.0.1:9090/" -UseBasicParsing).StatusCode

# 2. Kiểm tra bảo mật: /docs và /_admin trên cổng công cộng :8080 phải trả về 404
curl.exe -s -o NUL -w "GET :8080/docs -> HTTP %{http_code}`n" http://127.0.0.1:8080/docs
curl.exe -s -o NUL -w "GET :8080/_admin -> HTTP %{http_code}`n" http://127.0.0.1:8080/_admin
curl.exe -s -o NUL -w "GET :8080/_admin/stats -> HTTP %{http_code}`n" http://127.0.0.1:8080/_admin/stats
```

Kết quả mong đợi:
- `http://127.0.0.1:8080/` → `200`
- `http://127.0.0.1:9090/` → `200`
- `http://127.0.0.1:8080/docs` → `404`
- `http://127.0.0.1:8080/_admin` và `http://127.0.0.1:8080/_admin/stats` → `404`

---

## 5. Hướng Dẫn Chạy Lại 2 Kịch Bản Thực Nghiệm (S1 & S2) & Bảng Số Liệu Tham Chiếu

### 5.1. Kịch bản 1 (S1): High-Rate HTTP Flood & Phòng ngự 1 (L1)

**Đặc điểm tấn công**: 1 nguồn IP giả lập (`10.0.66.66`) mở `60` kết nối đồng thời bắn dồn dập vào `/api/search?q=Laptop&sort=relevance` (xoay vòng 10 từ khóa phổ biến) làm cạn kiệt pool 4 luồng DB của Origin. Khi bật **L1**, Rate Limit (`429`) + Short-TTL Cache (`X-Cache: HIT`) + Concurrency Limiting (`503`) sẽ triệt tiêu cuộc tấn công ngay tại Edge Proxy.

**Chạy đo định lượng tự động 3 pha (`1_Baseline` → `2_Under_Attack_S1` → `3_Mitigated_L1`):**

```powershell
# Chạy với thông số chuẩn đã chốt (20s/pha, Legit 3.0 req/s, Attack 60 kết nối đồng thời)
.\scripts\run_s1_benchmark.ps1

# Hoặc tùy chỉnh tham số:
.\scripts\run_s1_benchmark.ps1 -Duration 20 -LegitRPS 3.0 -AttackConcurrency 60
```

**Hoặc chạy tấn công S1 thủ công để demo trực tiếp trên màn hình SOC Console:**

```powershell
.\scripts\attack_s1.ps1 -Duration 20 -Concurrency 60 -Target "http://127.0.0.1:8080" -AttackerIP "10.0.66.66"
```

#### Bảng số liệu tham chiếu đã chốt — Kịch bản 1 (S1)
*(Thông số: `Duration=20s/pha`, `Legit=3.0 req/s`, `AttackConcurrency=60`)*

| Pha thực nghiệm | Chế độ | Legit OK | Search OK | Độ trễ p50 | Độ trễ p95 | Attack Sent (RPS) | 429 (L1) | 503 (L1) | 403 (L2) | Cache Hit | CPU Origin |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1_Baseline` | `OFF` | 100.00% | 100.00% | 6.54 ms | 51.15 ms | 0 (0.0) | 0 | 0 | 0 | 0 | 0.20% |
| `2_Under_Attack_S1` | `OFF` | 100.00% | 100.00% | 1,853.36 ms | 2,086.45 ms | 665 (33.25) | 0 | 0 | 0 | 0 | 8.22% |
| `3_Mitigated_L1` | `L1` | 100.00% | 100.00% | 44.75 ms | 124.29 ms | 3,598 (179.90) | 3,424 | 10 | 0 | 163 | 0.27% |

> **Nhận xét đối chiếu S1**: Khi bị HTTP Flood mà chưa bật bảo vệ, độ trễ p95 của người dùng thật tăng vọt từ `51.15 ms` lên `2,086.45 ms` (~40,8 lần) và CPU Origin tăng từ `0.20%` lên `8.22%`. Khi bật **L1**, Proxy chặn `3,424` yêu cầu bằng `429` và phục vụ `163` truy vấn từ Edge Cache, kéo p95 xuống còn `124.29 ms` và CPU Origin về `0.27%` với tỷ lệ thành công của người dùng thật đạt `100%`.

---

### 5.2. Kịch bản 2 (S2): Low-Rate Distributed Flood (`&r=...`) & Phòng ngự 2 (L2)

**Đặc điểm tấn công**: Giả lập botnet gồm `45` nguồn IP độc lập (`10.20.0.1` .. `10.20.0.45`), mỗi IP chỉ gửi `3.0 req/s` (**thấp hơn** ngưỡng Rate Limit `8 req/s` nên không bị dính `429`), đồng thời gắn chuỗi ngẫu nhiên cache-busting `&r=...` vào từng yêu cầu (ví dụ `/api/search?q=Laptop&sort=relevance&r=1_1_4821`) để vô hiệu hóa TTL Cache. Tổng lưu lượng cộng dồn (~135 req/s) xuyên thủng L1, làm bão hòa Semaphore `503` ảnh hưởng ngược tới người dùng hợp lệ; chỉ được xử lý triệt để khi bật **L2** (`l1_l2`).

**Chạy đo định lượng tự động 4 pha (`1_Baseline` → `2_Under_Attack_S2` → `3_L1_Only_Bypassed` → `4_Mitigated_L1_L2`):**

```powershell
# Chạy với thông số chuẩn đã chốt (22s/pha, Legit 3.0 req/s, 45 bot x 3.0 req/s)
.\scripts\run_s2_benchmark.ps1

# Hoặc tùy chỉnh tham số:
.\scripts\run_s2_benchmark.ps1 -Duration 22 -LegitRPS 3.0 -Bots 45 -RpsPerBot 3.0
```

**Hoặc chạy tấn công S2 thủ công để demo trực tiếp trên màn hình SOC Console:**

```powershell
.\scripts\attack_s2.ps1 -Duration 22 -Bots 45 -RpsPerBot 3.0 -Target "http://127.0.0.1:8080"
```

*(Tùy chọn) Chạy riêng script mô phỏng người dùng hợp lệ trong lúc demo thủ công:*

```powershell
& .\.venv\Scripts\python.exe -m scripts.legit_probe --target http://127.0.0.1:8080 --duration 20 --rps 3.0 --ip 10.0.1.10
```

#### Bảng số liệu tham chiếu đã chốt — Kịch bản 2 (S2)
*(Thông số: `Duration=22s/pha`, `Legit=3.0 req/s`, `Botnet=45 IP × 3.0 req/s`)*

| Pha thực nghiệm | Chế độ | Legit OK | Search OK | Độ trễ p50 | Độ trễ p95 | Attack Sent (RPS) | 429 (L1) | 503 (L1) | 403 (L2) | Cache Hit | CPU Origin |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1_Baseline` | `OFF` | 100.00% | 100.00% | 6.37 ms | 49.99 ms | 0 (0.0) | 0 | 0 | 0 | 0 | 0.21% |
| `2_Under_Attack_S2` | `OFF` | 100.00% | 100.00% | 1,213.09 ms | 1,464.88 ms | 771 (35.05) | 0 | 0 | 0 | 0 | 8.03% |
| `3_L1_Only_Bypassed` | `L1` | 82.81% | 62.07% | 17.22 ms | 212.29 ms | 2,892 (131.45) | 0 | 2,153 | 0 | 14 | 8.89% |
| `4_Mitigated_L1_L2` | `L1_L2` | 100.00% | 100.00% | 12.73 ms | 46.49 ms | 2,866 (130.27) | 0 | 117 | 2,686 | 23 | 0.88% |

> **Nhận xét đối chiếu S2**: Ở pha `3_L1_Only_Bypassed`, L1 không phát hiện được bot nào (`429 = 0`), Cache Hit gần như vô hiệu (`14`), CPU Origin vẫn cao (`8.89%`) và `2,153` phản hồi `503` làm tỷ lệ tìm kiếm thành công của người dùng thật tụt xuống `62.07%`. Khi bật đa lớp **L1 + L2** (`4_Mitigated_L1_L2`), `BaselineAnomalyShield` phát hiện bất thường và cách ly động `2,686` yêu cầu bot bằng `403 Forbidden`, khôi phục `Legit OK = 100%`, `Search OK = 100%`, p95 giảm về `46.49 ms` (tương đương Baseline) và CPU Origin hạ xuống `0.88%`.

> **Xem báo cáo tự sinh**: Sau mỗi lần chạy `run_s1_benchmark.ps1` hoặc `run_s2_benchmark.ps1`, hệ thống tự xuất 3 tệp (`.csv`, `.json`, `.html` kèm biểu đồ SVG) vào thư mục `results\`. Mở trực tiếp tệp `results\s1_report_*.html` hoặc `results\s2_report_*.html` bằng trình duyệt để xem biểu đồ.

---

## 6. Hướng Dẫn Dừng Sạch Hệ Thống

Sau khi sử dụng xong, luôn chạy script dừng để đóng trọn vẹn tiến trình nền Origin và Edge Proxy, giải phóng RAM và 3 cổng `8000`, `8080`, `9090`:

```powershell
.\scripts\stop_lab.ps1
```

Xác nhận lại 3 cổng đã đóng hoàn toàn (lệnh không trả về dòng nào là đạt):

```powershell
Get-NetTCPConnection -LocalPort 8000,8080,9090 -ErrorAction SilentlyContinue
```

---

## 7. Khắc Phục Các Lỗi Thường Gặp Trên Windows

| Triệu chứng / Thông báo lỗi | Nguyên nhân | Cách khắc phục |
| :--- | :--- | :--- |
| `...cannot be loaded because running scripts is disabled on this system` | Chính sách ExecutionPolicy mặc định của PowerShell chặn chạy tệp `.ps1`. | Chạy `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` trong cửa sổ PowerShell hiện tại rồi chạy lại script. |
| `'python' is not recognized as an internal or external command` | Chưa cài Python hoặc quên tích **Add python.exe to PATH**. | Cài lại Python 3.10+ và tích chọn **Add python.exe to PATH**, sau đó đóng và mở lại PowerShell. |
| `start_lab.ps1` báo `[ERROR] Khong ket noi duoc he thong` hoặc lỗi `WinError 10048` | Một trong 3 cổng `8000`, `8080`, `9090` đang bị tiến trình khác chiếm dụng. | Chạy `.\scripts\stop_lab.ps1`. Nếu vẫn bận, tìm PID chiếm cổng bằng `Get-NetTCPConnection -LocalPort 8000,8080,9090 -ErrorAction SilentlyContinue \| Select-Object LocalPort,OwningProcess` rồi dừng bằng `Stop-Process -Id 12345 -Force` (thay `12345` bằng `OwningProcess` vừa tìm được). Kiểm tra thêm `logs\origin_err.log` và `logs\proxy_err.log`. |
| Tiếng Việt bị lỗi dấu / ký tự lạ trên cửa sổ PowerShell | Code page mặc định của Windows Console không phải UTF-8. | Chạy `chcp 65001` và `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8` trước khi chạy lệnh. |
| `ModuleNotFoundError: No module named 'fastapi'` (hoặc `'httpx'`, `'psutil'`) | Gọi nhầm `python` toàn cục của hệ thống thay vì Python trong `.venv`, hoặc chưa chạy `setup_env.ps1`. | Chạy lại `.\scripts\setup_env.ps1` và luôn gọi script qua `.ps1` hoặc dùng đúng `& .\.venv\Scripts\python.exe -m ...`. |
| Thiếu file `data\eshop.db` khi tự chạy thủ công | Chưa chạy bước khởi tạo CSDL. | Chạy `& .\.venv\Scripts\python.exe -m app.seed_db` để tạo lại ngay 25.000 sản phẩm trong `data\eshop.db`. |

---

## 8. Lưu Ý Sử Dụng & Giới Hạn Phạm Vi

> **Cảnh báo quan trọng**: Toàn bộ mã nguồn và kịch bản tạo lưu lượng (`scripts/attack_s1_http_flood.py`, `scripts/attack_s2_low_rate_distributed.py`) trong kho lưu trữ này **chỉ được thiết kế phục vụ mục đích học tập, nghiên cứu học thuật và kiểm thử phòng thủ cục bộ trên máy cá nhân (`127.0.0.1`)**. Nghiêm cấm tuyệt đối việc sử dụng các công cụ này để kiểm thử hoặc tấn công bất kỳ hệ thống, máy chủ hay mạng nào khi chưa có sự cho phép bằng văn bản của chủ sở hữu.
