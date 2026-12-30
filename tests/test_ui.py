import subprocess
import sys
from datetime import datetime, timedelta

import pytest
import zxingcpp
from PIL import Image
from PySide6.QtGui import QImage
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDateEdit, QLineEdit, QMessageBox, QPushButton, QSpinBox

from hlalab.barcodes import code128_modules, parse_scan
from hlalab.config import Config
from hlalab.db import Store
from hlalab.ui import dialogs, labels, main, pages, theme


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    theme.apply(a)
    return a


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HLALAB_CONFIG", str(tmp_path / "config.json"))
    cfg = Config()
    cfg.update(local_dir=str(tmp_path / "local"), shared_dir=str(tmp_path / "share"), lang="en")
    # Nothing in a test may wait for a click.
    monkeypatch.setattr(QMessageBox, "exec", lambda self: pytest.fail("unexpected message: " + self.text()))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: pytest.fail(f"unexpected warning: {a[1:]}"))
    monkeypatch.setattr(labels.LabelDialog, "exec", lambda self: 0)
    w = main.Window(cfg, demo_mode=True)
    assert w.start()
    yield w
    w.close()


def to_pil(img):
    img = img.convertToFormat(QImage.Format_RGB888)
    return Image.frombuffer("RGB", (img.width(), img.height()), bytes(img.constBits()), "raw", "RGB", img.bytesPerLine(), 1)


@pytest.mark.parametrize("size", list(labels.SIZES))
@pytest.mark.parametrize("dpi", [203, 300, 600])
def test_printed_label_can_be_scanned(app, full, size, dpi):
    lot = full.row("SELECT * FROM v_lots ORDER BY LENGTH(item_name) DESC LIMIT 1")
    full.save("items", {"item_no": "BILL-10445512"}, lot["item_id"])  # the fullest label there is
    lot = full.lot(lot["id"])
    d = labels.describe(lot, "lot")
    img = to_pil(labels.label_image(d, size, dpi))
    assert d["_fits"] and d["no"] == "Item# BILL-10445512", "every line is on the label, however small"
    found = {str(r.format).split(".")[-1].replace(" ", "").upper(): r.text for r in zxingcpp.read_barcodes(img)}
    qr = next(v for k, v in found.items() if "QR" in k)
    assert next(v for k, v in found.items() if "128" in k) == lot["barcode"]
    assert parse_scan(qr) == lot["barcode"] and lot["lot_no"] in qr and lot["order_no"] in qr and f"ITEMNO={lot['item_no']}|" in qr


def test_code128_reads_back(app):
    for text in ("L000123", "I999999", "L1234567", "AbC-9"):
        bits = "0" * 12 + code128_modules(text) + "0" * 12
        img = Image.new("L", (len(bits) * 3, 90))
        img.putdata([0 if bits[x // 3] == "1" else 255 for _ in range(90) for x in range(len(bits) * 3)])
        assert zxingcpp.read_barcode(img).text == text


@pytest.mark.parametrize("typed,want", [("L000012", "L000012"), ("l000012\n", "L000012"), ("ㅣ000012", "L000012"), ("ㅑ000003", "I000003"),
                                        ("HLA1|L000012|ITEM=Kit L999999", "L000012"), ("DG-1024", None), ("", None)])
def test_scanner_input(typed, want):
    assert parse_scan(typed) == want


def test_scan_routes_to_the_right_place(win, monkeypatch):
    opened = []
    monkeypatch.setattr(win, "open_lot", opened.append)
    lot = win.store.row("SELECT * FROM v_lots WHERE qty_current>0")
    for text in (lot["barcode"], lot["lot_no"]):
        win.scan.setText(text)
        win.on_scan()
    assert opened == [lot["id"]] * 2
    for text in (lot["item_barcode"], lot["item_no"]):
        win.go("home")
        win.scan.setText(text)
        win.on_scan()
        assert win.stack.currentWidget().widget() is win.pages["stock"] and win.pages["stock"].table.current()["id"] == lot["item_id"]


def test_order_receive_use_through_the_forms(win):
    s = win.store
    f = dialogs.OrderForm(win, s, item_id=1)
    f.no.setText("PO-UI")
    f.qty.setValue(2)
    f.accept()
    assert f.result() == 1
    o = s.row("SELECT * FROM v_orders WHERE order_no='PO-UI'")
    assert o["ordered_by"] == s.actor_id and o["qty"] == 2
    r = dialogs.ReceiveForm(win, s, o)
    r.lot.setText("UI-LOT")
    assert r.new_lot.text()
    r.accept()
    lot = s.lot(r.ids[0])
    assert lot["qc_status"] == "pending" and lot["qty_current"] == 2
    assert s.order(o["id"])["status"] == "received"
    # QC not done: refuse until a reason is written
    u = dialogs.StockForm(win, s, lot, "use")
    u.accept()
    assert u.result() == 0 and u.error.text() and s.lot(lot["id"])["qty_current"] == 2
    q = dialogs.QCForm(win, s, lot)
    q.accept()
    assert s.lot(lot["id"])["qc_status"] == "pass"
    u = dialogs.StockForm(win, s, s.lot(lot["id"]), "use")
    u.run.setText("NGS-UI")
    u.accept()
    assert s.lot(lot["id"])["qty_current"] == 1 and s.value("SELECT run_ref FROM moves ORDER BY id DESC") == "NGS-UI"


def test_filters(win):
    for key, count in (("orders", "v_orders"), ("received", "v_lots")):
        win.go(key)
        p = win.pages[key]
        assert p.table.proxy.rowCount() == win.store.value(f"SELECT COUNT(*) FROM {count}")
        p.parts.group.button(2).click()
        assert p.table.proxy.rowCount() == win.store.value(f"SELECT COUNT(*) FROM {count} WHERE part_id=2")
        p.find.setText("no such thing")
        assert p.table.proxy.rowCount() == 0
    for n, c in enumerate(win.pages["home"].cards.values()):
        c.slot()


def test_nothing_is_cut_off_in_a_small_window(win, app):
    for n in range(5):
        win.store.save("parts", {"name": f"Another long part name {n}"})
    win.resize(win.minimumSize())
    win.show()
    for key, page in win.pages.items():
        win.go(key)
        for _ in range(4):
            app.processEvents()
        assert win.width() <= 1000, f"{key} forces a {win.width()} px wide window"
        assert page.width() <= page.area.viewport().width(), f"{key} is wider than the window"
        for kind in (QPushButton, QDateEdit, QComboBox, QCheckBox, QLineEdit):
            for w in page.findChildren(kind):
                if not w.isVisible() or isinstance(w.parent(), (QDateEdit, QComboBox, QSpinBox)):
                    continue
                name = f"{key}: {kind.__name__} '{w.text() if hasattr(w, 'text') else w.currentText()}'"
                if kind is not QLineEdit:
                    assert w.width() >= w.minimumSizeHint().width() and w.height() >= w.minimumSizeHint().height(), f"{name} is cut off"
                if kind in (QPushButton, QDateEdit):
                    assert w.width() >= w.sizeHint().width(), f"{name} is cut off"
                assert page.rect().contains(QRect(w.mapTo(page, w.rect().topLeft()), w.size())), f"{name} is outside"


def test_new_part_appears_everywhere(win):
    win.store.save("parts", {"name": "Flow cytometry"})
    win.changed()
    win.go("orders")
    assert "Flow cytometry" in [b.text() for b in win.pages["orders"].parts.group.buttons()]
    assert dialogs.ItemForm(win, win.store).part.findText("Flow cytometry") >= 0


def test_second_window_warns_and_reads_only(win, monkeypatch):
    seen = []
    monkeypatch.setattr(main.Window, "conflict", lambda self, info: seen.append(info) or "view")
    w2 = main.Window(win.cfg, demo_mode=True)
    assert w2.start() and seen[0]["user"] == win.store.actor
    assert not w2.store.editing and w2.banner_text.text() and w2.ensure_edit() is False
    win.store.save("parts", {"name": "Fresh"})
    w2.tick()
    assert w2.store.value("SELECT 1 FROM parts WHERE name='Fresh'")
    win.toggle_edit()
    assert not win.store.editing
    assert (win.store.path.parent / "exports" / "HLA_Lab_Aid_latest.xlsx").exists()
    assert w2.ensure_edit() is True and w2.store.editing
    w2.close()


def test_conflict_message(win, monkeypatch):
    texts = []

    def fake(self):
        texts.append(self.text() + " " + self.informativeText() + " " + "|".join(b.text() for b in self.buttons()))
        return 0
    monkeypatch.setattr(QMessageBox, "exec", fake)
    info = {"user": "Kim", "pc": "LAB-3", "since": "2026-01-01 09:00", "age": 1, "stale": False}
    win.conflict(info)
    win.conflict({**info, "stale": True, "age": 600})
    assert "Kim is editing on LAB-3" in texts[0] and "Take over" not in texts[0]
    assert "10 minutes" in texts[1] and "Take over editing" in texts[1]


def test_idle_releases_editing(win):
    main.ACTIVITY.last = datetime.now() - timedelta(minutes=win.cfg["idle_minutes"] + 1)
    win.tick()
    assert not win.store.editing
    main.ACTIVITY.last = datetime.now()


@pytest.mark.skipif(sys.platform == "win32", reason="folder permissions differ")
def test_read_only_folder_opens_for_viewing(win):
    win.toggle_edit()
    folder = win.store.path.parent
    folder.chmod(0o555)
    try:
        w2 = main.Window(win.cfg, demo_mode=True)
        assert w2.start() and not w2.store.editing and "only read" in w2.banner_text.text()
        w2.close()
    finally:
        folder.chmod(0o755)


def test_switching_shared_folder_forgets_the_person(win, tmp_path, monkeypatch):
    monkeypatch.setattr(win, "reopen", lambda: None)
    win.demo = False
    win.cfg.update(user_id=3, user_name="Kim")
    p = win.pages["settings"]
    p.shared.setText(str(tmp_path / "elsewhere"))
    p.save()
    win.demo = True
    assert win.cfg["user_id"] is None and win.cfg["shared_dir"].endswith("elsewhere")


def test_offline_share_keeps_last_copy(win):
    win.toggle_edit()
    hidden = win.store.path.with_name("gone.db")
    win.store.path.rename(hidden)
    win.tick()
    assert win.offline and win.banner_text.text() and win.store.value("SELECT COUNT(*) FROM items") == 20
    hidden.rename(win.store.path)
    win.tick()
    assert not win.offline


def test_order_page_actions(win, monkeypatch):
    monkeypatch.setattr(pages, "ask", lambda *a: True)
    win.go("orders", status="ordered")
    p = win.pages["orders"]
    p.table.selectRow(0)
    oid = p.table.current()["id"]
    p.cancel()
    assert win.store.order(oid)["status"] == "cancelled"


def test_setup_saves_folders(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HLALAB_CONFIG", str(tmp_path / "c.json"))
    d = main.Setup(Config())
    d.shared.setText("relative")
    assert d.try_save() is False
    d.local.setText(str(tmp_path / "내 파일"))
    d.shared.setText(str(tmp_path / "공유"))
    d.accept()
    c = Config()
    assert c["setup_done"] and c["shared_dir"] == str(tmp_path / "공유") and (tmp_path / "공유").is_dir()


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_whole_program_selfcheck(tmp_path, lang):
    r = subprocess.run([sys.executable, "main.py", "--selfcheck", str(tmp_path), "--lang", lang], cwd=main.Path(__file__).parents[1],
                       capture_output=True, timeout=300)
    assert r.returncode == 0, (tmp_path / "result.json").read_text("utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows network share")
def test_real_network_path(tmp_path):
    p = str(tmp_path)
    unc = main.Path(rf"\\localhost\{p[0]}${p[2:]}") / "HLA_Lab_Aid.db"
    a, b = Store(unc), Store(unc)
    a.open_edit()
    a.save("parts", {"name": "Net"})
    b.open_view()
    assert b.value("SELECT 1 FROM parts WHERE name='Net'")
    a.close()
    b.open_edit()
    b.close()
