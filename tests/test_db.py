import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from hlalab import db
from hlalab.db import DEFAULT_PARTS, DEFAULT_STORAGE, SCHEMA_VERSION, Invalid, Store, sqlite_uri


def day(n):
    return (date.today() + timedelta(days=n)).isoformat()


def recv(s, qty=5, **kw):
    return s.receive({"qty": qty, "received_date": kw.pop("received_date", "2026-01-10"), **kw}, s.ids["o"])


def balanced(s):
    return s.value("SELECT COUNT(*) FROM lots l WHERE ABS(qty_current-(SELECT SUM(delta) FROM moves WHERE lot_id=l.id))>1e-6") == 0


def test_starts_with_requested_parts_and_storage(store):
    assert [r["name"] for r in store.rows("SELECT name FROM parts ORDER BY id")] == DEFAULT_PARTS
    assert [r["name"] for r in store.rows("SELECT name FROM storage ORDER BY id")] == DEFAULT_STORAGE


def test_order_to_stock_to_use(stocked):
    s, ids = stocked, stocked.ids
    assert s.order(ids["o"])["status"] == "ordered" and s.item(ids["i"])["on_order"] == 5
    a, = recv(s, 3, lot_no="A", expiry=day(100))
    assert s.order(ids["o"])["status"] == "partial" and s.item(ids["i"])["on_order"] == 2
    b, = recv(s, 2, lot_no="B")
    assert s.order(ids["o"])["status"] == "received" and s.item(ids["i"])["stock"] == 5
    assert s.lot(a)["barcode"] != s.lot(b)["barcode"] and s.lot(a)["qc_status"] == "pending"
    s.set_qc(a, "pass", ids["u"])
    s.change_stock(a, "use", 1, ids["u"], run_ref="NGS-1")
    s.change_stock(a, "adjust", 1.5, ids["u"], "count")
    s.change_stock(a, "dispose", 0.5, ids["u"], "spill")
    assert s.lot(a)["qty_current"] == 1 and balanced(s)
    with pytest.raises(Invalid):
        s.change_stock(a, "use", 2)
    assert s.lot(a)["qty_current"] == 1


def test_failed_or_expired_stock_is_not_usable(stocked):
    s = stocked
    a, = recv(s, 2, expiry=day(-1))
    b, = recv(s, 2, expiry=day(50))
    c, = recv(s, 1, expiry=day(0))  # still good on its last day
    s.set_qc(b, "fail")
    i = s.item(s.ids["i"])
    assert (i["stock"], i["usable"], i["level"]) == (5, 1, "low")


def test_opening_splits_one_unit_and_shortens_its_life(stocked):
    s = stocked
    a, = recv(s, 3, expiry=day(200), received_date=day(-5))
    s.set_qc(a, "pass")
    b = s.open_unit(a, day(-2), s.ids["u"])
    assert b != a and s.lot(a)["qty_current"] == 2 and s.lot(b)["qty_current"] == 1
    assert s.lot(b)["use_by"] == day(28) and s.lot(a)["use_by"] == day(200)
    assert s.lot(b)["qc_status"] == "pass" and s.order(s.ids["o"])["qty_received"] == 3 and balanced(s)
    assert s.use_first(s.lot(a))["id"] == b and s.use_first(s.lot(b)) is None
    with pytest.raises(Invalid):
        s.open_unit(b)


def test_opening_never_extends_the_printed_date(stocked):
    a, = recv(stocked, 1, expiry=day(5))
    stocked.open_unit(a)
    assert stocked.lot(a)["use_by"] == day(5)


def test_one_barcode_per_unit(stocked):
    ids = stocked.receive({"qty": 4, "received_date": "2026-01-10"}, stocked.ids["o"], per_unit=True)
    assert len({stocked.lot(i)["barcode"] for i in ids}) == 4 and stocked.item(1)["stock"] == 4
    with pytest.raises(Invalid):
        stocked.receive({"qty": 1.5, "received_date": "2026-01-10"}, stocked.ids["o"], per_unit=True)


@pytest.mark.parametrize("bad", [{"qty": 0}, {"qty": -1}, {"qty": "x"}, {"order_no": " "}, {"item_id": None}, {"order_date": "31/12"}])
def test_bad_orders_are_refused(stocked, bad):
    with pytest.raises(Invalid):
        stocked.save_order({"order_no": "P", "item_id": stocked.ids["i"], "qty": 1, "order_date": "2026-01-01", **bad})


def test_receipt_rules(stocked):
    with pytest.raises(Invalid):
        recv(stocked, 1, received_date="2025-12-31")
    stocked.set_cancelled(stocked.ids["o"])
    with pytest.raises(Invalid):
        recv(stocked, 1)
    stocked.set_cancelled(stocked.ids["o"], False)
    a, = recv(stocked, 1)
    stocked.undo_receive(a)
    assert stocked.item(1)["stock"] == 0 and stocked.order(stocked.ids["o"])["status"] == "ordered"
    b, = recv(stocked, 1)
    assert b != a, "a barcode is never used twice"
    stocked.change_stock(b, "use", 1)
    with pytest.raises(Invalid):
        stocked.undo_receive(b)


def test_duplicates_and_removal(stocked):
    s = stocked
    with pytest.raises(Invalid):
        s.save("items", {"name": "Copy", "vendor_id": s.ids["v"], "catalog_no": "c-1", "part_id": 1, "storage_id": 1})
    with pytest.raises(Invalid):
        s.save("parts", {"name": "crossmatch"})
    assert s.remove("vendors", s.ids["v"]) == "hidden" and s.value("SELECT active FROM vendors WHERE id=?", (s.ids["v"],)) == 0
    p = s.save("parts", {"name": "New part"})
    assert s.remove("parts", p) == "deleted"


def test_billing_item_number_is_optional_and_unique(stocked):
    s, i = stocked, stocked.ids["i"]
    other = {"vendor_id": s.ids["v"], "part_id": 1, "storage_id": 1}
    a = s.save("items", {"name": "A", "catalog_no": "A", "item_no": "", **other})
    s.save("items", {"name": "B", "catalog_no": "B", "item_no": None, **other})  # any number of items may be unregistered
    s.save("items", {"item_no": " AB-104 "}, i)
    s.save("items", {"item_no": "ab-104"}, i)  # its own number is not a duplicate
    with pytest.raises(Invalid, match="Kit"):
        s.save("items", {"item_no": "AB-104"}, a)
    with pytest.raises(Invalid, match="Kit"):
        s.save("items", {"name": "C", "catalog_no": "C", "item_no": "AB-104", **other})
    assert s.order(s.ids["o"])["item_no"] == s.lot(recv(s, 1)[0])["item_no"] == "ab-104"
    s.save("items", {"item_no": ""}, i)
    s.save("items", {"item_no": "AB-104"}, a)


OLD = Path(__file__).parent / "data" / "v1.0.0.sqlite"  # written by the released 1.0.0


def check_upgraded(s):
    lot = s.row("SELECT * FROM v_lots")
    assert (lot["qty_current"], lot["lot_no"], lot["qc_status"], lot["item_no"], lot["order_no"]) == (2, "A1", "pass", None, "PO-1")
    assert s.value("SELECT COUNT(*) FROM v_items") == 2 and s.value("SELECT COUNT(*) FROM moves") == 2
    assert s.value("PRAGMA user_version") == SCHEMA_VERSION and s.value("PRAGMA integrity_check") == "ok"


def test_data_from_1_0_0_is_upgraded_when_someone_edits(tmp_path):
    p = tmp_path / "HLA_Lab_Aid.db"
    p.write_bytes(OLD.read_bytes())
    s = Store(p)
    s.open_view()
    check_upgraded(s)
    assert p.read_bytes() == OLD.read_bytes(), "looking must not change the shared file"
    s.open_edit()
    check_upgraded(s)
    s.save("items", {"item_no": "104455"}, 1)
    kept, = (tmp_path / "backups").glob("*before-upgrade_v1_*.db")
    assert sqlite3.connect(kept).execute("PRAGMA user_version").fetchone()[0] == 1
    new = Store(tmp_path / "new" / "HLA_Lab_Aid.db")
    new.open_edit()
    shape = "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite%' ORDER BY 1, 2"
    assert s.rows(shape) == new.rows(shape)
    for t in s.rows("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"):
        cols = f"SELECT name FROM pragma_table_info('{t['name']}') ORDER BY 1"
        assert s.rows(cols) == new.rows(cols), t
    new.close()
    s.restore_from(kept)  # an old backup is brought up to date as well
    check_upgraded(s)
    s.close()
    s.open_edit()
    check_upgraded(s)
    s.close()
    assert len(list((tmp_path / "backups").glob("*before-upgrade*"))) == 1


def test_failed_upgrade_leaves_the_file_as_it_was(tmp_path, monkeypatch):
    p = tmp_path / "HLA_Lab_Aid.db"
    p.write_bytes(OLD.read_bytes())
    monkeypatch.setitem(db.UPGRADES, 1, db.UPGRADES[1] + "SELECT * FROM missing;")
    with pytest.raises(sqlite3.Error):
        Store(p).open_edit()
    assert sqlite3.connect(p).execute("PRAGMA user_version").fetchone()[0] == 1 and not p.with_suffix(".lock").exists()
    monkeypatch.undo()
    s = Store(p)
    s.open_edit()
    check_upgraded(s)
    s.close()


def test_every_change_is_in_the_history(stocked):
    a, = recv(stocked, 1)
    stocked.update_lot(a, {"lot_no": "Z9"})
    text = " ".join(f"{r['user']} {r['action']} {r['detail']}" for r in stocked.rows("SELECT * FROM audit"))
    for want in ("add items", "add order", "receive", "edit lot", "Z9", "Tester"):
        assert want in text


def test_failure_in_the_middle_changes_nothing(stocked):
    before = stocked.value("SELECT COUNT(*) FROM audit")
    with pytest.raises(ZeroDivisionError):
        with stocked.write():
            recv(stocked, 1)
            1 / 0
    assert stocked.value("SELECT COUNT(*) FROM lots") == 0 and stocked.value("SELECT COUNT(*) FROM audit") == before


def test_backup_and_restore(stocked, tmp_path):
    f = stocked.backup_to(tmp_path / "b.db")
    recv(stocked, 1)
    stocked.restore_from(f)
    assert stocked.value("SELECT COUNT(*) FROM lots") == 0
    assert list(stocked.backup_dir().glob("*before-restore*"))
    (tmp_path / "junk.db").write_text("not a database, just some text that is long enough to be read")
    with pytest.raises(Invalid):
        stocked.restore_from(tmp_path / "junk.db")
    sqlite3.connect(tmp_path / "other.db").execute("CREATE TABLE t(x)").connection.commit()
    with pytest.raises(Invalid):
        stocked.restore_from(tmp_path / "other.db")


def test_restore_never_reissues_a_printed_barcode(stocked, tmp_path):
    f = stocked.backup_to(tmp_path / "b.db")
    printed = [stocked.lot(recv(stocked, 1)[0])["barcode"] for _ in range(3)]
    stocked.restore_from(f)
    assert stocked.lot(recv(stocked, 1)[0])["barcode"] not in printed


def test_foreign_or_newer_file_is_refused_and_unlocked(tmp_path):
    p = tmp_path / "HLA_Lab_Aid.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE t(x)")
    c.commit()
    c.close()
    with pytest.raises(Invalid):
        Store(p).open_edit()
    assert not p.with_suffix(".lock").exists()
    c = sqlite3.connect(p)
    c.execute("PRAGMA user_version=99")
    c.close()
    with pytest.raises(Invalid):
        Store(p).open_view()


def test_next_order_number(stocked):
    n = stocked.next_order_no()
    stocked.save_order({"order_no": n, "item_id": stocked.ids["i"], "qty": 1, "order_date": day(0)})
    assert stocked.next_order_no() != n


def test_folder_names_with_spaces_korean_and_symbols(tmp_path):
    s = Store(tmp_path / "공유 폴더 #1 100%?".replace("?", "") / "HLA_Lab_Aid.db")
    s.open_edit()
    s.open_view()
    assert s.value("SELECT COUNT(*) FROM parts") == 4
    s.close()
    assert sqlite_uri("//srv/a b/x.db", "ro") == "file:////srv/a%20b/x.db?mode=ro"
