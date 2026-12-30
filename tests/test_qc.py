"""QC documents per lot, pass criteria, the form generator and its documents."""
import io
import json
import re
import zipfile
import zlib
from xml.etree import ElementTree as ET

import pytest
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit

from hlalab import demo, docs, qcform
from hlalab.db import Invalid, ReadOnly, Store
from hlalab.ui import dialogs, lotdocs, qc, qcfile
from test_ui import app, win  # noqa: F401

PDF = demo.pdf("DEMO")


def line(rule, a=None, b=None, name="X", unit=""):
    return qcform.check_test({"name": name, "rule": rule, "a": a, "b": b, "unit": unit})


SPEC = {"purpose": "P", "steps": "", "info": ["vendor"], "review": True, "fields": [{"name": "Instrument", "required": True}, {"name": "Extra", "required": False}],
        "tests": [{"name": "Positive", "rule": "ge", "a": "1,000", "unit": "MFI"}, {"name": "Clean", "rule": "yes"}, {"name": "Remark", "rule": "note"}]}
GOOD = {"fields": {"Instrument": "L1"}, "tests": {"Positive": "1000", "Clean": "yes"}}


@pytest.fixture
def lot(stocked):
    lid = stocked.receive({"qty": 2, "lot_no": "LOT.7", "received_date": "2026-01-10", "expiry": "2027-01-01"}, stocked.ids["o"])[0]
    return stocked.lot(lid)


# --- pass criteria ---
@pytest.mark.parametrize("rule,a,b,value,want", [
    ("ge", "10", None, "10", "pass"), ("ge", "10", None, "9.99", "fail"), ("le", "10", None, "10", "pass"), ("le", "10", None, "10.01", "fail"),
    ("between", "1", "3", "3", "pass"), ("between", "1", "3", "0.9", "fail"), ("tol", "200", "10", "220", "pass"), ("tol", "200", "10", "179.9", "fail"),
    ("tol", "-20", "10", "-22", "pass"), ("tol", "-20", "10", "-17", "fail"), ("ge", "1000", None, "1,250", "pass"),
    ("diff", "20", None, ["1000", "1200"], "pass"), ("diff", "20", None, ["1000", "790"], "fail"), ("diff", "20", None, ["1000", ""], None),
    ("diff", "0", None, ["0", "0"], "pass"), ("text", "A2,  B7", None, "a2, b7", "pass"), ("text", "A2", None, "A24", "fail"),
    ("yes", None, None, "yes", "pass"), ("yes", None, None, "no", "fail"), ("yes", None, None, None, None), ("note", None, None, "", "na"), ("ge", "1", None, " ", None)])
def test_judging(rule, a, b, value, want):
    assert qcform.judge(line(rule, a, b), value) == want


def test_results_that_cannot_be_judged_are_refused():
    for t, v in ((line("ge", "1"), "high"), (line("ge", "1"), "nan"), (line("diff", "5"), ["0", "3"])):
        with pytest.raises(Invalid):
            qcform.judge(t, v)


@pytest.mark.parametrize("bad", [{"name": "", "rule": "yes"}, {"name": "X", "rule": "ge"}, {"name": "X", "rule": "ge", "a": "abc"},
                                 {"name": "X", "rule": "between", "a": "5", "b": "1"}, {"name": "X", "rule": "tol", "a": "0", "b": "5"},
                                 {"name": "X", "rule": "tol", "a": "5", "b": "0"}, {"name": "X", "rule": "text"}, {"name": "X", "rule": "odd"}])
def test_incomplete_criteria_are_refused(bad):
    with pytest.raises(Invalid):
        qcform.check_test(bad)


def test_outlines_carry_no_limits():
    """The program must never suggest a clinical limit of its own."""
    for _, spec in qcform.starters():
        assert all(t["a"] is None and t["b"] is None for t in spec["tests"])


def test_overall_needs_everything():
    spec = qcform.check_spec(SPEC)
    assert qcform.overall(spec, GOOD) == ("pass", [])
    assert qcform.overall(spec, {**GOOD, "fields": {}}) == (None, ["Instrument"])
    assert qcform.overall(spec, {**GOOD, "tests": {"Positive": "1000"}}) == (None, ["Clean"])
    assert qcform.overall(spec, {**GOOD, "tests": {"Positive": "999", "Clean": "yes"}})[0] == "fail"
    for broken in ({**SPEC, "tests": []}, {**SPEC, "tests": [{"name": "R", "rule": "note"}]}, {**SPEC, "tests": SPEC["tests"] * 2}):
        with pytest.raises(Invalid):
            qcform.check_spec(broken)


# --- records ---
def test_record_sets_status_and_keeps_its_criteria(lot, stocked):
    s = stocked
    form = s.save_qc_form("Beads", SPEC, None, {lot["item_id"]})
    assert s.lot(lot["id"])["qc_form_id"] == form
    with pytest.raises(Invalid, match="Clean"):
        s.save_qc_record(lot["id"], form, {**GOOD, "tests": {"Positive": "5"}}, s.ids["u"], "2026-01-11")
    with pytest.raises(Invalid):
        s.save_qc_record(lot["id"], form, GOOD, None, "2026-01-11")
    assert s.lot(lot["id"])["qc_status"] == "pending"
    rid = s.save_qc_record(lot["id"], form, GOOD, s.ids["u"], "2026-01-11")
    assert (s.lot(lot["id"])["qc_status"], s.lot(lot["id"])["qc_date"]) == ("pass", "2026-01-11")
    stricter = {**SPEC, "tests": [{**SPEC["tests"][0], "a": "5000"}, *SPEC["tests"][1:]]}
    s.save_qc_form("Beads", stricter, form)
    assert s.value("SELECT version FROM qc_forms") == 2
    s.save_qc_form("Beads", stricter, form)
    assert s.value("SELECT version FROM qc_forms") == 2, "saving without a change is not a new version"
    r = s.qc_record(rid)
    assert (r["form_version"], r["spec"]["tests"][0]["a"], r["result"]) == (1, 1000, "pass")
    assert s.qc_record(s.save_qc_record(lot["id"], form, GOOD, s.ids["u"], "2026-01-12"))["result"] == "fail"
    assert s.lot(lot["id"])["qc_status"] == "fail"
    with pytest.raises(Invalid):
        s.review_qc_record(rid, s.ids["u"], "2026-01-10")
    s.review_qc_record(rid, s.ids["u"], "2026-01-12")
    with pytest.raises(Invalid):
        s.review_qc_record(rid, s.ids["u"], "2026-01-13")
    with pytest.raises(Invalid):
        s.undo_receive(lot["id"])
    assert s.remove("qc_forms", form) == "hidden"
    assert s.lot(lot["id"])["qc_form_id"] == form
    s.save_qc_form("Beads", stricter, form, set())
    assert s.lot(lot["id"])["qc_form_id"] is None


# --- documents per lot ---
def test_documents_follow_the_lot_number(lot, stocked):
    s = stocked
    d = s.add_doc(lot["id"], "CoA: LOT.7?.PDF", PDF, "coa", "https://v.example/a.pdf", s.ids["u"])
    row, data = s.read_doc(d)
    path = s.path.parent / row["file"]
    assert data == PDF and path.exists() and path.parts[-4] == "documents" and not re.search(r'[<>:"|?*]', row["file"])
    again = s.receive({"qty": 1, "lot_no": "lot.7", "received_date": "2026-01-20"}, s.ids["o"])[0]
    other = s.receive({"qty": 1, "lot_no": "LOT8", "received_date": "2026-01-20"}, s.ids["o"])[0]
    assert [s.lot(x)["docs"] for x in (lot["id"], again, other)] == [1, 1, 0]
    with pytest.raises(Invalid, match="Already"):
        s.add_doc(again, "copy.pdf", PDF, "coa")
    second = s.add_doc(lot["id"], "CoA: LOT.7?.PDF", PDF + b"%2", "coa")
    assert s.read_doc(second)[0]["file"] != row["file"], "never overwrites"
    s.remove_doc(second)
    assert s.lot(again)["docs"] == 1 and (s.path.parent / s.read_doc(second)[0]["file"]).exists()
    path.write_bytes(PDF + b"changed")
    with pytest.raises(Invalid, match="changed"):
        s.read_doc(d)
    path.unlink()
    with pytest.raises(Invalid, match="missing"):
        s.read_doc(d)


def test_correcting_a_lot_number_takes_its_documents_along(lot, stocked):
    s = stocked
    s.add_doc(lot["id"], "a.pdf", PDF, "coa")
    keep = {k: lot[k] for k in ("expiry", "opened_date", "received_date", "part_id", "storage_id", "qc_required", "received_by", "notes")}
    s.update_lot(lot["id"], {**keep, "lot_no": "LOT77"})
    assert s.lot(lot["id"])["docs"] == 1


def test_failed_save_leaves_no_file(lot, stocked, monkeypatch):
    monkeypatch.setattr(stocked, "log", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        stocked.add_doc(lot["id"], "a.pdf", PDF, "coa")
    assert not [p for p in (stocked.path.parent / "documents").rglob("*") if p.is_file()]
    assert stocked.lot(lot["id"])["docs"] == 0


@pytest.mark.parametrize("name,data", [("a.exe", b"MZ"), ("a.docm", b"PK\x03\x04"), ("a.pdf", b"<html>Sign in</html>"), ("a.pdf", b""), ("a.csv", b"a\0b"), ("a", PDF)])
def test_only_real_documents_are_kept(lot, stocked, name, data):
    with pytest.raises(Invalid):
        stocked.add_doc(lot["id"], name, data, "coa")


def test_readers_cannot_file_documents(lot, stocked):
    second = Store(stocked.path)
    second.open_view()
    with pytest.raises(ReadOnly):
        second.add_doc(lot["id"], "a.pdf", PDF, "coa")
    assert second.lot(lot["id"])["docs"] == 0
    second.close()


# --- vendor's website ---
PAGE = """<a href="/files/inserts/KIR 2021 9L3 PI R02.pdf">x</a> <a href='/files/worksheets/KIR%202021%209L3%20worksheet.docx'>w</a>
<a href="/files/certificates/KIR 2021 9L3.pdf">c</a> <a href="/files/certificates/KIR 2021 9L3.pdf">again</a>
<a href="/files/certificates/KIR 2021 19L34.pdf">another lot</a> <a href="https://evil.example/9L3.pdf">elsewhere</a>
<a href="http://v.example/9L3.pdf">not secure</a> <a href="/9L3.exe">program</a> <a href="/login">Login</a>"""


def test_reads_the_vendors_list_for_one_lot(monkeypatch):
    seen = []
    monkeypatch.setattr(docs, "get", lambda a: seen.append(a) or (a, "text/html", PAGE.encode()))
    address = docs.fill("https://v.example/lot-search?q={lot}&ProductNo={catalog}", "104.101-12&x", "9L3")
    assert address == "https://v.example/lot-search?q=9L3&ProductNo=104.101-12%26x"
    found = docs.find(address, "9L3")
    assert [f["kind"] for f in found] == ["insert", "worksheet", "coa"]
    assert found[0]["url"] == "https://v.example/files/inserts/KIR%202021%209L3%20PI%20R02.pdf"
    for bad in ("http://v.example/{lot}", "file:///{lot}", "javascript:{lot}"):
        with pytest.raises(Invalid):
            docs.fill(bad, "c", "l")
    with pytest.raises(Invalid):
        docs.fill("https://v.example/{lot}", "c", None)


def test_known_vendors_and_own_address():
    assert "{lot}" in docs.site_for("GenDx")["address"]
    assert docs.site_for("One Lambda, Inc.")["address"].startswith("https://forms.onelambda.com")
    assert docs.site_for("Acme") is None
    assert docs.site_for("GenDx", "https://own.example")["address"] == "https://own.example"
    assert all(s[2] == ("auto" if "{lot}" in s[3] else "web") and s[3].startswith("https://") for s in docs.SITES)


def test_find_and_file_from_the_lot_window(win, monkeypatch):  # noqa: F811
    s = win.store
    vendor = s.value("SELECT id FROM vendors WHERE name='Example Bead Co.'")
    s.save("vendors", {"doc_url": "https://v.example/?lot={lot}"}, vendor)
    lot = s.row("SELECT * FROM v_lots WHERE vendor_id=? AND docs=0 ORDER BY id DESC", (vendor,))
    pages = {f"https://v.example/?lot={lot['lot_no']}": ("text/html", f'<a href="/c/{lot["lot_no"]} coa.pdf">c</a><a href="/c/{lot["lot_no"]} PI.pdf">p</a>'.encode()),
             f"https://v.example/c/{lot['lot_no']}%20coa.pdf": ("application/pdf", PDF), f"https://v.example/c/{lot['lot_no']}%20PI.pdf": ("text/html", b"<html>login")}
    monkeypatch.setattr(docs, "get", lambda a: (a, *pages[a]))
    monkeypatch.setattr(lotdocs.FoundForm, "exec", lambda self: 1)
    warned = []
    monkeypatch.setattr(lotdocs.QMessageBox, "warning", lambda *a: warned.append(a[2]))
    card = dialogs.LotCard(win, lot["id"], "docs")
    card.docs.find()
    assert s.lot(lot["id"])["docs"] == 1 and s.lot_docs(lot)[0]["source"].endswith("coa.pdf")
    assert len(warned) == 1 and "PI.pdf" in warned[0], "a login page saved as PDF is refused and reported"


# --- the generator, end to end ---
def test_make_a_form_fill_it_in_and_get_the_document(win, monkeypatch):  # noqa: F811
    s = win.store
    lot = s.row("SELECT * FROM v_lots WHERE qc_status='pending' ORDER BY id DESC")
    start = qcform.starters()[2]
    d = qc.FormEditor(win, s, start=start)
    assert not d.try_save() and "criterion" in d.error.text()
    d.name.setText("My beads")
    lines = d.tests.values()
    for t, a in zip(lines, ("10000", "1000", "50", "DEMO-A")):
        t["a"] = a
    d.tests.set_lines(lines)
    d.tests.act(d.tests.lines[1], -1)
    assert [t["name"] for t in d.tests.values()][:2] == ["Negative control bead", "Positive control bead"]
    d.show()
    d.resize(1028, 720)  # what a 1024-wide screen leaves
    d.grab()
    assert d.width() <= 1028 and d.tests.columnWidth(0) >= 165
    d.preview()
    assert "≤ 1,000 MFI" in d.view.toPlainText() and "My beads" in d.view.toPlainText()
    for n in range(d.items.count()):
        if d.items.item(n).data(0x100) == lot["item_id"]:
            d.items.item(n).setCheckState(qc.Qt.Checked)
    monkeypatch.setattr(qc, "ask", lambda *a, **k: True)
    assert d.try_save(), d.error.text()

    def fill(form):
        edits = form.holder.findChildren(QLineEdit)
        for w, v in zip(edits, ("Luminex 1", "QC-1", "", "abc", "14250", "87", "demo-a")):
            w.setText(v)
        assert "numbers" in form.result.text()
        edits[3].setText("310")
        assert form.result.text() == "Final result: PASS"
        return QDialog.Accepted if form.try_save() else QDialog.Rejected
    monkeypatch.setattr(qc.FillForm, "exec", fill)
    monkeypatch.setattr(qc.RecordView, "exec", lambda self: 0)
    assert win.fill_qc(lot["id"])
    lot = s.lot(lot["id"])
    rec = s.qc_record(s.value("SELECT MAX(id) FROM qc_records"))
    assert lot["qc_status"] == "pass" and rec["form_name"] == "My beads" and rec["doc_id"]
    first = s.read_doc(rec["doc_id"])
    assert first[1].startswith(b"%PDF") and first[0]["kind"] == "qc"
    monkeypatch.setattr(qc.ReviewForm, "exec", lambda self: self.try_save())
    qc.RecordView(win, rec["id"]).review()
    rec = s.qc_record(rec["id"])
    assert rec["reviewed_by"] and [x["id"] for x in s.lot_docs(lot) if x["kind"] == "qc"] == [rec["doc_id"]], "the signed PDF replaces the unsigned one"
    win.go("qc", status="nodoc")
    assert lot["id"] in [r["id"] for r in win.pages["qc"].todo.src.data_rows], "the lab's own record is not a vendor document"


def test_result_box_for_every_rule(win):  # noqa: F811
    s = win.store
    tests = [{"name": k, "rule": k, "a": "x" if k == "text" else "1", "b": "2"} for k in qcform.RULES]
    fid = s.save_qc_form("All rules", {**SPEC, "tests": tests})
    f = qc.FillForm(win, s, s.row("SELECT * FROM v_lots LIMIT 1"), fid)
    assert set(f.read_tests) == set(qcform.RULES) and f.holder.findChildren(QComboBox)
    assert not f.try_save()


def test_document_as_word_and_pdf(app, lot, stocked):  # noqa: F811
    nasty = '5 < 6 & "x" \x0b 한글'
    spec = {**SPEC, "purpose": nasty, "tests": SPEC["tests"] + [{"name": f"Check {n}", "rule": "yes"} for n in range(60)]}
    form = stocked.save_qc_form("Long", spec)
    values = {"fields": {"Instrument": nasty}, "tests": {**GOOD["tests"], **{f"Check {n}": "yes" for n in range(60)}}}
    rid = stocked.save_qc_record(lot["id"], form, values, stocked.ids["u"], "2026-01-11", nasty)
    rec, blocks, foot = qc.record_files(stocked, rid)
    pdf = qcfile.to_pdf(blocks, foot)
    assert pdf.startswith(b"%PDF") and len(re.findall(rb"/Type\s*/Page\b(?!s)", pdf + b"".join(_inflate(pdf)))) >= 3, "long forms continue on more pages"
    for b in (blocks, qcform.document("Long", 1, qcform.check_spec(spec)), qcform.document("Long", 1, qcform.check_spec(spec), lot)):
        with zipfile.ZipFile(io.BytesIO(qcfile.to_docx(b, foot))) as z:
            assert z.testzip() is None
            text = "".join(ET.fromstring(z.read("word/document.xml")).itertext())
            for n in z.namelist():
                ET.fromstring(z.read(n))
        assert '5 < 6 & "x"' in text and "≥ 1,000 MFI" in text and "Check 59" in text
    assert "LOT.7" in "".join(str(b) for b in blocks) and json.dumps(rec["vals"])


def _inflate(pdf):
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        try:
            yield zlib.decompress(m[1])
        except zlib.error:
            pass
