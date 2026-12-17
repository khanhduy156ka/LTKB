"""
Origin Web Server (TechMart) - Chạy trên 127.0.0.1:8000 (ẩn sau Reverse Proxy).
Cung cấp giao diện bán lẻ thiết bị công nghệ và các API dữ liệu sản phẩm:
  - Trang chủ (GET /) và danh mục sản phẩm có phân trang (GET /api/featured).
  - Xem chi tiết sản phẩm (GET /api/products/{id}).
  - Tìm kiếm, lọc, sắp xếp và phân trang toàn văn (GET /api/search?q=...) trên pool 4 luồng SQLite.
"""
import asyncio
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.config import DB_PATH, ORIGIN_DB_WORKERS
from app.seed_db import seed_database

app = FastAPI(title="TechMart Storefront", version="2.1.0", docs_url=None, redoc_url=None, openapi_url=None)

DB_EXECUTOR = ThreadPoolExecutor(max_workers=ORIGIN_DB_WORKERS, thread_name_prefix="origin-db")
_thread_local = threading.local()


def _get_conn() -> sqlite3.Connection:
    conn = getattr(_thread_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _thread_local.conn = conn
    return conn


@app.on_event("startup")
def on_startup() -> None:
    if not DB_PATH.exists():
        seed_database()


@app.on_event("shutdown")
def on_shutdown() -> None:
    DB_EXECUTOR.shutdown(wait=False)


def _db_featured(page: int, page_size: int) -> dict:
    conn = _get_conn()
    total = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    total_pages = max(1, (total + page_size - 1) // page_size)
    safe_page = max(1, min(page, total_pages))
    offset = (safe_page - 1) * page_size
    rows = conn.execute(
        "SELECT id, sku, name, category, brand, price, rating, stock FROM products ORDER BY id LIMIT ? OFFSET ?",
        (page_size, offset),
    ).fetchall()
    return {
        "total_products": total,
        "page": safe_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "items": [dict(r) for r in rows],
    }


def _db_get_product(product_id: int) -> Optional[dict]:
    conn = _get_conn()
    row = conn.execute(
        "SELECT id, sku, name, category, brand, price, rating, stock, description FROM products WHERE id = ?",
        (product_id,),
    ).fetchone()
    return dict(row) if row else None


def _db_heavy_search(q: str, category: str, sort: str, page: int, page_size: int) -> dict:
    """Truy vấn tìm kiếm, xếp hạng và phân trang trực tiếp trên bảng sản phẩm SQLite."""
    t0 = time.perf_counter()
    conn = _get_conn()
    pattern = f"%{q.strip()}%"

    if category and category != "ALL":
        sql = """
            SELECT id, sku, name, category, brand, price, rating, stock, description
            FROM products
            WHERE category = ? AND (name LIKE ? OR description LIKE ? OR category LIKE ?)
        """
        rows = conn.execute(sql, (category, pattern, pattern, pattern)).fetchall()
    else:
        sql = """
            SELECT id, sku, name, category, brand, price, rating, stock, description
            FROM products
            WHERE name LIKE ? OR description LIKE ? OR category LIKE ?
        """
        rows = conn.execute(sql, (pattern, pattern, pattern)).fetchall()

    q_lower = q.strip().lower()
    scored = []
    price_sum = 0
    for r in rows:
        price_val = r["price"]
        price_sum += price_val
        name_lower = r["name"].lower()
        score = (3 if q_lower and q_lower in name_lower else 1) + r["rating"] * 0.5
        scored.append((score, price_val, r))

    if sort == "price_asc":
        scored.sort(key=lambda x: x[1])
    elif sort == "price_desc":
        scored.sort(key=lambda x: x[1], reverse=True)
    else:
        scored.sort(key=lambda x: (x[0], x[2]["rating"]), reverse=True)

    total_matches = len(scored)
    total_pages = max(1, (total_matches + page_size - 1) // page_size)
    safe_page = max(1, min(page, total_pages))
    offset = (safe_page - 1) * page_size

    avg_price = int(price_sum / total_matches) if total_matches else 0
    page_items = [
        {
            "id": r["id"],
            "sku": r["sku"],
            "name": r["name"],
            "category": r["category"],
            "brand": r["brand"],
            "price": r["price"],
            "rating": r["rating"],
            "stock": r["stock"],
        }
        for _, _, r in scored[offset : offset + page_size]
    ]
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "query": q,
        "category": category or "ALL",
        "sort": sort,
        "page": safe_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "total_matches": total_matches,
        "avg_price": avg_price,
        "origin_compute_ms": elapsed_ms,
        "items": page_items,
    }


@app.get("/health")
async def health():
    return {"status": "ok", "service": "origin-eshop", "workers": ORIGIN_DB_WORKERS}


@app.get("/api/featured")
async def get_featured(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=60),
):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(DB_EXECUTOR, _db_featured, page, page_size)


@app.get("/api/products/{product_id}")
async def get_product(product_id: int):
    loop = asyncio.get_running_loop()
    item = await loop.run_in_executor(DB_EXECUTOR, _db_get_product, product_id)
    if not item:
        raise HTTPException(status_code=404, detail="Không tìm thấy sản phẩm")
    return item


@app.get("/api/search")
async def search_products(
    q: str = Query(default="Laptop", max_length=80),
    category: str = Query(default="ALL", max_length=40),
    sort: str = Query(default="relevance", max_length=20),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=60),
    limit: Optional[int] = Query(default=None, ge=1, le=60),
):
    effective_size = limit if limit is not None else page_size
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(DB_EXECUTOR, _db_heavy_search, q, category, sort, page, effective_size)


ESHOP_HTML = """<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>TechMart — Hệ thống bán lẻ Laptop &amp; Thiết bị Công nghệ</title>
  <style>
    :root {
      --bg: #f5f6f8;
      --surface: #ffffff;
      --brand: #d70018;
      --brand-dark: #b30014;
      --ink: #18181b;
      --muted: #64748b;
      --line: #e4e4e7;
      --ok: #15803d;
    }
    * { box-sizing: border-box; font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--ink); min-height: 100vh; display: flex; flex-direction: column; }

    .topbar { background: #18181b; color: #d4d4d8; font-size: 12px; padding: 6px 0; }
    .topbar-inner { max-width: 1180px; margin: 0 auto; padding: 0 16px; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; }

    header { background: var(--brand); color: #fff; position: sticky; top: 0; z-index: 20; box-shadow: 0 2px 10px rgba(0,0,0,0.08); }
    .header-inner { max-width: 1180px; margin: 0 auto; padding: 12px 16px; display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
    .logo { font-size: 22px; font-weight: 800; letter-spacing: -0.4px; color: #fff; text-decoration: none; white-space: nowrap; }
    .logo span { font-weight: 400; opacity: 0.9; font-size: 13px; display: block; line-height: 1.1; }

    .search-form { flex: 1; min-width: 240px; display: flex; background: #fff; border-radius: 8px; overflow: hidden; }
    .search-form input { flex: 1; border: none; padding: 10px 14px; font-size: 14px; outline: none; color: var(--ink); }
    .search-form button { background: #18181b; color: #fff; border: none; padding: 0 18px; font-size: 14px; font-weight: 600; cursor: pointer; }
    .search-form button:hover { background: #27272a; }

    .header-actions { display: flex; align-items: center; gap: 12px; font-size: 13px; white-space: nowrap; }
    .cart-pill { background: rgba(255,255,255,0.16); padding: 8px 14px; border-radius: 8px; font-weight: 600; cursor: pointer; border: 1px solid rgba(255,255,255,0.25); color: #fff; }

    .cat-nav { background: var(--surface); border-bottom: 1px solid var(--line); }
    .cat-inner { max-width: 1180px; margin: 0 auto; padding: 10px 16px; display: flex; gap: 8px; overflow-x: auto; align-items: center; justify-content: space-between; flex-wrap: wrap; }
    .cat-list { display: flex; gap: 8px; flex-wrap: wrap; }
    .cat-btn { background: #f4f4f5; color: #27272a; border: 1px solid transparent; padding: 7px 14px; border-radius: 999px; font-size: 13px; font-weight: 600; cursor: pointer; }
    .cat-btn:hover { background: #e4e4e7; }
    .cat-btn.active { background: #fef2f2; color: var(--brand); border-color: #fecaca; }

    .sort-wrap { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--muted); }
    .sort-wrap select { padding: 6px 10px; border: 1px solid var(--line); border-radius: 6px; font-size: 13px; background: #fff; color: var(--ink); }

    main { max-width: 1180px; width: 100%; margin: 20px auto 36px; padding: 0 16px; flex: 1; }
    .section-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 14px; flex-wrap: wrap; gap: 8px; scroll-margin-top: 76px; }
    .section-head h1 { margin: 0; font-size: 20px; font-weight: 700; }
    .result-count { font-size: 13px; color: var(--muted); }

    .notice { display: none; background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; padding: 12px 16px; border-radius: 8px; margin-bottom: 16px; font-size: 14px; }

    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(255px, 1fr)); gap: 16px; }
    .card { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 16px; display: flex; flex-direction: column; justify-content: space-between; transition: box-shadow 0.15s ease, transform 0.15s ease; }
    .card:hover { box-shadow: 0 6px 18px rgba(0,0,0,0.07); transform: translateY(-1px); }
    .tag-row { display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: var(--muted); margin-bottom: 8px; }
    .brand-tag { background: #f4f4f5; color: #3f3f46; padding: 2px 8px; border-radius: 4px; font-weight: 600; }
    .card h3 { margin: 0 0 10px; font-size: 15px; line-height: 1.4; font-weight: 600; color: var(--ink); }
    .price { font-size: 18px; font-weight: 700; color: var(--brand); margin: 4px 0 8px; }
    .stock-line { display: flex; justify-content: space-between; font-size: 12px; color: var(--muted); margin-bottom: 12px; }
    .in-stock { color: var(--ok); font-weight: 600; }
    .card-actions { display: flex; gap: 8px; }
    .btn-detail { flex: 1; background: #fff; color: var(--ink); border: 1px solid var(--line); padding: 8px 10px; border-radius: 6px; font-size: 13px; font-weight: 600; cursor: pointer; }
    .btn-detail:hover { background: #f4f4f5; }
    .btn-buy { background: var(--brand); color: #fff; border: none; padding: 8px 12px; border-radius: 6px; font-size: 13px; font-weight: 600; cursor: pointer; }
    .btn-buy:hover { background: var(--brand-dark); }

    .pagination-bar { margin-top: 24px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 12px 16px; }
    .page-info { font-size: 13px; color: var(--muted); }
    .page-controls { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .pg-btn { min-width: 34px; height: 34px; padding: 0 10px; border-radius: 6px; border: 1px solid var(--line); background: #fff; color: var(--ink); font-size: 13px; font-weight: 600; cursor: pointer; }
    .pg-btn:hover:not(:disabled) { background: #f4f4f5; }
    .pg-btn.active { background: var(--brand); color: #fff; border-color: var(--brand); }
    .pg-btn:disabled { opacity: 0.45; cursor: not-allowed; }
    .pg-dots { color: var(--muted); padding: 0 4px; font-size: 13px; }

    .modal { position: fixed; inset: 0; background: rgba(0,0,0,0.5); display: none; align-items: center; justify-content: center; padding: 16px; z-index: 50; }
    .modal-box { background: #fff; border-radius: 12px; max-width: 540px; width: 100%; padding: 24px; box-shadow: 0 18px 40px rgba(0,0,0,0.2); }
    .modal-box h2 { margin: 8px 0; font-size: 19px; line-height: 1.35; }
    .modal-desc { color: #3f3f46; font-size: 14px; line-height: 1.6; margin: 12px 0 18px; }
    .modal-foot { display: flex; justify-content: flex-end; gap: 10px; }

    .drawer-backdrop { position: fixed; inset: 0; background: rgba(15,23,42,0.48); display: none; justify-content: flex-end; z-index: 60; }
    .drawer-backdrop.open { display: flex; }
    .drawer { background: #fff; width: 100%; max-width: 430px; height: 100%; display: flex; flex-direction: column; box-shadow: -8px 0 32px rgba(15,23,42,0.18); }
    .drawer-head { padding: 18px 20px; border-bottom: 1px solid var(--line); display: flex; justify-content: space-between; align-items: center; }
    .drawer-head h2 { margin: 0; font-size: 18px; }
    .drawer-close { background: #f4f4f5; border: none; width: 32px; height: 32px; border-radius: 8px; font-size: 18px; cursor: pointer; color: var(--ink); line-height: 1; }
    .drawer-close:hover { background: #e4e4e7; }
    .drawer-body { flex: 1; overflow-y: auto; padding: 16px 20px; }
    .cart-empty { text-align: center; color: var(--muted); padding: 48px 12px; font-size: 14px; line-height: 1.6; }
    .cart-item { border: 1px solid var(--line); border-radius: 10px; padding: 12px; margin-bottom: 12px; background: #fafafa; }
    .cart-item-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
    .cart-item-name { font-size: 14px; font-weight: 600; line-height: 1.35; color: var(--ink); }
    .cart-item-sku { font-size: 12px; color: var(--muted); margin-top: 2px; }
    .cart-remove { background: transparent; border: none; color: #dc2626; font-size: 12px; font-weight: 600; cursor: pointer; padding: 2px 6px; border-radius: 4px; white-space: nowrap; }
    .cart-remove:hover { background: #fee2e2; }
    .cart-item-bottom { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; gap: 8px; }
    .qty-box { display: inline-flex; align-items: center; border: 1px solid var(--line); border-radius: 6px; background: #fff; overflow: hidden; }
    .qty-btn { width: 28px; height: 28px; border: none; background: #fff; color: var(--ink); font-size: 15px; font-weight: 700; cursor: pointer; }
    .qty-btn:hover { background: #f4f4f5; }
    .qty-val { min-width: 30px; text-align: center; font-size: 13px; font-weight: 600; }
    .cart-item-sub { font-size: 14px; font-weight: 700; color: var(--brand); }
    .drawer-foot { border-top: 1px solid var(--line); padding: 16px 20px; background: #fff; }
    .cart-total-row { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 12px; }
    .cart-total-label { font-size: 14px; color: var(--muted); }
    .cart-total-val { font-size: 20px; font-weight: 800; color: var(--brand); }
    .drawer-actions { display: flex; gap: 10px; }
    .drawer-actions .btn-detail { flex: 0 0 auto; padding: 10px 14px; }
    .drawer-actions .btn-buy { flex: 1; padding: 10px 14px; font-size: 14px; }
    .checkout-done { background: #f0fdf4; border: 1px solid #bbf7d0; color: #166534; border-radius: 10px; padding: 14px; font-size: 13px; line-height: 1.55; margin-bottom: 12px; }

    .toast { position: fixed; right: 20px; bottom: 20px; background: #18181b; color: #fff; padding: 10px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; box-shadow: 0 8px 24px rgba(0,0,0,0.2); opacity: 0; transform: translateY(10px); pointer-events: none; transition: opacity 0.2s, transform 0.2s; z-index: 70; }
    .toast.show { opacity: 1; transform: translateY(0); }

    footer { background: #fff; border-top: 1px solid var(--line); padding: 24px 16px; color: var(--muted); font-size: 13px; }
    .footer-inner { max-width: 1180px; margin: 0 auto; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 16px; }
    footer strong { color: var(--ink); }
  </style>
</head>
<body>
  <div class="topbar">
    <div class="topbar-inner">
      <div>Hệ thống bán lẻ công nghệ chính hãng — Giao nhanh 2h nội thành Hà Nội &amp; TP.HCM</div>
      <div>Hotline mua hàng: 1800.6868 (8:00 - 21:30)</div>
    </div>
  </div>

  <header>
    <div class="header-inner">
      <a href="/" class="logo">TechMart<span>Thiết bị công nghệ chính hãng</span></a>
      <form class="search-form" id="searchForm">
        <input type="text" id="q" placeholder="Bạn cần tìm Laptop, Điện thoại, Màn hình, Router..." autocomplete="off" />
        <button type="submit">Tìm kiếm</button>
      </form>
      <div class="header-actions">
        <button type="button" class="cart-pill" id="cartBtn">Giỏ hàng (<span id="cartCount">0</span>)</button>
      </div>
    </div>
  </header>

  <nav class="cat-nav">
    <div class="cat-inner">
      <div class="cat-list" id="catList">
        <button type="button" class="cat-btn active" data-cat="ALL">Tất cả</button>
        <button type="button" class="cat-btn" data-cat="Laptop">Laptop</button>
        <button type="button" class="cat-btn" data-cat="Dien thoai">Điện thoại</button>
        <button type="button" class="cat-btn" data-cat="Man hinh">Màn hình</button>
        <button type="button" class="cat-btn" data-cat="Linh kien">Linh kiện</button>
        <button type="button" class="cat-btn" data-cat="Thiet bi mang">Thiết bị mạng</button>
        <button type="button" class="cat-btn" data-cat="Phu kien">Phụ kiện</button>
      </div>
      <div class="sort-wrap">
        <label for="sort">Sắp xếp:</label>
        <select id="sort">
          <option value="relevance">Phổ biến nhất</option>
          <option value="price_asc">Giá thấp đến cao</option>
          <option value="price_desc">Giá cao đến thấp</option>
        </select>
      </div>
    </div>
  </nav>

  <main>
    <div class="section-head" id="sectionHead">
      <h1 id="sectionTitle">Sản phẩm nổi bật</h1>
      <div class="result-count" id="resultCount">Đang tải danh mục...</div>
    </div>

    <div class="notice" id="noticeBox"></div>
    <div class="grid" id="grid"></div>
    <div class="pagination-bar" id="paginationBar" style="display:none;"></div>
  </main>

  <div class="modal" id="modal" onclick="if(event.target.id==='modal') closeModal()">
    <div class="modal-box" id="modalBody"></div>
  </div>

  <div class="drawer-backdrop" id="cartDrawer" onclick="if(event.target.id==='cartDrawer') closeCart()">
    <div class="drawer" role="dialog" aria-label="Giỏ hàng">
      <div class="drawer-head">
        <h2>Giỏ hàng (<span id="drawerCount">0</span>)</h2>
        <button type="button" class="drawer-close" onclick="closeCart()" aria-label="Đóng giỏ hàng">&times;</button>
      </div>
      <div class="drawer-body" id="cartBody"></div>
      <div class="drawer-foot" id="cartFoot"></div>
    </div>
  </div>

  <div class="toast" id="toast"></div>

  <footer>
    <div class="footer-inner">
      <div>
        <strong>CÔNG TY TNHH BÁN LẺ CÔNG NGHỆ TECHMART</strong><br />
        Showroom: 128 Cầu Giấy, Hà Nội • 240 Nguyễn Thị Minh Khai, Q.3, TP.HCM
      </div>
      <div>
        Bảo hành chính hãng • Trả góp 0% • Hỗ trợ kỹ thuật: cskh@techmart.vn
      </div>
    </div>
  </footer>

  <script>
    const CATEGORY_LABELS = {
      'ALL': 'Tất cả',
      'Laptop': 'Laptop',
      'Dien thoai': 'Điện thoại',
      'Man hinh': 'Màn hình',
      'Linh kien': 'Linh kiện',
      'Thiet bi mang': 'Thiết bị mạng',
      'Phu kien': 'Phụ kiện'
    };

    let selectedCategory = 'ALL';
    let currentPage = 1;
    const PAGE_SIZE = 12;
    let visibleProducts = new Map();
    let cart = [];
    let checkoutMessage = '';
    let toastTimer = null;

    function esc(s) {
      return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }
    function fmtVND(n) { return Number(n).toLocaleString('vi-VN') + ' ₫'; }
    function closeModal() { document.getElementById('modal').style.display = 'none'; }

    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove('show'), 2200);
    }

    function showNotice(msg) {
      const box = document.getElementById('noticeBox');
      if (!msg) {
        box.style.display = 'none';
        box.textContent = '';
      } else {
        box.textContent = msg;
        box.style.display = 'block';
      }
    }

    function loadCartStorage() {
      try {
        const raw = localStorage.getItem('techmart_cart_v1');
        if (raw) {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) cart = parsed;
        }
      } catch (e) {}
      updateCartBadge();
    }

    function saveCartStorage() {
      try { localStorage.setItem('techmart_cart_v1', JSON.stringify(cart)); } catch (e) {}
    }

    function getCartQtyTotal() {
      return cart.reduce((acc, it) => acc + it.qty, 0);
    }

    function getCartAmountTotal() {
      return cart.reduce((acc, it) => acc + it.price * it.qty, 0);
    }

    function updateCartBadge() {
      const totalQty = getCartQtyTotal();
      document.getElementById('cartCount').textContent = totalQty;
      const dc = document.getElementById('drawerCount');
      if (dc) dc.textContent = totalQty;
    }

    function addProductToCart(product) {
      if (!product) return;
      checkoutMessage = '';
      const existing = cart.find(it => it.id === product.id);
      if (existing) {
        existing.qty += 1;
      } else {
        cart.push({
          id: product.id,
          sku: product.sku,
          name: product.name,
          brand: product.brand,
          price: Number(product.price),
          qty: 1
        });
      }
      saveCartStorage();
      updateCartBadge();
      showToast(`Đã thêm "${product.name}" vào giỏ hàng`);
    }

    function addToCartById(id) {
      const product = visibleProducts.get(id);
      if (product) addProductToCart(product);
    }

    function changeCartQty(id, delta) {
      const idx = cart.findIndex(it => it.id === id);
      if (idx === -1) return;
      cart[idx].qty += delta;
      if (cart[idx].qty <= 0) {
        cart.splice(idx, 1);
      }
      saveCartStorage();
      updateCartBadge();
      renderCartDrawer();
    }

    function removeFromCart(id) {
      cart = cart.filter(it => it.id !== id);
      saveCartStorage();
      updateCartBadge();
      renderCartDrawer();
    }

    function clearCart() {
      cart = [];
      checkoutMessage = '';
      saveCartStorage();
      updateCartBadge();
      renderCartDrawer();
    }

    function submitOrder() {
      if (!cart.length) return;
      const totalQty = getCartQtyTotal();
      const totalAmt = fmtVND(getCartAmountTotal());
      const orderCode = 'TM-' + String(Math.floor(100000 + Math.random() * 900000));
      cart = [];
      saveCartStorage();
      updateCartBadge();
      checkoutMessage = `Đặt hàng thành công! Mã đơn ${orderCode} (${totalQty} sản phẩm, tổng ${totalAmt}). Bộ phận CSKH TechMart sẽ liên hệ xác nhận trong ít phút.`;
      renderCartDrawer();
    }

    function openCart() {
      renderCartDrawer();
      document.getElementById('cartDrawer').classList.add('open');
    }

    function closeCart() {
      document.getElementById('cartDrawer').classList.remove('open');
    }

    function renderCartDrawer() {
      const body = document.getElementById('cartBody');
      const foot = document.getElementById('cartFoot');
      updateCartBadge();

      let html = '';
      if (checkoutMessage) {
        html += `<div class="checkout-done">${esc(checkoutMessage)}</div>`;
      }

      if (!cart.length) {
        html += '<div class="cart-empty">Giỏ hàng của bạn hiện đang trống.<br />Hãy chọn sản phẩm yêu thích để thêm vào giỏ.</div>';
        body.innerHTML = html;
        foot.innerHTML = `<div class="drawer-actions"><button type="button" class="btn-detail" style="width:100%;" onclick="closeCart()">Tiếp tục mua sắm</button></div>`;
        return;
      }

      html += cart.map(it => `
        <div class="cart-item">
          <div class="cart-item-top">
            <div>
              <div class="cart-item-name">${esc(it.name)}</div>
              <div class="cart-item-sku">${esc(it.brand)} • ${esc(it.sku)} • ${fmtVND(it.price)}</div>
            </div>
            <button type="button" class="cart-remove" onclick="removeFromCart(${it.id})">Xóa</button>
          </div>
          <div class="cart-item-bottom">
            <div class="qty-box">
              <button type="button" class="qty-btn" onclick="changeCartQty(${it.id}, -1)" aria-label="Giảm số lượng">−</button>
              <span class="qty-val">${it.qty}</span>
              <button type="button" class="qty-btn" onclick="changeCartQty(${it.id}, 1)" aria-label="Tăng số lượng">+</button>
            </div>
            <div class="cart-item-sub">${fmtVND(it.price * it.qty)}</div>
          </div>
        </div>
      `).join('');

      body.innerHTML = html;
      foot.innerHTML = `
        <div class="cart-total-row">
          <span class="cart-total-label">Tổng tạm tính (${getCartQtyTotal()} sản phẩm)</span>
          <span class="cart-total-val">${fmtVND(getCartAmountTotal())}</span>
        </div>
        <div class="drawer-actions">
          <button type="button" class="btn-detail" onclick="clearCart()">Xóa hết</button>
          <button type="button" class="btn-buy" onclick="submitOrder()">Đặt hàng ngay</button>
        </div>
      `;
    }

    function renderPagination(page, totalPages, totalItems) {
      const bar = document.getElementById('paginationBar');
      if (!totalItems || totalPages <= 1) {
        bar.style.display = 'none';
        bar.innerHTML = '';
        return;
      }

      const startIdx = (page - 1) * PAGE_SIZE + 1;
      const endIdx = Math.min(page * PAGE_SIZE, totalItems);
      const infoHtml = `<div class="page-info">Hiển thị <strong>${startIdx.toLocaleString('vi-VN')}–${endIdx.toLocaleString('vi-VN')}</strong> trên tổng <strong>${totalItems.toLocaleString('vi-VN')}</strong> sản phẩm (Trang ${page}/${totalPages})</div>`;

      const pages = [];
      const addPage = (p) => { if (!pages.includes(p)) pages.push(p); };
      addPage(1);
      for (let p = Math.max(2, page - 2); p <= Math.min(totalPages - 1, page + 2); p++) {
        addPage(p);
      }
      if (totalPages > 1) addPage(totalPages);

      let btnsHtml = `
        <button type="button" class="pg-btn" ${page <= 1 ? 'disabled' : ''} onclick="goToPage(1)">« Đầu</button>
        <button type="button" class="pg-btn" ${page <= 1 ? 'disabled' : ''} onclick="goToPage(${page - 1})">‹ Trước</button>
      `;

      let prev = 0;
      for (const p of pages) {
        if (prev && p - prev > 1) {
          btnsHtml += `<span class="pg-dots">...</span>`;
        }
        btnsHtml += `<button type="button" class="pg-btn ${p === page ? 'active' : ''}" onclick="goToPage(${p})">${p}</button>`;
        prev = p;
      }

      btnsHtml += `
        <button type="button" class="pg-btn" ${page >= totalPages ? 'disabled' : ''} onclick="goToPage(${page + 1})">Sau ›</button>
        <button type="button" class="pg-btn" ${page >= totalPages ? 'disabled' : ''} onclick="goToPage(${totalPages})">Cuối »</button>
      `;

      bar.innerHTML = `${infoHtml}<div class="page-controls">${btnsHtml}</div>`;
      bar.style.display = 'flex';
    }

    function goToPage(p) {
      if (p < 1) return;
      currentPage = p;
      const head = document.getElementById('sectionHead');
      if (head) head.scrollIntoView({ behavior: 'smooth', block: 'start' });
      loadCurrentView();
    }

    function renderProducts(items) {
      const grid = document.getElementById('grid');
      if (!items || items.length === 0) {
        grid.innerHTML = '<div style="grid-column:1/-1; color:#64748b; padding:24px 0;">Không tìm thấy sản phẩm phù hợp với từ khóa của bạn.</div>';
        return;
      }
      items.forEach(it => visibleProducts.set(it.id, it));
      grid.innerHTML = items.map(it => `
        <div class="card">
          <div>
            <div class="tag-row">
              <span class="brand-tag">${esc(it.brand)}</span>
              <span>★ ${it.rating}</span>
            </div>
            <h3>${esc(it.name)}</h3>
          </div>
          <div>
            <div class="price">${fmtVND(it.price)}</div>
            <div class="stock-line">
              <span class="in-stock">${it.stock > 0 ? 'Còn hàng' : 'Tạm hết hàng'}</span>
              <span>Mã: ${esc(it.sku)}</span>
            </div>
            <div class="card-actions">
              <button type="button" class="btn-detail" onclick="viewDetail(${it.id})">Chi tiết</button>
              <button type="button" class="btn-buy" onclick="addToCartById(${it.id})">Thêm giỏ</button>
            </div>
          </div>
        </div>
      `).join('');
    }

    async function loadFeatured() {
      showNotice('');
      document.getElementById('sectionTitle').textContent = 'Danh mục sản phẩm';
      document.getElementById('resultCount').textContent = 'Đang tải...';
      try {
        const resp = await fetch(`/api/featured?page=${currentPage}&page_size=${PAGE_SIZE}`);
        if (!resp.ok) {
          showNotice('Hệ thống đang có lượng truy cập cao, vui lòng tải lại trang sau giây lát.');
          document.getElementById('resultCount').textContent = '';
          document.getElementById('paginationBar').style.display = 'none';
          return;
        }
        const data = await resp.json();
        currentPage = data.page;
        document.getElementById('resultCount').textContent = `Tổng cộng ${data.total_products.toLocaleString('vi-VN')} sản phẩm`;
        renderProducts(data.items);
        renderPagination(data.page, data.total_pages, data.total_products);
      } catch (e) {
        showNotice('Không thể kết nối tới máy chủ. Vui lòng kiểm tra đường truyền và thử lại.');
        document.getElementById('paginationBar').style.display = 'none';
      }
    }

    async function doSearch() {
      const q = document.getElementById('q').value.trim();
      const sort = document.getElementById('sort').value;
      showNotice('');

      const catLabel = CATEGORY_LABELS[selectedCategory] || selectedCategory;
      document.getElementById('sectionTitle').textContent = q
        ? `Kết quả tìm kiếm cho "${q}"`
        : (selectedCategory === 'ALL' ? 'Danh mục sản phẩm' : `Danh mục: ${catLabel}`);
      document.getElementById('resultCount').textContent = 'Đang tìm kiếm...';

      try {
        const url = `/api/search?q=${encodeURIComponent(q)}&category=${encodeURIComponent(selectedCategory)}&sort=${encodeURIComponent(sort)}&page=${currentPage}&page_size=${PAGE_SIZE}`;
        const resp = await fetch(url);
        if (!resp.ok) {
          if (resp.status === 429) {
            showNotice('Bạn đang thao tác quá nhanh. Vui lòng chờ vài giây rồi tìm kiếm lại.');
          } else if (resp.status === 403) {
            showNotice('Yêu cầu tạm thời bị từ chối bởi chính sách bảo mật hệ thống.');
          } else {
            showNotice('Hệ thống tìm kiếm đang tạm bận do lưu lượng truy cập lớn. Vui lòng thử lại sau.');
          }
          document.getElementById('resultCount').textContent = '';
          document.getElementById('paginationBar').style.display = 'none';
          return;
        }
        const data = await resp.json();
        currentPage = data.page;
        document.getElementById('resultCount').textContent = `Tìm thấy ${data.total_matches.toLocaleString('vi-VN')} sản phẩm`;
        renderProducts(data.items);
        renderPagination(data.page, data.total_pages, data.total_matches);
      } catch (e) {
        showNotice('Kết nối tới máy chủ bị gián đoạn. Vui lòng thử lại sau.');
        document.getElementById('resultCount').textContent = '';
        document.getElementById('paginationBar').style.display = 'none';
      }
    }

    function loadCurrentView() {
      const q = document.getElementById('q').value.trim();
      const sort = document.getElementById('sort').value;
      if (!q && selectedCategory === 'ALL' && sort === 'relevance') {
        loadFeatured();
      } else {
        doSearch();
      }
    }

    async function viewDetail(id) {
      const modal = document.getElementById('modal');
      const body = document.getElementById('modalBody');
      body.innerHTML = '<p style="color:#64748b;">Đang tải thông tin sản phẩm...</p>';
      modal.style.display = 'flex';

      try {
        const resp = await fetch(`/api/products/${id}`);
        if (!resp.ok) {
          body.innerHTML = `<h2>Không thể tải sản phẩm</h2><p class="modal-desc">Hệ thống đang tạm bận, vui lòng thử lại sau giây lát.</p><div class="modal-foot"><button class="btn-detail" onclick="closeModal()">Đóng</button></div>`;
          return;
        }
        const p = await resp.json();
        visibleProducts.set(p.id, p);
        body.innerHTML = `
          <div class="tag-row"><span class="brand-tag">${esc(p.brand)}</span><span>Mã SKU: ${esc(p.sku)}</span></div>
          <h2>${esc(p.name)}</h2>
          <div class="price">${fmtVND(p.price)}</div>
          <p class="modal-desc">${esc(p.description)}</p>
          <div class="stock-line">
            <span class="in-stock">Còn ${p.stock} sản phẩm tại kho</span>
            <span>Đánh giá: ★ ${p.rating} / 5.0</span>
          </div>
          <div class="modal-foot">
            <button type="button" class="btn-detail" onclick="closeModal()">Đóng</button>
            <button type="button" class="btn-buy" onclick="addToCartById(${p.id}); closeModal();">Thêm vào giỏ hàng</button>
          </div>
        `;
      } catch (e) {
        body.innerHTML = `<h2>Lỗi kết nối</h2><p class="modal-desc">Không thể tải thông tin chi tiết sản phẩm lúc này.</p><div class="modal-foot"><button class="btn-detail" onclick="closeModal()">Đóng</button></div>`;
      }
    }

    document.getElementById('searchForm').addEventListener('submit', (e) => {
      e.preventDefault();
      currentPage = 1;
      loadCurrentView();
    });

    document.getElementById('sort').addEventListener('change', () => {
      currentPage = 1;
      loadCurrentView();
    });

    document.querySelectorAll('.cat-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.cat-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        selectedCategory = btn.dataset.cat;
        currentPage = 1;
        loadCurrentView();
      });
    });

    document.getElementById('cartBtn').addEventListener('click', openCart);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        closeModal();
        closeCart();
      }
    });

    loadCartStorage();
    loadCurrentView();
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def homepage():
    return HTMLResponse(content=ESHOP_HTML)
