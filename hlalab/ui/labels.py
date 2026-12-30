"""Barcode labels: layout, preview, PDF and printing."""
from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPageLayout, QPageSize, QPainter, QPixmap
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFileDialog, QScrollArea, QSpinBox, QVBoxLayout

from ..barcodes import code128_modules, item_payload, lot_payload, qr_matrix
from ..i18n import T
from .widgets import button, guarded, hbox, label

SIZES = {  # key: (name, label width mm, label height mm)
    "57x32": ("57 × 32 mm", 57, 32), "62x29": ("62 × 29 mm (Brother)", 62, 29), "50x25": ("50 × 25 mm", 50, 25),
    "5160": ("Avery 5160 (Letter, 30)", 66.675, 25.4),
}


def describe(rec, kind):
    no = f"Item# {rec['item_no']}" if rec["item_no"] else ""
    if kind == "item":
        return {"code": rec["barcode"], "qr": item_payload(rec), "title": rec["name"],
                "lines": [f"Cat# {rec['catalog_no']}", rec["vendor_name"], rec["storage_name"]], "bold": "", "no": no}
    exp = f"EXP {rec['expiry'] or '-'}"
    if rec["opened_date"]:
        exp = f"OPEN {rec['opened_date']}  USE BY {rec['use_by'] or '-'}"
    return {"code": rec["barcode"], "qr": lot_payload(rec), "title": rec["item_name"], "bold": exp, "no": no,
            "lines": [f"Cat# {rec['catalog_no']}  Lot {rec['lot_no'] or '-'}",
                      f"Rcv {rec['received_date']}  {rec['storage_name']}" + ("  QC" if rec["qc_required"] else "")]}


def draw_label(p, rect, d, dots_mm):
    """Draw one label. Bars sit on whole printer dots so scanners read them cleanly."""
    pad = 1.5 * dots_mm
    r = rect.adjusted(pad, pad, -pad, -pad)
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.black)

    def font(mm, bold=False):
        f = QFont(p.font())
        f.setPixelSize(max(6, round(mm * dots_mm)))
        f.setBold(bold)
        return f

    small = min(2.5, r.height() / dots_mm / 9.5)
    code_font = font(small)
    text_h = QFontMetricsF(code_font, p.device()).height()
    bar_h = r.height() * .23
    # Code 128 across the bottom, with the 10-module quiet zone each side
    bits = code128_modules(d["code"])
    unit = max(1, int(r.width() // (len(bits) + 20)))
    unit = min(unit, max(1, round(.38 * dots_mm)))
    x0 = int(r.left() + (r.width() - unit * len(bits)) / 2)
    y0 = int(r.bottom() - text_h - bar_h)
    for n, bit in enumerate(bits):
        if bit == "1":
            p.fillRect(x0 + n * unit, y0, unit, int(bar_h), Qt.black)
    p.setFont(code_font)
    p.drawText(QRectF(r.left(), r.bottom() - text_h, r.width(), text_h), Qt.AlignCenter, "   ".join(t for t in (d["code"], d["no"]) if t))

    top = QRectF(r.left(), r.top(), r.width(), y0 - r.top() - .8 * dots_mm)
    qr = qr_matrix(d["qr"])
    cell = max(1, int(min(top.height(), r.width() * .36) // (len(qr) + 2)))
    side = cell * len(qr)
    qx, qy = int(top.left() + cell), int(top.top() + max(0, (top.height() - side) / 2))
    for y, row in enumerate(qr):
        for x, on in enumerate(row):
            if on:
                p.fillRect(qx + x * cell, qy + y * cell, cell, cell, Qt.black)

    tx = qx + side + max(4 * cell, 1.5 * dots_mm)
    y = top.top()

    lines = [(d["title"], 1.2, True), *([(d["bold"], 1.2, True)] if d["bold"] else []), *((t, 1, False) for t in d["lines"])]
    height = lambda k: sum(QFontMetricsF(font(small * s * k, b), p.device()).height() for _, s, b in lines)  # noqa: E731
    fit = 1.0
    while height(fit) > top.height() and fit > .5:  # smaller text rather than a missing line
        fit -= .02
    d["_fits"] = height(fit) <= top.height()

    def line(text, f):
        nonlocal y
        fm = QFontMetricsF(f, p.device())
        p.setFont(f)
        p.drawText(QRectF(tx, y, r.right() - tx, fm.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(text, Qt.ElideRight, r.right() - tx))
        y += fm.height()

    for text, size, bold in lines:
        line(text, font(small * size * fit, bold))


def label_image(d, size="57x32", dpi=203):
    _, w, h = SIZES[size]
    k = dpi / 25.4
    img = QImage(round(w * k), round(h * k), QImage.Format_RGB32)
    img.fill(Qt.white)
    p = QPainter(img)
    draw_label(p, QRectF(img.rect()), d, k)
    p.end()
    return img


def print_labels(printer, labels, size, start=1):
    """Send label descriptions to an already chosen printer or PDF file."""
    _, w, h = SIZES[size]
    sheet = size == "5160"
    page = QPageSize(QPageSize.Letter) if sheet else QPageSize(QSizeF(w, h), QPageSize.Millimeter, f"Label {w}x{h}",
                                                              QPageSize.ExactMatch)
    printer.setFullPage(True)
    # Stated in portrait order: a wide label must not be rotated by the driver
    printer.setPageLayout(QPageLayout(page, QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    printer.setFullPage(True)
    p = QPainter()
    if not p.begin(printer):
        raise OSError(T("프린터를 시작할 수 없습니다.", "Could not start the printer."))
    k = printer.resolution() / 25.4
    for n, d in enumerate(labels):
        slot = n + (start - 1 if sheet else 0)
        if n and (slot % 30 == 0 if sheet else True):
            printer.newPage()
        x, y = ((4.76 + (slot % 30 % 3) * 69.85) * k, (12.7 + (slot % 30 // 3) * 25.4) * k) if sheet else (0, 0)
        p.save()
        draw_label(p, QRectF(x, y, w * k, h * k), d, k)
        p.restore()
    p.end()


class LabelDialog(QDialog):
    def __init__(self, parent, records, kind, cfg):
        super().__init__(parent)
        self.records, self.kind, self.cfg = records, kind, cfg
        self.setWindowTitle(T("바코드 라벨 인쇄", "Print barcode labels"))
        self.setMinimumSize(560, 480)
        self.size = QComboBox()
        for key, (name, *_), in SIZES.items():
            self.size.addItem(name, key)
        self.size.setCurrentIndex(max(0, self.size.findData(cfg["label_size"])))
        self.size.currentIndexChanged.connect(self.preview)
        self.copies = QSpinBox(minimum=1, maximum=200, value=1)
        self.copies.valueChanged.connect(self.count)
        self.per_qty = QCheckBox(T("현재 수량만큼 인쇄", "One label per unit in stock"))
        self.per_qty.setVisible(kind == "lot")
        self.per_qty.toggled.connect(self.copies.setDisabled)
        self.per_qty.toggled.connect(self.count)
        self.start = QSpinBox(minimum=1, maximum=30, value=1)
        self.start_label = label(T("시작 칸", "Start at label"))
        self.image = label("")
        self.image.setAlignment(Qt.AlignCenter)
        self.total = label("", "muted")
        area = QScrollArea(widgetResizable=True)
        area.setWidget(self.image)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addLayout(hbox(label(T("라벨 크기", "Label size")), self.size, self.start_label, self.start, None))
        lay.addLayout(hbox(label(T("항목당 매수", "Copies of each")), self.copies, self.per_qty, None))
        lay.addWidget(area, 1)
        lay.addLayout(hbox(self.total, None, button(T("닫기", "Close"), self.reject),
                           button(T("PDF로 저장", "Save as PDF"), self.pdf),
                           button(T("인쇄", "Print"), self.print, True)))
        self.preview()

    def labels(self):
        out = []
        for r in self.records:
            n = max(1, min(500, round(r["qty_current"]))) if self.per_qty.isChecked() else self.copies.value()
            out += [describe(r, self.kind)] * n
        return out

    def count(self, *_):
        self.total.setText(T(f"총 {len(self.labels())}장", f"{len(self.labels())} labels in total"))

    def preview(self, *_):
        key = self.size.currentData()
        self.start.setVisible(key == "5160")
        self.start_label.setVisible(key == "5160")
        shown = self.records[:6]
        imgs = [label_image(describe(r, self.kind), key, 203) for r in shown]
        gap = 14
        pm = QPixmap(max(i.width() for i in imgs) + 2, sum(i.height() + gap for i in imgs))
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        y = 0
        for i in imgs:
            p.drawImage(1, y + 1, i)
            p.setPen(QColor("#aab6c1"))
            p.drawRect(0, y, i.width() + 1, i.height() + 1)
            y += i.height() + gap
        p.end()
        self.image.setPixmap(pm)
        self.count()

    def _remember(self):
        self.cfg["label_size"] = self.size.currentData()
        self.cfg.save()

    @guarded
    def pdf(self):
        path, _ = QFileDialog.getSaveFileName(self, T("PDF로 저장", "Save as PDF"),
                                              str(self.cfg.local("Labels") / f"labels_{self.records[0]['barcode']}.pdf"), "PDF (*.pdf)")
        if path:
            save_pdf(path, self.labels(), self.size.currentData(), self.start.value())
            self._remember()
            self.accept()

    @guarded
    def print(self):
        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName("HLA labels")
        if QPrintDialog(printer, self).exec() == QDialog.Accepted:
            print_labels(printer, self.labels(), self.size.currentData(), self.start.value())
            self._remember()
            self.accept()


def save_pdf(path, labels, size, start=1):
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(path))
    print_labels(printer, labels, size, start)
