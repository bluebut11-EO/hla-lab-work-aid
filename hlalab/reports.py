"""Report data. Each report returns one table and one chart built from the same rows."""
from datetime import date

from .db import fmt_qty
from .i18n import T, status_label

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER = "#8a8f98"
STATUS = {"pass": "#0a8a3a", "pending": "#d99100", "fail": "#d03b3b"}


def part_colors(store):
    """Each part keeps its own color no matter which filter is on."""
    ids = [r["id"] for r in store.rows("SELECT id FROM parts ORDER BY id")]
    return {pid: SERIES[n] if n < len(SERIES) else OTHER for n, pid in enumerate(ids)}


def _months(start, end):
    y, m, out = start.year, start.month, []
    while (y, m) <= (end.year, end.month):
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _where(date_col, start, end, part_id, part_col="part_id"):
    sql, args = f"{date_col} BETWEEN ? AND ?", [start.isoformat(), end.isoformat()]
    if part_id:
        sql += f" AND {part_col}=?"
        args.append(part_id)
    return sql, args


def _monthly(store, rows, start, end, part_id):
    """rows: month, part_id, n -> stacked columns by part."""
    months = _months(start, end)
    colors = part_colors(store)
    names = {r["id"]: r["name"] for r in store.rows("SELECT id, name FROM parts ORDER BY id")}
    data = {(r["month"], r["part_id"]): r["n"] for r in rows}
    used = [pid for pid in names if pid == part_id or any(k[1] == pid for k in data)]
    series = [{"name": names[p], "color": colors[p], "values": [data.get((m, p), 0) for m in months]} for p in used]
    table = [[m, *(s["values"][n] for s in series), sum(s["values"][n] for s in series)] for n, m in enumerate(months)]
    return ([T("월", "Month"), *(s["name"] for s in series), T("합계", "Total")], table,
            {"kind": "columns", "categories": months, "series": series})


def _bars(rows, label, value, color, limit=10):
    top = rows[:limit]
    return {"kind": "bars", "categories": [r[label] for r in top], "total": len(rows),
            "series": [{"name": "", "color": color, "values": [r[value] for r in top],
                        "colors": [r.get("color", color) for r in top]}]}


def orders_month(s, start, end, part):
    w, a = _where("order_date", start, end, part)
    rows = s.rows(f"SELECT substr(order_date,1,7) month, part_id, COUNT(*) n FROM v_orders WHERE {w} "
                  "AND status<>'cancelled' GROUP BY 1,2", a)
    return _monthly(s, rows, start, end, part)


def usage_month(s, start, end, part):
    w, a = _where("substr(m.ts,1,10)", start, end, part, "l.part_id")
    rows = s.rows(f"SELECT substr(m.ts,1,7) month, l.part_id, COUNT(*) n FROM moves m JOIN lots l ON l.id=m.lot_id "
                  f"WHERE m.kind='use' AND {w} GROUP BY 1,2", a)
    return _monthly(s, rows, start, end, part)


def usage_item(s, start, end, part):
    w, a = _where("substr(m.ts,1,10)", start, end, part, "l.part_id")
    rows = s.rows(f"SELECT l.item_name, l.part_name, l.part_id, l.item_no, l.catalog_no, l.unit, -SUM(m.delta) used, COUNT(*) n "
                  f"FROM moves m JOIN v_lots l ON l.id=m.lot_id WHERE m.kind='use' AND {w} "
                  "GROUP BY l.item_id, l.part_id ORDER BY used DESC, l.item_name", a)
    return ([T("아이템", "Item"), "Item #", T("파트", "Part"), "Catalog #", T("사용 수량", "Qty used"), T("단위", "Unit"),
             T("사용 횟수", "Times used")],
            [[r["item_name"], r["item_no"], r["part_name"], r["catalog_no"], r["used"], r["unit"], r["n"]] for r in rows],
            _bars(_colored(s, rows), "item_name", "used", SERIES[0]))


def _colored(s, rows):
    colors = part_colors(s)
    for r in rows:
        r["color"] = colors.get(r["part_id"], OTHER)
    return rows


def stock_item(s, start, end, part):
    rows = s.rows("SELECT * FROM v_items WHERE (active=1 OR stock>0)" + (" AND part_id=?" if part else "")
                  + " ORDER BY stock DESC, name", [part] if part else [])
    return ([T("아이템", "Item"), "Item #", T("파트", "Part"), T("벤더", "Vendor"), "Catalog #", T("현재 수량", "In stock"),
             T("사용 가능", "Usable"), T("최소 재고", "Minimum"), T("주문 중", "On order"), T("단위", "Unit"), T("상태", "Level")],
            [[r["name"], r["item_no"], r["part_name"], r["vendor_name"], r["catalog_no"], r["stock"], r["usable"], r["min_stock"],
              r["on_order"], r["unit"], status_label(r["level"])] for r in rows],
            _bars(_colored(s, rows), "name", "stock", SERIES[0]))


def vendor_orders(s, start, end, part):
    w, a = _where("order_date", start, end, part)
    rows = s.rows(f"SELECT vendor_name, COUNT(*) n, COUNT(DISTINCT item_id) items, SUM(status IN ('ordered','partial')) "
                  f"open FROM v_orders WHERE {w} AND status<>'cancelled' GROUP BY vendor_id ORDER BY n DESC, 1", a)
    return ([T("벤더", "Vendor"), T("주문 건수", "Orders"), T("아이템 종류", "Different items"), T("미수령", "Not received")],
            [[r["vendor_name"], r["n"], r["items"], r["open"]] for r in rows], _bars(rows, "vendor_name", "n", SERIES[0]))


def person_orders(s, start, end, part):
    w, a = _where("order_date", start, end, part)
    rows = s.rows(f"SELECT COALESCE(ordered_by_name, '-') who, COUNT(*) n, MAX(order_date) last FROM v_orders WHERE {w} "
                  "AND status<>'cancelled' GROUP BY 1 ORDER BY n DESC, 1", a)
    return ([T("주문자", "Ordered by"), T("주문 건수", "Orders"), T("최근 주문일", "Last order")],
            [[r["who"], r["n"], r["last"]] for r in rows], _bars(rows, "who", "n", SERIES[0]))


def lead_time(s, start, end, part):
    w, a = _where("o.order_date", start, end, part, "o.part_id")
    rows = s.rows("SELECT vendor_name, ROUND(AVG(d),1) days, MIN(d) lo, MAX(d) hi, COUNT(*) n FROM ("
                  "SELECT o.vendor_name, o.vendor_id, julianday(MIN(l.received_date))-julianday(o.order_date) d "
                  f"FROM v_orders o JOIN lots l ON l.order_id=o.id WHERE {w} GROUP BY o.id) GROUP BY vendor_id "
                  "ORDER BY days DESC, 1", a)
    return ([T("벤더", "Vendor"), T("평균 소요일", "Average days"), T("최단", "Fastest"), T("최장", "Slowest"),
             T("주문 건수", "Orders")],
            [[r["vendor_name"], r["days"], r["lo"], r["hi"], r["n"]] for r in rows],
            _bars(rows, "vendor_name", "days", SERIES[0]))


def expiry_list(s, start, end, part):
    rows = s.rows("SELECT * FROM v_lots WHERE qty_current>0 AND use_by IS NOT NULL" + (" AND part_id=?" if part else "")
                  + " ORDER BY use_by, barcode", [part] if part else [])
    # Group by how soon, because the dates run ahead of the report period.
    names = [T("만료됨", "Expired"), T("30일 이내", "Within 30 days"), T("31~90일", "31-90 days"),
             T("91~180일", "91-180 days"), T("180일 이후", "Over 180 days")]
    counts = [0] * 5
    for r in rows:
        d = r["days_left"]
        counts[0 if d < 0 else 1 if d <= 30 else 2 if d <= 90 else 3 if d <= 180 else 4] += 1
    return ([T("사용 기한", "Use by"), T("남은 일수", "Days left"), T("아이템", "Item"), T("파트", "Part"), "Lot #",
             T("현재 수량", "In stock"), T("보관", "Storage"), T("바코드", "Barcode")],
            [[r["use_by"], r["days_left"], r["item_name"], r["part_name"], r["lot_no"], r["qty_current"],
              r["storage_name"], r["barcode"]] for r in rows],
            {"kind": "bars", "categories": names, "series": [{"name": "", "color": SERIES[0], "values": counts}]})


def lot_trace(s, start, end, part):
    """Which lots went into which assay or run: the answer to a vendor's lot recall."""
    w, a = _where("substr(m.ts,1,10)", start, end, part, "l.part_id")
    rows = s.rows("SELECT m.ts, m.run_ref, l.item_name, l.lot_no, l.barcode, l.qc_status, -m.delta used, u.name who, m.note "
                  f"FROM moves m JOIN v_lots l ON l.id=m.lot_id LEFT JOIN users u ON u.id=m.user_id "
                  f"WHERE m.kind='use' AND {w} ORDER BY m.id DESC", a)
    runs = {}
    for r in rows:
        key = r["run_ref"] or T("(기록 안 함)", "(not recorded)")
        runs[key] = runs.get(key, 0) + 1
    top = [{"run": k, "n": n} for k, n in sorted(runs.items(), key=lambda x: (-x[1], x[0]))]
    return ([T("일시", "When"), T("검사 / Run", "Assay / run"), T("아이템", "Item"), "Lot #", T("바코드", "Barcode"),
             T("수량", "Qty"), T("담당자", "Person"), T("QC (현재)", "QC (now)"), T("메모", "Note")],
            [[r["ts"], r["run_ref"], r["item_name"], r["lot_no"], r["barcode"], r["used"], r["who"], status_label(r["qc_status"]),
              r["note"]] for r in rows], _bars(top, "run", "n", SERIES[0]))


def qc_status(s, start, end, part):
    w, a = _where("received_date", start, end, part)
    rows = s.rows(f"SELECT part_name, SUM(qc_status='pass') pass, SUM(qc_status='pending') pending, "
                  f"SUM(qc_status='fail') fail FROM v_lots WHERE qc_required=1 AND {w} GROUP BY part_id ORDER BY part_id", a)
    return ([T("파트", "Part"), *(status_label(k) for k in STATUS), T("합계", "Total")],
            [[r["part_name"], r["pass"], r["pending"], r["fail"], r["pass"] + r["pending"] + r["fail"]] for r in rows],
            {"kind": "bars", "categories": [r["part_name"] for r in rows],
             "series": [{"name": status_label(k), "color": c, "values": [r[k] for r in rows]} for k, c in STATUS.items()]})


# key, title(ko, en), subtitle(ko, en), function, uses the period filter
REPORTS = [
    ("orders_month", ("월별 주문 건수", "Orders by month"), ("파트별, 취소 제외", "By part, cancelled orders excluded"), orders_month, True),
    ("stock_item", ("아이템별 현재 수량", "Current stock by item"), ("오늘 기준, 막대 색은 파트", "As of today, bar color shows the part"), stock_item, False),
    ("usage_month", ("월별 사용 횟수", "Usage by month"), ("사용 처리한 횟수, 파트별", "Number of times stock was used, by part"), usage_month, True),
    ("usage_item", ("아이템별 사용 수량", "Quantity used by item"), ("막대 색은 파트", "Bar color shows the part"), usage_item, True),
    ("lot_trace", ("Lot 추적 (검사별 사용)", "Lot tracing"), ("어떤 검사에 어떤 Lot을 썼는지, 막대는 사용 기록 수", "Which lots were used in which assay, bars count the records"), lot_trace, True),
    ("expiry_list", ("유효기간 현황", "Expiration outlook"), ("재고가 남은 로트 수, 오늘 기준", "Lots still in stock, as of today"), expiry_list, False),
    ("qc_status", ("QC 현황", "QC status"), ("QC가 필요한 로트 수, 수령일 기준", "Lots that need QC, by received date"), qc_status, True),
    ("vendor_orders", ("벤더별 주문 건수", "Orders by vendor"), ("취소 제외", "Cancelled orders excluded"), vendor_orders, True),
    ("lead_time", ("벤더별 배송 소요일", "Delivery time by vendor"), ("주문일부터 첫 수령일까지 평균 일수", "Average days from order to first delivery"), lead_time, True),
    ("person_orders", ("주문자별 주문 건수", "Orders by person"), ("취소 제외", "Cancelled orders excluded"), person_orders, True),
]


def build(store, key, start, end, part_id=None):
    _, title, sub, fn, dated = next(r for r in REPORTS if r[0] == key)
    header, rows, chart = fn(store, start, end, part_id)
    part = store.value("SELECT name FROM parts WHERE id=?", (part_id,)) if part_id else T("전체 파트", "All parts")
    period = f"{start} ~ {end}" if dated else date.today().isoformat()
    legend = []
    if key in ("stock_item", "usage_item") and not part_id:
        colors = part_colors(store)
        shown = {r[1] for r in rows[:10]}
        legend = [(r["name"], colors[r["id"]]) for r in store.rows("SELECT id, name FROM parts ORDER BY id")
                  if r["name"] in shown]
    chart["legend"] = legend
    return {"key": key, "title": T(*title), "subtitle": f"{T(*sub)} · {part} · {period}", "header": header,
            "rows": rows, "chart": chart}


def cell_text(v):
    return "" if v is None else fmt_qty(v) if isinstance(v, (int, float)) else str(v)
