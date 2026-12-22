# DDoS_Lab

Hệ thống lab chạy cục bộ trên Windows để mô phỏng và thử nghiệm phòng chống tấn công DDoS tầng ứng dụng (L7). Dự án chạy trực tiếp bằng Python `.venv`, không cần Docker hay máy ảo.

Thành phần chính gồm website bán lẻ TechMart (Origin Server), Edge Reverse Proxy có hai tầng phòng thủ L1/L2, giao diện giám sát SOC và các script chạy 2 kịch bản tấn công / đo định lượng (S1 và S2).

## 1. Kiến trúc và bảng cổng

```text
  Nguoi dung / Bot   +----------------------------------------------------+
  ------------------>| Edge Reverse Proxy (app/proxy_server.py)           |
  Data Plane         |   L2: BaselineAnomalyShield (403, cach ly 20s)     |    Origin Server
  0.0.0.0:8080       |   L1: TokenBucket (429) -> TTLCache (HIT)          |--> 127.0.0.1:8000
                     |       -> Search Semaphore (503)                    |    app/origin_server.py
  Quan tri SOC       | Management Plane (127.0.0.1:9090, chi mo loopback) |    Pool 4 luong DB
  ------------------>|   Dashboard SOC + API doi che do nong              |    data/eshop.db
                     +----------------------------------------------------+
```

| Dịch vụ | Địa chỉ | File chính | Vai trò |
| :--- | :--- | :--- | :--- |
| Origin Server (TechMart) | `127.0.0.1:8000` | `app/origin_server.py`, `app/seed_db.py` | Giao diện bán hàng, tìm kiếm/lọc/phân trang trên SQLite `data/eshop.db` (25.000 sản phẩm, ~8.7 MB), pool 4 luồng DB (`ORIGIN_DB_WORKERS=4`). Đã tắt `/docs`, `/redoc`, `/openapi.json`. |
| Edge Reverse Proxy (Data Plane) | `0.0.0.0:8080` | `app/proxy_server.py`, `app/defense_engine.py` | Cổng công cộng đứng trước Origin. Chặn `/_admin`, `/_admin/*`, `/docs`, `/docs/*`, `/redoc`, `/openapi.json` bằng `404`, tắt header `Server`, ghi log JSONL vào `logs/proxy_events.jsonl`. |
| SOC Console (Management Plane) | `127.0.0.1:9090` | `app/proxy_server.py` | Chạy cùng tiến trình Proxy nhưng chỉ lắng nghe loopback. Có trang giám sát (`/`, `/monitor`, `/_admin/monitor`) và các API `/_admin/stats`, `/_admin/defense`, `/_admin/baseline`, `/_admin/reset-stats`. |

### Bốn chế độ phòng thủ

| Chế độ | Nhãn trên SOC | Cách hoạt động |
| :--- | :--- | :--- |
| `off` | BYPASS (OFF) | Chuyển thẳng request về Origin, không chặn `429`/`503`/`403`, không dùng cache. |
| `l1` | CHỈ L1 | Bật Token Bucket theo IP (`8 req/s`, burst `15`) trả `429`; LRU TTL Cache `10s` (tối đa `500` mục) cho `/api/search` trả `200` kèm `X-Cache: HIT`; Semaphore `MAX_SEARCH_CONCURRENCY=3` (timeout `0.12s`) trả `503`. L2 chỉ đếm và theo dõi nền. |
| `l2` | CHỈ L2 | `BaselineAnomalyShield` theo dõi cửa sổ trượt `5s` so với `data/baseline_profile.json` (Search RPS, số IP tìm kiếm duy nhất, tỷ lệ truy vấn ngẫu nhiên) để tính `Anomaly Score` (0-100): từ `30` là `ELEVATED`, từ `60` là `UNDER_ATTACK`. Khi `UNDER_ATTACK`, xét hành vi từng IP trong cửa sổ `15s` (giữ grace-window `60s` cho IP có duyệt trang thường) và cách ly IP bot `20s` bằng `403`. Không bật `429`/`503`/cache. |
| `l1_l2` | ĐA LỚP L1 + L2 | Chạy song song cả L1 và L2 để chặn cả S1 và S2. |

### Cấu trúc thư mục

```text
LTKB/
├── app/
│   ├── config.py                     # Cổng, ngưỡng L1/L2, đường dẫn động theo BASE_DIR
│   ├── defense_engine.py             # TokenBucketLimiter, TTLCache, BaselineAnomalyShield
│   ├── origin_server.py              # Web TechMart và API sản phẩm (127.0.0.1:8000)
│   ├── proxy_server.py               # Reverse Proxy (0.0.0.0:8080) + SOC (127.0.0.1:9090)
│   └── seed_db.py                    # Tạo data/eshop.db với 25.000 sản phẩm tiếng Việt
├── data/
│   └── baseline_profile.json         # Hồ sơ baseline cho L2 (eshop.db sinh khi chạy setup)
├── scripts/
│   ├── setup_env.ps1                 # Tạo .venv, cài package và khởi tạo data/eshop.db
│   ├── start_lab.ps1                 # Khởi chạy Origin và Proxy, tự dò IP LAN thật
│   ├── stop_lab.ps1                  # Dừng Origin và Proxy theo file PID
│   ├── attack_s1.ps1                 # Chạy tấn công S1 thủ công
│   ├── attack_s1_http_flood.py       # Sinh tải S1 (High-Rate HTTP Flood)
│   ├── attack_s2.ps1                 # Chạy tấn công S2 thủ công
│   ├── attack_s2_low_rate_distributed.py # Sinh tải S2 (Low-Rate Distributed + &r=...)
│   ├── legit_probe.py                # Giả lập người dùng duyệt web và tìm kiếm
│   ├── benchmark_common.py           # Đo CPU/RAM, gọi API SOC, lưu kết quả
│   ├── benchmark_s1.py               # Benchmark 3 pha kịch bản S1
│   ├── benchmark_s2.py               # Benchmark 4 pha kịch bản S2
│   ├── report_builder.py             # Xuất báo cáo HTML kèm biểu đồ SVG
│   ├── run_s1_benchmark.ps1          # Wrapper chạy benchmark S1
│   └── run_s2_benchmark.ps1          # Wrapper chạy benchmark S2
├── requirements.txt
└── README.md
```

## 2. Yêu cầu môi trường

- Windows 10 hoặc 11 (64-bit), Windows PowerShell 5.1 trở lên.
- Python 3.10 trở lên (khuyến nghị 3.11-3.13), có tích chọn `Add python.exe to PATH` khi cài.
- Git for Windows.
- Ba cổng `8000`, `8080`, `9090` chưa bị ứng dụng khác chiếm.

Kiểm tra nhanh trước khi cài:

```powershell
python --version
git --version
Get-NetTCPConnection -LocalPort 8000,8080,9090 -ErrorAction SilentlyContinue
```

Lệnh thứ ba không in gì nghĩa là cả 3 cổng đang trống.

## 3. Cài đặt trên máy Windows mới

Clone repo từ ổ đĩa bất kỳ (mọi đường dẫn trong code và script đều tính tương đối từ thư mục gốc dự án):

```powershell
git clone https://github.com/khanhduy156ka/LTKB.git
cd LTKB
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Lệnh `Set-ExecutionPolicy` ở trên chỉ có hiệu lực trong cửa sổ PowerShell đang mở.

Chạy script cài đặt tự động:

```powershell
.\scripts\setup_env.ps1
```

Script sẽ tạo `.venv\`, cài thư viện theo `requirements.txt` (cache pip đặt ở `.cache\pip\`) và chạy `python -m app.seed_db` để tạo `data\eshop.db` gồm 25.000 sản phẩm (~8.7 MB).

Nếu muốn tự chạy từng bước thay vì dùng script:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m app.seed_db
```

## 4. Khởi chạy và kiểm tra nhanh

```powershell
# Mặc định chạy chế độ off
.\scripts\start_lab.ps1

# Hoặc chọn sẵn chế độ: off | l1 | l2 | l1_l2
.\scripts\start_lab.ps1 -DefenseMode l1
.\scripts\start_lab.ps1 -DefenseMode l2
.\scripts\start_lab.ps1 -DefenseMode l1_l2
```

Khi khởi chạy xong, script in PID của Origin/Proxy, địa chỉ `Web TechMart` (`http://127.0.0.1:8080/`), `SOC Console` (`http://127.0.0.1:9090/`) và dòng `Demo LAN` nếu tìm được card mạng vật lý đang hoạt động (tự ưu tiên card giữ default route `0.0.0.0/0` và bỏ qua card ảo như VMware VMnet1/VMnet8, VirtualBox, WSL, Hyper-V, vEthernet, OpenVPN/TAP).

Mở hai cửa sổ trình duyệt để theo dõi trực tiếp:

- Bên trái: `http://127.0.0.1:8080/` (TechMart - Data Plane)
- Bên phải: `http://127.0.0.1:9090/` (SOC Console - Management Plane, có 4 nút chuyển nóng `BYPASS (OFF)`, `CHỈ L1`, `CHỈ L2`, `ĐA LỚP L1 + L2`)

Kiểm tra phản hồi và việc chặn đường dẫn nội bộ trên cổng `8080`:

```powershell
(Invoke-WebRequest -Uri "http://127.0.0.1:8080/" -UseBasicParsing).StatusCode
(Invoke-WebRequest -Uri "http://127.0.0.1:9090/" -UseBasicParsing).StatusCode

curl.exe -s -o NUL -w "GET :8080/docs -> HTTP %{http_code}`n" http://127.0.0.1:8080/docs
curl.exe -s -o NUL -w "GET :8080/_admin -> HTTP %{http_code}`n" http://127.0.0.1:8080/_admin
curl.exe -s -o NUL -w "GET :8080/_admin/stats -> HTTP %{http_code}`n" http://127.0.0.1:8080/_admin/stats
```

Kết quả đúng: `:8080/` và `:9090/` trả `200`; ba đường dẫn `/docs`, `/_admin`, `/_admin/stats` trên `:8080` đều trả `404`.

## 5. Truy cập thử từ thiết bị khác trong mạng LAN

Proxy đã lắng nghe trên `0.0.0.0:8080` nên các thiết bị khác (máy tính khác, điện thoại, máy tính bảng) dùng chung mạng LAN, Wi-Fi hoặc Hotspot với máy chủ chạy lab đều có thể mở trang TechMart. Trang SOC `:9090` vẫn chỉ mở trên `127.0.0.1` của máy chạy lab.

1. Lấy địa chỉ IPv4 thật của máy chạy lab: dùng địa chỉ ở dòng `Demo LAN` do `start_lab.ps1` in ra, hoặc chạy `ipconfig` trong PowerShell/CMD và xem mục `IPv4 Address` dưới `Wireless LAN adapter Wi-Fi` hoặc `Ethernet adapter` (bỏ qua các adapter ảo như `VMware Network Adapter VMnet1`, `VMnet8`, `vEthernet`).
2. Nếu thiết bị khác không tải được trang do Windows Firewall chặn, mở PowerShell với quyền Administrator và thêm rule tạm cho cổng `8080`:

   ```powershell
   New-NetFirewallRule -DisplayName "DDoS_Lab_8080_Temp" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8080 -Profile Private
   ```

   Lưu ý: rule trên chỉ áp dụng khi mạng đang ở hồ sơ `Private`. Nếu Windows đặt mạng hiện tại là `Public` (kiểm tra bằng `Get-NetConnectionProfile`), chuyển mạng đó sang `Private` hoặc đổi tham số trong lệnh trên thành `-Profile Any`.

3. Trên thiết bị test cùng mạng, mở trình duyệt và truy cập:

   ```text
   http://<IP-LAN>:8080/
   ```

   Nếu mạng Wi-Fi chung (quán cà phê, trường học, công ty) bật AP Isolation chặn các thiết bị giao tiếp trực tiếp, hãy chuyển sang nối các thiết bị qua cùng một mạng Hotspot hoặc mạng LAN riêng.

4. Sau khi thử xong, gỡ rule Firewall tạm:

   ```powershell
   Remove-NetFirewallRule -DisplayName "DDoS_Lab_8080_Temp"
   ```

## 6. Chạy 2 kịch bản thực nghiệm (S1 và S2)

### 6.1. Kịch bản S1: High-Rate Distributed HTTP Flood

Giả lập `6` IP bot (`10.10.0.1` đến `10.10.0.6` qua header `X-Simulated-IP`), chia đều `60` kết nối đồng thời gọi liên tục `/api/search?q=<từ-khóa>&sort=relevance` (xoay vòng 10 từ khóa cố định, không gắn tham số né cache `&r=`), làm nghẽn pool 4 luồng DB khi tắt phòng thủ.

```powershell
# Chạy benchmark tự động 3 pha (1_Baseline -> 2_Under_Attack_S1 -> 3_Mitigated_L1)
.\scripts\run_s1_benchmark.ps1

# Hoặc đổi tham số
.\scripts\run_s1_benchmark.ps1 -Duration 20 -LegitRPS 3.0 -AttackConcurrency 60 -Bots 6

# Hoặc chỉ bắn lưu lượng S1 để quan sát trên SOC
.\scripts\attack_s1.ps1 -Duration 20 -Concurrency 60 -Bots 6 -Target "http://127.0.0.1:8080"

# Trường hợp muốn chạy 1 nguồn IP cố định (tùy chọn -AttackerIP chỉ có hiệu lực khi -Bots 1)
.\scripts\attack_s1.ps1 -Duration 20 -Concurrency 60 -Bots 1 -AttackerIP "10.0.66.66" -Target "http://127.0.0.1:8080"
```

Kết quả tham chiếu S1 (`Duration=20s/pha`, `Legit=3.0 req/s`, `AttackConcurrency=60`, `Bots=6`):

| Pha | Chế độ | Legit OK | Search OK | p50 | p95 | Attack Sent (RPS) | 429 | 503 | 403 | Cache Hit | CPU Origin |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1_Baseline` | OFF | 100.00% | 100.00% | 13.09 ms | 65.74 ms | 0 (0.0) | 0 | 0 | 0 | 0 | 0.17% |
| `2_Under_Attack_S1` | OFF | 100.00% | 100.00% | 2,357.47 ms | 2,663.12 ms | 528 (26.40) | 0 | 0 | 0 | 0 | 8.15% |
| `3_Mitigated_L1` | L1 | 100.00% | 100.00% | 140.91 ms | 218.39 ms | 1,403 (70.15) | 376 | 55 | 0 | 968 | 0.28% |

Khi không bật phòng thủ, p95 tăng từ `65.74 ms` lên `2,663.12 ms` (~40,5 lần) và CPU Origin tăng từ `0.17%` lên `8.15%`. Bật L1 chặn `376` request vượt ngưỡng tốc độ bằng `429`, giảm tải `55` request bằng `503` khi tranh chấp cache lúc mới nạp/hết TTL và phục vụ `968` request từ cache, giữ `Legit OK` và `Search OK` ở `100.00%`, đưa p95 về `218.39 ms` và CPU Origin về `0.28%`.

### 6.2. Kịch bản S2: Low-Rate Distributed Flood

Giả lập `45` IP (`10.20.0.1` đến `10.20.0.45`), mỗi IP gửi `3.0 req/s` (dưới ngưỡng Rate Limit `8 req/s` nên không bị `429`) kèm tham số `&r=...` đổi liên tục để tránh TTL Cache. Tổng tải ~135 req/s đi qua L1 và làm đầy Semaphore `503`, cần bật thêm L2 (`l1_l2`) để cách ly động các IP bot.

```powershell
# Chạy benchmark tự động 4 pha (1_Baseline -> 2_Under_Attack_S2 -> 3_L1_Only_Bypassed -> 4_Mitigated_L1_L2)
.\scripts\run_s2_benchmark.ps1

# Hoặc đổi tham số
.\scripts\run_s2_benchmark.ps1 -Duration 22 -LegitRPS 3.0 -Bots 45 -RpsPerBot 3.0

# Hoặc chỉ bắn lưu lượng S2 thủ công
.\scripts\attack_s2.ps1 -Duration 22 -Bots 45 -RpsPerBot 3.0 -Target "http://127.0.0.1:8080"
```

Chạy thêm lưu lượng người dùng hợp lệ khi demo thủ công:

```powershell
& .\.venv\Scripts\python.exe -m scripts.legit_probe --target http://127.0.0.1:8080 --duration 20 --rps 3.0 --ip 10.0.1.10
```

Kết quả tham chiếu S2 (`Duration=22s/pha`, `Legit=3.0 req/s`, `45 IP x 3.0 req/s`):

| Pha | Chế độ | Legit OK | Search OK | p50 | p95 | Attack Sent (RPS) | 429 | 503 | 403 | Cache Hit | CPU Origin |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1_Baseline` | OFF | 100.00% | 100.00% | 6.37 ms | 49.99 ms | 0 (0.0) | 0 | 0 | 0 | 0 | 0.21% |
| `2_Under_Attack_S2` | OFF | 100.00% | 100.00% | 1,213.09 ms | 1,464.88 ms | 771 (35.05) | 0 | 0 | 0 | 0 | 8.03% |
| `3_L1_Only_Bypassed` | L1 | 82.81% | 62.07% | 17.22 ms | 212.29 ms | 2,892 (131.45) | 0 | 2,153 | 0 | 14 | 8.89% |
| `4_Mitigated_L1_L2` | L1_L2 | 100.00% | 100.00% | 12.73 ms | 46.49 ms | 2,866 (130.27) | 0 | 117 | 2,686 | 23 | 0.88% |

Ở pha `3_L1_Only_Bypassed`, L1 không phát sinh `429`, cache chỉ hit `14` lần, `2,153` phản hồi `503` kéo tỷ lệ tìm kiếm thành công của người dùng xuống `62.07%`. Khi bật `l1_l2`, L2 cách ly `2,686` request bot bằng `403`, tỷ lệ thành công trở lại `100%`, p95 về `46.49 ms` và CPU Origin hạ xuống `0.88%`.

Mỗi lần chạy benchmark sẽ sinh 3 file (`.csv`, `.json`, `.html`) trong thư mục `results\`. Mở file `s1_report_*.html` hoặc `s2_report_*.html` bằng trình duyệt để xem biểu đồ.

## 7. Dừng hệ thống

```powershell
.\scripts\stop_lab.ps1
Get-NetTCPConnection -LocalPort 8000,8080,9090 -ErrorAction SilentlyContinue
```

Lệnh kiểm tra cổng không trả về dòng nào nghĩa là Origin và Proxy đã tắt hẳn.

## 8. Lỗi thường gặp

| Hiện tượng | Cách xử lý |
| :--- | :--- |
| `running scripts is disabled on this system` | Chạy `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` trong cửa sổ PowerShell hiện tại. |
| `'python' is not recognized` | Cài Python 3.10+, tích `Add python.exe to PATH`, mở lại PowerShell. |
| `start_lab.ps1` báo không kết nối được hoặc `WinError 10048` | Chạy `.\scripts\stop_lab.ps1`. Nếu cổng vẫn bận, tìm PID bằng `Get-NetTCPConnection -LocalPort 8000,8080,9090 -ErrorAction SilentlyContinue` và tắt bằng `Stop-Process -Id <PID> -Force`. Xem thêm `logs\origin_err.log`, `logs\proxy_err.log`. |
| Lỗi hiển thị dấu tiếng Việt trong terminal | Chạy `chcp 65001` và `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`. |
| `ModuleNotFoundError: No module named 'fastapi'` (hoặc `'httpx'`, `'psutil'`) | Chạy lại `.\scripts\setup_env.ps1` và gọi script bằng `.ps1` hoặc `& .\.venv\Scripts\python.exe -m ...`. |
| Thiếu `data\eshop.db` | Chạy `& .\.venv\Scripts\python.exe -m app.seed_db`. |

## 9. Phạm vi sử dụng

Mã nguồn và hai script tạo tải (`scripts/attack_s1_http_flood.py`, `scripts/attack_s2_low_rate_distributed.py`) chỉ dùng cho học tập và thực nghiệm cục bộ trên máy cá nhân (`127.0.0.1`). Không dùng để gửi lưu lượng tới hệ thống hoặc máy chủ không có sự cho phép của chủ sở hữu.
