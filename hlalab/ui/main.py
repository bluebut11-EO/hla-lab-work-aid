"""Main window, start-up, and who may edit right now."""
import argparse
import getpass
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QLocale, QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFileDialog, QFrame, QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, demo, exchange, i18n
from ..barcodes import parse_scan
from ..config import DB_NAME, Config
from ..db import Store
from ..i18n import T
from ..lock import LockHeld
from . import pages, qc, theme
from .dialogs import LotCard, OrderForm, ReceiveForm, RecordForm
from .labels import LabelDialog
from .widgets import EXPECTED, Form, button, explain, guarded, hbox, label

PAGES = [("home", pages.Home), ("orders", pages.Orders), ("received", pages.Received), ("stock", pages.Stock),
         ("qc", qc.QC), ("catalog", pages.Catalog), ("users", pages.Users), ("reports", pages.Reports), ("data", pages.Data),
         ("settings", pages.Settings)]


class Activity(QObject):
    """Remembers when the keyboard or mouse was last used."""

    def __init__(self):
        super().__init__()
        self.last = datetime.now()

    def eventFilter(self, _obj, e):
        if e.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel, QEvent.MouseMove):
            self.last = datetime.now()
        return False


def who(info):
    name = info.get("user") or T("다른 사용자", "Another user")
    pc, since = info.get("pc", "?"), info.get("since", "?")
    return T(f"{name}님이 {pc} PC에서 편집 중입니다 ({since}부터).", f"{name} is editing on {pc} (since {since}).")


class Window(QMainWindow):
    def __init__(self, cfg, demo_mode=False, quiet=False):
        super().__init__()
        self.cfg, self.demo, self.quiet = cfg, demo_mode, quiet
        self.want_reopen = False
        self.holder = None
        self.offline = self.no_write = False
        folder = Path(cfg["local_dir"]) / "Demo" if demo_mode else Path(cfg["shared_dir"])
        self.store = Store(folder / DB_NAME)
        self.store.actor = cfg.get("user_name") or getpass.getuser()
        self.setWindowTitle(APP_NAME + (T(" - 데모", " - Demo") if demo_mode else ""))
        room = self.screen().availableGeometry()
        self.resize(min(1360, room.width() - 20), min(860, room.height() - 50))
        self.setMinimumSize(960, 600)

    # --- opening -----------------------------------------------------------
    def start(self):
        """Open the data. False if nothing could be opened."""
        try:
            self.store.open_edit()
        except LockHeld as e:
            choice = self.conflict(e.info)
            try:
                if choice == "takeover":
                    self.store.open_edit(takeover=True)
                elif choice == "retry":
                    return self.start()
                elif choice == "view":
                    self.store.open_view()
                    self.holder = e.info
                else:
                    return False
            except LockHeld:
                return self.start()
        except PermissionError:
            if not self.store.path.exists():
                raise
            self.store.open_view()  # a folder this person may only read
            self.no_write = True
        if self.demo and self.store.editing and not self.store.value("SELECT COUNT(*) FROM items"):
            demo.seed(self.store)
        self.build()
        self.pick_user_first_time()
        self.timer = QTimer(self, interval=5000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        return True

    def conflict(self, info):
        """Second person warning. Returns view, retry, takeover or None."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(T("다른 사람이 편집 중", "Someone else is editing"))
        box.setText(who(info))
        opts = {}
        if info.get("stale"):
            box.setInformativeText(T(f"하지만 {int(info['age'] // 60)}분 동안 응답이 없습니다. 그 PC가 꺼졌거나 연결이 끊긴 것 같습니다.",
                                     f"But that PC has not responded for {int(info['age'] // 60)} minutes. It may be off or disconnected."))
            opts[box.addButton(T("편집 권한 가져오기", "Take over editing"), QMessageBox.ActionRole)] = "takeover"
        else:
            box.setInformativeText(T("한 번에 한 명만 수정할 수 있습니다. 읽기 전용으로 열면 내용은 볼 수 있고 저장은 할 수 없습니다.",
                                     "Only one person can make changes at a time. In read-only mode you can look at everything but not save."))
        view = box.addButton(T("읽기 전용으로 보기", "View read-only"), QMessageBox.AcceptRole)
        opts[view] = "view"
        opts[box.addButton(T("다시 시도", "Try again"), QMessageBox.ActionRole)] = "retry"
        box.addButton(T("닫기", "Close"), QMessageBox.RejectRole)
        box.setDefaultButton(view)
        box.exec()
        return opts.get(box.clickedButton())

    def build(self):
        nav = QFrame(objectName="nav")
        nav.setFixedWidth(212)
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(12, 18, 12, 14)
        nl.setSpacing(3)
        nl.addWidget(label("HLA Lab Work Aid", "brand"))
        nl.addSpacing(16)
        self.stack, self.pages, self.nav = QStackedWidget(), {}, QButtonGroup(self)
        for n, (key, cls) in enumerate(PAGES):
            page = self.pages[key] = cls(self)
            area = QScrollArea(widgetResizable=True)  # a small window scrolls instead of squeezing
            area.setWidget(page)
            page.area = area
            self.stack.addWidget(area)
            b = QPushButton(T(*cls.title))
            b.setCheckable(True)
            key_no = (n + 1) % 10
            b.setToolTip(f"Alt+{key_no}")
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            QShortcut(QKeySequence(f"Alt+{key_no}"), self, lambda k=key: self.go(k))
            self.nav.addButton(b, n)
            nl.addWidget(b)
        nl.addStretch(1)

        self.title = label("", "title")
        self.scan = QLineEdit(placeholderText=T("바코드 스캔 또는 입력 (F2)", "Scan or type a barcode (F2)"))
        self.scan.setMinimumWidth(180)
        self.scan.setMaximumWidth(290)
        self.scan.returnPressed.connect(self.on_scan)
        QShortcut(QKeySequence("F2"), self, lambda: (self.scan.setFocus(), self.scan.selectAll()))
        self.mode = label("")
        self.toggle = button("", self.toggle_edit)
        self.user = QComboBox()
        self.user.setMinimumWidth(130)
        self.user.setToolTip(T("지금 이 PC를 사용하는 사람", "Who is using this PC"))
        self.user.activated.connect(self.set_user)
        top = QFrame(objectName="top")
        tl = hbox(self.title, self.scan, self.mode, self.toggle, self.user, spacing=12)
        tl.setContentsMargins(22, 10, 18, 10)
        tl.insertStretch(1, 1)
        tl.setStretchFactor(self.scan, 2)
        top.setLayout(tl)

        self.banner = QFrame(objectName="banner")
        self.banner_text = label("", "", True)
        bl = hbox(self.banner_text)
        bl.setContentsMargins(22, 8, 18, 8)
        self.banner.setLayout(bl)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(top)
        if self.demo:
            bar = QFrame(objectName="demo")
            dl = hbox(label(T("데모 데이터입니다. 벤더, 사람, Lot 번호는 모두 가상이며 실제 공유 파일과 분리되어 있습니다.",
                              "Demo data. All vendors, people and lots are made up and kept apart from your shared file.")))
            dl.setContentsMargins(22, 7, 18, 7)
            bar.setLayout(dl)
            right.addWidget(bar)
        right.addWidget(self.banner)
        right.addWidget(self.stack, 1)
        root = QWidget()
        rl = hbox(nav, spacing=0)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(right, 1)
        root.setLayout(rl)
        self.setCentralWidget(root)
        self.statusBar().setSizeGripEnabled(False)
        self.load_users()
        self.show_mode()
        self.go("home")

    # --- navigation and messages ------------------------------------------
    def go(self, key, **flt):
        page = self.pages[key]
        n = [k for k, _ in PAGES].index(key)
        self.nav.button(n).setChecked(True)
        self.stack.setCurrentWidget(page.area)
        self.title.setText(T(*page.title))
        self.scan.setFocus()  # a scanner works on every screen without clicking first
        if flt:
            page.show_filter(**flt)
        self.refresh()

    @guarded
    def refresh(self):
        self.stack.currentWidget().widget().refresh()

    def changed(self):
        self.load_users()
        self.refresh()
        self.say(T(f"저장했습니다 ({datetime.now():%H:%M:%S})", f"Saved ({datetime.now():%H:%M:%S})"))

    def say(self, text):
        self.statusBar().showMessage(text, 10000)

    @contextmanager
    def busy(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            yield
        finally:
            QApplication.restoreOverrideCursor()

    # --- editing rights ----------------------------------------------------
    def show_mode(self):
        on = self.store.editing
        self.mode.setText(T("● 편집 중", "● Editing") if on else T("○ 읽기 전용", "○ Read-only"))
        self.mode.setStyleSheet(f"color: {'#12602f' if on else '#7a4a00'}; font-weight: 600;")
        self.toggle.setText(T("편집 종료", "Stop editing") if on else T("편집 시작", "Start editing"))
        self.toggle.setToolTip(T("다른 사람이 편집할 수 있게 넘깁니다", "Let someone else edit") if on else "")
        text = ""
        if self.offline:
            text = T("공유 폴더에 연결할 수 없습니다. 마지막으로 읽은 내용을 보여 드리고 있습니다.",
                     "The shared folder cannot be reached. Showing the last copy that was read.")
        elif not on and self.no_write:
            text = T("이 공유 폴더에 저장할 권한이 없어 보기만 할 수 있습니다. 수정하려면 IT 부서에 쓰기 권한을 요청하세요.",
                     "You may only read this shared folder. Ask IT for write permission to make changes.")
        elif not on and self.holder:
            text = who(self.holder) + " " + T("변경 내용은 자동으로 새로 고쳐집니다.", "Their changes appear here automatically.")
        self.banner_text.setText(text)
        self.banner.setVisible(bool(text))

    def ensure_edit(self):
        """True if this PC may write, taking the free lock when possible."""
        if self.store.editing:
            return True
        try:
            try:
                self.store.open_edit()
            except LockHeld as e:
                while True:
                    choice = self.conflict(e.info)
                    if choice not in ("takeover", "retry"):
                        self.holder = e.info
                        self.show_mode()
                        return False
                    try:
                        self.store.open_edit(takeover=choice == "takeover")
                        break
                    except LockHeld as again:
                        e = again
        except EXPECTED as e:
            QMessageBox.warning(self, T("편집할 수 없음", "Cannot edit"), explain(e))
            return False
        self.holder, self.offline, self.no_write = None, False, False
        self.show_mode()
        self.load_users()
        self.refresh()
        return True

    def toggle_edit(self):
        if self.store.editing:
            self.stop_editing(T("편집을 마쳤습니다. 이제 다른 사람이 편집할 수 있습니다.", "Editing stopped. Someone else can edit now."))
        else:
            self.ensure_edit()

    def publish(self):
        """Leave fresh Excel/XML/Access copies for people without the program."""
        if not (self.store.editing and self.store.changed):
            return
        for fmt in self.cfg["publish"]:
            if fmt == "mdb" and not exchange.access_available():
                continue
            try:
                with self.busy():
                    exchange.export(self.store, self.store.path.parent / "exports" / f"HLA_Lab_Aid_latest.{fmt}")
            except EXPECTED as e:
                self.say(T("자동 사본을 만들지 못했습니다: ", "Automatic copy failed: ") + explain(e))
        self.store.changed = False

    @guarded
    def stop_editing(self, message):
        self.publish()
        self.store.open_view()
        self.holder = None
        self.show_mode()
        self.refresh()
        self.say(message)

    def tick(self):
        modal = QApplication.activeModalWidget()
        if self.store.editing:
            idle = (datetime.now() - ACTIVITY.last).total_seconds() / 60
            if self.cfg["idle_minutes"] and idle >= self.cfg["idle_minutes"] and not modal:
                self.stop_editing(T("한동안 사용하지 않아 편집을 자동으로 마쳤습니다.", "Editing stopped because the program was idle."))
            return
        if modal:
            return
        before = (self.offline, (self.holder or {}).get("token"))
        try:
            fresh = self.store.refresh_view()
            self.holder, self.offline = self.store_holder(), False
            if fresh:
                self.load_users()
                self.refresh()
        except EXPECTED:
            self.offline = True
        if before != (self.offline, (self.holder or {}).get("token")):
            self.show_mode()

    def store_holder(self):
        from ..lock import EditLock
        return EditLock(self.store.path).read()

    # --- user --------------------------------------------------------------
    def load_users(self):
        rows = self.store.rows("SELECT id, name FROM users WHERE active=1 ORDER BY name COLLATE NOCASE")
        uid = self.cfg["user_id"] if not self.demo else self.store.actor_id or (rows[0]["id"] if rows else None)
        self.user.clear()
        self.user.addItem(T("사용자 선택", "Choose user"), None)
        for r in rows:
            self.user.addItem(r["name"], r["id"])
        self.user.setCurrentIndex(max(0, self.user.findData(uid)))
        self._apply_user()

    def _apply_user(self):
        self.store.actor_id = self.user.currentData()
        self.store.actor = self.user.currentText() if self.store.actor_id else getpass.getuser()
        if self.store.editing and self.store.lock.user != self.store.actor:
            self.store.lock.user = self.store.actor
            self.store.lock.refresh()

    def set_user(self, *_):
        if not self.demo:
            self.cfg["user_id"] = self.user.currentData()
            self.cfg["user_name"] = self.user.currentText() if self.user.currentData() else ""
            self.cfg.save()
        self._apply_user()

    def pick_user_first_time(self):
        if self.demo or self.quiet or self.store.actor_id:
            return
        if not self.store.value("SELECT COUNT(*) FROM users WHERE active=1") and self.store.editing:
            f = RecordForm(self, self.store, "users")
            f.setWindowTitle(T("첫 사용자 등록", "Add the first user"))
            if f.exec():
                self.cfg.update(user_id=f.saved_id, user_name=f.w["name"].text().strip())
                self.cfg.save()
                self.load_users()
                self.refresh()
        else:
            self.say(T("오른쪽 위에서 사용자를 선택하세요.", "Choose your name at the top right."))

    # --- actions used by several screens ------------------------------------
    def new_order(self, item_id=None):
        if self.ensure_edit():
            f = OrderForm(self, self.store, item_id=item_id)
            f.exec()
            if f.added:
                self.changed()

    def receive_loose(self):
        self.receive(None)

    @guarded
    def receive(self, order_id):
        if not self.ensure_edit():
            return
        f = ReceiveForm(self, self.store, self.store.order(order_id) if order_id else None)
        if f.exec():
            self.changed()
            LabelDialog(self, [self.store.lot(i) for i in f.ids], "lot", self.cfg).exec()

    @guarded
    def open_lot(self, lot_id, tab=None):
        LotCard(self, lot_id, tab).exec()

    @guarded
    def fill_qc(self, lot_id, parent=None):
        """Fill in the QC form of a lot, file the finished document and show it."""
        if not self.store.value("SELECT 1 FROM qc_forms WHERE active=1"):
            QMessageBox.information(parent or self, T("QC 양식 없음", "No QC forms yet"), T(
                "먼저 QC 화면의 '양식 만들기'에서 양식을 만드세요.", "First make a form under 'Form generator' on the QC screen."))
            return False
        if not self.ensure_edit():
            return False
        f = qc.FillForm(parent or self, self.store, self.store.lot(lot_id))
        if not f.exec():
            return False
        qc.file_record(self.store, f.saved_id)
        self.changed()
        qc.RecordView(self, f.saved_id).exec()
        return True

    @guarded
    def on_scan(self):
        text = self.scan.text().strip()
        self.scan.clear()
        if not text:
            return
        code = parse_scan(text)
        lot = self.store.value("SELECT id FROM lots WHERE barcode=?", (code,)) if code else None
        item = self.store.value("SELECT id FROM items WHERE barcode=?", (code,)) if code else None
        if not (lot or item):  # a vendor's own barcode, item number, catalog number or lot number
            lots = self.store.rows("SELECT id FROM lots WHERE lot_no=? COLLATE NOCASE", (text,))
            items = self.store.rows("SELECT id FROM items WHERE item_no=?", (text,)) \
                or self.store.rows("SELECT id FROM items WHERE catalog_no=?", (text,))
            lot = lots[0]["id"] if len(lots) == 1 else None
            item = items[0]["id"] if len(items) == 1 and not lots else None
            if len(lots) > 1:
                self.go("received", status="")
                self.pages["received"].find.setText(text)
                return
        if lot:
            self.open_lot(lot)
        elif item:
            self.go("stock", item=item)
        else:
            QMessageBox.information(self, T("찾지 못함", "Not found"), T(f"등록되지 않은 바코드입니다: {text[:80]}", f"Unknown barcode: {text[:80]}"))
        self.scan.setFocus()

    # --- closing -----------------------------------------------------------
    def reopen(self):
        self.want_reopen = True
        self.close()

    def closeEvent(self, e):
        if hasattr(self, "timer"):
            self.timer.stop()
        self.publish()
        self.store.close()
        e.accept()


class Setup(Form):
    """First start: where files go."""

    def __init__(self, cfg):
        super().__init__(None, APP_NAME, T("시작", "Start"))
        self.cfg, self.demo = cfg, False
        self.setMinimumWidth(640)
        self.outer.insertWidget(0, label(T("처음 설정", "First-time setup"), "title"))
        self.outer.insertWidget(1, label(T("같은 공유 폴더를 고른 PC끼리 데이터를 함께 봅니다. 공유 드라이브가 아직 없으면 그대로 시작하고 나중에 설정에서 바꿀 수 있습니다.",
                                           "PCs that choose the same shared folder see the same data. You can start now and change it later in Settings."), "muted", True))
        self.local, self.shared = QLineEdit(cfg["local_dir"]), QLineEdit(cfg["shared_dir"])
        for text, w in ((T("기본 파일 폴더", "Local folder"), self.local), (T("공유 폴더", "Shared folder"), self.shared)):
            self.form.addRow(text, hbox(w, button(T("찾아보기", "Browse"), lambda w=w: self.browse(w))))
        self.buttons.addButton(button(T("데모 먼저 보기", "Try the demo"), self.try_demo), self.buttons.ButtonRole.ActionRole)

    def browse(self, w):
        d = QFileDialog.getExistingDirectory(self, T("폴더 선택", "Choose folder"), w.text())
        if d:
            w.setText(str(Path(d)))

    def try_demo(self):
        self.demo = True
        self.reject()

    def save(self):
        from ..db import Invalid
        for w in (self.local, self.shared):
            if not Path(w.text().strip()).is_absolute():
                raise Invalid(T("폴더의 전체 경로를 입력하세요.", "Enter the full folder path."))
            Path(w.text().strip()).mkdir(parents=True, exist_ok=True)
        if self.shared.text().strip() != self.cfg["shared_dir"]:
            self.cfg.update(user_id=None, user_name="")  # user numbers belong to one shared file
        self.cfg.update(local_dir=self.local.text().strip(), shared_dir=self.shared.text().strip(), setup_done=True)
        self.cfg.save()


ACTIVITY = Activity()


def run(argv=None):
    ap = argparse.ArgumentParser(prog="HLALabWorkAid")
    ap.add_argument("--demo", action="store_true", help="open made-up demo data, separate from the shared file")
    ap.add_argument("--selfcheck", metavar="DIR", help="run the whole demo by itself, write results to DIR, and exit")
    ap.add_argument("--lang", choices=("ko", "en"), default="ko", help="language for --selfcheck")
    args, _ = ap.parse_known_args(argv)
    if args.selfcheck:
        from ..selfcheck import main as check
        return check(args.selfcheck, args.lang)
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    theme.apply(app)
    app.installEventFilter(ACTIVITY)
    demo_mode = args.demo
    while True:
        cfg = Config()
        i18n.set_lang(cfg["lang"] or ("ko" if QLocale.system().language() == QLocale.Korean else "en"))
        cfg["lang"] = i18n.lang()
        if not cfg["setup_done"] and not demo_mode:
            setup = Setup(cfg)
            if not setup.exec():
                if not setup.demo:
                    return 0
                demo_mode = True
        win = Window(cfg, demo_mode)
        try:
            opened = win.start()
        except EXPECTED as e:
            win.store.close()
            QMessageBox.critical(None, APP_NAME, explain(e) + f"\n\n{win.store.path}")
            if demo_mode:
                return 1
            opened, cfg["setup_done"] = None, False  # ask for the folders again
            setup = Setup(cfg)
            if not setup.exec():
                return 1
        if opened is None:
            continue
        if not opened:
            return 0
        win.show()
        app.exec()
        if not win.want_reopen:
            return 0
