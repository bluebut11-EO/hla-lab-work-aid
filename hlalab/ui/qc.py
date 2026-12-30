"""QC screen: what still needs QC, the form generator, and finished QC records."""
import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout, QHeaderView, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QScrollArea, QSplitter, QTableWidget, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import docs
from ..db import Invalid, today
from ..i18n import T
from ..qcform import (ALWAYS, INFO, MARK, NUMERIC, RULES, check_spec, criterion, document, fmt, judge, overall, starters)
from . import qcfile
from .dialogs import QCForm, choices
from .lotdocs import open_copy
from .pages import Page, lots_with_state
from .theme import CHIPS
from .widgets import DateBox, Form, PartTabs, Pick, Table, ask, button, flow, guarded, hbox, label, matches, search_box


def load_form(store, form_id):
    f = store.row("SELECT * FROM qc_forms WHERE id=?", (form_id,))
    return f and {**f, "spec": json.loads(f["spec"])}


def footer(name, version, lot=None, record=None):
    return " · ".join(str(x) for x in (name, f"v{version}", lot and f"Lot {lot['lot_no'] or lot['barcode']}",
                                       record and T(f"기록 {record['id']}", f"record {record['id']}")) if x)


def record_files(store, record_id):
    """(record, blocks, footer) of a finished record."""
    r = store.qc_record(record_id)
    lot = store.lot(r["lot_id"])
    return r, document(r["form_name"], r["form_version"], r["spec"], lot, r), footer(r["form_name"], r["form_version"], lot, r)


def file_record(store, record_id):
    _, blocks, foot = record_files(store, record_id)
    store.file_qc_record(record_id, qcfile.to_pdf(blocks, foot))


def save_as(parent, cfg, name, blocks, foot):
    """Ask where to save, as PDF or Word."""
    path, kind = QFileDialog.getSaveFileName(parent, T("문서 저장", "Save document"), str(cfg.local("QC") / docs.clean_name(name + ".pdf")),
                                             "PDF (*.pdf);;Word (*.docx)")
    if not path:
        return None
    word = path.lower().endswith(".docx") or ("docx" in kind and not path.lower().endswith(".pdf"))
    if not path.lower().endswith((".pdf", ".docx")):
        path += ".docx" if word else ".pdf"
    try:
        with open(path, "wb") as f:
            f.write((qcfile.to_docx if word else qcfile.to_pdf)(blocks, foot))
    except PermissionError:
        raise Invalid(T("파일이 다른 프로그램에서 열려 있습니다. 닫고 다시 시도하세요.", "The file is open in another program. Close it and retry.")) from None
    return path


class Rows(QTableWidget):
    """Editable list where every cell is an ordinary input box."""

    def __init__(self, titles, widths, make, changed):
        super().__init__(0, len(titles))
        self.make, self.changed, self.lines = make, changed, []
        self.setHorizontalHeaderLabels(titles)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(44)
        self.setShowGrid(False)
        self.setSelectionMode(QTableWidget.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for n, w in enumerate(widths):
            if w:
                self.setColumnWidth(n, w)
            else:
                self.horizontalHeader().setSectionResizeMode(n, QHeaderView.Stretch)
        self.setMinimumWidth(sum(widths) + 172)  # the name stays readable on a small screen

    def set_lines(self, lines):
        self.setRowCount(0)
        self.lines = []
        for x in lines:
            self.add(x, False)
        self.changed()

    def add(self, line=None, notify=True):
        n = self.rowCount()
        self.insertRow(n)
        cells, read = self.make(line or {})
        self.lines.append(read)
        for c, w in enumerate(cells):
            box, lay = QWidget(), hbox(w)
            lay.setContentsMargins(3, 3, 3, 3)
            box.setLayout(lay)
            self.setCellWidget(n, c, box)
        move = QWidget()
        lay = hbox(*(button(t, lambda k=k, r=read: self.act(r, k), tip=tip) for t, k, tip in (
            ("↑", -1, T("위로", "Move up")), ("↓", 1, T("아래로", "Move down")), ("✕", 0, T("지우기", "Remove")))), spacing=2)
        lay.setContentsMargins(2, 0, 2, 0)
        for b in (lay.itemAt(i).widget() for i in range(3)):
            b.setFixedWidth(30)
            b.setStyleSheet("padding: 5px 0;")
        move.setLayout(lay)
        self.setCellWidget(n, len(cells), move)
        if notify:
            cells[0].setFocus()
            self.scrollToBottom()
            self.changed()

    def act(self, read, step):
        lines, n = self.values(), self.lines.index(read)
        x = lines.pop(n)
        if step:
            lines.insert(max(0, min(len(lines), n + step)), x)
        self.set_lines(lines)

    def values(self):
        return [read() for read in self.lines]


class FormEditor(Form):
    """The generator: choose what the form asks and when it passes; the document is shown beside it."""

    def __init__(self, parent, store, rec=None, start=None):
        super().__init__(parent, T("QC 양식 수정", "Edit QC form") if rec else T("새 QC 양식", "New QC form"))
        self.store, self.rec, self.saved_id = store, rec, None
        name, spec = (rec["name"], rec["spec"]) if rec else start or starters()[0]
        self.name = QLineEdit(name if rec or spec["tests"] else "")
        self.name.setPlaceholderText(T("예: Class I 비드 새 Lot QC", "e.g. Class I beads, new lot QC"))
        self.purpose, self.steps = QPlainTextEdit(spec["purpose"]), QPlainTextEdit(spec["steps"])
        self.purpose.setFixedHeight(64)
        self.steps.setPlaceholderText(T("SOP 번호나 짧은 순서를 적습니다 (선택)", "SOP number or short steps (optional)"))
        self.info = {}
        grid = QGridLayout()
        for n, (k, t) in enumerate(INFO.items()):
            b = self.info[k] = QCheckBox(T(*t))
            b.setChecked(k in spec["info"] or k in ALWAYS)
            b.setEnabled(k not in ALWAYS)
            b.toggled.connect(self.later)
            grid.addWidget(b, n // 3, n % 3)
        self.review = QCheckBox(T("검토자 서명 필요", "Needs a reviewer's sign-off"))
        self.review.setChecked(spec["review"])
        self.active = QCheckBox(T("사용 중", "Active"))
        self.active.setChecked(bool(rec["active"]) if rec else True)

        self.tests = Rows([T("검사 항목", "Check"), T("판정 방법", "Judged by"), T("패스 조건", "Pass criterion"), T("단위", "Unit"), ""],
                          (0, 168, 158, 76, 112), self.test_line, self.later)
        self.fields = Rows([T("적을 내용", "What to write down"), "", ""], (0, 100, 112), self.field_line, self.later)
        self.items = QListWidget()
        for r in store.rows("SELECT id, name, vendor_name, qc_required, qc_form_id FROM v_items WHERE active=1 OR (qc_form_id=? AND qc_form_id IS NOT NULL) "
                            "ORDER BY qc_required DESC, name COLLATE NOCASE", (rec and rec["id"],)):
            i = QListWidgetItem(f"{r['name']}  [{r['vendor_name']}]" + ("  · QC" if r["qc_required"] else ""))
            i.setData(Qt.UserRole, r["id"])
            i.setCheckState(Qt.Checked if rec and r["qc_form_id"] == rec["id"] else Qt.Unchecked)
            self.items.addItem(i)

        def tab(*parts):
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 12, 8, 0)
            lay.setSpacing(8)
            for x, stretch in parts:
                lay.addWidget(x, stretch) if isinstance(x, QWidget) else lay.addLayout(x, stretch)
            return w
        self.tabs = QTabWidget()
        self.tabs.addTab(tab((label(T("결과가 어떤 값이면 합격인지 정합니다. 기준 숫자는 랩의 SOP와 책임자가 정한 값을 넣으세요.",
                                      "Set which results pass. Use the limits from your laboratory's SOP and director."), "muted", True), 0),
                             (self.tests, 1), (hbox(button(T("+ 검사 항목", "+ Check"), self.tests.add), None), 0)),
                         T("패스 조건", "Pass criteria"))
        self.tabs.addTab(tab((label(T("문서 위쪽에 자동으로 채울 정보", "Filled in automatically at the top"), "h2"), 0), (grid, 0),
                             (label(T("검사할 때 적을 내용", "Written down during the QC"), "h2"), 0), (self.fields, 1),
                             (hbox(button(T("+ 기록 칸", "+ Entry"), self.fields.add), None, self.review), 0)), T("필요한 요소", "Required elements"))
        self.tabs.addTab(tab((label(T("목적", "Purpose"), "h2"), 0), (self.purpose, 0), (label(T("방법", "Procedure"), "h2"), 0), (self.steps, 1)),
                         T("목적과 방법", "Purpose and procedure"))
        self.tabs.addTab(tab((label(T("고른 아이템을 QC할 때 이 양식이 자동으로 열립니다.", "This form opens by itself for the items you tick."), "muted", True), 0),
                             (self.items, 1)), T("쓸 아이템", "Items"))
        self.view = QTextBrowser()
        self.view.setStyleSheet("background: white; border: 1px solid #dbe2e9; border-radius: 6px; padding: 10px; font-size: 8.5pt;")
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(8, 0, 0, 0)
        sl.addWidget(label(T("만들어질 문서", "The document"), "h2"))
        sl.addWidget(self.view, 1)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addLayout(hbox(label(T("양식 이름 *", "Form name *")), self.name, *([self.active] if rec else [])))
        ll.addWidget(self.tabs, 1)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(side)
        split.setSizes([770, 430])
        split.setChildrenCollapsible(False)
        self.outer.insertWidget(0, split, 1)
        self.resize(1240, 720)
        self.timer = QTimer(self, singleShot=True, interval=200)
        self.timer.timeout.connect(self.preview)
        for w in (self.purpose, self.steps):
            w.textChanged.connect(self.later)
        self.name.textChanged.connect(self.later)
        self.review.toggled.connect(self.later)
        self.tests.set_lines(spec["tests"])
        self.fields.set_lines(spec["fields"])
        self.preview()

    def later(self, *_):
        if hasattr(self, "timer"):
            self.timer.start()

    def test_line(self, t):
        name, unit = QLineEdit(t.get("name") or ""), QLineEdit(t.get("unit") or "")
        rule = QComboBox()
        for k, r in RULES.items():
            rule.addItem(T(*r[:2]), k)
        rule.setCurrentIndex(rule.findData(t.get("rule") or "ge"))
        a, b = (QLineEdit(fmt(t.get(k)) if isinstance(t.get(k), (int, float)) else t.get(k) or "") for k in "ab")
        limits = QWidget()
        lay = hbox(a, b, spacing=4)
        lay.setContentsMargins(0, 0, 0, 0)
        limits.setLayout(lay)

        def shape():
            r = RULES[rule.currentData()]
            for w, title in ((a, r[2]), (b, r[3])):
                w.setVisible(bool(title))
                w.setPlaceholderText(T(*title) if title else "")
                w.setToolTip(T(*title) if title else "")
            unit.setEnabled(rule.currentData() in NUMERIC or rule.currentData() == "note")
            self.later()
        rule.currentIndexChanged.connect(shape)
        for w in (name, a, b):
            w.setCursorPosition(0)
        for w in (name, a, b, unit):
            w.textChanged.connect(self.later)
        name.setToolTip(name.text())
        name.textChanged.connect(name.setToolTip)
        shape()
        return [name, rule, limits, unit], lambda: {
            "name": name.text(), "rule": rule.currentData(), "a": a.text() or None, "b": b.text() or None, "unit": unit.text()}

    def field_line(self, f):
        name, need = QLineEdit(f.get("name") or ""), QCheckBox(T("필수", "Required"))
        need.setChecked(f.get("required", True))
        name.textChanged.connect(self.later)
        need.toggled.connect(self.later)
        return [name, need], lambda: {"name": name.text(), "required": need.isChecked()}

    def spec(self):
        return {"purpose": self.purpose.toPlainText(), "steps": self.steps.toPlainText(), "info": [k for k, b in self.info.items() if b.isChecked()],
                "fields": self.fields.values(), "tests": self.tests.values(), "review": self.review.isChecked()}

    def preview(self):
        """Show the document while it is still unfinished: gaps appear as '…'."""
        s = self.spec()
        for t in s["tests"]:
            t["name"], t["unit"] = t["name"] or "…", t["unit"].strip()
            for k in "ab":
                try:
                    t[k] = float(t[k].replace(",", "")) if t["rule"] in NUMERIC and t[k] else t[k]
                except ValueError:
                    pass
        s["fields"] = [f for f in s["fields"] if f["name"].strip()]
        at = self.view.verticalScrollBar().value()
        blocks = document(self.name.text().strip() or T("(양식 이름)", "(form name)"), self.rec["version"] if self.rec else 1, s)
        self.view.setHtml(qcfile.to_html(blocks))
        self.view.verticalScrollBar().setValue(at)

    def save(self):
        ticked = {i.data(Qt.UserRole) for i in map(self.items.item, range(self.items.count())) if i.checkState() == Qt.Checked}
        taken = self.store.rows("SELECT i.id, i.name, f.name form FROM items i JOIN qc_forms f ON f.id=i.qc_form_id WHERE f.id IS NOT ?", (self.rec and self.rec["id"],))
        moved = [f"{r['name']} ({r['form']})" for r in taken if r["id"] in ticked]
        check_spec(self.spec())
        if moved and not ask(self, T("양식 바꾸기", "Change form"), T("이미 다른 양식을 쓰는 아이템입니다. 이 양식으로 바꿀까요?\n", "These items use another form. Switch them to this one?\n")
                             + "\n".join(moved)):
            return False
        self.saved_id = self.store.save_qc_form(self.name.text(), self.spec(), self.rec and self.rec["id"], ticked, int(self.active.isChecked()))


class StartForm(Form):
    """Pick an outline for a new form."""

    def __init__(self, parent):
        super().__init__(parent, T("새 QC 양식", "New QC form"), T("다음", "Next"))
        self.pick = self.add(T("시작할 틀", "Start from"), QComboBox())
        self.starts = starters()
        for name, _ in self.starts:
            self.pick.addItem(name)
        self.pick.setCurrentIndex(1)
        self.outer.insertWidget(1, label(T("틀에는 검사 항목만 있고 기준 숫자는 비어 있습니다. 랩에서 정한 값을 넣어야 저장됩니다.",
                                           "Outlines list the checks but leave the limits empty. Enter your laboratory's own values to save."), "muted", True))

    def chosen(self):
        return self.starts[self.pick.currentIndex()]


class FillForm(Form):
    """Fill in a form for one lot. Every line is judged as it is typed."""

    def __init__(self, parent, store, lot, form_id=None):
        super().__init__(parent, T("QC 양식 작성", "Fill in QC form"), T("저장하고 문서 만들기", "Save and create document"))
        self.store, self.lot, self.saved_id = store, lot, None
        self.outer.insertWidget(0, label(f"{lot['barcode']}  {lot['item_name']}", "h2", True))
        self.outer.insertWidget(1, label(f"Lot {lot['lot_no'] or '-'} · EXP {lot['expiry'] or '-'}", "muted", True))
        self.pick = self.add(T("양식", "Form"), Pick(store.rows("SELECT id, name FROM qc_forms WHERE active=1 OR id=? ORDER BY name COLLATE NOCASE",
                                                               (form_id or lot["qc_form_id"],)), form_id or lot["qc_form_id"]))
        self.holder = QScrollArea(widgetResizable=True)
        self.outer.insertWidget(3, self.holder, 1)
        self.result = label("", "", True)
        self.day, self.by = DateBox(today()), Pick(choices(store, "users"), store.actor_id, "-")
        self.notes = QLineEdit()
        self.notes.setPlaceholderText(T("환자 이름이나 번호는 적지 마세요", "Never enter patient names or numbers"))
        foot = QGridLayout()
        for n, (t, w) in enumerate(((T("수행자 *", "Performed by *"), self.by), (T("날짜 *", "Date *"), self.day), (T("메모", "Notes"), self.notes))):
            foot.addWidget(label(t), n // 2, n % 2 * 2)
            foot.addWidget(w, n // 2, n % 2 * 2 + 1, 1, 3 if n == 2 else 1)
        foot.setColumnStretch(1, 1)
        foot.setColumnStretch(3, 1)
        self.outer.insertLayout(4, foot)
        self.outer.insertWidget(5, self.result)
        self.resize(820, 700)
        self.form_rec = None
        self.pick.currentIndexChanged.connect(self.load)
        self.load()

    def load(self, *_):
        fid = self.pick.currentData()
        self.form_rec = f = load_form(self.store, fid) if fid else None
        self.read_fields, self.read_tests, self.marks = {}, {}, {}
        body = QWidget(objectName="page")
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 10, 0)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(2, 1)
        n = 0
        if f and (f["spec"]["purpose"] or f["spec"]["steps"]):
            grid.addWidget(label("\n".join(x for x in (f["spec"]["purpose"], f["spec"]["steps"]) if x), "muted", True), n, 0, 1, 4)
            n += 1
        for x in f["spec"]["fields"] if f else ():
            w = QLineEdit()
            w.textChanged.connect(self.check)
            self.read_fields[x["name"]] = w.text
            grid.addWidget(label(x["name"] + (" *" if x["required"] else ""), "", True), n, 0)
            grid.addWidget(w, n, 2)
            n += 1
        if f:
            for c, t in ((0, T("검사 항목", "Check")), (1, T("패스 조건", "Pass criterion")), (2, T("결과", "Result")), (3, T("판정", "Pass / fail"))):
                grid.addWidget(label(t, "h2"), n, c)
            n += 1
        for t in f["spec"]["tests"] if f else ():
            grid.addWidget(label(t["name"], "", True), n, 0)
            grid.addWidget(label(criterion(t), "muted", True), n, 1)
            grid.addWidget(self.result_box(t), n, 2)
            m = self.marks[t["name"]] = label("")
            m.setAlignment(Qt.AlignCenter)
            m.setFixedWidth(76)
            grid.addWidget(m, n, 3)
            n += 1
        grid.setColumnMinimumWidth(0, 200)
        grid.setColumnMinimumWidth(1, 170)
        grid.setRowStretch(n, 1)
        self.holder.setWidget(body)
        self.check()

    def result_box(self, t):
        if t["rule"] == "yes":
            w = QComboBox()
            for k, text in ((None, "-"), ("yes", T("예", "Yes")), ("no", T("아니요", "No"))):
                w.addItem(text, k)
            w.currentIndexChanged.connect(self.check)
            self.read_tests[t["name"]] = w.currentData
            return w
        boxes = [QLineEdit() for _ in range(2 if t["rule"] == "diff" else 1)]
        for b in boxes:
            b.textChanged.connect(self.check)
        if len(boxes) == 1:
            boxes[0].setPlaceholderText(t["unit"])
            self.read_tests[t["name"]] = boxes[0].text
            return boxes[0]
        boxes[0].setPlaceholderText(T("기존 Lot", "Current lot"))
        boxes[1].setPlaceholderText(T("새 Lot", "New lot"))
        self.read_tests[t["name"]] = lambda: [b.text() for b in boxes]
        w = QWidget()
        lay = hbox(*boxes)
        lay.setContentsMargins(0, 0, 0, 0)
        w.setLayout(lay)
        return w

    def values(self):
        return {"fields": {k: f().strip() for k, f in self.read_fields.items()}, "tests": {k: f() for k, f in self.read_tests.items()}}

    def check(self, *_):
        self.ok.setEnabled(bool(self.form_rec))
        if not self.form_rec:
            self.show_result("", T("쓸 양식을 고르세요. 양식은 QC 화면의 '양식 만들기'에서 만듭니다.", "Choose a form. Forms are made under 'Form generator' on the QC screen."))
            return
        v, bad = self.values(), False
        for t in self.form_rec["spec"]["tests"]:
            try:
                m = judge(t, v["tests"][t["name"]])
                text, colors = T(*MARK[m]), CHIPS.get(m, ("transparent", "#5c6b7a"))
            except Invalid:
                bad, text, colors = True, T("숫자?", "Number?"), CHIPS["pending"]
            self.marks[t["name"]].setText(text)
            self.marks[t["name"]].setStyleSheet(f"background: {colors[0]}; color: {colors[1]}; border-radius: 9px; padding: 4px; font-weight: 600;")
        if bad:
            return self.show_result("pending", T("숫자로 적어야 하는 결과가 있습니다.", "Some results must be numbers."))
        result, missing = overall(self.form_rec["spec"], v)
        self.show_result(result or "pending", T("최종 판정: ", "Final result: ") + T(*MARK[result]) if result else
                         T(f"남은 칸 {len(missing)}개: ", f"{len(missing)} left: ") + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else ""))

    def show_result(self, state, text):
        bg, fg = CHIPS.get(state, ("transparent", "#5c6b7a"))
        self.result.setText(text)
        self.result.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 6px; padding: 8px 12px; font-weight: 600;")

    def save(self):
        if not self.form_rec:
            raise Invalid(T("양식을 고르세요.", "Choose a form."))
        self.saved_id = self.store.save_qc_record(self.lot["id"], self.form_rec["id"], self.values(), self.by.value(), self.day.value(), self.notes.text())


class ReviewForm(Form):
    def __init__(self, parent, store, record):
        super().__init__(parent, T("QC 검토", "Review QC"), T("검토 완료", "Mark reviewed"))
        self.store, self.record = store, record
        self.outer.insertWidget(0, label(f"{record['item_name']} · Lot {record['lot_no'] or '-'}", "h2", True))
        self.by = self.add(T("검토자 *", "Reviewer *"), Pick(choices(store, "users"), store.actor_id, "-"))
        self.day = self.add(T("검토일 *", "Review date *"), DateBox(today()))

    def save(self):
        if self.by.value() and self.by.value() == self.record["performed_by"] and not ask(self, T("검토자 확인", "Check reviewer"), T(
                "QC를 수행한 사람과 검토자가 같습니다. 그대로 기록할까요?", "The reviewer is the person who performed the QC. Record it anyway?")):
            return False
        self.store.review_qc_record(self.record["id"], self.by.value(), self.day.value())


class RecordView(QDialog):
    """A finished record as the document looks, with PDF, Word and review."""

    def __init__(self, win, record_id):
        super().__init__(win)
        self.win, self.record_id = win, record_id
        self.setWindowTitle(T("QC 기록", "QC record"))
        self.resize(820, 740)
        self.view = QTextBrowser()
        self.view.setStyleSheet("background: white; border: 1px solid #dbe2e9; border-radius: 6px; padding: 14px;")
        self.b_review = button(T("검토 서명", "Review"), self.review)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(self.view, 1)
        lay.addLayout(hbox(button(T("PDF 열기", "Open PDF"), self.pdf, True), button(T("PDF / Word로 저장", "Save as PDF / Word"), self.save),
                           self.b_review, None, button(T("닫기", "Close"), self.accept)))
        self.load()

    def load(self):
        self.record, self.blocks, self.foot = record_files(self.win.store, self.record_id)
        self.view.setHtml(qcfile.to_html(self.blocks))
        self.b_review.setVisible(bool(self.record["spec"]["review"] and not self.record["reviewed_by"]))

    @guarded
    def pdf(self):
        if self.record["doc_id"]:
            d, data = self.win.store.read_doc(self.record["doc_id"])
            open_copy(self.win.cfg, d["name"], data)
        else:
            open_copy(self.win.cfg, f"QC record {self.record_id}.pdf", qcfile.to_pdf(self.blocks, self.foot))

    @guarded
    def save(self):
        path = save_as(self, self.win.cfg, f"QC {self.record['lot_no'] or self.record['barcode']} {self.record['form_name']}", self.blocks, self.foot)
        if path:
            self.win.say(T(f"저장했습니다: {path}", f"Saved: {path}"))

    @guarded
    def review(self):
        if self.win.ensure_edit() and ReviewForm(self, self.win.store, self.record).exec():
            file_record(self.win.store, self.record_id)
            self.win.changed()
            self.load()


class QC(Page):
    title = ("QC", "QC")

    def __init__(self, win):
        super().__init__(win)
        self.tabs = QTabWidget()
        self.lay.addWidget(self.tabs, 1)
        for title, make in ((T("QC할 Lot", "Lots to check"), self.make_todo), (T("QC 기록", "QC records"), self.make_records),
                            (T("양식 만들기", "Form generator"), self.make_forms)):
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 12, 0, 0)
            lay.setSpacing(12)
            make(lay)
            self.tabs.addTab(w, title)

    # --- lots ---
    def make_todo(self, lay):
        self.parts = PartTabs()
        self.which = QComboBox()
        for k, t in (("pending", T("QC 대기", "Waiting for QC")), ("nodoc", T("벤더 문서가 없는 Lot", "Lots without vendor documents")),
                     ("all", T("QC가 필요한 모든 Lot", "All lots that need QC"))):
            self.which.addItem(t, k)
        self.find = search_box(T("아이템, Lot #, 바코드, 벤더", "Item, lot #, barcode, vendor"))
        self.todo = Table([
            ("barcode", T("바코드", "Barcode"), "text"), ("item_name", T("아이템", "Item"), "text"), ("lot_no", "Lot #", "text"),
            ("qc_status", "QC", "status"), ("docs", T("문서", "Documents"), "num"), ("form_name", T("QC 양식", "QC form"), "text"),
            ("how", T("벤더 문서 받는 방법", "Vendor documents"), "text"), ("received_date", T("수령일", "Received"), "text"),
            ("vendor_name", T("벤더", "Vendor"), "text"), ("part_name", T("파트", "Part"), "text")])
        self.todo.opened.connect(lambda r: self.win.open_lot(r["id"], "docs"))
        self.lot_buttons = [button(T("QC 양식 작성", "Fill in QC form"), lambda: self.win.fill_qc(self.todo.current()["id"]), True),
                            button(T("QC 문서", "QC documents"), lambda: self.win.open_lot(self.todo.current()["id"], "docs")),
                            button(T("빈 양식 저장", "Save empty form"), self.blank_for_lot),
                            button(T("결과만 기록", "Record result only"), self.quick)]
        lay.addLayout(hbox(self.find, self.which, None))
        lay.addWidget(self.parts)
        lay.addLayout(flow(*self.lot_buttons))
        lay.addWidget(self.todo, 1)
        self.count = label("", "muted")
        lay.addWidget(self.count)
        self.parts.changed.connect(self.refresh)
        self.which.currentIndexChanged.connect(self.refresh)
        self.find.textChanged.connect(self.refresh)
        self.todo.picked.connect(self.sync)

    # --- records ---
    def make_records(self, lay):
        self.find_rec = search_box(T("아이템, Lot #, 양식, 사람", "Item, lot #, form, person"))
        self.waiting = QCheckBox(T("검토 대기만", "Waiting for review only"))
        self.records = Table([
            ("id", T("기록 번호", "Record no."), "num"), ("performed_date", T("QC 날짜", "QC date"), "text"), ("item_name", T("아이템", "Item"), "text"),
            ("lot_no", "Lot #", "text"), ("result", T("판정", "Result"), "status"), ("form_name", T("양식", "Form"), "text"),
            ("form_version", T("버전", "Version"), "num"), ("performed_name", T("수행자", "Performed by"), "text"),
            ("review", T("검토", "Review"), "text"), ("barcode", T("바코드", "Barcode"), "text")])
        self.records.opened.connect(lambda r: self.view(r["id"]))
        self.b_view = button(T("문서 보기 / 검토", "View / review"), lambda: self.view(self.records.current()["id"]), True)
        lay.addLayout(hbox(self.find_rec, self.waiting, None, button(T("표 내보내기", "Export table"), lambda: self.export_table(self.records, "QC records"))))
        lay.addLayout(flow(self.b_view))
        lay.addWidget(self.records, 1)
        self.find_rec.textChanged.connect(self.refresh)
        self.waiting.toggled.connect(self.refresh)
        self.records.picked.connect(self.sync)

    # --- forms ---
    def make_forms(self, lay):
        self.hidden_too = QCheckBox(T("숨긴 양식도 보기", "Show hidden"))
        self.forms = Table([("name", T("양식", "Form"), "text"), ("version", T("버전", "Version"), "num"), ("checks", T("검사 항목", "Checks"), "num"),
                            ("items", T("쓰는 아이템", "Used for"), "text"), ("records", T("기록", "Records"), "num"), ("active", T("사용 중", "Active"), "yes")])
        self.forms.opened.connect(lambda _: self.edit_form())
        self.form_buttons = [button(T("수정", "Edit"), self.edit_form), button(T("복사해서 새로", "Copy"), self.copy_form),
                             button(T("빈 양식 저장 (PDF / Word)", "Save empty form (PDF / Word)"), self.blank), button(T("삭제", "Delete"), self.remove_form)]
        lay.addWidget(label(T("검사 항목, 패스 조건, 적을 내용을 정하면 QC 문서가 만들어집니다. 기록이 있는 양식을 고치면 새 버전이 되고, 지난 기록은 그때의 기준을 그대로 지킵니다.",
                              "Choose the checks, pass criteria and entries, and the QC document is made for you. Editing a form that has records makes a new version; "
                              "old records keep the criteria they were judged by."), "muted", True))
        lay.addLayout(flow(button(T("새 QC 양식", "New QC form"), self.new_form, True), *self.form_buttons, self.hidden_too))
        lay.addWidget(self.forms, 1)
        self.hidden_too.toggled.connect(self.refresh)
        self.forms.picked.connect(self.sync)

    def show_filter(self, status="pending"):
        self.tabs.setCurrentIndex(0)
        self.which.setCurrentIndex(self.which.findData(status))
        self.parts.set_value(None)
        self.find.clear()

    def refresh(self, *_):
        s = self.store
        self.parts.load(s)
        pid = self.parts.value()
        names = {r["id"]: r["name"] for r in s.rows("SELECT id, name FROM qc_forms")}
        address = {r["id"]: r["doc_url"] for r in s.rows("SELECT id, doc_url FROM vendors")}
        where = {"pending": "qc_status='pending' AND qty_current>0", "nodoc": "qc_required=1 AND qty_current>0", "all": "qc_required=1"}[self.which.currentData()]
        have = {(r["item_id"], r["lot_no"].lower()) for r in s.rows("SELECT DISTINCT item_id, lot_no FROM docs WHERE NOT removed AND kind<>'qc'")}
        rows = [r for r in lots_with_state(s, where, (), self.win.cfg["expiry_days"]) if (not pid or r["part_id"] == pid)
                and matches(r, self.find.text(), ("item_name", "lot_no", "barcode", "vendor_name", "item_no", "catalog_no"))
                and (self.which.currentData() != "nodoc" or (r["item_id"], r["doc_key"].lower()) not in have)]
        for r in rows:
            site = docs.site_for(r["vendor_name"], address[r["vendor_id"]])
            r["form_name"] = names.get(r["qc_form_id"], "")
            r["how"] = "" if not site else T("프로그램에서 바로", "From this program") if "{lot}" in site["address"] else T("사이트에서 직접", "On the vendor's site")
        self.todo.set_rows(rows)
        self.count.setText(T(f"{len(rows)}개", f"{len(rows)} lots"))
        recs = s.rows("SELECT * FROM v_qc_records ORDER BY id DESC")
        for r in recs:
            r["review"] = f"{r['reviewed_name']} {r['reviewed_date']}" if r["reviewed_by"] else \
                T("검토 대기", "Waiting") if json.loads(r["spec"])["review"] else "-"
        self.records.set_rows([r for r in recs if matches(r, self.find_rec.text(), ("item_name", "lot_no", "form_name", "performed_name", "reviewed_name", "barcode"))
                               and (not self.waiting.isChecked() or r["review"] == T("검토 대기", "Waiting"))])
        forms = s.rows("SELECT f.*, (SELECT COUNT(*) FROM qc_records WHERE form_id=f.id) records, "
                       "(SELECT GROUP_CONCAT(name, ', ') FROM items WHERE qc_form_id=f.id) items FROM qc_forms f ORDER BY name COLLATE NOCASE")
        for r in forms:
            r["checks"], r["_dim"] = len(json.loads(r["spec"])["tests"]), not r["active"]
        self.forms.set_rows([r for r in forms if r["active"] or self.hidden_too.isChecked()])
        self.sync()

    def sync(self):
        for b in self.lot_buttons:
            b.setEnabled(bool(self.todo.current()))
        for b in self.form_buttons:
            b.setEnabled(bool(self.forms.current()))
        self.b_view.setEnabled(bool(self.records.current()))

    # --- actions ---
    def quick(self):
        r = self.todo.current()
        self.edit(lambda: QCForm(self, self.store, self.store.lot(r["id"])))

    @guarded
    def view(self, record_id):
        RecordView(self.win, record_id).exec()

    @guarded
    def blank_for_lot(self):
        lot = self.store.lot(self.todo.current()["id"])
        if not lot["qc_form_id"]:
            raise Invalid(T("이 아이템에 정해진 QC 양식이 없습니다. '양식 만들기'에서 양식을 만들고 이 아이템을 고르세요.",
                            "No QC form is set for this item. Make one under 'Form generator' and tick this item."))
        self.save_blank(load_form(self.store, lot["qc_form_id"]), lot)

    @guarded
    def blank(self):
        self.save_blank(load_form(self.store, self.forms.current()["id"]))

    def save_blank(self, f, lot=None):
        name = f"{f['name']} v{f['version']}" + (f" Lot {lot['lot_no'] or lot['barcode']}" if lot else "")
        path = save_as(self, self.win.cfg, name, document(f["name"], f["version"], f["spec"], lot), footer(f["name"], f["version"], lot))
        if path:
            self.win.say(T(f"저장했습니다: {path}", f"Saved: {path}"))

    def new_form(self):
        if self.win.ensure_edit():
            start = StartForm(self)
            if start.exec():
                self.edit(lambda: FormEditor(self, self.store, start=start.chosen()))

    def edit_form(self):
        r = self.forms.current()
        self.edit(lambda: FormEditor(self, self.store, load_form(self.store, r["id"])))

    def copy_form(self):
        f = load_form(self.store, self.forms.current()["id"])

        def make():
            d = FormEditor(self, self.store, start=(f["name"], f["spec"]))
            d.name.setText(f["name"] + T(" 복사", " copy"))
            return d
        self.edit(make)

    @guarded
    def remove_form(self):
        r = self.forms.current()
        if not self.win.ensure_edit():
            return
        used = self.store.in_use("qc_forms", r["id"])
        if ask(self, T("삭제", "Delete"), T(f"'{r['name']}'은(는) 아이템이나 기록에 쓰이고 있어 지우지 않고 숨깁니다. 계속할까요?",
                                          f"'{r['name']}' is in use, so it will be hidden instead of deleted. Continue?") if used
               else T(f"'{r['name']}'을(를) 삭제할까요?", f"Delete '{r['name']}'?"), T("숨기기", "Hide") if used else T("삭제", "Delete")):
            self.store.remove("qc_forms", r["id"])
            self.win.changed()
