"""Turn a QC form or record (blocks from qcform.document) into a preview, a PDF or a Word file."""
import io
import zipfile
from html import escape
from xml.sax.saxutils import escape as xml_escape

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument

from ..i18n import T
from ..qcform import MARK
from .theme import CHIPS, INK, MUTED

FAMILIES = ["Segoe UI", "Malgun Gothic", "Noto Sans CJK KR", "Noto Sans"]
HEAD, EDGE = "#eaf0f5", "#aebac5"  # EDGE is dark enough to survive a photocopier


def _lines(text):
    return escape(str(text)).replace("\n", "<br>")


def to_html(blocks):
    out = [f"<style>* {{ color: {INK}; }} td, th {{ padding: 5px 7px; }} .g td, .g th {{ border: 1px solid {EDGE}; }}</style>"]
    gap = '<p style="font-size: 5pt; margin: 0;">&nbsp;</p>'  # space after a table; Qt ignores the next margin
    grid = f'class="g" width="100%" cellspacing="0" border="1" style="border-collapse: collapse; border-color: {EDGE};"'
    for kind, *b in blocks:
        if kind == "title":
            out.append(f'<p style="font-size: 17pt; font-weight: 600; margin: 0;">{_lines(b[0])}</p>'
                       f'<p style="font-size: 9pt; color: {MUTED}; margin: 2px 0 8px 0;">{_lines(b[1])}</p>')
        elif kind == "result":
            bg, fg = CHIPS[b[0]]
            out.append(f'<table width="100%" cellspacing="0" style="margin-bottom: 4px;"><tr><td bgcolor="{bg}" style="color: {fg}; font-size: 13pt; '
                       f'font-weight: 600;">{T("최종 판정", "Final result")}: {T(*MARK[b[0]])}</td></tr></table>')
        elif kind == "head":
            out.append(f'<p style="font-size: 11pt; font-weight: 600; margin: 12px 0 4px 0;">{_lines(b[0])}</p>')
        elif kind == "text":
            out.append(f'<p style="margin: 0;">{_lines(b[0])}</p>')
        elif kind == "pairs":
            rows = [b[0][n:n + 2] for n in range(0, len(b[0]), 2)]
            out.append(f"<table {grid}>" + "".join("<tr>" + "".join(
                f'<td width="20%" bgcolor="{HEAD}">{_lines(k)}</td><td width="30%">{_lines(v) or "&nbsp;"}</td>' for k, v in r)
                + ("<td></td><td></td>" if len(r) == 1 else "") + "</tr>" for r in rows) + "</table>" + gap)
        elif kind == "table":
            header, rows, marks = b
            widths = (31, 24, 23, 22)
            body = "".join("<tr>" + "".join(
                f'<td{f""" bgcolor="{CHIPS[m][0]}" style="color: {CHIPS[m][1]}; font-weight: 600;" """ if n == 3 and m in ("pass", "fail") else ""}>'
                f'{_lines(c) or "&nbsp;"}</td>' for n, c in enumerate(r)) + "</tr>" for r, m in zip(rows, marks))
            out.append(f"<table {grid}><thead><tr>" + "".join(f'<th width="{w}%" align="left" bgcolor="{HEAD}">{_lines(h)}</th>'
                                                             for h, w in zip(header, widths)) + f"</tr></thead>{body}</table>" + gap)
    return "".join(out)


def to_pdf(blocks, footer):
    """PDF bytes, Letter size, with the document's name and page number on every page."""
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    w = QPdfWriter(buf)
    w.setTitle(footer)
    w.setPageLayout(QPageLayout(QPageSize(QPageSize.Letter), QPageLayout.Portrait, QMarginsF(16, 14, 16, 14), QPageLayout.Millimeter))
    w.setResolution(300)
    page = w.pageLayout().paintRectPixels(300)
    font = QFont()
    font.setFamilies(FAMILIES)
    font.setPointSizeF(9.5)
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(w)
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    doc.setHtml(to_html(blocks))
    foot = 80
    size = QSizeF(page.width(), page.height() - foot)
    doc.setPageSize(size)
    p = QPainter(w)
    small = QFont(font)
    small.setPointSizeF(8)
    for n in range(doc.pageCount()):
        if n:
            w.newPage()
        p.save()
        p.translate(0, -n * size.height())
        doc.drawContents(p, QRectF(0, n * size.height(), size.width(), size.height()))
        p.restore()
        p.setFont(small)
        p.setPen(QColor(MUTED))
        area = QRectF(0, size.height() + 20, size.width(), foot - 20)
        number = f"{n + 1} / {doc.pageCount()}"
        room = area.width() - p.fontMetrics().horizontalAdvance(number) - 40
        p.drawText(area, Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(footer, Qt.ElideRight, int(room)))
        p.drawText(area, Qt.AlignRight | Qt.AlignVCenter, number)
    p.end()
    buf.close()
    return bytes(buf.data())


# --- Word ------------------------------------------------------------------
_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
_PARTS = {
    "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/></Types>',
    "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    "word/_rels/document.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/></Relationships>',
    "word/styles.xml": f'<w:styles {_W}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Segoe UI" w:hAnsi="Segoe UI" w:eastAsia="Malgun Gothic" '
    'w:cs="Segoe UI"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:before="0" w:after="40"/></w:pPr>'
    '</w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="34"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/>'
    '<w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="22"/></w:rPr></w:style></w:styles>',
}
_WIDTH = 10000  # table width in twentieths of a point


def _run(text, color="", bold=False, size=0):
    # characters XML cannot hold would make Word refuse the file
    text = "".join(c for c in str(text) if c in "\t\n" or " " <= c <= "\ud7ff" or "\ue000" <= c <= "\ufffd" or c > "\uffff")
    look = ("<w:b/>" if bold else "") + (f'<w:color w:val="{color.lstrip("#")}"/>' if color else "") + (f'<w:sz w:val="{size}"/>' if size else "")
    lines = "<w:br/>".join(f'<w:t xml:space="preserve">{xml_escape(t)}</w:t>' for t in text.split("\n"))
    return f"<w:r>{f'<w:rPr>{look}</w:rPr>' if look else ''}{lines}</w:r>"


def _par(text, style="", **look):
    return f'<w:p>{f"""<w:pPr><w:pStyle w:val="{style}"/></w:pPr>""" if style else ""}{_run(text, **look)}</w:p>'


def _table(widths, rows, repeat=False):
    """rows: lists of (text, background, text color, bold)"""
    edge = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="{EDGE.lstrip("#")}"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    out = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{edge}</w:tblBorders><w:tblLayout w:type="fixed"/><w:tblCellMar>'
           '<w:top w:w="50" w:type="dxa"/><w:left w:w="90" w:type="dxa"/><w:bottom w:w="50" w:type="dxa"/><w:right w:w="90" w:type="dxa"/></w:tblCellMar></w:tblPr>'
           "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>"]
    for n, row in enumerate(rows):
        out.append("<w:tr><w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if repeat and not n else "") + "</w:trPr>")
        for w, (text, bg, fg, bold) in zip(widths, row):
            shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{bg.lstrip("#")}"/>' if bg else ""
            out.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shade}</w:tcPr>{_par(text, color=fg, bold=bold)}</w:tc>')
        out.append("</w:tr>")
    return "".join(out) + '</w:tbl><w:p><w:pPr><w:spacing w:after="0" w:line="120" w:lineRule="exact"/></w:pPr></w:p>'  # Word needs a paragraph after a table


def to_docx(blocks, footer):
    """Word file bytes with the same content as the PDF."""
    out = []
    for kind, *b in blocks:
        if kind == "title":
            out += [_par(b[0], "Title"), _par(b[1], color=MUTED, size=17)]
        elif kind == "result":
            bg, fg = CHIPS[b[0]]
            out.append(_table([_WIDTH], [[(f"{T('최종 판정', 'Final result')}: {T(*MARK[b[0]])}", bg, fg, True)]]))
        elif kind == "head":
            out.append(_par(b[0], "Heading1"))
        elif kind == "text":
            out.append(_par(b[0]))
        elif kind == "pairs":
            cells = [((k, HEAD, "", False), (v, "", "", False)) for k, v in b[0]]
            if len(cells) % 2:
                cells.append((("", "", "", False),) * 2)
            out.append(_table([1800, 3200, 1800, 3200], [cells[n] + cells[n + 1] for n in range(0, len(cells), 2)]))
        elif kind == "table":
            header, rows, marks = b
            out.append(_table([3100, 2400, 2300, 2200], [[(h, HEAD, "", True) for h in header]] + [
                [(c, *(CHIPS[m] if n == 3 and m in ("pass", "fail") else ("", "")), n == 3 and m in ("pass", "fail")) for n, c in enumerate(r)]
                for r, m in zip(rows, marks)], True))
    field = lambda code: f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>' \
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'  # noqa: E731
    parts = dict(_PARTS)
    parts["word/footer1.xml"] = (f'<w:ftr {_W}><w:p><w:pPr><w:tabs><w:tab w:val="right" w:pos="{_WIDTH}"/></w:tabs></w:pPr>{_run(footer, MUTED, size=16)}'
                                 f'<w:r><w:tab/></w:r>{field("PAGE")}{_run(" / ")}{field("NUMPAGES")}</w:p></w:ftr>')
    parts["word/document.xml"] = (f'<w:document {_W}><w:body>{"".join(out)}<w:sectPr><w:footerReference w:type="default" r:id="rId2"/>'
                                  '<w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="900" w:right="1120" w:bottom="900" w:left="1120" w:header="500" '
                                  'w:footer="500" w:gutter="0"/></w:sectPr></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + text)
    return buf.getvalue()
