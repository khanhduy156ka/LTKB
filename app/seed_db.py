"""Khởi tạo cơ sở dữ liệu SQLite cho TechMart với 25.000 sản phẩm công nghệ thực tế."""
import random
import sqlite3
import time
from pathlib import Path

from app.config import DATA_DIR, DB_PATH, PRODUCT_COUNT

# Danh mục giữ đúng khóa kỹ thuật (tương thích bộ lọc UI & kịch bản đo),
# kèm tên hiển thị có dấu, nhóm sản phẩm, thương hiệu đúng ngành, dải giá (đơn vị: 100.000 VNĐ) và thông số thực tế.
CATEGORY_SPECS = [
    {
        "key": "Laptop",
        "label": "Laptop",
        "sub_types": [
            ("Laptop Văn phòng", 110, 230, ["Dell", "ASUS", "Lenovo", "HP", "Acer"]),
            ("Ultrabook", 165, 360, ["Apple", "Dell", "ASUS", "Lenovo", "HP"]),
            ("Gaming Laptop", 185, 450, ["ASUS", "MSI", "Lenovo", "Dell", "Acer"]),
            ("Workstation", 240, 480, ["Dell", "Lenovo", "HP", "Apple"]),
        ],
        "adjectives": ["Chính hãng", "Hiệu năng cao", "Siêu mỏng nhẹ", "Phiên bản 2026", "Cao cấp", "Vỏ nhôm nguyên khối"],
        "specs": [
            "CPU Intel Core Ultra 5, RAM 16GB DDR5, SSD NVMe 512GB, màn hình 14 inch IPS, bảo hành 24 tháng",
            "CPU Intel Core i7 / Ryzen 7, RAM 32GB, SSD NVMe 1TB, màn hình 165Hz chuẩn màu sRGB, bảo hành 24 tháng",
            "Thiết kế kim loại nguyên khối, pin thời lượng dài, sạc nhanh USB-C 100W, tối ưu văn phòng và lập trình",
            "Hệ thống tản nhiệt kép hiệu suất cao, hỗ trợ Wi-Fi 6E, bàn phím LED, bảo hành chính hãng 24 tháng",
        ],
    },
    {
        "key": "Dien thoai",
        "label": "Điện thoại",
        "sub_types": [
            ("Điện thoại Smartphone 5G", 45, 145, ["Samsung", "Xiaomi", "OPPO", "vivo", "Sony"]),
            ("Smartphone Pro", 130, 260, ["Apple", "Samsung", "Xiaomi", "Sony", "OPPO"]),
            ("Smartphone Ultra", 220, 360, ["Apple", "Samsung", "Xiaomi", "Sony"]),
            ("Điện thoại Lite", 40, 95, ["Samsung", "Xiaomi", "OPPO", "vivo"]),
        ],
        "adjectives": ["Chính hãng VN/A", "Phiên bản 2026", "Mỏng nhẹ", "Pin bền bỉ", "Cao cấp", "Camera sắc nét"],
        "specs": [
            "Màn hình AMOLED 120Hz, RAM 8GB, bộ nhớ 256GB, hỗ trợ 5G và sạc nhanh 67W, bảo hành 12 tháng",
            "Màn hình OLED LTPO 6.7 inch, RAM 12GB, bộ nhớ 512GB, cụm camera chống rung quang học OIS, bảo hành 12 tháng",
            "Kháng nước bụi chuẩn IP68, khung viền hợp kim bền bỉ, bảo mật sinh trắc học thế hệ mới",
            "Pin dung lượng 5000mAh tối ưu tiết kiệm năng lượng, âm thanh nổi Dolby Atmos, hỗ trợ eSIM",
        ],
    },
    {
        "key": "Man hinh",
        "label": "Màn hình",
        "sub_types": [
            ("Màn hình Văn phòng IPS", 25, 65, ["Dell", "LG", "Samsung", "HP", "ViewSonic"]),
            ("Màn hình Gaming 165Hz", 42, 115, ["ASUS", "MSI", "LG", "Samsung", "ViewSonic"]),
            ("Màn hình 4K", 75, 165, ["Dell", "LG", "Samsung", "ASUS", "HP"]),
            ("Màn hình đồ họa IPS", 68, 180, ["Dell", "ASUS", "LG", "ViewSonic"]),
        ],
        "adjectives": ["Chính hãng", "Chống chói", "Chuẩn màu 99% sRGB", "Phiên bản 2026", "Viền siêu mỏng", "Cao cấp"],
        "specs": [
            "Kích thước 27 inch tấm nền IPS, tần số quét 165Hz, thời gian phản hồi 1ms, cổng HDMI 2.1 và DisplayPort",
            "Độ phân giải 4K UHD, độ phủ màu 98% DCI-P3, hỗ trợ USB-C xuất hình kiêm sạc 65W, bảo hành 36 tháng",
            "Công nghệ lọc ánh sáng xanh bảo vệ mắt, chân đế công thái học nâng hạ xoay dọc linh hoạt",
            "Tỷ lệ tương phản cao, hỗ trợ HDR400 và AMD FreeSync, phù hợp thiết kế đồ họa và giải trí",
        ],
    },
    {
        "key": "Thiet bi mang",
        "label": "Thiết bị mạng",
        "sub_types": [
            ("Router Wi-Fi 6", 6, 32, ["TP-Link", "ASUS", "MikroTik", "Ubiquiti"]),
            ("Bộ phát Mesh Wi-Fi", 12, 48, ["TP-Link", "ASUS", "Ubiquiti", "Aruba"]),
            ("Switch Gigabit", 4, 38, ["Cisco", "TP-Link", "Aruba", "Ubiquiti"]),
            ("Firewall Mini", 22, 60, ["Cisco", "MikroTik", "Ubiquiti"]),
        ],
        "adjectives": ["Chính hãng", "Chuyên dụng", "Bền bỉ", "Phủ sóng rộng", "Phiên bản 2026", "Ổn định 24/7"],
        "specs": [
            "Chuẩn Wi-Fi 6 băng tần kép AX3000, hỗ trợ OFDMA và MU-MIMO cho nhiều thiết bị đồng thời, bảo hành 24 tháng",
            "Cổng WAN/LAN Gigabit tốc độ cao, hỗ trợ VLAN, VPN và quản trị tập trung cho doanh nghiệp nhỏ",
            "Tích hợp tường lửa phần cứng, bảo mật WPA3, chống nhiễu sóng và tối ưu băng thông thông minh",
            "Thiết kế tản nhiệt thụ động vận hành êm ái liên tục 24/7, lắp đặt linh hoạt để bàn hoặc treo tường",
        ],
    },
    {
        "key": "Linh kien",
        "label": "Linh kiện",
        "sub_types": [
            ("Ổ cứng SSD NVMe", 9, 45, ["Samsung", "Kingston", "Western Digital", "Corsair"]),
            ("RAM DDR5", 8, 42, ["Kingston", "Corsair", "Samsung"]),
            ("Nguồn máy tính 750W", 14, 38, ["Corsair", "MSI", "ASUS", "GIGABYTE"]),
            ("Tản nhiệt nước AIO", 16, 52, ["Corsair", "ASUS", "MSI"]),
            ("Bo mạch chủ Gaming", 25, 80, ["ASUS", "MSI", "GIGABYTE"]),
        ],
        "adjectives": ["Chính hãng", "Hiệu năng cao", "Tốc độ cao", "Bền bỉ", "Phiên bản 2026", "Chuyên dụng"],
        "specs": [
            "Giao tiếp PCIe Gen4 x4 tốc độ đọc lên tới 7000MB/s, tích hợp tản nhiệt nhôm, bảo hành 36 tháng",
            "Chuẩn RAM DDR5 bus 6000MHz độ trễ thấp, hỗ trợ Intel XMP và AMD EXPO, ổn định cao",
            "Đạt chứng nhận hiệu suất 80 Plus Gold, tụ điện Nhật Bản cao cấp, bảo vệ quá áp và quá dòng toàn diện",
            "Tương thích chuẩn ATX/mATX hiện đại, linh kiện bền bỉ tối ưu cho máy trạm và PC hiệu năng cao",
        ],
    },
    {
        "key": "Phu kien",
        "label": "Phụ kiện",
        "sub_types": [
            ("Chuột không dây", 2, 26, ["Logitech", "ASUS", "Apple"]),
            ("Bàn phím cơ", 6, 38, ["Keychron", "Logitech", "ASUS"]),
            ("Tai nghe Bluetooth", 4, 58, ["Sony", "Apple", "Samsung", "Anker"]),
            ("Sạc nhanh GaN", 3, 18, ["Anker", "Apple", "Samsung"]),
            ("Hub USB-C đa năng", 3, 22, ["Anker", "UGREEN", "Apple", "ASUS"]),
            ("Cáp sạc nhanh USB-C", 1.5, 6, ["Anker", "Apple", "Samsung", "UGREEN"]),
        ],
        "adjectives": ["Chính hãng", "Nhỏ gọn", "Đa năng", "Phiên bản 2026", "Giá tốt", "Bền bỉ"],
        "specs": [
            "Kết nối không dây Bluetooth 5.3 và đầu thu 2.4GHz độ trễ thấp, pin sử dụng dài ngày, bảo hành 12 tháng",
            "Thiết kế công thái học chắc chắn, tương thích tốt Windows, macOS, iOS và Android",
            "Công nghệ chống ồn chủ động ANC, âm thanh rõ nét, hộp sạc nhỏ gọn tiện mang theo mỗi ngày",
            "Hỗ trợ chuẩn sạc nhanh PD 3.0, chip kiểm soát nhiệt độ thông minh an toàn tuyệt đối cho thiết bị",
        ],
    },
]


def _pick_realistic_price(rng: random.Random, min_100k: float, max_100k: float) -> int:
    """Sinh giá VNĐ sát thực tế bán lẻ (làm tròn bậc 10.000đ - 100.000đ)."""
    raw = rng.uniform(min_100k, max_100k) * 100_000
    if raw < 1_000_000:
        return int(round(raw / 10_000) * 10_000)
    if raw < 5_000_000:
        return int(round(raw / 50_000) * 50_000)
    return int(round(raw / 100_000) * 100_000) - 10_000


def seed_database(db_path: Path = DB_PATH, count: int = PRODUCT_COUNT, force: bool = False) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if db_path.exists() and not force:
        conn = sqlite3.connect(db_path)
        try:
            existing = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            if existing >= count:
                size_mb = db_path.stat().st_size / (1024 * 1024)
                print(f"[OK] CSDL da ton tai: {db_path} ({existing:,} san pham, {size_mb:.2f} MB)")
                return
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()

    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()

    t0 = time.perf_counter()
    rng = random.Random(2026)

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            brand TEXT NOT NULL,
            price INTEGER NOT NULL,
            rating REAL NOT NULL,
            stock INTEGER NOT NULL,
            description TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX idx_products_category ON products(category);")

    rows = []
    for i in range(1, count + 1):
        cat = rng.choice(CATEGORY_SPECS)
        cat_key = cat["key"]
        cat_label = cat["label"]
        sub_type, min_100k, max_100k, valid_brands = rng.choice(cat["sub_types"])
        brand = rng.choice(valid_brands)
        adj = rng.choice(cat["adjectives"])
        spec = rng.choice(cat["specs"])
        model_code = f"{brand[:2].upper()}-{rng.randint(100, 999)}{rng.choice(['X', 'S', 'P', 'G'])}"
        sku = f"SKU-{i:06d}"
        name = f"{sub_type} {brand} {model_code} {adj}"
        price = _pick_realistic_price(rng, min_100k, max_100k)
        rating = round(rng.uniform(4.0, 5.0), 1)
        stock = rng.randint(0, 120)
        description = f"{name} thuộc danh mục {cat_label}. {spec}. Mã sản phẩm: {sku}."
        rows.append((sku, name, cat_key, brand, price, rating, stock, description))

    conn.executemany(
        """
        INSERT INTO products (sku, name, category, brand, price, rating, stock, description)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    conn.close()

    elapsed = time.perf_counter() - t0
    size_mb = db_path.stat().st_size / (1024 * 1024)
    print(f"[OK] Da tao {count:,} san pham tai {db_path} ({size_mb:.2f} MB) trong {elapsed:.2f}s")


if __name__ == "__main__":
    seed_database(force=True)
