"""Drive the real program with demo data and leave proof behind.

Used by CI on the installed Windows program and by tools/screenshots.py.
Writes a picture of every screen, exports in every format, a report PDF,
a label PDF and result.json. Exit code 0 only if every step worked.
"""
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path


def main(out, lang="ko"):
    out = Path(out).absolute()
    out.mkdir(parents=True, exist_ok=True)
    from .config import installer_defaults
    result = {"platform": sys.platform, "frozen": bool(getattr(sys, "frozen", False)),
              "installer_folders": installer_defaults(), "steps": [], "error": None}
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            os.environ["HLALAB_CONFIG"] = str(Path(work) / "config.json")
            _run(out, lang, Path(work), result["steps"])
    except BaseException:
        result["error"] = traceback.format_exc()
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
    return 1 if result["error"] else 0


def _run(out, lang, work, steps):
    from PySide6.QtWidgets import QApplication

    from . import __version__, exchange, i18n
    from .config import Config
    from .db import Store
    from .lock import LockHeld
    from .ui import theme
    from .ui.dialogs import ItemForm, LotCard, OrderForm, ReceiveForm, StockForm
    from .ui.labels import LabelDialog, describe, save_pdf
    from .ui import qc, qcfile
    from .ui.main import PAGES, Setup, Window
    from .ui.pages import print_report, save_table

    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    i18n.set_lang(lang)
    cfg = Config()
    cfg.update(local_dir=str(work), shared_dir=str(work / "Shared"), lang=lang)
    win = Window(cfg, demo_mode=True)
    assert win.start(), "demo did not open"
    win.resize(1360, 860)
    win.show()
    steps.append(f"version {__version__}, demo opened for editing")

    def shot(w, name):
        for _ in range(5):
            app.processEvents()
        assert w.grab().save(str(out / f"{name}.png")), name

    s = win.store
    for key, _ in PAGES:
        win.go(key)
        page = win.pages[key]
        if key == "stock":
            page.table.selectRow(6)
        if key == "settings":  # pictures are public: no real folder names
            page.local.setText(r"C:\Users\lab\Documents\HLA Lab Work Aid")
            page.shared.setText(r"\\server\HLA\LabAid")
        shot(win, key)
    win.go("reports")
    rep = win.pages["reports"]
    for n in range(rep.list.count()):
        rep.list.setCurrentRow(n)
        shot(win, f"report_{n}_{rep.data['key']}")
        save_table(out / f"report_{rep.data['key']}.xlsx", rep.data["title"], rep.data["header"], rep.data["rows"], rep.data["chart"])
    steps.append(f"{len(PAGES)} screens and {rep.list.count()} reports")

    lots = s.rows("SELECT * FROM v_lots WHERE qty_current>0 AND expiry IS NOT NULL ORDER BY id DESC LIMIT 3")
    order = s.row("SELECT * FROM v_orders WHERE status='partial' LIMIT 1")
    expired = s.row("SELECT * FROM v_lots WHERE qty_current>0 AND days_left<0")
    record = s.row("SELECT * FROM v_qc_records WHERE reviewed_by IS NOT NULL ORDER BY id LIMIT 1")
    form = qc.load_form(s, record["form_id"])

    def filled(d):
        """A form halfway through, with one result outside its limit."""
        from PySide6.QtWidgets import QLineEdit
        for w, text in zip(d.holder.findChildren(QLineEdit), ("Demo instrument 1", "QC-0115", "", "14250", "1800", "87")):
            w.setText(text)
        return d
    for name, make in (("setup", lambda: Setup(cfg)), ("order", lambda: OrderForm(win, s, item_id=7)),
                       ("receive", lambda: ReceiveForm(win, s, order)), ("item", lambda: ItemForm(win, s, s.item(8))),
                       ("lot", lambda: LotCard(win, lots[0]["id"])),
                       ("lot_docs", lambda: LotCard(win, record["lot_id"], "docs")), ("qc_form", lambda: qc.FormEditor(win, s, form)),
                       ("qc_fill", lambda: filled(qc.FillForm(win, s, s.lot(record["lot_id"])))), ("qc_record", lambda: qc.RecordView(win, record["id"])), ("use", lambda: StockForm(win, s, expired, "use")),
                       ("labels", lambda: LabelDialog(win, lots, "lot", cfg))):
        d = make()
        if name == "setup":
            d.local.setText(r"C:\Users\lab\Documents\HLA Lab Work Aid")
            d.shared.setText(r"\\server\HLA\LabAid")
        d.show()
        shot(d, f"dialog_{name}")
        d.close()

    from PySide6.QtPrintSupport import QPrinter
    save_pdf(out / "labels.pdf", [describe(x, "lot") for x in lots], "57x32")
    pr = QPrinter(QPrinter.HighResolution)
    pr.setOutputFormat(QPrinter.PdfFormat)
    pr.setOutputFileName(str(out / "report.pdf"))
    rep.list.setCurrentRow(1)
    print_report(pr, rep.data)
    assert (out / "labels.pdf").stat().st_size > 1000 and (out / "report.pdf").stat().st_size > 1000
    steps.append("label PDF and report PDF")

    tab = win.pages["qc"].tabs
    win.go("qc")
    for n, name in ((1, "qc_records"), (2, "qc_forms")):
        tab.setCurrentIndex(n)
        shot(win, name)
    tab.setCurrentIndex(0)
    from .qcform import document
    rec, blocks, foot = qc.record_files(s, record["id"])
    (out / "qc_record.pdf").write_bytes(qcfile.to_pdf(blocks, foot))
    (out / "qc_record.docx").write_bytes(qcfile.to_docx(blocks, foot))
    empty = document(form["name"], form["version"], form["spec"])
    (out / "qc_empty_form.pdf").write_bytes(qcfile.to_pdf(empty, qc.footer(form["name"], form["version"])))
    (out / "qc_empty_form.docx").write_bytes(qcfile.to_docx(empty, qc.footer(form["name"], form["version"])))
    qc.file_record(s, record["id"])
    filed = s.qc_record(record["id"])["doc_id"]
    assert s.read_doc(filed)[1].startswith(b"%PDF") and rec["result"] == "pass"
    steps.append("QC form and record as PDF and Word, record filed with its lot")
    import ssl
    assert ssl.create_default_context().verify_mode == ssl.CERT_REQUIRED  # needed to fetch documents from vendors
    steps.append("secure connections available")

    want = {t: len(rows) for t, (_, rows) in exchange.collect(s).items()}
    for fmt in ["xlsx", "xml"] + (["mdb"] if exchange.access_available() else []):
        f = exchange.export(s, out / f"demo_data.{fmt}")
        back = exchange.read_file(f)
        assert {t: len(r) for t, r in back.items()} == want, f"{fmt}: {want} != { {t: len(r) for t, r in back.items()} }"
        plan = exchange.import_data(s, back)
        assert all(r["added"] == r["updated"] == 0 and not r["errors"] for r in plan.values()), f"{fmt}: {plan}"
        other = Store(work / f"copy_{fmt}" / "HLA_Lab_Aid.db")
        other.open_edit()
        plan = exchange.import_data(other, back, True)
        assert not any(r["errors"] for r in plan.values()), f"{fmt}: {plan}"
        assert exchange.collect(other)["Received"] == exchange.collect(s)["Received"], fmt
        other.close()
        steps.append(f"{fmt}: exported, read back and imported into an empty database unchanged")

    second = Store(s.path)
    try:
        second.open_edit()
        raise AssertionError("two editors at once")
    except LockHeld as e:
        assert e.info["token"] == s.lock.token
    second.open_view()
    assert second.value("SELECT COUNT(*) FROM lots") == want["Received"]
    second.close()
    steps.append("second user refused editing, allowed viewing")
    win.close()
    assert not s.path.with_suffix(".lock").exists(), "lock left behind"
    assert (s.path.parent / "exports" / "HLA_Lab_Aid_latest.xlsx").exists()
    steps.append("closed cleanly, automatic Excel copy written")
