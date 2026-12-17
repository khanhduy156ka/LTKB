"""Sinh báo cáo HTML trực quan có biểu đồ SVG từ kết quả đo CSV/JSON để đưa vào Chương III."""
from html import escape
from pathlib import Path
from typing import List


def _split_phase_label(lbl: str) -> List[str]:
    parts = lbl.split("_")
    if len(parts) <= 2:
        return [lbl]
    if lbl.endswith("_L1_L2"):
        return [lbl[:-6], "L1_L2"]
    mid = max(2, len(parts) // 2 + 1)
    return ["_".join(parts[:mid]), "_".join(parts[mid:])]


def _svg_bar_chart(
    title: str,
    labels: List[str],
    values: List[float],
    unit: str,
    colors: List[str],
    is_int: bool = False,
) -> str:
    w, h = 560, 255
    pad_l, pad_r, pad_t, pad_b = 56, 20, 44, 56
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b
    max_val = max(values) if values and max(values) > 0 else 1.0
    max_val *= 1.18
    n = max(1, len(labels))
    bar_w = min(74, int(plot_w / n * 0.52))
    step = plot_w / n

    grid_lines = []
    for frac in (0.25, 0.5, 0.75, 1.0):
        gy = pad_t + plot_h - frac * plot_h
        gval = max_val * frac
        gtxt = f"{int(round(gval)):,}" if is_int else f"{gval:.0f}"
        grid_lines.append(
            f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w - pad_r}" y2="{gy:.1f}" stroke="#e2e8f0" stroke-dasharray="3,3" />'
            f'<text x="{pad_l - 6}" y="{gy + 4:.1f}" text-anchor="end" font-size="10" fill="#64748b">{gtxt}</text>'
        )

    bars = []
    for i, (lbl, val) in enumerate(zip(labels, values)):
        bh = (val / max_val) * plot_h
        draw_h = max(2.0, bh) if val > 0 else 0.0
        x = pad_l + i * step + (step - bar_w) / 2
        y = pad_t + plot_h - draw_h
        cx = x + bar_w / 2
        color = colors[i % len(colors)]
        val_txt = f"{int(round(val)):,}{unit}" if is_int else f"{val:.1f}{unit}"
        lines = _split_phase_label(lbl)
        if len(lines) == 1:
            lbl_svg = f'<text x="{cx:.1f}" y="{h - 28}" text-anchor="middle" font-size="11" font-weight="600" fill="#334155">{escape(lines[0])}</text>'
        else:
            lbl_svg = (
                f'<text x="{cx:.1f}" y="{h - 32}" text-anchor="middle" font-size="10.5" font-weight="600" fill="#334155">'
                f'<tspan x="{cx:.1f}" dy="0">{escape(lines[0])}</tspan>'
                f'<tspan x="{cx:.1f}" dy="13">{escape(lines[1])}</tspan>'
                f"</text>"
            )
        rect_svg = (
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w}" height="{draw_h:.1f}" rx="4" fill="{color}" />'
            if draw_h > 0
            else ""
        )
        bars.append(
            f'{rect_svg}'
            f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">{escape(val_txt)}</text>'
            f"{lbl_svg}"
        )

    return f"""
    <svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" style="width:100%;height:auto;background:#fff;border:1px solid #cbd5e1;border-radius:10px;display:block;">
      <text x="{w/2}" y="24" text-anchor="middle" font-size="13.5" font-weight="700" fill="#1e3a8a">{escape(title)}</text>
      {''.join(grid_lines)}
      <line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{w - pad_r}" y2="{pad_t + plot_h}" stroke="#64748b" stroke-width="1.2" />
      <line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" stroke="#64748b" stroke-width="1.2" />
      {''.join(bars)}
    </svg>
    """


def build_html_report(title: str, subtitle: str, rows: List[dict], out_path: Path) -> Path:
    labels = [r["phase"] for r in rows]
    palette = ["#2563eb", "#dc2626", "#d97706", "#16a34a"]

    chart_ok = _svg_bar_chart("Tỷ lệ truy cập thành công của người dùng hợp lệ (%)", labels, [r["legit_ok_pct"] for r in rows], "%", palette)
    chart_p95 = _svg_bar_chart("Độ trễ p95 của người dùng hợp lệ (ms — thấp hơn là tốt hơn)", labels, [r["legit_p95_ms"] for r in rows], "ms", palette)
    chart_cpu = _svg_bar_chart("Mức tiêu thụ CPU trung bình của Origin Server (%)", labels, [r["origin_cpu_avg_pct"] for r in rows], "%", palette)
    chart_block = _svg_bar_chart(
        "Tổng yêu cầu độc hại bị Proxy chặn (429 + 503 + 403)",
        labels,
        [float(r["proxy_429"] + r["proxy_503"] + r["proxy_403"]) for r in rows],
        "",
        palette,
        is_int=True,
    )

    tr_html = "".join(
        f"""<tr>
          <td><strong>{escape(str(r['phase']))}</strong></td>
          <td>{escape(str(r['defense_mode']))}</td>
          <td>{r['legit_ok_pct']:.2f}%</td>
          <td>{r['legit_search_ok_pct']:.2f}%</td>
          <td>{r['legit_p50_ms']:.1f} ms</td>
          <td>{r['legit_p95_ms']:.1f} ms</td>
          <td>{r['proxy_429']:,}</td>
          <td>{r['proxy_503']:,}</td>
          <td>{r['proxy_403']:,}</td>
          <td>{r['proxy_cache_hit']:,}</td>
          <td>{r['origin_cpu_avg_pct']:.1f}%</td>
        </tr>"""
        for r in rows
    )

    title_map = {
        "KET QUA THUC NGHIEM KICH BAN 1 (HTTP FLOOD - PHONG NGU 1)": "KẾT QUẢ THỰC NGHIỆM KỊCH BẢN 1 (HTTP FLOOD — PHÒNG NGỰ 1)",
        "KET QUA THUC NGHIEM KICH BAN 2 (LOW-RATE DISTRIBUTED - PHONG NGU 2)": "KẾT QUẢ THỰC NGHIỆM KỊCH BẢN 2 (LOW-RATE DISTRIBUTED — PHÒNG NGỰ 2)",
    }
    safe_title = escape(title_map.get(title, title))
    safe_sub = escape(subtitle)
    html = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    * {{ box-sizing:border-box; }}
    body {{ font-family:"Segoe UI", Tahoma, sans-serif; background:#f8fafc; color:#0f172a; margin:0; padding:24px; }}
    .wrap {{ max-width:1160px; margin:0 auto; }}
    h1 {{ color:#1e3a8a; margin:0 0 6px; font-size:22px; }}
    .sub {{ color:#475569; margin-bottom:20px; font-size:14px; }}
    .charts {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(460px, 1fr)); gap:16px; margin-bottom:22px; }}
    table {{ width:100%; border-collapse:collapse; background:#fff; border-radius:10px; overflow:hidden; box-shadow:0 1px 6px rgba(0,0,0,0.06); }}
    th, td {{ padding:10px 12px; border-bottom:1px solid #e2e8f0; text-align:center; font-size:13px; }}
    th {{ background:#1e3a8a; color:#fff; white-space:nowrap; }}
    td:first-child {{ text-align:left; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>{safe_title}</h1>
    <div class="sub">{safe_sub}</div>
    <div class="charts">
      {chart_ok}
      {chart_p95}
      {chart_cpu}
      {chart_block}
    </div>
    <h3>Bảng số liệu đối chiếu chi tiết</h3>
    <table>
      <thead>
        <tr>
          <th>Pha thực nghiệm</th>
          <th>Chế độ</th>
          <th>Legit OK</th>
          <th>Search OK</th>
          <th>p50</th>
          <th>p95</th>
          <th>429 (L1)</th>
          <th>503 (L1)</th>
          <th>403 (L2)</th>
          <th>Cache Hit</th>
          <th>CPU Origin</th>
        </tr>
      </thead>
      <tbody>{tr_html}</tbody>
    </table>
  </div>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")
    return out_path
