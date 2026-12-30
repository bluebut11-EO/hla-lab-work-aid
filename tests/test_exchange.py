import sys

import pytest
from openpyxl import Workbook, load_workbook

from hlalab import exchange, reports
from hlalab.db import Invalid, Store

FORMATS = ["xlsx", "xml"] + (["mdb"] if sys.platform == "win32" else [])


@pytest.mark.parametrize("fmt", FORMATS)
def test_round_trip(full, tmp_path, fmt):
    f = exchange.export(full, tmp_path / f"공유 a.{fmt}")
    data = exchange.read_file(f)
    again = exchange.import_data(full, data)
    assert all(r["added"] == r["updated"] == 0 and not r["errors"] for r in again.values()), again
    new = Store(tmp_path / "new" / "HLA_Lab_Aid.db")
    new.open_edit()
    exchange.import_data(new, data, True)
    a, b = exchange.collect(full), exchange.collect(new)
    for t in ("Parts", "Vendors", "Users", "Orders", "Received"):
        assert a[t] == b[t], t
    twice = exchange.import_data(new, data, True)
    assert all(r["added"] == 0 for r in twice.values())
    new.close()


def test_old_file_does_not_double_stock_after_edits(full, tmp_path):
    f = exchange.export(full, tmp_path / "a.xlsx")
    lot = full.row("SELECT * FROM lots WHERE qty_current>1 AND opened_date IS NULL")
    full.update_lot(lot["id"], {"expiry": "2030-01-01"})
    full.open_unit(lot["id"])
    order = full.row("SELECT * FROM orders LIMIT 1")
    full.save_order({**order, "qty": order["qty"] + 3}, order["id"])
    before = full.value("SELECT SUM(qty_current) FROM lots")
    exchange.import_data(full, exchange.read_file(f), True)
    assert full.value("SELECT SUM(qty_current) FROM lots") == before


def test_preview_changes_nothing(full):
    before = list(full.conn.iterdump())
    r = exchange.import_data(full, {"Items": [{"Item Name": "N", "Vendor": "New V", "Catalog No": "9"}]})
    assert r["Items"]["added"] == 1 and list(full.conn.iterdump()) == before


def test_a_labs_own_spreadsheet(store, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(["Item", "Vender", "Catalog #", "Ordered number", "Ordered item #", "Ordered date", "Ordered person", "Storage place", "QC", "Part"])
    ws.append(["Beads", "ACME", 12345, "PO 7", 3, "1/15/2026", "Kim", "-80 c", "need", "Luminex screening"])
    ws.append(["Beads", "ACME", 12345, "PO 8", "three", "1/15/2026", "Kim", "", "", ""])
    ws.append([None] * 10)
    wb.save(tmp_path / "lab.xlsx")
    r = exchange.import_data(store, exchange.read_file(tmp_path / "lab.xlsx"), True)
    assert r["Orders"]["added"] == 1 and [n for n, _ in r["Orders"]["errors"]] == [3]
    o = store.row("SELECT * FROM v_orders")
    assert (o["catalog_no"], o["qty"], o["order_date"], o["ordered_by_name"], o["storage_name"], o["qc_required"], o["part_name"]) == \
        ("12345", 3, "2026-01-15", "Kim", "-80°C", 1, "Luminex screening")


@pytest.mark.parametrize("text,want", [("RT", "Room Temp"), ("room temp.", "Room Temp"), ("4c degree", "4°C"), ("-20 c degree", "-20°C"),
                                       ("-80", "-80°C"), ("4 °C", "4°C"), ("Shelf B", "Shelf B"), ("", None)])
def test_storage_spelling(text, want):
    assert exchange._storage_name(text) == want


def test_cancelled_and_short_orders_survive(stocked, tmp_path):
    s = stocked
    s.receive({"qty": 2, "received_date": "2026-01-10"}, s.ids["o"])
    s.set_cancelled(s.ids["o"])
    assert s.order(s.ids["o"])["status"] == "closed"
    data = exchange.read_file(exchange.export(s, tmp_path / "a.xml"))
    new = Store(tmp_path / "n" / "HLA_Lab_Aid.db")
    new.open_edit()
    r = exchange.import_data(new, data, True)
    assert not any(x["errors"] for x in r.values()) and new.row("SELECT status FROM v_orders")["status"] == "closed"
    new.close()


def test_typed_formula_stays_text(store, tmp_path):
    store.save("vendors", {"name": "=1+1", "notes": "a\x07b"})
    f = exchange.export(store, tmp_path / "a.xlsx")
    c = load_workbook(f)["Vendors"]["A2"]
    assert c.value == "=1+1" and c.data_type == "s"
    exchange.read_file(exchange.export(store, tmp_path / "a.xml"))


def test_dangerous_or_broken_files_are_refused(store, tmp_path):
    p = tmp_path / "x.xml"
    p.write_text('<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>')
    with pytest.raises(Invalid):
        exchange.read_file(p)
    (tmp_path / "x.xlsx").write_text("nope")
    with pytest.raises(Invalid):
        exchange.read_file(tmp_path / "x.xlsx")
    with pytest.raises(Invalid):
        exchange.import_data(store, {"Sheet1": [{"a": 1}]})


def test_reports_agree_with_the_data(full):
    from datetime import date, timedelta
    a, b = date.today() - timedelta(days=400), date.today()
    for key, *_ in reports.REPORTS:
        for part in (None, 1):
            r = reports.build(full, key, a, b, part)
            assert all(len(row) == len(r["header"]) for row in r["rows"]), key
            assert all(len(s["values"]) == len(r["chart"]["categories"]) for s in r["chart"]["series"]), key
    n = full.value("SELECT COUNT(*) FROM v_orders WHERE status<>'cancelled'")
    assert sum(r[-1] for r in reports.build(full, "orders_month", a, b)["rows"]) == n
    assert sum(r[1] for r in reports.build(full, "vendor_orders", a, b)["rows"]) == n
    assert sum(r[4] for r in reports.build(full, "stock_item", a, b)["rows"]) == full.value("SELECT SUM(qty_current) FROM lots")
    uses = full.value("SELECT COUNT(*) FROM moves WHERE kind='use'")
    assert len(reports.build(full, "lot_trace", a, b)["rows"]) == uses > 0


def test_empty_database_reports(store):
    from datetime import date
    for key, *_ in reports.REPORTS:
        reports.build(store, key, date(2026, 1, 1), date(2026, 12, 31))
