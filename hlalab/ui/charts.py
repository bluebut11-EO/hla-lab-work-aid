"""Small chart painter: stacked columns and horizontal bars, on screen and on paper."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath
from PySide6.QtWidgets import QToolTip, QWidget

from ..db import fmt_qty
from ..i18n import T
from .theme import INK, LINE, MUTED, SURFACE


def nice_max(v):
    if v <= 0:
        return 4, 1
    for exp in range(-2, 9):
        for step in (1, 2, 5):
            s = step * 10 ** exp
            if s >= 1 and v <= s * 5:
                n = int(-(-v // s))
                return n * s, s
    return v, v


def draw_chart(p, rect, chart):
    """Paint the chart into rect; returns [(hit rect, tooltip)]."""
    hits = []
    cats, series = chart["categories"], [s for s in chart["series"] if s["values"]]
    fm = QFontMetricsF(p.font(), p.device())
    h = fm.height()
    if not cats or not any(any(s["values"]) for s in series):
        p.setPen(QColor(MUTED))
        p.drawText(rect, Qt.AlignCenter, T("이 조건에 해당하는 데이터가 없습니다.", "No data for this selection."))
        return hits
    legend = chart.get("legend") or ([(s["name"], s["color"]) for s in series] if len(series) > 1 else [])
    top = rect.top()
    if legend:
        x = rect.left()
        for name, color in legend:
            w = fm.horizontalAdvance(name) + h * 2.1
            if x + w > rect.right() and x > rect.left():
                x, top = rect.left(), top + h * 1.5
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, top + h * .15, h * .7, h * .7), h * .15, h * .15)
            p.setPen(QColor(INK))
            p.drawText(QPointF(x + h, top + fm.ascent()), name)
            x += w
        top += h * 1.9
    body = QRectF(rect.left(), top, rect.width(), rect.bottom() - top)
    totals = [sum(s["values"][n] or 0 for s in series) for n in range(len(cats))]
    peak, step = nice_max(max(totals))
    gap = max(1.0, h / 9)
    (_columns if chart["kind"] == "columns" else _bars)(p, body, cats, series, totals, peak, step, fm, h, gap, hits)
    return hits


def _tip(cat, s, n):
    return f"{cat}\n" + (f"{s['name']}: " if s["name"] else "") + fmt_qty(s["values"][n])


def _mark(p, r, color, radius, side):
    """A bar with only its far end rounded."""
    path = QPainterPath()
    if side and radius > 0:
        rad = min(radius, r.width() / 2, r.height() / 2)
        path.addRoundedRect(r, rad, rad)
        if side == "right":
            path.addRect(QRectF(r.left(), r.top(), r.width() / 2, r.height()))
        else:
            path.addRect(QRectF(r.left(), r.center().y(), r.width(), r.height() / 2))
        path.setFillRule(Qt.WindingFill)
    else:
        path.addRect(r)
    p.fillPath(path.simplified(), QColor(color))


def _columns(p, body, cats, series, totals, peak, step, fm, h, gap, hits):
    left = body.left() + fm.horizontalAdvance(fmt_qty(peak)) + h * .8
    plot = QRectF(left, body.top() + h * 1.2, body.right() - left, body.height() - h * 2.8)
    v = 0
    while v <= peak + 1e-9:
        y = plot.bottom() - plot.height() * v / peak
        p.setPen(QColor(LINE))
        p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(QColor(MUTED))
        t = fmt_qty(v)
        p.drawText(QPointF(left - h * .5 - fm.horizontalAdvance(t), y + fm.ascent() / 2 - h * .1), t)
        v += step
    slot = plot.width() / len(cats)
    width = min(slot * .6, h * 1.8)
    every = max(1, int((fm.horizontalAdvance("2026-12") + h) // slot) + 1)
    for n, cat in enumerate(cats):
        x, y = plot.left() + slot * (n + .5), plot.bottom()
        live = [s for s in series if s["values"][n]]
        for k, s in enumerate(live):
            hh = plot.height() * s["values"][n] / peak
            last = k == len(live) - 1
            r = QRectF(x - width / 2, y - hh, width, max(1.0, hh - (0 if k == 0 else gap)))
            _mark(p, r, s["color"], h * .25, "top" if last else None)
            hits.append((QRectF(x - slot / 2, y - hh, slot, hh), _tip(cat, s, n)))
            y -= hh
        p.setPen(QColor(INK))
        if totals[n] and every == 1:
            t = fmt_qty(totals[n])
            p.drawText(QPointF(x - fm.horizontalAdvance(t) / 2, y - h * .3), t)
        p.setPen(QColor(MUTED))
        if n % every == 0:
            p.drawText(QPointF(x - fm.horizontalAdvance(cat) / 2, plot.bottom() + h * 1.2), cat)


def _bars(p, body, cats, series, totals, peak, step, fm, h, gap, hits):
    label_w = min(max(fm.horizontalAdvance(c) for c in cats) + h * .3, body.width() * .38)
    left = body.left() + label_w + h * .5
    room = body.right() - left - fm.horizontalAdvance(fmt_qty(max(totals))) - h
    slot = min(body.height() / len(cats), h * 2.6)
    thick = min(slot * .66, h * 1.5)
    p.setPen(QColor(LINE))
    p.drawLine(QPointF(left, body.top()), QPointF(left, body.top() + slot * len(cats)))
    for n, cat in enumerate(cats):
        yc = body.top() + slot * (n + .5)
        p.setPen(QColor(INK))
        t = fm.elidedText(cat, Qt.ElideRight, label_w)
        p.drawText(QPointF(left - h * .5 - fm.horizontalAdvance(t), yc + fm.ascent() / 2 - h * .1), t)
        x = left
        live = [s for s in series if s["values"][n]]
        for k, s in enumerate(live):
            w = room * s["values"][n] / max(totals)
            r = QRectF(x + (gap if k else 0), yc - thick / 2, max(1.0, w - (gap if k else 0)), thick)
            _mark(p, r, s.get("colors", [s["color"]] * len(cats))[n], h * .25, "right" if k == len(live) - 1 else None)
            hits.append((QRectF(x, yc - slot / 2, w, slot), _tip(cat, s, n)))
            x += w
        p.setPen(QColor(INK))
        p.drawText(QPointF(x + h * .4, yc + fm.ascent() / 2 - h * .1), fmt_qty(totals[n]))


class ChartView(QWidget):
    def __init__(self):
        super().__init__()
        self.chart, self.hits = None, []
        self.setMouseTracking(True)
        self.setMinimumHeight(260)

    def set_chart(self, chart):
        self.chart = chart
        rows = len(chart["categories"]) if chart["kind"] == "bars" else 0
        self.setMinimumHeight(max(260, int((rows * 1.5 + 2) * self.fontMetrics().height()) + 24))
        self.setAccessibleDescription("; ".join(chart["categories"]))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(SURFACE))
        if self.chart:
            self.hits = draw_chart(p, QRectF(self.rect()).adjusted(16, 14, -16, -10), self.chart)
        p.end()

    def mouseMoveEvent(self, e):
        for r, tip in self.hits:
            if r.contains(e.position()):
                QToolTip.showText(e.globalPosition().toPoint(), tip, self)
                return
        QToolTip.hideText()
