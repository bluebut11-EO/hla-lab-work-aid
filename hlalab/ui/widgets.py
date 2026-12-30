"""Shared pieces: tables, filters, form dialogs and safe error handling."""
import sqlite3
from functools import wraps

from PySide6.QtCore import QAbstractTableModel, QDate, QPoint, QRect, QRectF, QSize, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QCompleter, QDateEdit, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLayout, QLineEdit, QMessageBox, QPushButton, QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

from ..db import Invalid, ReadOnly, fmt_qty
from ..i18n import T, status_label
from ..lock import LockLost
from .theme import CHIPS


def explain(e):
    if isinstance(e, Invalid):
        return str(e)
    if isinstance(e, (ReadOnly, LockLost)):
        return T("편집 권한이 없어 저장하지 못했습니다. 위쪽의 '편집 시작'을 누른 뒤 다시 시도하세요.",
                 "Not saved: you no longer have edit access. Click 'Start editing' at the top and try again.")
    if isinstance(e, (OSError, sqlite3.OperationalError)):
        return T(f"공유 폴더에 접근할 수 없습니다. 네트워크 연결과 폴더 권한을 확인하세요.\n\n{e}",
                 f"Cannot reach the shared folder. Check the network and folder permissions.\n\n{e}")
    return f"{type(e).__name__}: {e}"


EXPECTED = (Invalid, ReadOnly, LockLost, OSError, sqlite3.Error)


def guarded(fn):
    """Show expected problems as a message instead of losing the click."""
    @wraps(fn)
    def run(self, *args, **kw):
        try:
            return fn(self, *args, **kw)
        except EXPECTED as e:
            QMessageBox.warning(self if isinstance(self, QWidget) else None, T("확인 필요", "Please check"), explain(e))
    return run


def button(text, slot=None, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if slot:
        b.clicked.connect(lambda _=False: slot())
    b.setToolTip(tip)
    b.setAutoDefault(False)
    return b


def label(text, name="", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def hbox(*widgets, spacing=8):
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        elif isinstance(w, QWidget):
            lay.addWidget(w)
        else:
            lay.addLayout(w)
    return lay


class _Model(QAbstractTableModel):
    def __init__(self, cols):
        super().__init__()
        self.cols, self.data_rows = cols, []

    def set_rows(self, rows):
        self.beginResetModel()
        self.data_rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.data_rows)

    def columnCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.cols)

    def headerData(self, n, orient, role=Qt.DisplayRole):
        if orient == Qt.Horizontal and role == Qt.DisplayRole:
            return self.cols[n][1]
        if orient == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignRight if self.cols[n][2] == "num" else Qt.AlignLeft))

    def text(self, row, n):
        key, _, kind = self.cols[n]
        v = row.get(key)
        if kind == "status":
            return status_label(v)
        if kind == "yes":
            return T("예", "Yes") if v else T("아니오", "No")
        if v is None:
            return ""
        return fmt_qty(v) if kind == "num" else str(v)

    def data(self, idx, role=Qt.DisplayRole):
        row, (key, _, kind) = self.data_rows[idx.row()], self.cols[idx.column()]
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            return self.text(row, idx.column())
        if role == Qt.UserRole:
            v = row.get(key)
            return (v if v is not None else float("inf")) if kind == "num" else self.text(row, idx.column()).lower()
        if role == Qt.UserRole + 1:
            return row.get(key) if kind == "status" else row.get("_chip") if kind == "expiry" else None
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignRight if kind == "num" else Qt.AlignLeft))
        if role == Qt.ForegroundRole and row.get("_dim"):
            return QColor("#8794a0")


class _Sort(QSortFilterProxyModel):
    def lessThan(self, a, b):
        x, y = a.data(Qt.UserRole), b.data(Qt.UserRole)
        try:
            return x < y
        except TypeError:
            return str(x) < str(y)


class _Chip(QStyledItemDelegate):
    def paint(self, p, opt, idx):
        state, text = idx.data(Qt.UserRole + 1), idx.data(Qt.DisplayRole)
        if state not in CHIPS or not text:
            return super().paint(p, opt, idx)
        self.initStyleOption(opt, idx)
        opt.text = ""
        opt.widget.style().drawControl(opt.widget.style().ControlElement.CE_ItemViewItem, opt, p, opt.widget)
        bg, fg = CHIPS[state]
        w = min(opt.fontMetrics.horizontalAdvance(text) + 18, opt.rect.width() - 8)
        r = QRectF(opt.rect.left() + 4, opt.rect.center().y() - 10, w, 21)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(QColor(fg))
        p.drawText(r, Qt.AlignCenter, opt.fontMetrics.elidedText(text, Qt.ElideRight, int(w - 8)))
        p.restore()

    def sizeHint(self, opt, idx):
        s = super().sizeHint(opt, idx)
        if idx.data(Qt.UserRole + 1) in CHIPS:
            s.setWidth(s.width() + 22)
        return s


class Table(QTableView):
    """cols: (key, title, kind) with kind text | num | status | yes | expiry."""
    opened = Signal(dict)
    picked = Signal()

    def __init__(self, cols, multi=False):
        super().__init__()
        self.cols = cols
        self.src = _Model(cols)
        self.proxy = _Sort()
        self.proxy.setSourceModel(self.src)
        self.setModel(self.proxy)
        self.setItemDelegate(_Chip(self))
        self.setSortingEnabled(True)
        self.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection if multi else QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(33)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.doubleClicked.connect(lambda i: self.opened.emit(self.src.data_rows[self.proxy.mapToSource(i).row()]))
        self.selectionModel().selectionChanged.connect(lambda *_: self.picked.emit())

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.current():
            self.opened.emit(self.current())
        else:
            super().keyPressEvent(e)

    def set_rows(self, rows):
        keep = {r.get("id") for r in self.selected()} - {None}
        first = not self.src.data_rows
        self.src.set_rows(rows)
        if first and rows:
            self.fit()
        for n in range(self.proxy.rowCount()) if keep else ():
            if self.src.data_rows[self.proxy.mapToSource(self.proxy.index(n, 0)).row()].get("id") in keep:
                self.selectionModel().select(self.proxy.index(n, 0), self.selectionModel().SelectionFlag.Select
                                             | self.selectionModel().SelectionFlag.Rows)
        self.picked.emit()

    def fit(self):
        head = self.horizontalHeader()
        for n in range(len(self.cols)):
            head.setSectionResizeMode(n, QHeaderView.Interactive)
            self.resizeColumnToContents(n)
            self.setColumnWidth(n, min(max(self.columnWidth(n) + 10, 54), 300))
        head.setStretchLastSection(True)

    def selected(self):
        return [self.src.data_rows[self.proxy.mapToSource(i).row()] for i in self.selectionModel().selectedRows()]

    def current(self):
        rows = self.selected()
        return rows[0] if len(rows) == 1 else None

    def select_id(self, row_id):
        for n in range(self.proxy.rowCount()):
            i = self.proxy.index(n, 0)
            if self.src.data_rows[self.proxy.mapToSource(i).row()].get("id") == row_id:
                self.selectRow(n)
                self.scrollTo(i)
                return True
        return False

    def contents(self):
        """Header and rows as currently sorted, for export."""
        rows = [self.src.data_rows[self.proxy.mapToSource(self.proxy.index(n, 0)).row()] for n in range(self.proxy.rowCount())]
        return ([c[1] for c in self.cols],
                [[r.get(k) if kind == "num" else self.src.text(r, n) for n, (k, _, kind) in enumerate(self.cols)] for r in rows])


class Flow(QLayout):
    """Left to right, wrapping to a new line when the window is narrow."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = []
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, n):
        return self.items[n] if 0 <= n < len(self.items) else None

    def takeAt(self, n):
        return self.items.pop(n) if 0 <= n < len(self.items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        w = max((i.sizeHint().width() for i in self.items), default=0)
        return QSize(w, max((i.sizeHint().height() for i in self.items), default=0))

    def setGeometry(self, r):
        super().setGeometry(r)
        self._place(r, True)

    def _place(self, r, move):
        x, y, line, gap = r.x(), r.y(), 0, 6
        for i in self.items:
            s = i.sizeHint()
            if x + s.width() > r.right() + 1 and x > r.x():
                x, y, line = r.x(), y + line + gap, 0
            if move:
                i.setGeometry(QRect(QPoint(x, y), s))
            x, line = x + s.width() + gap, max(line, s.height())
        return y + line - r.y()


def flow(*widgets):
    lay = Flow()
    for w in widgets:
        lay.addWidget(w)
    return lay


class PartTabs(QWidget):
    """All parts / one part switch, shared by every list."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.lay = Flow(self)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        policy.setVerticalPolicy(policy.Policy.Fixed)
        self.setSizePolicy(policy)
        self.group = QButtonGroup(self)
        self.group.idClicked.connect(lambda _: self.changed.emit())
        self.names = None

    def load(self, store):
        parts = store.rows("SELECT id, name FROM parts WHERE active=1 ORDER BY id")
        names = [(0, T("전체", "All"))] + [(p["id"], p["name"]) for p in parts]
        if names == self.names:
            return
        current, self.names = self.value() or 0, names
        for b in self.group.buttons():
            self.group.removeButton(b)
            b.deleteLater()
        while self.lay.count():
            self.lay.takeAt(0)
        for pid, name in names:
            b = QPushButton(name)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setChecked(pid == current)
            self.group.addButton(b, pid)
            self.lay.addWidget(b)
        if self.group.checkedId() < 0:
            self.group.button(0).setChecked(True)

    def value(self):
        n = self.group.checkedId()
        return n if n > 0 else None

    def set_value(self, pid):
        b = self.group.button(pid or 0)
        if b:
            b.setChecked(True)


def search_box(hint):
    w = QLineEdit()
    w.setPlaceholderText(hint)
    w.setClearButtonEnabled(True)
    w.setMinimumWidth(320)
    return w


def matches(row, text, keys):
    words = text.lower().split()
    hay = " ".join(str(row.get(k) or "") for k in keys).lower()
    return all(w in hay for w in words)


class Pick(QComboBox):
    """Drop-down you can also type into to narrow the list."""

    def __init__(self, rows, value=None, empty=None):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.completer().setFilterMode(Qt.MatchContains)
        self.completer().setCompletionMode(QCompleter.PopupCompletion)
        self.empty = empty
        self.currentIndexChanged.connect(lambda _: self.lineEdit().setCursorPosition(0))
        self.load(rows, value)

    def load(self, rows, value=None):
        self.clear()
        if self.empty is not None:
            self.addItem(self.empty, None)
        for r in rows:
            self.addItem(r["name"], r["id"])
        self.set_value(value)

    def set_value(self, value):
        n = self.findData(value) if value is not None else (0 if self.empty is not None else -1)
        self.setCurrentIndex(n)
        if n < 0:
            self.setEditText("")

    def value(self):
        text = self.currentText().strip()
        if self.currentIndex() >= 0 and self.itemText(self.currentIndex()) == text:
            return self.currentData()
        n = self.findText(text, Qt.MatchFixedString)
        if n >= 0:
            return self.itemData(n)
        if text:
            raise Invalid(T(f"목록에 없는 값입니다: {text}", f"Not in the list: {text}"))
        return None


class DateBox(QWidget):
    """Date field; optional ones have a check box so 'no date' is explicit."""

    def __init__(self, value=None, optional=False):
        super().__init__()
        self.edit = QDateEdit(calendarPopup=True)
        self.edit.setDisplayFormat("yyyy-MM-dd")
        self.edit.setDate(QDate.fromString(value, "yyyy-MM-dd") if value else QDate.currentDate())
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        self.none = None
        if optional:
            self.none = QCheckBox(T("없음", "None"))
            self.none.toggled.connect(self.edit.setDisabled)
            self.none.setChecked(not value)
            lay.addWidget(self.none)

    def value(self):
        return None if self.none and self.none.isChecked() else self.edit.date().toString("yyyy-MM-dd")


class QtyBox(QDoubleSpinBox):
    def textFromValue(self, v):
        return fmt_qty(v) or "0"

    def valueFromText(self, text):
        return float(text.replace(",", "") or 0)

    def validate(self, text, pos):
        return super().validate(text.replace(",", ""), pos)


def qty_box(value=1.0, low=0.0):
    w = QtyBox()
    w.setDecimals(2)
    w.setRange(low, 1_000_000)
    w.setValue(value or 0)
    return w


class Form(QDialog):
    """Dialog that stays open, with everything typed, until the save succeeds."""

    def __init__(self, parent, title, save_text=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(22, 20, 22, 18)
        self.outer.setSpacing(14)
        self.form = QFormLayout()
        self.form.setSpacing(10)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.outer.addLayout(self.form)
        self.error = label("", "error", True)
        self.error.hide()
        self.outer.addWidget(self.error)
        self.buttons = QDialogButtonBox()
        self.ok = self.buttons.addButton(save_text or T("저장", "Save"), QDialogButtonBox.AcceptRole)
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.buttons.addButton(T("취소", "Cancel"), QDialogButtonBox.RejectRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.outer.addWidget(self.buttons)

    def add(self, text, widget):
        self.form.addRow(text, widget)
        return widget

    def save(self):
        """Overridden: write the change, raising Invalid for problems."""

    def try_save(self):
        try:
            result = self.save()
        except EXPECTED as e:
            self.error.setText(explain(e))
            self.error.show()
            return False
        self.error.hide()
        return result is not False

    def accept(self):
        if self.try_save():
            super().accept()


def ask(parent, title, text, yes=None):
    box = QMessageBox(QMessageBox.Question, title, text, parent=parent)
    ok = box.addButton(yes or T("계속", "Continue"), QMessageBox.AcceptRole)
    box.setDefaultButton(box.addButton(T("취소", "Cancel"), QMessageBox.RejectRole))
    box.exec()
    return box.clickedButton() is ok
