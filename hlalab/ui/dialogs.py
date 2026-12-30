"""Data entry windows."""
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLineEdit, QPlainTextEdit, QSpinBox, QTabWidget, QVBoxLayout

from ..db import Invalid, fmt_qty, today
from ..docs import SITES
from ..i18n import T, status_label
from .labels import LabelDialog
from .lotdocs import DocsPanel
from .widgets import DateBox, Form, Pick, Table, ask, button, flow, guarded, hbox, label, qty_box


def choices(store, table, keep=None):
    """Active entries, plus the one already used by the record being edited."""
    return store.rows(f"SELECT id, name FROM {table} WHERE active=1 OR id=? ORDER BY "
                      + ("id" if table in ("parts", "storage") else "name COLLATE NOCASE"), (keep,))


def item_choices(store, keep=None):
    return store.rows("SELECT id, name || '  [' || vendor_name || ' ' || catalog_no || COALESCE(' · #' || item_no, '') || ']' name FROM v_items "
                      "WHERE active=1 OR id=? ORDER BY name COLLATE NOCASE", (keep,))


def notes_box(text):
    w = QPlainTextEdit(text or "")
    w.setFixedHeight(64)
    w.setTabChangesFocus(True)
    return w


FIELDS = {
    "vendors": [("name", "벤더 이름", "Vendor name"), ("contact", "담당자", "Contact"), ("phone", "전화", "Phone"),
                ("email", "이메일", "Email"), ("website", "웹사이트", "Website"),
                ("doc_url", "QC 문서 주소", "QC document address"), ("account_no", "고객 번호", "Account no."),
                ("notes", "메모", "Notes")],
    "users": [("name", "이름", "Name"), ("initials", "이니셜", "Initials"), ("title", "직책", "Title"),
              ("email", "이메일", "Email"), ("phone", "전화", "Phone")],
    "parts": [("name", "파트 이름", "Part name")],
    "storage": [("name", "보관 장소", "Storage place")],
}
TITLES = {"vendors": ("벤더", "vendor"), "users": ("사용자", "user"), "parts": ("파트", "part"),
          "storage": ("보관 장소", "storage place"), "items": ("아이템", "item")}


def form_title(table, new):
    ko, en = TITLES[table]
    return T(f"새 {ko}" if new else f"{ko} 수정", f"New {en}" if new else f"Edit {en}")


class RecordForm(Form):
    """Vendor, user, part or storage place."""

    def __init__(self, parent, store, table, rec=None):
        super().__init__(parent, form_title(table, not rec))
        self.store, self.table, self.rec, self.saved_id = store, table, rec, None
        rec = rec or {}
        self.w = {}
        for key, ko, en in FIELDS[table]:
            w = notes_box(rec.get(key)) if key == "notes" else QLineEdit(rec.get(key) or "")
            if key == "doc_url":
                w = QComboBox(editable=True)
                for s in SITES:
                    w.addItem(s[3])
                w.setCurrentText(rec.get(key) or "")
                w.lineEdit().setPlaceholderText(T("비워 두면 알려진 벤더는 자동으로 찾습니다", "Leave empty: known vendors are found by name"))
                w.setToolTip(T("주소에 {lot}과 {catalog}를 넣으면 그 자리에 번호가 들어갑니다", "{lot} and {catalog} in the address are replaced with the numbers"))
                w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.w[key] = self.add(T(ko, en) + (" *" if key == "name" else ""), w)
        self.part = None
        if table == "users":
            self.part = self.add(T("담당 파트", "Part"), Pick(choices(store, "parts", rec.get("part_id")), rec.get("part_id"), "-"))
        self.active = QCheckBox(T("사용 중 (끄면 선택 목록에서 숨김)", "Active (turn off to hide from lists)"))
        self.active.setChecked(bool(rec.get("active", 1)))
        if rec:
            self.add("", self.active)

    def save(self):
        d = {k: (w.toPlainText() if isinstance(w, QPlainTextEdit) else w.currentText() if isinstance(w, QComboBox) else w.text()) for k, w in self.w.items()}
        d["active"] = int(self.active.isChecked())
        if self.part:
            d["part_id"] = self.part.value()
        self.saved_id = self.store.save(self.table, d, self.rec and self.rec["id"])


class ItemForm(Form):
    def __init__(self, parent, store, rec=None, part_id=None):
        super().__init__(parent, form_title("items", not rec))
        self.store, self.rec, self.saved_id = store, rec, None
        r = rec or {}
        self.name = self.add(T("아이템 이름 *", "Item name *"), QLineEdit(r.get("name") or ""))
        self.vendor = Pick(choices(store, "vendors", r.get("vendor_id")), r.get("vendor_id"))
        self.form.addRow(T("벤더 *", "Vendor *"), hbox(self.vendor, button(T("새 벤더", "New vendor"), self.new_vendor)))
        self.vendor.setSizePolicy(self.name.sizePolicy())
        self.cat = self.add("Catalog # *", QLineEdit(r.get("catalog_no") or ""))
        self.item_no = self.add("Item #", QLineEdit(r.get("item_no") or ""))
        self.item_no.setPlaceholderText(T("Billing 부서 번호. 등록 전이면 비워 두세요", "From the billing department. Leave empty if not registered"))
        self.part = self.add(T("파트 *", "Part *"), Pick(choices(store, "parts", r.get("part_id")), r.get("part_id") or part_id))
        self.storage = self.add(T("보관 장소 *", "Storage *"), Pick(choices(store, "storage", r.get("storage_id")), r.get("storage_id")))
        self.unit = self.add(T("단위", "Unit"), QComboBox(editable=True))
        self.unit.addItems(["ea", "kit", "box", "vial", "tube", "bottle", "pack"])
        self.unit.setCurrentText(r.get("unit") or "ea")
        self.minimum = self.add(T("최소 재고 (이하이면 부족 알림)", "Minimum stock (alert at or below)"), qty_box(r.get("min_stock", 0)))
        self.open_days = QSpinBox(minimum=0, maximum=3650, value=int(r.get("open_days") or 0), suffix=T(" 일", " days"))
        self.open_days.setSpecialValueText(T("제한 없음", "No limit"))
        self.add(T("개봉 후 사용 기한", "Usable after opening"), self.open_days)
        self.qc = QCheckBox(T("받을 때마다 QC 필요 (새 Lot, 새 배송)", "QC needed for every new lot or shipment"))
        self.qc.setChecked(bool(r.get("qc_required")))
        self.add("QC", self.qc)
        self.qc_form = self.add(T("QC 양식", "QC form"), Pick(choices(store, "qc_forms", r.get("qc_form_id")), r.get("qc_form_id"), "-"))
        self.notes = self.add(T("메모", "Notes"), notes_box(r.get("notes")))
        self.active = QCheckBox(T("사용 중 (끄면 선택 목록에서 숨김)", "Active (turn off to hide from lists)"))
        self.active.setChecked(bool(r.get("active", 1)))
        if rec:
            self.add("", self.active)

    def new_vendor(self):
        f = RecordForm(self, self.store, "vendors")
        if f.exec():
            self.vendor.load(choices(self.store, "vendors"), f.saved_id)

    def save(self):
        self.saved_id = self.store.save("items", {
            "name": self.name.text(), "vendor_id": self.vendor.value(), "catalog_no": self.cat.text(),
            "item_no": self.item_no.text(),
            "part_id": self.part.value(), "storage_id": self.storage.value(), "unit": self.unit.currentText(),
            "min_stock": self.minimum.value(), "open_days": self.open_days.value() or None, "qc_required": int(self.qc.isChecked()),
            "qc_form_id": self.qc_form.value(), "notes": self.notes.toPlainText(), "active": int(self.active.isChecked())}, self.rec and self.rec["id"])


class OrderForm(Form):
    def __init__(self, parent, store, rec=None, item_id=None):
        super().__init__(parent, T("주문 수정", "Edit order") if rec else T("새 주문", "New order"))
        self.store, self.rec, self.added = store, rec, 0
        r = rec or {}
        self.no = self.add(T("주문 번호 *", "Order number *"), QLineEdit(r.get("order_no") or store.next_order_no()))
        self.item = Pick(item_choices(store, r.get("item_id")), r.get("item_id") or item_id)
        self.setMinimumWidth(640)
        self.form.addRow(T("아이템 *", "Item *"), hbox(self.item, button(T("새 아이템", "New item"), self.new_item)))
        self.info = self.add("", label("", "muted", True))
        self.qty = self.add(T("주문 수량 *", "Ordered qty *"), qty_box(r.get("qty", 1)))
        self.part = self.add(T("파트 *", "Part *"), Pick(choices(store, "parts", r.get("part_id")), r.get("part_id")))
        self.day = self.add(T("주문일 *", "Ordered date *"), DateBox(r.get("order_date") or today()))
        self.by = self.add(T("주문자", "Ordered by"), Pick(choices(store, "users", r.get("ordered_by")),
                                                        r.get("ordered_by") if rec else store.actor_id, "-"))
        self.notes = self.add(T("메모", "Notes"), notes_box(r.get("notes")))
        self.item.currentIndexChanged.connect(self.show_item)
        self.show_item(keep_part=bool(rec))
        if not rec:
            more = button(T("저장 후 계속 추가", "Save and add another"), self.save_more)
            self.buttons.addButton(more, self.buttons.ButtonRole.ActionRole)

    def show_item(self, _=0, keep_part=False):
        i = self.store.item(self.item.currentData()) if self.item.currentData() else None
        if not i:
            self.info.setText(T("이름, 벤더, Catalog #, Item #로 찾을 수 있습니다.", "Search by name, vendor, catalog # or item #."))
            return
        no = f"Item # {i['item_no']}" if i["item_no"] else T("Item # 없음", "No item #")
        self.info.setText(f"{no} · {i['vendor_name']} · {i['catalog_no']} · {i['storage_name']} · "
                          + T(f"현재 {fmt_qty(i['stock'])} {i['unit']}, 주문 중 {fmt_qty(i['on_order'])}",
                              f"{fmt_qty(i['stock'])} {i['unit']} in stock, {fmt_qty(i['on_order'])} on order"))
        if not keep_part:
            self.part.set_value(i["part_id"])

    def new_item(self):
        f = ItemForm(self, self.store)
        if f.exec():
            self.item.load(item_choices(self.store), f.saved_id)

    def save(self):
        self.store.save_order({"order_no": self.no.text(), "item_id": self.item.value(), "qty": self.qty.value(),
                               "part_id": self.part.value(), "order_date": self.day.value(), "ordered_by": self.by.value(),
                               "notes": self.notes.toPlainText()}, self.rec and self.rec["id"])
        self.added += 1

    def save_more(self):
        if self.try_save():
            self.item.set_value(None)
            self.qty.setValue(1)
            self.notes.clear()
            self.info.setText(T(f"{self.added}건 저장했습니다. 같은 주문 번호로 다음 아이템을 고르세요.",
                                f"{self.added} saved. Choose the next item for the same order number."))
            self.item.setFocus()


class ReceiveForm(Form):
    """Delivery against an order, or without one (order=None)."""

    def __init__(self, parent, store, order=None):
        super().__init__(parent, T("수령 등록", "Receive items"), T("저장하고 바코드 만들기", "Save and create barcode"))
        self.store, self.order, self.ids = store, order, []
        if order:
            self.item = None
            self.left = max(0, order["qty"] - order["qty_received"])
            self.outer.insertWidget(0, label(order["item_name"], "h2", True))
            self.outer.insertWidget(1, label(T(
                f"{order['order_no']} · 주문 {fmt_qty(order['qty'])} {order['unit']} · 이미 받은 수량 {fmt_qty(order['qty_received'])}",
                f"{order['order_no']} · ordered {fmt_qty(order['qty'])} {order['unit']} · already received {fmt_qty(order['qty_received'])}"),
                "muted", True))
        else:
            self.left = 1
            self.item = self.add(T("아이템 *", "Item *"), Pick(item_choices(store)))
            self.item.currentIndexChanged.connect(self.defaults)
        self.qty = self.add(T("받은 수량 *", "Received qty *"), qty_box(self.left or 1))
        self.day = self.add(T("수령일 *", "Received date *"), DateBox(today()))
        self.lot = self.add("Lot #", QLineEdit())
        self.new_lot = self.add("", label("", "muted", True))
        self.lot.textChanged.connect(self.check_lot)
        self.exp = self.add(T("유효기간 (없으면 랩에서 정한 날짜)", "Expiration (or date set by the lab)"), DateBox(None, True))
        self.storage = self.add(T("보관 장소 *", "Storage *"), Pick(choices(store, "storage")))
        self.qc = QCheckBox(T("QC 필요", "QC needed"))
        self.add("QC", self.qc)
        self.by = self.add(T("받은 사람", "Received by"), Pick(choices(store, "users"), store.actor_id, "-"))
        self.each = QCheckBox(T("낱개마다 다른 바코드 만들기", "Create a separate barcode for every unit"))
        self.add(T("바코드", "Barcode"), self.each)
        self.notes = self.add(T("메모", "Notes"), notes_box(""))
        self.defaults()

    def defaults(self, *_):
        iid = self.order["item_id"] if self.order else self.item.currentData()
        i = self.store.item(iid) if iid else None
        if i:
            self.storage.set_value(i["storage_id"])
            self.qc.setChecked(bool(i["qc_required"]))
        self.check_lot()

    def check_lot(self, *_):
        iid = self.order["item_id"] if self.order else self.item.currentData()
        new = iid and self.store.is_new_lot(iid, self.lot.text().strip())
        self.new_lot.setText(T("처음 받는 Lot입니다. 사용 전에 QC가 필요한지 확인하세요.",
                               "First time this lot is received. Check whether it needs QC before use.") if new else "")
        self.form.setRowVisible(self.new_lot, bool(new))

    def save(self):
        exp, day = self.exp.value(), self.day.value()
        if self.order and self.qty.value() > self.left and not ask(self, T("수량 확인", "Check quantity"), T(
                f"남은 주문 수량({fmt_qty(self.left)})보다 많이 받았습니다. 그대로 저장할까요?",
                f"This is more than the {fmt_qty(self.left)} still on order. Save anyway?")):
            return False
        if exp and exp < day and not ask(self, T("유효기간 확인", "Check expiration"), T(
                "유효기간이 수령일보다 빠릅니다. 그대로 저장할까요?", "It expired before it was received. Save anyway?")):
            return False
        d = {"qty": self.qty.value(), "received_date": day, "lot_no": self.lot.text(), "expiry": exp,
             "storage_id": self.storage.value(), "qc_required": self.qc.isChecked(), "received_by": self.by.value(),
             "notes": self.notes.toPlainText()}
        if self.item:
            d["item_id"] = self.item.value()
        self.ids = self.store.receive(d, self.order and self.order["id"], self.each.isChecked())


class LotForm(Form):
    def __init__(self, parent, store, lot):
        super().__init__(parent, T("수령 정보 수정", "Edit received item"))
        self.store, self.lot = store, lot
        self.outer.insertWidget(0, label(f"{lot['barcode']}  {lot['item_name']}", "h2", True))
        self.no = self.add("Lot #", QLineEdit(lot["lot_no"] or ""))
        self.exp = self.add(T("유효기간", "Expiration date"), DateBox(lot["expiry"], True))
        self.opened = self.add(T("개봉일", "Opened date"), DateBox(lot["opened_date"], True))
        self.day = self.add(T("수령일", "Received date"), DateBox(lot["received_date"]))
        self.part = self.add(T("파트", "Part"), Pick(choices(store, "parts", lot["part_id"]), lot["part_id"]))
        self.storage = self.add(T("보관 장소", "Storage"), Pick(choices(store, "storage", lot["storage_id"]), lot["storage_id"]))
        self.qc = QCheckBox(T("QC 필요 (바꾸면 QC 결과가 초기화됨)", "QC needed (changing this resets the result)"))
        self.qc.setChecked(bool(lot["qc_required"]))
        self.add("QC", self.qc)
        self.by = self.add(T("받은 사람", "Received by"), Pick(choices(store, "users", lot["received_by"]), lot["received_by"], "-"))
        self.notes = self.add(T("메모", "Notes"), notes_box(lot["notes"]))

    def save(self):
        part, place = self.part.value(), self.storage.value()
        if not (part and place):
            raise Invalid(T("파트와 보관 장소를 선택하세요.", "Choose a part and a storage place."))
        self.store.update_lot(self.lot["id"], {
            "lot_no": self.no.text(), "expiry": self.exp.value(), "opened_date": self.opened.value(),
            "received_date": self.day.value(), "part_id": part,
            "storage_id": place, "qc_required": self.qc.isChecked(), "received_by": self.by.value(),
            "notes": self.notes.toPlainText()})


class StockForm(Form):
    def __init__(self, parent, store, lot, kind):
        title = {"use": T("사용", "Use"), "adjust": T("수량 조정", "Adjust quantity"), "dispose": T("폐기", "Dispose")}[kind]
        super().__init__(parent, title, title)
        self.store, self.lot, self.kind = store, lot, kind
        self.outer.insertWidget(0, label(f"{lot['barcode']}  {lot['item_name']}", "h2", True))
        first = store.use_first(lot) if kind == "use" else None
        if first:
            self.outer.insertWidget(1, label(T(f"먼저 만료되는 로트가 있습니다: {first['barcode']} (Lot {first['lot_no'] or '-'}, {first['use_by']}까지)",
                                               f"Another lot expires sooner: {first['barcode']} (Lot {first['lot_no'] or '-'}, use by {first['use_by']})"), "warn", True))
        self.outer.insertWidget(1, label(f"Lot {lot['lot_no'] or '-'} · " + T("사용 기한", "use by") + f" {lot['use_by'] or '-'} · "
                                         + T(f"현재 {fmt_qty(lot['qty_current'])} {lot['unit']}",
                                             f"{fmt_qty(lot['qty_current'])} {lot['unit']} in stock"), "muted", True))
        text = {"use": T("사용 수량", "Quantity used"), "adjust": T("실제로 센 수량", "Counted quantity"),
                "dispose": T("폐기 수량", "Quantity disposed")}[kind]
        self.qty = self.add(text, qty_box(min(1, lot["qty_current"]) if kind == "use" else lot["qty_current"]))
        self.by = self.add(T("담당자", "Person"), Pick(choices(store, "users"), store.actor_id, "-"))
        self.run = None
        if kind == "use":
            self.run = self.add(T("검사 / Run 이름", "Assay / run"), QLineEdit())
            self.run.setPlaceholderText(T("예: NGS-0115. 환자 정보는 적지 마세요", "e.g. NGS-0115. Never enter patient information"))
        self.note = self.add(T("사유 / 메모", "Reason / note"), QLineEdit())
        self.qty.setFocus()
        self.qty.selectAll()

    def save(self):
        if self.kind == "use":
            lot = self.store.lot(self.lot["id"])
            why = []
            if lot["qc_status"] in ("pending", "fail"):
                why.append(status_label(lot["qc_status"]))
            if lot["days_left"] is not None and lot["days_left"] < 0:
                why.append(T(f"사용 기한 지남 ({lot['use_by']})", f"past its use-by date ({lot['use_by']})"))
            if why and not self.note.text().strip():
                raise Invalid(T(f"이 항목은 {', '.join(why)} 상태입니다. 검사에 쓰면 안 되는지 확인하고, 사용하려면 사유를 적으세요.",
                                f"This lot is: {', '.join(why)}. Check that it may be used, and enter a reason."))
            if why and not ask(self, T("사용 전 확인", "Check before use"), T(
                    f"이 항목의 상태: {', '.join(why)}\n그래도 사용으로 기록할까요?",
                    f"This lot is: {', '.join(why)}\nRecord the use anyway?"), T("사용으로 기록", "Record use")):
                return False
        elif not self.note.text().strip():
            raise Invalid(T("사유를 입력하세요.", "Enter a reason."))
        self.store.change_stock(self.lot["id"], self.kind, self.qty.value(), self.by.value(), self.note.text(),
                                self.run.text() if self.run else None)


class QCForm(Form):
    def __init__(self, parent, store, lot):
        super().__init__(parent, T("QC 결과", "QC result"))
        self.store, self.lot = store, lot
        self.outer.insertWidget(0, label(f"{lot['barcode']}  {lot['item_name']}", "h2", True))
        self.outer.insertWidget(1, label(f"Lot {lot['lot_no'] or '-'} · EXP {lot['expiry'] or '-'}", "muted"))
        self.result = self.add(T("결과", "Result"), QComboBox())
        for k in ("pass", "fail", "pending"):
            self.result.addItem(status_label(k), k)
        self.result.setCurrentIndex(max(0, self.result.findData(lot["qc_status"])) if lot["qc_status"] != "pending" else 0)
        self.day = self.add(T("QC 날짜", "QC date"), DateBox(lot["qc_date"] or today()))
        self.by = self.add(T("담당자", "Done by"), Pick(choices(store, "users", lot["qc_by"]), lot["qc_by"] or store.actor_id, "-"))
        self.note = self.add(T("메모", "Note"), QLineEdit())

    def save(self):
        self.store.set_qc(self.lot["id"], self.result.currentData(), self.by.value(), self.day.value(), self.note.text())


class LotCard(QDialog):
    """Everything about one barcode. Opens when a label is scanned."""

    def __init__(self, win, lot_id, tab=None):
        super().__init__(win)
        self.win, self.lot_id = win, lot_id
        self.setMinimumSize(800, 640)
        self.resize(840, 700)
        self.head = label("", "title", True)
        self.sub = label("", "muted", True)
        self.body = label("", "", True)
        self.table = Table([("ts", T("일시", "When"), "text"), ("kind", T("구분", "Type"), "status"),
                            ("delta", T("변화", "Change"), "num"), ("user", T("담당자", "Person"), "text"),
                            ("run_ref", T("검사 / Run", "Assay / run"), "text"), ("note", T("메모", "Note"), "text")])
        self.b_open = button(T("개봉", "Mark opened"), self.open_unit)
        self.b_use = button(T("사용", "Use"), lambda: self.act(StockForm, "use"), True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(12)
        for w in (self.head, self.sub, self.body):
            lay.addWidget(w)
        lay.addLayout(flow(self.b_use, self.b_open, button(T("QC 양식 작성", "Fill in QC form"), self.fill),
                           button(T("QC 결과", "QC result"), lambda: self.act(QCForm)),
                           button(T("수량 조정", "Adjust"), lambda: self.act(StockForm, "adjust")),
                           button(T("폐기", "Dispose"), lambda: self.act(StockForm, "dispose")),
                           button(T("정보 수정", "Edit"), lambda: self.act(LotForm)),
                           button(T("라벨 인쇄", "Print label"), self.print)))
        self.docs = DocsPanel(win, self)
        self.records = Table([("id", T("기록 번호", "Record no."), "num"), ("performed_date", T("QC 날짜", "QC date"), "text"),
                              ("result", T("판정", "Result"), "status"), ("form_name", T("양식", "Form"), "text"),
                              ("performed_name", T("수행자", "Performed by"), "text"), ("reviewed_name", T("검토자", "Reviewed by"), "text")])
        self.records.opened.connect(lambda r: self.view(r["id"]))
        self.tabs = QTabWidget()
        for w, t in ((self.table, T("입출고 기록", "Stock history")), (self.docs, ""), (self.records, "")):
            self.tabs.addTab(w, t)
        self.tabs.setCurrentIndex(1 if tab == "docs" else 0)
        lay.addWidget(self.tabs, 1)
        lay.addLayout(hbox(None, button(T("닫기", "Close"), self.accept)))
        self.load()

    def load(self):
        lot = self.lot = self.win.store.lot(self.lot_id)
        if not lot:
            self.reject()
            return
        self.setWindowTitle(lot["barcode"])
        self.head.setText(lot["item_name"])
        self.sub.setText(f"{lot['barcode']} · {lot['part_name']} · {lot['vendor_name']} · Cat# {lot['catalog_no']}"
                         + (f" · Item# {lot['item_no']}" if lot["item_no"] else ""))
        left = "" if lot["days_left"] is None else T(f" ({lot['days_left']}일 남음)", f" ({lot['days_left']} days left)") \
            if lot["days_left"] >= 0 else T(" (만료됨)", " (expired)")
        rows = [(T("현재 수량", "In stock"), f"<b>{fmt_qty(lot['qty_current'])} {lot['unit']}</b> / {fmt_qty(lot['qty_received'])}"),
                ("Lot #", lot["lot_no"]), (T("유효기간", "Expires"), lot["expiry"]),
                (T("사용 기한", "Use by"), (lot["use_by"] or "-") + left + (T(f" · {lot['opened_date']} 개봉", f" · opened {lot['opened_date']}")
                                                                      if lot["opened_date"] else "")),
                (T("보관 장소", "Storage"), lot["storage_name"]),
                ("QC", status_label(lot["qc_status"]) + (f" · {lot['qc_date']} {lot['qc_by_name'] or ''}" if lot["qc_date"] else "")),
                (T("주문", "Order"), f"{lot['order_no']} · {lot['order_date']} · {lot['ordered_by_name'] or '-'}" if lot["order_no"] else None),
                (T("수령", "Received"), f"{lot['received_date']} · {lot['received_by_name'] or '-'}"), (T("메모", "Notes"), lot["notes"])]
        from html import escape
        cells = "".join(f"<tr><td style='color:#5c6b7a;padding:3px 24px 3px 0'>{k}</td><td style='padding:3px 0'>"
                        f"{v if str(v).startswith('<b>') and k == rows[0][0] else escape(str(v or '-'))}</td></tr>" for k, v in rows)
        self.body.setText(f"<table>{cells}</table>")
        self.b_use.setEnabled(lot["qty_current"] > 0)
        self.b_open.setEnabled(lot["qty_current"] > 0 and not lot["opened_date"])
        self.table.set_rows(self.win.store.rows("SELECT m.id, m.ts, m.kind, m.delta, u.name user, m.run_ref, m.note FROM moves m "
                                                "LEFT JOIN users u ON u.id=m.user_id WHERE lot_id=? ORDER BY m.id DESC", (self.lot_id,)))
        self.docs.load(lot)
        self.records.set_rows(self.win.store.rows("SELECT * FROM v_qc_records WHERE lot_id=? ORDER BY id DESC", (self.lot_id,)))
        self.tabs.setTabText(1, T("QC 문서", "QC documents") + f" ({lot['docs']})")
        self.tabs.setTabText(2, T("QC 기록", "QC records") + f" ({len(self.records.src.data_rows)})")

    def fill(self):
        if self.win.fill_qc(self.lot_id, self):
            self.load()

    def view(self, record_id):
        self.win.pages["qc"].view(record_id)
        self.load()

    def act(self, form, *args):
        if self.win.ensure_edit() and form(self, self.win.store, self.win.store.lot(self.lot_id), *args).exec():
            self.win.changed()
            self.load()

    @guarded
    def open_unit(self):
        if not self.win.ensure_edit():
            return
        sealed = self.lot["qty_current"] > 1
        if not ask(self, T("개봉", "Mark opened"), T("오늘 날짜로 개봉을 기록합니다.", "Records today as the opened date.")
                   + (T(" 1개만 새 바코드로 분리하고 나머지는 미개봉으로 둡니다.", " One unit gets its own barcode; the rest stay sealed.") if sealed else ""),
                   T("개봉 기록", "Mark opened")):
            return
        self.lot_id = self.win.store.open_unit(self.lot_id, user_id=self.win.store.actor_id)
        self.win.changed()
        self.load()
        if sealed:
            self.print()

    @guarded
    def print(self):
        LabelDialog(self, [self.lot], "lot", self.win.cfg).exec()
