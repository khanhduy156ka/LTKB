"""
Edge Reverse Proxy & SOC Defense Console (Tách biệt Data Plane và Management Plane).
  - Data Plane (0.0.0.0:8080)       : Tiếp nhận lưu lượng công cộng, bảo vệ Origin 127.0.0.1:8000.
                                      Chặn mọi truy cập /_admin/* từ bên ngoài (404).
  - Management Plane (127.0.0.1:9090): Bảng giám sát SOC (/monitor) và API điều khiển chế độ
                                      phòng thủ (off | l1 | l2 | l1_l2), hoàn toàn cô lập.
"""
import asyncio
import json
import time
import uuid
from collections import Counter
from typing import Dict, Optional

import httpx
from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from app.config import (
    ADMIN_HOST,
    ADMIN_PORT,
    ALLOW_SIMULATED_IP,
    ANOMALY_WINDOW_SEC,
    BASELINE_PATH,
    CONCURRENCY_ACQUIRE_TIMEOUT,
    DEFAULT_BASELINE_SEARCH_RPS,
    DEFAULT_BASELINE_UNIQUE_SEARCH_IPS,
    DEFAULT_DEFENSE_MODE,
    IP_PROFILE_WINDOW_SEC,
    LOGS_DIR,
    MAX_SEARCH_CONCURRENCY,
    ORIGIN_URL,
    PROXY_HOST,
    PROXY_LOG_PATH,
    PROXY_PORT,
    QUARANTINE_TTL_SEC,
    RATE_LIMIT_BURST,
    RATE_LIMIT_RPS,
    SEARCH_CACHE_MAX_ENTRIES,
    SEARCH_CACHE_TTL_SEC,
    UPSTREAM_TIMEOUT_SEC,
)
from app.defense_engine import BaselineAnomalyShield, TokenBucketLimiter, TTLCache

# Data Plane: Không mở /docs hay /openapi.json ra ngoài
app = FastAPI(
    title="TechMart Edge Gateway",
    version="2.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Management Plane: Chỉ lắng nghe nội bộ 127.0.0.1:9090
admin_app = FastAPI(title="TechMart Edge Shield - SOC Console", version="2.1.0")


class ProxyState:
    def __init__(self):
        self.defense_mode: str = DEFAULT_DEFENSE_MODE  # "off" | "l1" | "l2" | "l1_l2"
        self.limiter = TokenBucketLimiter(RATE_LIMIT_RPS, RATE_LIMIT_BURST)
        self.cache = TTLCache(SEARCH_CACHE_TTL_SEC, SEARCH_CACHE_MAX_ENTRIES)
        self.anomaly_shield = BaselineAnomalyShield(
            window_sec=ANOMALY_WINDOW_SEC,
            ip_window_sec=IP_PROFILE_WINDOW_SEC,
            quarantine_ttl_sec=QUARANTINE_TTL_SEC,
            baseline_search_rps=DEFAULT_BASELINE_SEARCH_RPS,
            baseline_unique_search_ips=DEFAULT_BASELINE_UNIQUE_SEARCH_IPS,
            baseline_path=BASELINE_PATH,
        )
        self.search_semaphore = asyncio.Semaphore(MAX_SEARCH_CONCURRENCY)
        self.active_search_in_flight: int = 0
        self.client: Optional[httpx.AsyncClient] = None
        self.log_file = None
        self.reset_stats()

    @property
    def l1_enabled(self) -> bool:
        return self.defense_mode in {"l1", "l1_l2"}

    @property
    def l2_enabled(self) -> bool:
        return self.defense_mode in {"l2", "l1_l2"}

    def reset_stats(self) -> None:
        self.started_at = time.time()
        self.total_requests = 0
        self.status_counts: Counter = Counter()
        self.action_counts: Counter = Counter()
        self.ip_counts: Counter = Counter()
        self.limiter.reset()
        self.cache.clear()
        self.anomaly_shield.reset_runtime()


state = ProxyState()


def _extract_client_ip(request: Request) -> str:
    if ALLOW_SIMULATED_IP:
        sim_ip = request.headers.get("X-Simulated-IP")
        if sim_ip:
            return sim_ip.strip()
    return request.client.host if request.client else "unknown"


def _log_event(
    client_ip: str,
    method: str,
    path: str,
    query: str,
    status_code: int,
    latency_ms: float,
    action: str,
) -> None:
    state.total_requests += 1
    state.status_counts[str(status_code)] += 1
    state.action_counts[action] += 1
    state.ip_counts[client_ip] += 1

    if state.log_file is not None:
        record = {
            "ts": round(time.time(), 3),
            "ip": client_ip,
            "method": method,
            "path": path,
            "query": query,
            "status": status_code,
            "latency_ms": round(latency_ms, 2),
            "defense_mode": state.defense_mode,
            "action": action,
        }
        state.log_file.write(json.dumps(record, ensure_ascii=False) + "\n")


def _waf_block_response(
    request: Request,
    path: str,
    status_code: int,
    title: str,
    message: str,
    req_id: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Response:
    headers = {"X-Request-ID": req_id}
    if extra_headers:
        headers.update(extra_headers)

    accept = request.headers.get("accept", "")
    if "text/html" in accept and not path.startswith("/api/"):
        html = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{status_code} — {title}</title>
  <style>
    body {{ margin:0; font-family:"Segoe UI", system-ui, sans-serif; background:#f8fafc; color:#0f172a; display:flex; align-items:center; justify-content:center; min-height:100vh; padding:20px; }}
    .box {{ max-width:520px; width:100%; background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:28px; box-shadow:0 8px 24px rgba(15,23,42,0.06); }}
    .code {{ font-size:13px; font-weight:700; color:#b91c1c; letter-spacing:0.6px; text-transform:uppercase; }}
    h1 {{ margin:8px 0 12px; font-size:22px; }}
    p {{ margin:0 0 18px; color:#475569; line-height:1.55; font-size:14px; }}
    .meta {{ border-top:1px solid #e2e8f0; padding-top:12px; font-size:12px; color:#64748b; display:flex; justify-content:space-between; }}
  </style>
</head>
<body>
  <div class="box">
    <div class="code">HTTP {status_code} • Edge Security Gateway</div>
    <h1>{title}</h1>
    <p>{message}</p>
    <div class="meta"><span>TechMart Edge Protection</span><span>Request ID: {req_id}</span></div>
  </div>
</body>
</html>"""
        return HTMLResponse(content=html, status_code=status_code, headers=headers)

    return JSONResponse(
        status_code=status_code,
        content={"detail": message, "request_id": req_id},
        headers=headers,
    )


@app.on_event("startup")
async def on_startup() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    state.log_file = open(PROXY_LOG_PATH, "a", encoding="utf-8", buffering=1)
    state.client = httpx.AsyncClient(
        base_url=ORIGIN_URL,
        timeout=httpx.Timeout(UPSTREAM_TIMEOUT_SEC),
        limits=httpx.Limits(max_connections=400, max_keepalive_connections=80),
    )


@app.on_event("shutdown")
async def on_shutdown() -> None:
    if state.client:
        await state.client.aclose()
    if state.log_file:
        state.log_file.close()


# ==============================================================================
# MANAGEMENT PLANE (127.0.0.1:9090) — Bảng điều khiển SOC & API quản trị nội bộ
# ==============================================================================
@admin_app.get("/health")
async def admin_health():
    return {"status": "ok", "service": "edge-soc-admin", "defense_mode": state.defense_mode}


@admin_app.get("/_admin/stats")
async def admin_stats():
    uptime = max(1.0, time.time() - state.started_at)
    return {
        "defense_mode": state.defense_mode,
        "l1_enabled": state.l1_enabled,
        "l2_enabled": state.l2_enabled,
        "config": {
            "rate_limit_rps": RATE_LIMIT_RPS,
            "rate_limit_burst": RATE_LIMIT_BURST,
            "max_search_concurrency": MAX_SEARCH_CONCURRENCY,
            "cache_ttl_sec": SEARCH_CACHE_TTL_SEC,
            "quarantine_ttl_sec": QUARANTINE_TTL_SEC,
        },
        "uptime_sec": round(uptime, 1),
        "total_requests": state.total_requests,
        "avg_rps": round(state.total_requests / uptime, 2),
        "active_search_in_flight": state.active_search_in_flight,
        "status_counts": dict(state.status_counts),
        "action_counts": dict(state.action_counts),
        "top_ips": state.ip_counts.most_common(10),
        "anomaly": state.anomaly_shield.snapshot(),
    }


@admin_app.post("/_admin/defense")
async def set_defense(mode: str = Query(..., pattern="^(off|l1|l2|l1_l2)$")):
    state.defense_mode = mode
    state.limiter.reset()
    state.cache.clear()
    state.anomaly_shield.reset_runtime()
    return {"defense_mode": state.defense_mode, "message": f"Defense mode set to {mode.upper()}"}


@admin_app.post("/_admin/baseline")
async def calibrate_baseline(
    search_rps: float = Query(..., ge=0.5, le=100.0),
    unique_search_ips: int = Query(..., ge=1, le=100),
):
    saved = state.anomaly_shield.update_baseline(search_rps, unique_search_ips)
    return {"status": "calibrated", "baseline": saved}


@admin_app.post("/_admin/reset-stats")
async def reset_stats():
    state.reset_stats()
    return {"status": "reset_ok"}


MONITOR_HTML = """<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <title>TechMart Edge Shield — SOC Console (Management Plane :9090)</title>
  <style>
    * { box-sizing:border-box; font-family:"Segoe UI", system-ui, sans-serif; }
    body { margin:0; background:#0f172a; color:#e2e8f0; padding:20px; }
    .wrap { max-width:1120px; margin:0 auto; }
    .top { display:flex; justify-content:space-between; align-items:flex-start; flex-wrap:wrap; gap:14px; margin-bottom:16px; border-bottom:1px solid #1e293b; padding-bottom:14px; }
    .sub { font-size:12px; color:#94a3b8; margin-top:4px; }
    .btn { padding:9px 14px; border:2px solid transparent; border-radius:8px; font-weight:700; cursor:pointer; color:#fff; font-size:13px; transition:opacity 0.15s, border-color 0.15s, box-shadow 0.15s; }
    .btn:hover { opacity:0.92; }
    .btn.active-mode { border-color:#f8fafc; box-shadow:0 0 0 2px rgba(248,250,252,0.28); }
    .btn-off { background:#dc2626; }
    .btn-l1 { background:#d97706; }
    .btn-l2-only { background:#2563eb; }
    .btn-l1l2 { background:#16a34a; }
    .btn-reset { background:#475569; }
    .cards { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px; margin-bottom:16px; }
    .card { background:#1e293b; border-radius:10px; padding:12px; border:1px solid #334155; }
    .label { font-size:12px; color:#94a3b8; }
    .val { font-size:24px; font-weight:700; margin-top:4px; }
    .row2 { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
    @media (max-width:780px){ .row2 { grid-template-columns:1fr; } }
    table { width:100%; border-collapse:collapse; background:#1e293b; border-radius:10px; overflow:hidden; margin-top:8px; }
    th, td { padding:9px 12px; text-align:left; border-bottom:1px solid #334155; font-size:13px; }
    th { background:#334155; color:#f8fafc; }
    .pill { padding:4px 10px; border-radius:999px; font-weight:700; font-size:12px; }
    .p-ok { background:#14532d; color:#86efac; }
    .p-warn { background:#78350f; color:#fde68a; }
    .p-info { background:#1e3a8a; color:#93c5fd; }
    .p-err { background:#7f1d1d; color:#fca5a5; }
    .p-off { background:#334155; color:#94a3b8; }
    .alert-box { background:#1e293b; border:1px solid #334155; border-radius:10px; padding:12px; margin-bottom:16px; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <div>
        <h2 style="margin:0;">TechMart Edge Shield — SOC Monitoring Console</h2>
        <div class="sub">Management Plane: 127.0.0.1:9090 &nbsp;|&nbsp; Public Data Plane: 0.0.0.0:8080 &nbsp;|&nbsp; Upstream Origin: 127.0.0.1:8000</div>
        <div style="margin-top:8px; display:flex; gap:10px; flex-wrap:wrap; font-size:13px; align-items:center;">
          <span>Chế độ: <span id="modePill" class="pill p-err">OFF</span></span>
          <span>Lớp L1 (Rate/Sem/Cache): <span id="l1Pill" class="pill p-off">TẮT</span></span>
          <span>Lớp L2 (Baseline Shield): <span id="l2Pill" class="pill p-off">TẮT</span></span>
          <span>Lưu lượng: <span id="anomPill" class="pill p-ok">NORMAL (0/100)</span></span>
        </div>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        <button class="btn btn-off" data-mode="off" onclick="setMode('off')">BYPASS (OFF)</button>
        <button class="btn btn-l1" data-mode="l1" onclick="setMode('l1')">CHỈ L1</button>
        <button class="btn btn-l2-only" data-mode="l2" onclick="setMode('l2')">CHỈ L2</button>
        <button class="btn btn-l1l2" data-mode="l1_l2" onclick="setMode('l1_l2')">ĐA LỚP L1 + L2</button>
        <button class="btn btn-reset" onclick="resetStats()">Reset Bộ Đếm</button>
      </div>
    </div>

    <div class="cards">
      <div class="card"><div class="label">Tổng yêu cầu</div><div class="val" id="totalReq">0</div></div>
      <div class="card"><div class="label">Hợp lệ (200)</div><div class="val" style="color:#4ade80;" id="okReq">0</div></div>
      <div class="card"><div class="label">Rate Limit L1 (429)</div><div class="val" style="color:#fbbf24;" id="rlReq">0</div></div>
      <div class="card"><div class="label">Ngắt tải L1 (503)</div><div class="val" style="color:#fb923c;" id="concReq">0</div></div>
      <div class="card"><div class="label">Cách ly L2 (403)</div><div class="val" style="color:#c084fc;" id="anomReq">0</div></div>
      <div class="card"><div class="label">Edge Cache Hit</div><div class="val" style="color:#38bdf8;" id="cacheReq">0</div></div>
      <div class="card"><div class="label">Lỗi Origin (502/504)</div><div class="val" style="color:#f87171;" id="errReq">0</div></div>
    </div>

    <div class="alert-box">
      <strong>Phân tích cửa sổ trượt 5s so với Baseline:</strong>
      <span id="baselineLine" style="margin-left:8px; color:#cbd5e1;">Đang thu thập...</span>
      <div id="alertList" style="margin-top:8px; font-size:13px; color:#fca5a5;"></div>
    </div>

    <div class="row2">
      <div>
        <h3 style="margin:4px 0; font-size:15px;">Top nguồn IP truy cập</h3>
        <table>
          <thead><tr><th>Địa chỉ IP</th><th>Số yêu cầu</th></tr></thead>
          <tbody id="ipRows"></tbody>
        </table>
      </div>
      <div>
        <h3 style="margin:4px 0; font-size:15px;">Danh sách IP đang bị cách ly (L2 Quarantine)</h3>
        <table>
          <thead><tr><th>Địa chỉ IP</th><th>Thời gian còn lại</th></tr></thead>
          <tbody id="qRows"></tbody>
        </table>
      </div>
    </div>
  </div>

  <script>
    function esc(s) {
      return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }
    async function setMode(m) {
      await fetch('/_admin/defense?mode=' + encodeURIComponent(m), { method: 'POST' });
      refresh();
    }
    async function resetStats() {
      await fetch('/_admin/reset-stats', { method: 'POST' });
      refresh();
    }
    async function refresh() {
      try {
        const r = await fetch('/_admin/stats');
        if (!r.ok) return;
        const d = await r.json();
        const mp = document.getElementById('modePill');
        const modeLabels = {
          'off': ['OFF (BYPASS)', 'p-err'],
          'l1': ['CHỈ L1', 'p-warn'],
          'l2': ['CHỈ L2', 'p-info'],
          'l1_l2': ['ĐA LỚP L1 + L2', 'p-ok']
        };
        const [mText, mCls] = modeLabels[d.defense_mode] || [d.defense_mode.toUpperCase(), 'p-err'];
        mp.textContent = mText;
        mp.className = 'pill ' + mCls;

        document.querySelectorAll('button[data-mode]').forEach(btn => {
          btn.classList.toggle('active-mode', btn.dataset.mode === d.defense_mode);
        });

        const l1p = document.getElementById('l1Pill');
        l1p.textContent = d.l1_enabled ? 'BẬT' : 'TẮT';
        l1p.className = 'pill ' + (d.l1_enabled ? 'p-warn' : 'p-off');

        const l2p = document.getElementById('l2Pill');
        l2p.textContent = d.l2_enabled ? 'BẬT' : 'TẮT';
        l2p.className = 'pill ' + (d.l2_enabled ? 'p-info' : 'p-off');

        const am = d.anomaly.metrics || {};
        const ap = document.getElementById('anomPill');
        ap.textContent = `${am.status || 'NORMAL'} (Score ${am.anomaly_score || 0}/100)`;
        ap.className = 'pill ' + (am.status === 'UNDER_ATTACK' ? 'p-err' : am.status === 'ELEVATED' ? 'p-warn' : 'p-ok');

        document.getElementById('totalReq').textContent = d.total_requests;
        document.getElementById('okReq').textContent = d.status_counts['200'] || 0;
        document.getElementById('rlReq').textContent = d.status_counts['429'] || 0;
        document.getElementById('concReq').textContent = d.status_counts['503'] || 0;
        document.getElementById('anomReq').textContent = d.status_counts['403'] || 0;
        document.getElementById('cacheReq').textContent = d.action_counts['cache_hit'] || 0;
        document.getElementById('errReq').textContent = (d.status_counts['502'] || 0) + (d.status_counts['504'] || 0);

        document.getElementById('baselineLine').textContent =
          `Search RPS: ${am.current_search_rps || 0} (Baseline ${am.baseline_search_rps || 0}) | ` +
          `Unique Search IPs: ${am.unique_search_ips || 0} (Baseline ${am.baseline_unique_search_ips || 0}) | ` +
          `Tỷ lệ truy vấn ngẫu nhiên: ${Math.round((am.unique_query_ratio || 0) * 100)}% | ` +
          `Đang cách ly: ${am.quarantined_count || 0}\u00A0IP`;

        const alerts = d.anomaly.recent_alerts || [];
        document.getElementById('alertList').innerHTML = alerts.length
          ? alerts.slice(0, 3).map(a => `• [${esc(a.level)}] ${esc(a.msg)}`).join('<br/>')
          : '<span style="color:#64748b;">Chưa ghi nhận cảnh báo bất thường.</span>';

        document.getElementById('ipRows').innerHTML = d.top_ips.map(([ip, cnt]) =>
          `<tr><td>${esc(ip)}</td><td><strong>${cnt}</strong></td></tr>`
        ).join('') || '<tr><td colspan="2">Chưa có lưu lượng</td></tr>';

        const qlist = d.anomaly.quarantined_ips || [];
        document.getElementById('qRows').innerHTML = qlist.map(q =>
          `<tr><td>${esc(q.ip)}</td><td>${q.remaining_sec}s</td></tr>`
        ).join('') || '<tr><td colspan="2">Không có IP nào bị cách ly</td></tr>';
      } catch (e) {}
    }
    setInterval(refresh, 1000);
    refresh();
  </script>
</body>
</html>
"""


@admin_app.get("/", response_class=HTMLResponse)
@admin_app.get("/monitor", response_class=HTMLResponse)
@admin_app.get("/_admin/monitor", response_class=HTMLResponse)
async def admin_monitor():
    return HTMLResponse(content=MONITOR_HTML)


# ==============================================================================
# DATA PLANE (0.0.0.0:8080) — Cổng lưu lượng công cộng bảo vệ Origin Server
# ==============================================================================
@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def reverse_proxy(full_path: str, request: Request):
    t0 = time.perf_counter()
    path = "/" + full_path
    query_str = request.url.query
    req_id = uuid.uuid4().hex[:12]

    # Tuyệt đối không cho phép truy cập đường dẫn quản trị hoặc tài liệu API từ cổng công cộng
    if (
        path == "/_admin"
        or path.startswith("/_admin/")
        or path in {"/docs", "/redoc", "/openapi.json"}
        or path.startswith("/docs/")
    ):
        return JSONResponse(status_code=404, content={"detail": "Not Found"}, headers={"X-Request-ID": req_id})

    client_ip = _extract_client_ip(request)
    is_heavy_search = path == "/api/search"

    # Giám sát Baseline luôn chạy nền để cấp dữ liệu cho SOC Console; chỉ chặn khi bật L2 (l2 hoặc l1_l2)
    if path != "/health":
        allowed_l2, _reason_l2 = state.anomaly_shield.inspect_and_decide(
            client_ip=client_ip,
            path=path,
            query_str=query_str,
            enforce=state.l2_enabled,
        )
        if not allowed_l2:
            dt_ms = (time.perf_counter() - t0) * 1000
            _log_event(client_ip, request.method, path, query_str, 403, dt_ms, "anomaly_blocked")
            return _waf_block_response(
                request=request,
                path=path,
                status_code=403,
                title="Truy cập bị từ chối",
                message="Hệ thống ghi nhận lưu lượng bất thường từ địa chỉ mạng của bạn. Yêu cầu tạm thời bị chặn theo chính sách bảo mật.",
                req_id=req_id,
            )

    # PHÒNG NGỰ 1 (L1): Rate Limiting + Short-TTL Cache + Concurrency Limiting (chỉ chạy khi l1 hoặc l1_l2)
    if state.l1_enabled and path != "/health":
        if not state.limiter.allow(client_ip):
            dt_ms = (time.perf_counter() - t0) * 1000
            _log_event(client_ip, request.method, path, query_str, 429, dt_ms, "rate_limited")
            return _waf_block_response(
                request=request,
                path=path,
                status_code=429,
                title="Quá nhiều yêu cầu",
                message="Địa chỉ của bạn đang gửi quá nhiều yêu cầu trong thời gian ngắn. Vui lòng thử lại sau giây lát.",
                req_id=req_id,
                extra_headers={"Retry-After": "1"},
            )

        if is_heavy_search and request.method == "GET":
            cache_key = f"{path}?{query_str}"
            cached = state.cache.get(cache_key)
            if cached is not None:
                body, content_type = cached
                dt_ms = (time.perf_counter() - t0) * 1000
                _log_event(client_ip, request.method, path, query_str, 200, dt_ms, "cache_hit")
                return Response(
                    content=body,
                    status_code=200,
                    media_type=content_type,
                    headers={"X-Cache": "HIT", "X-Request-ID": req_id},
                )

    acquired = False
    if state.l1_enabled and is_heavy_search:
        try:
            await asyncio.wait_for(state.search_semaphore.acquire(), timeout=CONCURRENCY_ACQUIRE_TIMEOUT)
            acquired = True
            state.active_search_in_flight += 1
        except asyncio.TimeoutError:
            dt_ms = (time.perf_counter() - t0) * 1000
            _log_event(client_ip, request.method, path, query_str, 503, dt_ms, "concurrency_shed")
            return _waf_block_response(
                request=request,
                path=path,
                status_code=503,
                title="Dịch vụ tạm thời bận",
                message="Hệ thống đang xử lý lượng truy cập lớn. Vui lòng thử lại sau vài giây.",
                req_id=req_id,
                extra_headers={"Retry-After": "1"},
            )

    try:
        target_url = f"{path}?{query_str}" if query_str else path
        upstream_resp = await state.client.request(
            method=request.method,
            url=target_url,
            content=await request.body(),
            headers={"X-Forwarded-For": client_ip, "X-Request-ID": req_id},
        )
        content_type = upstream_resp.headers.get("content-type", "application/json")
        body = upstream_resp.content

        if state.l1_enabled and is_heavy_search and request.method == "GET" and upstream_resp.status_code == 200:
            state.cache.set(f"{path}?{query_str}", body, content_type)

        dt_ms = (time.perf_counter() - t0) * 1000
        _log_event(client_ip, request.method, path, query_str, upstream_resp.status_code, dt_ms, "allow")
        resp_headers = {"X-Request-ID": req_id}
        if state.l1_enabled and is_heavy_search:
            resp_headers["X-Cache"] = "MISS"
        return Response(
            content=body,
            status_code=upstream_resp.status_code,
            media_type=content_type,
            headers=resp_headers,
        )
    except httpx.TimeoutException:
        dt_ms = (time.perf_counter() - t0) * 1000
        _log_event(client_ip, request.method, path, query_str, 504, dt_ms, "upstream_timeout")
        return _waf_block_response(
            request=request,
            path=path,
            status_code=504,
            title="Hết thời gian phản hồi",
            message="Máy chủ nội bộ không phản hồi kịp thời gian quy định. Vui lòng thử lại sau.",
            req_id=req_id,
        )
    except httpx.RequestError:
        dt_ms = (time.perf_counter() - t0) * 1000
        _log_event(client_ip, request.method, path, query_str, 502, dt_ms, "upstream_error")
        return _waf_block_response(
            request=request,
            path=path,
            status_code=502,
            title="Lỗi kết nối máy chủ",
            message="Không thể kết nối tới máy chủ dịch vụ. Vui lòng thử lại sau giây lát.",
            req_id=req_id,
        )
    finally:
        if acquired:
            state.active_search_in_flight -= 1
            state.search_semaphore.release()


async def run_dual_plane() -> None:
    import uvicorn

    data_cfg = uvicorn.Config(
        app,
        host=PROXY_HOST,
        port=PROXY_PORT,
        log_level="warning",
        access_log=False,
        server_header=False,
    )
    admin_cfg = uvicorn.Config(
        admin_app,
        host=ADMIN_HOST,
        port=ADMIN_PORT,
        log_level="warning",
        access_log=False,
    )
    data_server = uvicorn.Server(data_cfg)
    admin_server = uvicorn.Server(admin_cfg)
    admin_server.install_signal_handlers = lambda: None

    async def _run_data():
        await data_server.serve()
        admin_server.should_exit = True

    async def _run_admin():
        await admin_server.serve()
        data_server.should_exit = True

    await asyncio.gather(_run_data(), _run_admin())


if __name__ == "__main__":
    asyncio.run(run_dual_plane())
