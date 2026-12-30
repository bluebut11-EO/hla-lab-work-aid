"""QC documents of one lot: find them on the vendor's site, add files, open them."""
import threading
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFileDialog, QMessageBox, QVBoxLayout, QWidget

from .. import docs
from ..db import Invalid
from ..i18n import T
from .widgets import Form, Table, ask, button, flow, guarded, label


def in_background(work):
    """Run slow network work without freezing the window; its error is raised here."""
    box, loop = {}, QEventLoop()

    def run():
        try:
            box["value"] = work()
        except Exception as e:  # handed to the caller below
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    timer = QTimer(interval=50)
    timer.timeout.connect(lambda: t.is_alive() or loop.quit())
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        t.start()
        timer.start()
        loop.exec(QEventLoop.ExcludeUserInputEvents)
    finally:
        timer.stop()
        QApplication.restoreOverrideCursor()
    if "error" in box:
        raise box["error"]
    return box["value"]


def open_copy(cfg, name, data):
    """Open a copy on this PC, so the filed original cannot be changed by accident."""
    path = cfg.local("Documents") / docs.clean_name(name)
    try:
        path.write_bytes(data)
    except PermissionError:  # already open in Word or Excel
        path = path.with_name(f"{path.stem} {docs.digest(data)[:6]}{path.suffix}")
        if not path.exists():
            path.write_bytes(data)
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise Invalid(T(f"이 파일을 열 프로그램이 없습니다: {path}", f"No program is set up to open this file: {path}"))


class FoundForm(Form):
    """Choose which of the vendor's documents to keep."""

    def __init__(self, parent, found):
        super().__init__(parent, T("벤더 사이트에서 찾은 문서", "Documents on the vendor's site"), T("받아서 저장", "Download and file"))
        self.setMinimumWidth(620)
        self.boxes = []
        for f in found:
            b = QCheckBox(f["name"])
            b.setChecked(True)
            b.setToolTip(f["url"])
            self.add(docs.kind_label(f["kind"]), b)
            self.boxes.append((b, f))

    def chosen(self):
        return [f for b, f in self.boxes if b.isChecked()]

    def save(self):
        if not self.chosen():
            raise Invalid(T("받을 문서를 하나 이상 고르세요.", "Choose at least one document."))


class KindForm(Form):
    def __init__(self, parent, name):
        super().__init__(parent, T("문서 종류", "Kind of document"), T("저장", "File it"))
        self.outer.insertWidget(0, label(name, "h2", True))
        self.outer.insertWidget(1, label(T("환자 이름이나 번호가 들어 있는 문서는 넣지 마세요.", "Do not add documents that name or number patients."), "warn", True))
        self.kind = self.add(T("종류", "Kind"), QComboBox())
        for k in docs.KINDS:
            self.kind.addItem(docs.kind_label(k), k)
        self.kind.setCurrentIndex(self.kind.findData(docs.guess_kind(name)))


class DocsPanel(QWidget):
    def __init__(self, win, dialog):
        super().__init__()
        self.win, self.dialog, self.lot = win, dialog, None
        self.note = label("", "muted", True)
        self.table = Table([("kind_name", T("종류", "Kind"), "text"), ("name", T("파일", "File"), "text"),
                            ("added_at", T("저장일", "Filed"), "text"), ("added_name", T("저장한 사람", "Filed by"), "text"),
                            ("source", T("받은 곳", "Source"), "text")])
        self.table.opened.connect(lambda _: self.open())
        self.b_find = button("", self.find)
        self.b_open = button(T("열기", "Open"), self.open)
        self.b_remove = button(T("빼기", "Remove"), self.remove)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.addWidget(self.note)
        lay.addLayout(flow(self.b_find, button(T("파일 추가", "Add file"), self.add), self.b_open, self.b_remove))
        lay.addWidget(self.table, 1)
        self.table.picked.connect(self.sync)

    def load(self, lot):
        self.lot = lot
        self.site = docs.site_for(lot["vendor_name"], self.win.store.value("SELECT doc_url FROM vendors WHERE id=?", (lot["vendor_id"],)))
        auto = self.site and "{lot}" in self.site["address"]
        self.b_find.setText(T("벤더 사이트에서 찾기", "Find on vendor's site") if auto else T("벤더 사이트 열기", "Open vendor's site"))
        self.b_find.setEnabled(bool(self.site))
        self.note.setText(T(f"Lot {lot['doc_key']}의 문서입니다. 같은 Lot을 다시 받아도 함께 보입니다.", f"Documents of lot {lot['doc_key']}. Later deliveries of this lot show them too.")
                          + " " + (self.site["note"] if self.site else T("벤더 정보에 'QC 문서 주소'를 넣으면 여기서 바로 열 수 있습니다.",
                                                                       "Add a 'QC document address' to the vendor to open it from here.")))
        rows = self.win.store.lot_docs(lot)
        for r in rows:
            r["kind_name"] = docs.kind_label(r["kind"])
        self.table.set_rows(rows)
        self.sync()

    def sync(self):
        for b in (self.b_open, self.b_remove):
            b.setEnabled(bool(self.table.current()))

    def done(self, text):
        self.win.changed()
        self.dialog.load()
        self.win.say(text)

    @guarded
    def find(self):
        address, lot = self.site["address"], self.lot
        if "{lot}" not in address:
            QGuiApplication.clipboard().setText(lot["lot_no"] or lot["catalog_no"])
            QDesktopServices.openUrl(QUrl(docs.fill(address, lot["catalog_no"], lot["lot_no"])))
            self.note.setText(T(f"브라우저에서 사이트를 열었고 {lot['lot_no'] or lot['catalog_no']}을(를) 복사해 두었습니다. 찾는 칸에 붙여넣고, 받은 파일은 '파일 추가'로 넣으세요.",
                                f"The site is open in your browser and {lot['lot_no'] or lot['catalog_no']} is copied. Paste it into the search, then add the file with 'Add file'."))
            return
        address = docs.fill(address, lot["catalog_no"], lot["lot_no"])
        found = in_background(lambda: docs.find(address, lot["lot_no"]))
        if not found:
            if ask(self, T("찾지 못함", "Not found"), T(f"벤더 사이트에서 Lot {lot['lot_no']} 문서를 찾지 못했습니다. Catalog #와 Lot #를 확인하세요.",
                                                     f"No documents for lot {lot['lot_no']} on the vendor's site. Check the catalog and lot numbers."),
                   T("사이트 열기", "Open website")):
                QDesktopServices.openUrl(QUrl(address))
            return
        form = FoundForm(self, found)
        if not form.exec() or not self.win.ensure_edit():
            return
        kept, problems = 0, []
        for f in form.chosen():
            try:
                data = in_background(lambda f=f: docs.download(f))
                self.win.store.add_doc(lot["id"], f["name"], data, f["kind"], f["url"], self.win.store.actor_id)
                kept += 1
            except Invalid as e:
                problems.append(str(e))
        self.done(T(f"문서 {kept}개를 저장했습니다.", f"{kept} documents filed."))
        if problems:
            QMessageBox.warning(self, T("일부는 저장하지 못함", "Some were not filed"), "\n\n".join(problems))

    @guarded
    def add(self):
        start = Path.home() / "Downloads"
        path, _ = QFileDialog.getOpenFileName(self, T("이 Lot의 문서 고르기", "Choose a document for this lot"), str(start if start.exists() else Path.home()),
                                              "PDF, Word, Excel, " + T("그림", "pictures") + " (" + " ".join("*" + e for e in docs.TYPES) + ")")
        if path:
            self.add_file(path)

    def add_file(self, path):
        path = Path(path)
        if path.stat().st_size > docs.MAX_BYTES:
            raise Invalid(T("파일이 50MB보다 큽니다.", "The file is larger than 50 MB."))
        data = path.read_bytes()
        docs.check_file(path.name, data)
        form = KindForm(self, path.name)
        if form.exec() and self.win.ensure_edit():
            self.win.store.add_doc(self.lot["id"], path.name, data, form.kind.currentData(), None, self.win.store.actor_id)
            self.done(T("문서를 저장했습니다.", "Document filed."))

    @guarded
    def open(self):
        r = self.table.current()
        if r:
            d, data = self.win.store.read_doc(r["id"])
            open_copy(self.win.cfg, d["name"], data)

    @guarded
    def remove(self):
        r = self.table.current()
        if r and self.win.ensure_edit() and ask(self, T("문서 빼기", "Remove document"), T(
                f"'{r['name']}'을(를) 이 Lot에서 뺄까요? 파일은 공유 폴더에 남아 있습니다.",
                f"Take '{r['name']}' off this lot? The file itself stays in the shared folder."), T("빼기", "Remove")):
            self.win.store.remove_doc(r["id"])
            self.done(T("문서를 뺐습니다.", "Document removed."))
