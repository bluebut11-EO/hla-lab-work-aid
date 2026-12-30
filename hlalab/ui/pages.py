"""The screens behind each menu entry."""
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPageLayout, QPageSize, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QFrame, QGridLayout, QLineEdit,
                               QListWidget, QMessageBox, QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from .. import exchange, reports
from ..db import fmt_qty
from ..i18n import T, status_label
from .charts import ChartView, draw_chart
from .dialogs import ItemForm, LotCard, LotForm, OrderForm, QCForm, ReceiveForm, RecordForm, StockForm, choices, form_title
from .labels import LabelDialog
from .theme import INK, LINE, MUTED
from .widgets import PartTabs, Table, ask, button, explain, flow, guarded, hbox, label, matches, search_box


class Page(QWidget):
    title = ""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("page")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 18, 22, 16)
        self.lay.setSpacing(12)

    @property
    def store(self):
        return self.win.store

    def refresh(self):
        pass

    def edit(self, make):
        """Get edit access, open the form, refresh when it saved something."""
        if self.win.ensure_edit():
            dlg = make()
            if dlg.exec() or getattr(dlg, "added", 0):
                self.win.changed()
                return dlg

    def need(self, rec):
        if not rec:
            self.win.say(T("먼저 표에서 한 줄을 선택하세요.", "Select a row in the table first."))
        return rec

    @guarded
    def export_table(self, table, name):
        path, _ = QFileDialog.getSaveFileName(self, T("표 내보내기", "Export table"),
                                              str(self.win.cfg.local("Exports") / f"{name}_{date.today()}.xlsx"), "Excel (*.xlsx)")
        if path:
            save_table(path, name, *table.contents())
            self.win.say(T(f"저장했습니다: {path}", f"Saved: {path}"))


def save_table(path, name, header, rows, chart=None):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = name[:31]
    exchange.fill_sheet(ws, header, rows)
    if chart and rows and chart["categories"]:
        from openpyxl.chart import BarChart, Reference
        data = wb.create_sheet("Chart data")
        series = chart["series"]
        exchange.fill_sheet(data, [" "] + [s["name"] or header[0] for s in series],
                            [[c, *(s["values"][n] for s in series)] for n, c in enumerate(chart["categories"])])
        c = BarChart()
        c.type = "col" if chart["kind"] == "columns" else "bar"
        c.title, c.height, c.width = name, 11, 22
        c.add_data(Reference(data, min_col=2, max_col=len(series) + 1, min_row=1, max_row=len(chart["categories"]) + 1),
                   titles_from_data=True)
        c.set_categories(Reference(data, min_col=1, min_row=2, max_row=len(chart["categories"]) + 1))
        c.x_axis.delete = c.y_axis.delete = False
        if c.type == "bar":
            c.x_axis.scaling.orientation = "maxMin"
        if len(series) > 1:
            c.grouping, c.overlap = "stacked", 100
        else:
            c.legend = None
        for s, src in zip(c.series, series):
            s.graphicalProperties.solidFill = src["color"].lstrip("#")
        ws.add_chart(c, f"A{len(rows) + 4}")
    try:
        wb.save(path)
    except PermissionError:
        from ..db import Invalid
        raise Invalid(T("파일이 Excel에서 열려 있습니다. 닫고 다시 시도하세요.", "The file is open in Excel. Close it and retry.")) from None


class Card(QFrame):
    def __init__(self, title, slot):
        super().__init__()
        self.setObjectName("card")
        self.setProperty("link", True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.slot = slot
        self.value, self.note = label("0", "kpi"), label("", "muted", True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(2)
        for w in (label(title, "muted"), self.value, self.note):
            lay.addWidget(w)

    def mouseReleaseEvent(self, _):
        self.slot()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.slot()


class Home(Page):
    title = ("홈", "Home")

    def __init__(self, win):
        super().__init__(win)
        go = win.go
        self.cards = {
            "open": Card(T("미수령 주문", "Orders not received"), lambda: go("orders", status="open")),
            "low": Card(T("재고 부족", "Low stock"), lambda: go("stock", level="low")),
            "soon": Card(T("만료 임박 / 만료", "Expiring / expired"), lambda: go("received", status="soon")),
            "qc": Card(T("QC 대기", "Waiting for QC"), lambda: go("qc", status="pending"))}
        grid = QGridLayout()
        grid.setSpacing(12)
        for n, c in enumerate(self.cards.values()):
            grid.addWidget(c, 0, n)
            grid.setColumnStretch(n, 1)
        self.lay.addLayout(grid)
        self.lay.addLayout(hbox(button(T("새 주문", "New order"), win.new_order, True),
                                button(T("주문 없이 수령", "Receive without an order"), win.receive_loose), None))
        self.low = Table([("name", T("부족한 아이템", "Low items"), "text"),
                          ("usable", T("사용 가능", "Usable"), "num"), ("min_stock", T("최소", "Minimum"), "num"),
                          ("on_order", T("주문 중", "On order"), "num"), ("part_name", T("파트", "Part"), "text")])
        self.low.opened.connect(lambda r: go("stock", item=r["id"]))
        self.exp = Table([("item_name", T("만료 임박 아이템", "Expiring items"), "text"),
                          ("use_by", T("사용 기한", "Use by"), "expiry"), ("days_left", T("남은 일수", "Days left"), "num"),
                          ("qty_current", T("수량", "Qty"), "num"), ("barcode", T("바코드", "Barcode"), "text")])
        self.exp.opened.connect(lambda r: win.open_lot(r["id"]))
        for t in (self.low, self.exp):
            t.setMinimumHeight(170)
        self.chart = ChartView()
        self.chart_title = label("", "h2")
        row = QGridLayout()
        row.setSpacing(12)
        row.addWidget(self.low, 0, 0)
        row.addWidget(self.exp, 0, 1)
        self.lay.addLayout(row, 1)
        self.lay.addWidget(self.chart_title)
        self.lay.addWidget(self.chart, 1)

    def refresh(self):
        s, days = self.store, self.win.cfg["expiry_days"]
        opened = s.rows("SELECT order_date FROM v_orders WHERE status IN ('ordered','partial')")
        self.cards["open"].value.setText(str(len(opened)))
        old = sum((date.today() - date.fromisoformat(r["order_date"])).days > 14 for r in opened)
        self.cards["open"].note.setText(T(f"14일 넘은 주문 {old}건", f"{old} older than 14 days"))
        low = s.rows("SELECT * FROM v_items WHERE active=1 AND level='low' ORDER BY usable/min_stock, name")
        self.cards["low"].value.setText(str(len(low)))
        self.cards["low"].note.setText(T(f"그중 주문 안 된 아이템 {sum(not r['on_order'] for r in low)}개",
                                         f"{sum(not r['on_order'] for r in low)} of them not on order"))
        exp = lots_with_state(s, "qty_current>0 AND days_left<=?", (days,), days)
        exp.sort(key=lambda r: r["use_by"])
        self.cards["soon"].value.setText(str(len(exp)))
        self.cards["soon"].note.setText(T(f"{days}일 이내, 이미 만료 {sum(r['days_left'] < 0 for r in exp)}개",
                                          f"Within {days} days, {sum(r['days_left'] < 0 for r in exp)} already expired"))
        self.cards["qc"].value.setText(str(s.value("SELECT COUNT(*) FROM lots WHERE qc_status='pending' AND qty_current>0")))
        self.cards["qc"].note.setText(T("결과를 기록하면 사라집니다", "Clears when a result is recorded"))
        self.low.set_rows(low)
        self.exp.set_rows(exp)
        end = date.today()
        start = date(end.year - (end.month < 6), (end.month - 6) % 12 + 1, 1)
        r = reports.build(s, "orders_month", start, end)
        self.chart_title.setText(T("최근 6개월 주문 건수", "Orders in the last 6 months"))
        self.chart.set_chart(r["chart"])


def lots_with_state(store, where, args, days):
    rows = store.rows(f"SELECT * FROM v_lots WHERE {where} ORDER BY id DESC", args)
    for r in rows:
        d = r["days_left"]
        r["_chip"] = "expired" if d is not None and d < 0 else "soon" if d is not None and d <= days else None
        r["_dim"] = not r["qty_current"]
    return rows


class Orders(Page):
    title = ("주문", "Orders")

    def __init__(self, win):
        super().__init__(win)
        self.parts = PartTabs()
        self.status = QComboBox()
        for k, t in (("", T("모든 상태", "Any status")), ("open", T("미수령 (주문됨+일부)", "Not fully received")),
                     *((s, status_label(s)) for s in ("ordered", "partial", "received", "cancelled"))):
            self.status.addItem(t, k)
        self.find = search_box(T("아이템, Item #, 주문 번호, 벤더, Catalog #", "Item, item #, order no., vendor, catalog #"))
        self.table = Table([
            ("status", T("상태", "Status"), "status"), ("order_no", T("주문 번호", "Order no."), "text"),
            ("item_name", T("아이템", "Item"), "text"), ("item_no", "Item #", "text"), ("qty", T("주문 수량", "Ordered"), "num"),
            ("qty_received", T("받은 수량", "Received"), "num"), ("order_date", T("주문일", "Ordered date"), "text"),
            ("last_received", T("수령일", "Received date"), "text"), ("ordered_by_name", T("주문자", "Ordered by"), "text"),
            ("vendor_name", T("벤더", "Vendor"), "text"), ("catalog_no", "Catalog #", "text"),
            ("part_name", T("파트", "Part"), "text"), ("unit", T("단위", "Unit"), "text"), ("storage_name", T("보관", "Storage"), "text"),
            ("qc_required", "QC", "yes"), ("notes", T("메모", "Notes"), "text")])
        self.table.opened.connect(lambda _: self.modify())
        self.b_recv = button(T("수령 처리", "Receive"), self.receive)
        self.b_cancel = button(T("주문 취소", "Cancel order"), self.cancel)
        self.lay.addLayout(hbox(self.find, self.status, None, button(T("표 내보내기", "Export table"), lambda: self.export_table(self.table, "Orders"))))
        self.lay.addWidget(self.parts)
        self.lay.addLayout(hbox(button(T("새 주문", "New order"), win.new_order, True), self.b_recv,
                                button(T("수정", "Edit"), self.modify), self.b_cancel, None))
        self.lay.addWidget(self.table, 1)
        self.count = label("", "muted")
        self.lay.addWidget(self.count)
        self.parts.changed.connect(self.refresh)
        self.status.currentIndexChanged.connect(self.refresh)
        self.find.textChanged.connect(self.refresh)
        self.table.picked.connect(self.sync)

    def show_filter(self, status="", item=None):
        self.status.setCurrentIndex(self.status.findData(status))
        self.parts.set_value(None)
        self.find.clear()

    def refresh(self, *_):
        self.parts.load(self.store)
        want, pid = self.status.currentData(), self.parts.value()
        rows = [r for r in self.store.rows("SELECT * FROM v_orders ORDER BY order_date DESC, id DESC")
                if (not pid or r["part_id"] == pid)
                and (not want or r["status"] == want or (want == "open" and r["status"] in ("ordered", "partial"))
                     or (want == "cancelled" and r["status"] == "closed"))
                and matches(r, self.find.text(), ("item_name", "order_no", "vendor_name", "catalog_no", "item_no", "ordered_by_name"))]
        for r in rows:
            r["_dim"] = r["status"] in ("cancelled", "closed")
        self.table.set_rows(rows)
        self.count.setText(T(f"{len(rows)}건", f"{len(rows)} orders"))

    def sync(self):
        r = self.table.current()
        self.b_recv.setEnabled(bool(r and r["status"] in ("ordered", "partial")))
        self.b_cancel.setEnabled(bool(r and r["status"] != "received"))
        off = r and r["status"] in ("cancelled", "closed")
        self.b_cancel.setText(T("주문 다시 열기", "Reopen order") if off else T("주문 취소", "Cancel order"))

    def modify(self):
        r = self.need(self.table.current())
        if r:
            self.edit(lambda: OrderForm(self, self.store, self.store.order(r["id"])))

    def receive(self):
        r = self.need(self.table.current())
        if r:
            self.win.receive(r["id"])

    @guarded
    def cancel(self):
        r = self.need(self.table.current())
        if not r or not self.win.ensure_edit():
            return
        off = r["status"] in ("cancelled", "closed")
        if off or ask(self, T("주문 취소", "Cancel order"), T(f"{r['order_no']} · {r['item_name']} 주문을 취소할까요? 기록은 남습니다.",
                                                          f"Cancel {r['order_no']} · {r['item_name']}? The record is kept."),
                      T("주문 취소", "Cancel order")):
            self.store.set_cancelled(r["id"], not off)
            self.win.changed()


class Received(Page):
    title = ("받은 아이템", "Received items")

    def __init__(self, win):
        super().__init__(win)
        self.parts = PartTabs()
        self.status = QComboBox()
        for k, t in (("", T("전체", "All")), ("stock", T("재고 있음", "In stock")), ("pending", T("QC 대기", "Waiting for QC")),
                     ("soon", T("만료 임박 / 만료", "Expiring / expired")), ("fail", T("QC 불합격", "QC failed")), ("empty", T("소진", "Used up"))):
            self.status.addItem(t, k)
        self.find = search_box(T("아이템, Item #, 바코드, Lot #, 주문 번호", "Item, item #, barcode, lot #, order no."))
        self.table = Table([
            ("barcode", T("바코드", "Barcode"), "text"), ("item_name", T("아이템", "Item"), "text"), ("item_no", "Item #", "text"), ("catalog_no", "Catalog #", "text"),
            ("lot_no", "Lot #", "text"), ("use_by", T("사용 기한", "Use by"), "expiry"),
            ("qty_current", T("현재 수량", "In stock"), "num"), ("qty_received", T("받은 수량", "Received"), "num"),
            ("qc_status", "QC", "status"), ("storage_name", T("보관", "Storage"), "text"), ("part_name", T("파트", "Part"), "text"),
            ("expiry", T("유효기간", "Expires"), "text"), ("opened_date", T("개봉일", "Opened"), "text"), ("unit", T("단위", "Unit"), "text"),
            ("received_date", T("수령일", "Received date"), "text"), ("received_by_name", T("받은 사람", "Received by"), "text"),
            ("order_no", T("주문 번호", "Order no."), "text"), ("vendor_name", T("벤더", "Vendor"), "text")], multi=True)
        self.table.opened.connect(lambda r: win.open_lot(r["id"]))
        self.one = [button(T("상세 / 사용", "Details / use"), lambda: win.open_lot(self.table.current()["id"])),
                    button(T("QC 결과", "QC result"), lambda: self.form(QCForm)), button(T("수정", "Edit"), lambda: self.form(LotForm)),
                    button(T("수령 취소", "Undo receipt"), self.undo)]
        self.b_print = button(T("바코드 인쇄", "Print barcodes"), self.print, tip=T("여러 줄을 선택할 수 있습니다 (Ctrl/Shift)",
                                                                              "Select several rows with Ctrl or Shift"))
        self.lay.addLayout(hbox(self.find, self.status, None, button(T("표 내보내기", "Export table"), lambda: self.export_table(self.table, "Received"))))
        self.lay.addWidget(self.parts)
        self.lay.addLayout(flow(button(T("주문 없이 수령", "Receive without an order"), win.receive_loose), *self.one, self.b_print))
        self.lay.addWidget(self.table, 1)
        self.count = label("", "muted")
        self.lay.addWidget(self.count)
        self.parts.changed.connect(self.refresh)
        self.status.currentIndexChanged.connect(self.refresh)
        self.find.textChanged.connect(self.refresh)
        self.table.picked.connect(self.sync)

    def show_filter(self, status=""):
        self.status.setCurrentIndex(self.status.findData(status))
        self.parts.set_value(None)
        self.find.clear()

    def refresh(self, *_):
        self.parts.load(self.store)
        days, pid = self.win.cfg["expiry_days"], self.parts.value()
        where = {"": "1", "stock": "qty_current>0", "pending": "qc_status='pending' AND qty_current>0", "fail": "qc_status='fail'",
                 "soon": f"qty_current>0 AND days_left<={int(days)}", "empty": "qty_current=0"}[self.status.currentData()]
        rows = [r for r in lots_with_state(self.store, where, (), days) if (not pid or r["part_id"] == pid)
                and matches(r, self.find.text(), ("item_name", "barcode", "lot_no", "order_no", "catalog_no", "item_no", "vendor_name"))]
        self.table.set_rows(rows)
        self.count.setText(T(f"{len(rows)}개", f"{len(rows)} lots"))

    def sync(self):
        n = len(self.table.selected())
        for b in self.one:
            b.setEnabled(n == 1)
        self.b_print.setEnabled(n > 0)

    def form(self, cls):
        r = self.table.current()
        self.edit(lambda: cls(self, self.store, self.store.lot(r["id"])))

    @guarded
    def undo(self):
        r = self.table.current()
        if self.win.ensure_edit() and ask(self, T("수령 취소", "Undo receipt"), T(
                f"{r['barcode']} {r['item_name']} 수령 기록을 지울까요? 되돌릴 수 없습니다. 이미 붙인 라벨은 버려 주세요.",
                f"Delete the receipt {r['barcode']} {r['item_name']}? This cannot be undone. Discard its printed label."),
                T("수령 취소", "Undo receipt")):
            self.store.undo_receive(r["id"])
            self.win.changed()

    @guarded
    def print(self):
        LabelDialog(self, self.table.selected(), "lot", self.win.cfg).exec()


class Stock(Page):
    title = ("재고", "Inventory")

    def __init__(self, win):
        super().__init__(win)
        self.parts = PartTabs()
        self.level = QComboBox()
        for k, t in (("", T("전체", "All")), ("low", T("부족한 것만", "Low only")), ("have", T("재고 있음", "In stock"))):
            self.level.addItem(t, k)
        self.find = search_box(T("아이템, Item #, 벤더, Catalog #", "Item, item #, vendor, catalog #"))
        self.table = Table([
            ("level", T("상태", "Level"), "status"), ("name", T("아이템", "Item"), "text"), ("item_no", "Item #", "text"), ("part_name", T("파트", "Part"), "text"),
            ("stock", T("현재 수량", "In stock"), "num"), ("usable", T("사용 가능", "Usable"), "num"), ("min_stock", T("최소", "Minimum"), "num"),
            ("on_order", T("주문 중", "On order"), "num"), ("unit", T("단위", "Unit"), "text"), ("lots", T("로트 수", "Lots"), "num"),
            ("next_expiry", T("가장 빠른 기한", "Next use-by"), "text"), ("storage_name", T("보관", "Storage"), "text"),
            ("vendor_name", T("벤더", "Vendor"), "text"), ("catalog_no", "Catalog #", "text"), ("barcode", T("아이템 바코드", "Item barcode"), "text")])
        self.lots = Table([
            ("barcode", T("바코드", "Barcode"), "text"), ("lot_no", "Lot #", "text"), ("use_by", T("사용 기한", "Use by"), "expiry"),
            ("opened_date", T("개봉일", "Opened"), "text"),
            ("qty_current", T("현재 수량", "In stock"), "num"), ("qc_status", "QC", "status"), ("storage_name", T("보관", "Storage"), "text"),
            ("received_date", T("수령일", "Received date"), "text"), ("order_no", T("주문 번호", "Order no."), "text")])
        self.lots.opened.connect(lambda r: win.open_lot(r["id"]))
        self.acts = [button(t, (lambda k=k: self.move(k)), k == "use") for k, t in
                     (("use", T("사용", "Use")), ("adjust", T("수량 조정", "Adjust")), ("dispose", T("폐기", "Dispose")))]
        self.b_order = button(T("이 아이템 주문", "Order this item"), lambda: win.new_order(self.table.current()["id"]))
        self.lot_title = label("", "h2")
        self.lay.addLayout(hbox(self.find, self.level, None, button(T("표 내보내기", "Export table"), lambda: self.export_table(self.table, "Inventory"))))
        self.lay.addWidget(self.parts)
        self.lay.addLayout(hbox(self.b_order, None))
        low = QWidget()
        ll = QVBoxLayout(low)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addLayout(hbox(self.lot_title, None, *self.acts))
        ll.addWidget(self.lots, 1)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(low)
        split.setSizes([420, 260])
        self.lay.addWidget(split, 1)
        self.parts.changed.connect(self.refresh)
        self.level.currentIndexChanged.connect(self.refresh)
        self.find.textChanged.connect(self.refresh)
        self.table.picked.connect(self.load_lots)
        self.lots.picked.connect(self.sync)

    def show_filter(self, level="", item=None):
        self.level.setCurrentIndex(self.level.findData(level))
        self.parts.set_value(None)
        self.find.clear()
        self.refresh()
        if item:
            self.table.select_id(item)

    def refresh(self, *_):
        self.parts.load(self.store)
        want, pid = self.level.currentData(), self.parts.value()
        self.table.set_rows([r for r in self.store.rows("SELECT * FROM v_items WHERE active=1 OR stock>0 ORDER BY part_id, name")
                             if (not pid or r["part_id"] == pid) and (not want or (r["level"] == "low" if want == "low" else r["stock"] > 0))
                             and matches(r, self.find.text(), ("name", "vendor_name", "catalog_no", "item_no", "barcode"))])

    def load_lots(self):
        r = self.table.current()
        self.b_order.setEnabled(bool(r))
        self.lot_title.setText(r["name"] if r else T("위에서 아이템을 선택하면 로트가 나옵니다", "Select an item above to see its lots"))
        rows = lots_with_state(self.store, "item_id=? AND qty_current>0", (r["id"],), self.win.cfg["expiry_days"]) if r else []
        self.lots.set_rows(sorted(rows, key=lambda x: x["use_by"] or "9999"))  # first to expire comes first
        if rows and not self.lots.current():
            self.lots.selectRow(0)
        self.sync()

    def sync(self):
        for b in self.acts:
            b.setEnabled(bool(self.lots.current()))

    def move(self, kind):
        r = self.lots.current()
        self.edit(lambda: StockForm(self, self.store, self.store.lot(r["id"]), kind))


class MasterTab(QWidget):
    """List with add / edit / remove for one kind of record."""

    def __init__(self, page, table, cols, sql, extra=()):
        super().__init__()
        self.page, self.kind, self.sql = page, table, sql
        self.find = search_box(T("검색", "Search"))
        self.hidden_too = QCheckBox(T("숨긴 항목도 보기", "Show hidden"))
        self.table = Table(cols + [("active", T("사용 중", "Active"), "yes")], multi=table == "items")
        self.table.opened.connect(self.modify)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(12)
        lay.addLayout(hbox(self.find, self.hidden_too, None))
        lay.addLayout(hbox(button(form_title(table, True), self.new, True), button(T("수정", "Edit"), self.modify),
                           button(T("삭제", "Delete"), self.remove), *extra, None))
        lay.addWidget(self.table, 1)
        self.find.textChanged.connect(self.refresh)
        self.hidden_too.toggled.connect(self.refresh)

    def refresh(self, *_):
        keys = [c[0] for c in self.table.cols]
        rows = [r for r in self.page.store.rows(self.sql) if (r["active"] or self.hidden_too.isChecked()) and matches(r, self.find.text(), keys)]
        for r in rows:
            r["_dim"] = not r["active"]
        self.table.set_rows(rows)

    def form(self, rec=None):
        s = self.page.store
        return ItemForm(self, s, rec) if self.kind == "items" else RecordForm(self, s, self.kind, rec)

    def new(self):
        self.page.edit(self.form)

    def modify(self, *_):
        r = self.page.need(self.table.current())
        if r:
            self.page.edit(lambda: self.form(self.page.store.row(f"SELECT * FROM {self.kind} WHERE id=?", (r["id"],))))

    @guarded
    def remove(self):
        r = self.page.need(self.table.current())
        if not r or not self.page.win.ensure_edit():
            return
        used = self.page.store.in_use(self.kind, r["id"])
        text = T(f"'{r['name']}'은(는) 기록에 쓰이고 있어 지우지 않고 목록에서 숨깁니다. 계속할까요?",
                 f"'{r['name']}' is used in records, so it will be hidden instead of deleted. Continue?") if used else \
            T(f"'{r['name']}'을(를) 삭제할까요?", f"Delete '{r['name']}'?")
        if ask(self, T("삭제", "Delete"), text, T("숨기기", "Hide") if used else T("삭제", "Delete")):
            self.page.store.remove(self.kind, r["id"])
            self.page.win.changed()


class Catalog(Page):
    title = ("아이템 · 벤더 · 파트", "Items, vendors, parts")

    def __init__(self, win):
        super().__init__(win)
        name = lambda ko, en: ("name", T(ko, en), "text")  # noqa: E731
        items = MasterTab(self, "items", [
            name("아이템", "Item"), ("item_no", "Item #", "text"), ("vendor_name", T("벤더", "Vendor"), "text"), ("catalog_no", "Catalog #", "text"),
            ("part_name", T("파트", "Part"), "text"), ("storage_name", T("보관", "Storage"), "text"), ("unit", T("단위", "Unit"), "text"),
            ("qc_required", T("QC 필요", "QC needed"), "yes"), ("min_stock", T("최소 재고", "Minimum"), "num"),
            ("open_days", T("개봉 후 (일)", "After opening (days)"), "num"), ("barcode", T("바코드", "Barcode"), "text"), ("notes", T("메모", "Notes"), "text")],
            "SELECT * FROM v_items ORDER BY part_id, name", (button(T("아이템 바코드 인쇄", "Print item barcodes"), self.print),))
        vendors = MasterTab(self, "vendors", [
            name("벤더", "Vendor"), ("contact", T("담당자", "Contact"), "text"), ("phone", T("전화", "Phone"), "text"),
            ("email", T("이메일", "Email"), "text"), ("website", T("웹사이트", "Website"), "text"), ("doc_url", T("QC 문서 주소", "QC document address"), "text"),
            ("account_no", T("고객 번호", "Account no."), "text"), ("n", T("아이템 수", "Items"), "num"), ("notes", T("메모", "Notes"), "text")],
            "SELECT v.*, (SELECT COUNT(*) FROM items WHERE vendor_id=v.id) n FROM vendors v ORDER BY name")
        parts = MasterTab(self, "parts", [name("파트", "Part"), ("n", T("아이템 수", "Items"), "num")],
                          "SELECT p.*, (SELECT COUNT(*) FROM items WHERE part_id=p.id) n FROM parts p ORDER BY id")
        storage = MasterTab(self, "storage", [name("보관 장소", "Storage place"), ("n", T("아이템 수", "Items"), "num")],
                            "SELECT s.*, (SELECT COUNT(*) FROM items WHERE storage_id=s.id) n FROM storage s ORDER BY id")
        self.tabs = QTabWidget()
        for w, t in ((items, T("아이템", "Items")), (vendors, T("벤더", "Vendors")), (parts, T("파트", "Parts")),
                     (storage, T("보관 장소", "Storage"))):
            self.tabs.addTab(w, t)
        self.items = items
        self.lay.addWidget(self.tabs, 1)

    def refresh(self):
        for n in range(self.tabs.count()):
            self.tabs.widget(n).refresh()

    @guarded
    def print(self):
        rows = self.items.table.selected()
        if self.need(rows):
            LabelDialog(self, rows, "item", self.win.cfg).exec()


class Users(Page):
    title = ("사용자", "Users")

    def __init__(self, win):
        super().__init__(win)
        self.lay.addWidget(label(T("주문, 수령, QC 기록에 남길 사람입니다. 비밀번호 로그인은 없으며, 위쪽 오른편에서 지금 사용하는 사람을 고릅니다.",
                                   "People recorded on orders, receipts and QC. There is no password; choose who is using this PC at the top right."),
                                 "muted", True))
        self.tab = MasterTab(self, "users", [
            ("name", T("이름", "Name"), "text"), ("initials", T("이니셜", "Initials"), "text"), ("title", T("직책", "Title"), "text"),
            ("part_name", T("담당 파트", "Part"), "text"), ("email", T("이메일", "Email"), "text"), ("phone", T("전화", "Phone"), "text")],
            "SELECT u.*, p.name part_name FROM users u LEFT JOIN parts p ON p.id=u.part_id ORDER BY u.name")
        self.lay.addWidget(self.tab, 1)

    def refresh(self):
        self.tab.refresh()


class Reports(Page):
    title = ("보고서", "Reports")

    def __init__(self, win):
        super().__init__(win)
        self.list = QListWidget()
        self.list.setFixedWidth(210)
        for n, (_, t, *_) in enumerate(reports.REPORTS):
            self.list.addItem(T(*t))
            self.list.item(n).setSizeHint(QSize(180, 38))
        today = QDate.currentDate()
        self.start, self.end = QDateEdit(calendarPopup=True), QDateEdit(calendarPopup=True)
        for w, d in ((self.start, today.addMonths(-5).addDays(1 - today.addMonths(-5).day())), (self.end, today)):
            w.setDisplayFormat("yyyy-MM-dd")
            w.setDate(d)
        self.part = QComboBox()
        self.head, self.sub = label("", "h2"), label("", "muted", True)
        self.chart = ChartView()
        self.holder = QVBoxLayout()
        self.table = None
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addLayout(hbox(label(T("기간", "Period")), self.start, label("~"), self.end, label(T("파트", "Part")), self.part, None))
        right.addLayout(hbox(self.head, None, button("Excel", self.excel), button("PDF", self.pdf),
                             button(T("인쇄", "Print"), self.print)))
        right.addWidget(self.sub)
        right.addWidget(self.chart, 3)
        right.addLayout(self.holder, 2)
        body = hbox(self.list, spacing=16)
        body.addLayout(right, 1)
        self.lay.addLayout(body, 1)
        self.list.setCurrentRow(0)
        self.list.currentRowChanged.connect(self.refresh)
        self.part.currentIndexChanged.connect(self.refresh)
        self.start.dateChanged.connect(self.refresh)
        self.end.dateChanged.connect(self.refresh)
        self.data = None

    def refresh(self, *_):
        cur = self.part.currentData()
        parts = [(None, T("전체 파트", "All parts"))] + [(p["id"], p["name"]) for p in choices(self.store, "parts")]
        if parts != [(self.part.itemData(n), self.part.itemText(n)) for n in range(self.part.count())]:
            self.part.blockSignals(True)
            self.part.clear()
            for pid, n in parts:
                self.part.addItem(n, pid)
            self.part.setCurrentIndex(max(0, self.part.findData(cur)))
            self.part.blockSignals(False)
        key, *_, dated = reports.REPORTS[self.list.currentRow()]
        self.start.setEnabled(dated)
        self.end.setEnabled(dated)
        a, b = self.start.date().toPython(), self.end.date().toPython()
        self.data = d = reports.build(self.store, key, min(a, b), max(a, b), self.part.currentData())
        self.head.setText(d["title"])
        extra = d["chart"].get("total", 0) - len(d["chart"]["categories"])
        self.sub.setText(d["subtitle"] + (T(f" · 그래프는 상위 {len(d['chart']['categories'])}개", f" · chart shows the top {len(d['chart']['categories'])}")
                                          if extra > 0 else ""))
        self.chart.set_chart(d["chart"])
        if self.table:
            self.holder.removeWidget(self.table)
            self.table.hide()
            self.table.deleteLater()
        kinds = ["num" if d["rows"] and all(isinstance(r[n], (int, float, type(None))) for r in d["rows"]) else "text"
                 for n in range(len(d["header"]))]
        self.table = Table([(str(n), h, k) for n, (h, k) in enumerate(zip(d["header"], kinds))])
        self.table.setMinimumHeight(170)
        self.table.set_rows([{str(n): v for n, v in enumerate(r)} for r in d["rows"]])
        self.holder.addWidget(self.table)

    def path(self, ext, kind):
        return QFileDialog.getSaveFileName(self, T("보고서 저장", "Save report"), str(
            self.win.cfg.local("Reports") / f"{self.data['key']}_{date.today()}.{ext}"), kind)[0]

    @guarded
    def excel(self):
        path = self.path("xlsx", "Excel (*.xlsx)")
        if path:
            save_table(path, self.data["title"], self.data["header"], self.data["rows"], self.data["chart"])
            self.win.say(T(f"저장했습니다: {path}", f"Saved: {path}"))

    @guarded
    def pdf(self):
        path = self.path("pdf", "PDF (*.pdf)")
        if path:
            pr = QPrinter(QPrinter.HighResolution)
            pr.setOutputFormat(QPrinter.PdfFormat)
            pr.setOutputFileName(path)
            pr.setPageSize(QPageSize(QPageSize.Letter))
            print_report(pr, self.data)
            self.win.say(T(f"저장했습니다: {path}", f"Saved: {path}"))

    @guarded
    def print(self):
        pr = QPrinter(QPrinter.HighResolution)
        if QPrintDialog(pr, self).exec() == QDialog.Accepted:
            print_report(pr, self.data)


def print_report(printer, d):
    """Title, chart, then the full table over as many landscape pages as needed."""
    printer.setPageOrientation(QPageLayout.Landscape)
    p = QPainter()
    if not p.begin(printer):
        raise OSError(T("PDF 또는 프린터를 시작할 수 없습니다. 파일이 열려 있는지 확인하세요.",
                        "Could not start the PDF or printer. Check that the file is not open."))
    p.setRenderHint(QPainter.Antialiasing)
    W, H = printer.pageRect(QPrinter.DevicePixel).width(), printer.pageRect(QPrinter.DevicePixel).height()
    base = QFont(p.font())

    def use(size, bold=False):
        f = QFont(base)
        f.setPointSizeF(size)
        f.setBold(bold)
        p.setFont(f)
        return QFontMetricsF(f, printer)

    fm = use(16, True)
    p.setPen(QColor(INK))
    p.drawText(0, int(fm.ascent()), d["title"])
    y = fm.height() * 1.1
    fm = use(9)
    p.setPen(QColor(MUTED))
    p.drawText(0, int(y + fm.ascent()), d["subtitle"])
    y += fm.height() * 2
    draw_chart(p, QRectF(0, y, W, H - y - fm.height()), d["chart"])
    fm = use(8.5)
    h = fm.height() * 1.6
    text = [[reports.cell_text(v) for v in r] for r in d["rows"]]
    need = [max([fm.horizontalAdvance(c) for c in [d["header"][n], *(r[n] for r in text)]]) + h * .8 for n in range(len(d["header"]))]
    k = min(1.0, W / sum(need))
    xs = [sum(need[:n]) * k for n in range(len(need) + 1)]

    def line(cells, bold):
        nonlocal y
        m = use(8.5, bold)
        p.setPen(QColor(INK))
        for n, c in enumerate(cells):
            p.drawText(QRectF(xs[n], y, xs[n + 1] - xs[n] - h * .3, h), Qt.AlignVCenter | Qt.AlignLeft,
                       m.elidedText(c, Qt.ElideRight, xs[n + 1] - xs[n] - h * .3))
        y += h
        p.setPen(QColor(LINE))
        p.drawLine(0, int(y), int(W), int(y))

    y = H
    for r in text:
        if y + h > H:
            printer.newPage()
            y = 0
            line(d["header"], True)
        line(r, False)
    p.end()


class Data(Page):
    title = ("데이터 관리", "Data")

    def __init__(self, win):
        super().__init__(win)
        self.tabs = QTabWidget()
        share = QWidget()
        lay = QVBoxLayout(share)
        lay.setContentsMargins(0, 16, 0, 0)
        lay.setSpacing(12)
        for w in (label(T("전체 데이터 내보내기", "Export all data"), "h2"),
                  label(T("파트, 벤더, 사용자, 아이템, 주문, 수령, 입출고 기록을 한 파일로 만듭니다. Access 파일(.mdb)은 Office가 없어도 만들 수 있습니다.",
                          "Puts parts, vendors, users, items, orders, receipts and stock history in one file. Access files (.mdb) do not need Office."),
                        "muted", True)):
            lay.addWidget(w)
        self.acc = button("Access", lambda: self.export("mdb"))
        self.acc.setEnabled(exchange.access_available())
        lay.addLayout(hbox(button("Excel", lambda: self.export("xlsx"), True), button("XML", lambda: self.export("xml")), self.acc, None))
        lay.addSpacing(14)
        lay.addWidget(label(T("파일에서 가져오기", "Import from a file"), "h2"))
        lay.addWidget(label(T("Excel, XML, Access 파일을 읽습니다. 먼저 미리보기로 몇 건이 추가되는지 확인한 뒤 저장합니다. 이미 있는 주문과 수령 기록은 다시 넣지 않습니다.",
                              "Reads Excel, XML and Access files. You see a preview before anything is saved. Orders and receipts already present are skipped."),
                            "muted", True))
        lay.addLayout(hbox(button(T("파일 선택", "Choose file"), self.import_file, True),
                           button(T("빈 Excel 양식 저장", "Save a blank Excel form"), lambda: self.export("xlsx", True)), None))
        lay.addStretch(1)
        self.tabs.addTab(share, T("내보내기 / 가져오기", "Export / import"))

        back = QWidget()
        lay = QVBoxLayout(back)
        lay.setContentsMargins(0, 16, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(label(T("편집을 시작하는 날마다 공유 폴더의 backups에 자동 백업하고 최근 30개를 보관합니다.",
                              "A backup is made in the shared 'backups' folder on each day someone edits. The last 30 are kept."), "muted", True))
        lay.addLayout(hbox(button(T("지금 백업", "Back up now"), self.backup, True), button(T("선택한 백업으로 복원", "Restore selected"), self.restore), None))
        self.backups = Table([("name", T("파일", "File"), "text"), ("when", T("만든 시각", "Created"), "text"), ("size", T("크기 (KB)", "Size (KB)"), "num")])
        lay.addWidget(self.backups, 1)
        self.tabs.addTab(back, T("백업 / 복원", "Backups"))

        hist = QWidget()
        lay = QVBoxLayout(hist)
        lay.setContentsMargins(0, 16, 0, 0)
        self.find = search_box(T("사람, 아이템, 바코드 검색", "Search person, item, barcode"))
        self.audit = Table([("ts", T("일시", "When"), "text"), ("user", T("사용자", "User"), "text"), ("pc", "PC", "text"),
                            ("action", T("작업", "Action"), "text"), ("detail", T("내용", "Details"), "text")])
        self.find.textChanged.connect(self.load_audit)
        lay.addLayout(hbox(self.find, None, button(T("표 내보내기", "Export table"), lambda: self.export_table(self.audit, "History"))))
        lay.addWidget(self.audit, 1)
        self.tabs.addTab(hist, T("변경 기록", "Change history"))
        self.lay.addWidget(self.tabs, 1)

    def refresh(self):
        rows = []
        try:
            for f in self.store.backup_dir().glob("*.db"):
                st = f.stat()
                rows.append({"name": f.name, "path": f, "when": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"), "size": round(st.st_size / 1024)})
        except OSError:
            pass
        self.backups.set_rows(sorted(rows, key=lambda r: r["when"], reverse=True))
        self.load_audit()

    def load_audit(self, *_):
        words = self.find.text().split()
        sql = "SELECT * FROM audit" + (" WHERE " + " AND ".join(["(user||' '||action||' '||detail||' '||pc) LIKE ?"] * len(words)) if words else "")
        self.audit.set_rows(self.store.rows(sql + " ORDER BY id DESC LIMIT 2000", [f"%{w}%" for w in words]))

    @guarded
    def export(self, fmt, empty=False):
        name = "HLA_import_form" if empty else f"HLA_Lab_Aid_{date.today()}"
        path, _ = QFileDialog.getSaveFileName(self, T("내보내기", "Export"), str(self.win.cfg.local("Exports") / f"{name}.{fmt}"), exchange.FILE_FILTER[fmt])
        if path:
            if not Path(path).suffix:
                path += f".{fmt}"
            with self.win.busy():
                exchange.export(self.store, path, empty)
            self.win.say(T(f"저장했습니다: {path}", f"Saved: {path}"))

    @guarded
    def import_file(self):
        if not self.win.ensure_edit():
            return
        path, _ = QFileDialog.getOpenFileName(self, T("가져올 파일", "File to import"), self.win.cfg["local_dir"],
                                              T("데이터 파일", "Data files") + " (*.xlsx *.xlsm *.xml *.mdb *.accdb)")
        if not path:
            return
        with self.win.busy():
            tables = exchange.read_file(path)
            plan = exchange.import_data(self.store, tables)
        lines = [T(f"{t}: 추가 {r['added']}, 수정 {r['updated']}, 이미 있음 {r['same']}, 오류 {len(r['errors'])}",
                   f"{t}: {r['added']} new, {r['updated']} updated, {r['same']} already present, {len(r['errors'])} errors") for t, r in plan.items()]
        errors = [T(f"{t} {n}행: {e}", f"{t} row {n}: {e}") for t, r in plan.items() for n, e in r["errors"]]
        text = "\n".join(lines) + ("\n\n" + T("오류가 있는 행은 건너뜁니다:", "Rows with errors will be skipped:") + "\n" + "\n".join(errors[:12])
                                   + ("\n…" if len(errors) > 12 else "") if errors else "")
        if not sum(r["added"] + r["updated"] for r in plan.values()):
            QMessageBox.information(self, T("가져오기", "Import"), text + "\n\n" + T("추가하거나 바꿀 내용이 없습니다.", "Nothing to add or change."))
        elif ask(self, T("가져오기 미리보기", "Import preview"), text, T("가져오기", "Import")):
            self.store.backup_to(self.store.backup_dir() / f"{self.store.path.stem}_before-import_{datetime.now():%Y%m%d-%H%M%S}.db")
            exchange.import_data(self.store, tables, True)
            self.win.changed()

    @guarded
    def backup(self):
        f = self.store.backup_to(self.store.backup_dir() / f"{self.store.path.stem}_manual_{datetime.now():%Y%m%d-%H%M%S}.db")
        self.refresh()
        self.win.say(T(f"백업했습니다: {f.name}", f"Backed up: {f.name}"))

    @guarded
    def restore(self):
        r = self.need(self.backups.current())
        if r and self.win.ensure_edit() and ask(self, T("복원", "Restore"), T(
                f"모든 데이터를 {r['when']} 백업으로 바꿉니다. 그 뒤에 입력한 내용은 화면에서 사라집니다.\n현재 데이터는 먼저 따로 백업합니다.",
                f"Everything goes back to the backup from {r['when']}. Later entries disappear.\nThe current data is backed up first."), T("복원", "Restore")):
            self.store.restore_from(r["path"])
            self.win.changed()


class Settings(Page):
    title = ("설정", "Settings")

    def __init__(self, win):
        super().__init__(win)
        cfg = win.cfg
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(14)
        self.local, self.shared = QLineEdit(cfg["local_dir"]), QLineEdit(cfg["shared_dir"])
        self.lang = QComboBox()
        self.lang.addItem("한국어", "ko")
        self.lang.addItem("English", "en")
        self.lang.setCurrentIndex(self.lang.findData(cfg["lang"] or "ko"))
        self.idle = QSpinBox(minimum=0, maximum=240, value=cfg["idle_minutes"], suffix=T(" 분", " min"))
        self.days = QSpinBox(minimum=1, maximum=365, value=cfg["expiry_days"], suffix=T(" 일", " days"))
        self.pub = {k: QCheckBox(t) for k, t in (("xlsx", "Excel"), ("xml", "XML"), ("mdb", "Access"))}
        for k, w in self.pub.items():
            w.setChecked(k in cfg["publish"])
        self.pub["mdb"].setEnabled(exchange.access_available())
        rows = [
            (T("기본 파일 폴더", "Local folder"), hbox(self.local, button(T("찾아보기", "Browse"), lambda: self.browse(self.local))),
             T("이 PC에서 만든 보고서, 라벨, 내보낸 파일을 저장합니다.", "Reports, labels and exports made on this PC.")),
            (T("공유 폴더", "Shared folder"), hbox(self.shared, button(T("찾아보기", "Browse"), lambda: self.browse(self.shared))),
             T("모든 PC에서 같은 폴더를 지정하세요. 예: \\\\서버\\HLA\\LabAid", "Choose the same folder on every PC, e.g. \\\\server\\HLA\\LabAid")),
            (T("공유 폴더에 자동 사본", "Automatic copy in the shared folder"), hbox(*self.pub.values(), None),
             T("편집을 끝낼 때 exports 폴더에 최신 사본을 만듭니다. 사본을 고쳐도 원본은 바뀌지 않습니다.",
               "Written to 'exports' when editing ends. Changing the copy does not change the data.")),
            (T("자동으로 편집 종료", "Stop editing when idle"), hbox(self.idle, None),
             T("자리를 비워도 다른 사람이 편집할 수 있게 합니다. 0이면 끕니다.", "Lets others edit if you walk away. 0 turns this off.")),
            (T("만료 임박 기준", "Expiration warning"), hbox(self.days, None), T("유효기간이 이 기간 안이면 알립니다.", "Warn when a lot expires within this time.")),
            (T("언어", "Language"), hbox(self.lang, None), "")]
        for n, (t, w, hint) in enumerate(rows):
            grid.addWidget(label(t, "h2"), n * 2, 0)
            grid.addLayout(w, n * 2, 1)
            if hint:
                grid.addWidget(label(hint, "muted", True), n * 2 + 1, 1)
        grid.setColumnStretch(1, 1)
        self.lay.addLayout(grid)
        self.lay.addLayout(hbox(button(T("설정 저장", "Save settings"), self.save, True), None))
        from .. import __version__
        self.lay.addStretch(1)
        self.lay.addWidget(label(f"HLA Lab Work Aid {__version__}", "muted"))

    def browse(self, box):
        d = QFileDialog.getExistingDirectory(self, T("폴더 선택", "Choose folder"), box.text())
        if d:
            box.setText(str(Path(d)))

    @guarded
    def save(self):
        from ..db import Invalid
        cfg = self.win.cfg
        for box in (self.local, self.shared):
            if not Path(box.text().strip()).is_absolute():
                raise Invalid(T("폴더의 전체 경로를 입력하세요.", "Enter the full folder path."))
        restart = self.lang.currentData() != (cfg["lang"] or "ko") or self.shared.text().strip() != cfg["shared_dir"]
        Path(self.local.text().strip()).mkdir(parents=True, exist_ok=True)
        cfg.update(local_dir=self.local.text().strip(), lang=self.lang.currentData(),
                   idle_minutes=self.idle.value(), expiry_days=self.days.value(), publish=[k for k, w in self.pub.items() if w.isChecked()])
        if not self.win.demo:
            if self.shared.text().strip() != cfg["shared_dir"]:
                cfg.update(user_id=None, user_name="")  # user numbers belong to one shared file
            cfg["shared_dir"] = self.shared.text().strip()
        cfg.save()
        self.win.say(T("설정을 저장했습니다.", "Settings saved."))
        if restart:
            self.win.reopen()


__all__ = ["Home", "Orders", "Received", "Stock", "Catalog", "Users", "Reports", "Data", "Settings", "LotCard", "explain", "fmt_qty"]
