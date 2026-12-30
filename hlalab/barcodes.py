"""Barcode numbers, Code 128 encoding and the QR payload.

Every item type has one barcode (I000123). Every received lot has its own
(L000123). The printed label carries the short number as Code 128 for any
hand scanner, and a QR code that also holds the order/lot details.
"""
import re

import segno

_PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 "
    "122231 113222 123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 "
    "322112 322211 212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 "
    "112133 112331 132131 113123 113321 133121 313121 211331 231131 213113 213311 213131 311123 311321 "
    "331121 312113 312311 332111 314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 "
    "112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 111242 121142 121241 114212 "
    "124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 114311 411113 "
    "411311 113141 114131 311141 411131 211412 211214 211232 2331112").split()
_START_B, _TO_C, _STOP = 104, 99, 106


def lot_barcode(row_id):
    return f"L{row_id:06d}"


def item_barcode(row_id):
    return f"I{row_id:06d}"


def code128_modules(text):
    """Return the bar pattern as a string of 1 (bar) and 0 (space)."""
    if not text or any(not 32 <= ord(c) < 127 for c in text):
        raise ValueError("Code 128 needs printable ASCII")
    codes, i = [_START_B], 0
    m = re.fullmatch(r"([A-Z])((?:\d\d)+)", text)
    if m:  # letter + even digits: switch to the dense numeric set
        codes += [ord(m[1]) - 32, _TO_C] + [int(m[2][j:j + 2]) for j in range(0, len(m[2]), 2)]
    else:
        codes += [ord(c) - 32 for c in text]
    codes.append((codes[0] + sum(n * c for n, c in enumerate(codes[1:], 1))) % 103)
    codes.append(_STOP)
    out = []
    for code in codes:
        for i, w in enumerate(_PATTERNS[code]):
            out.append(("1" if i % 2 == 0 else "0") * int(w))
    return "".join(out)


def _clean(value):
    return re.sub(r"[|\r\n\t]+", " ", str(value or "")).strip()


def lot_payload(lot):
    """QR text: barcode first so any reader can find it, then the lot's details."""
    parts = ["HLA1", lot["barcode"]]
    for tag, key in (("ITEM", "item_name"), ("ITEMNO", "item_no"), ("CAT", "catalog_no"), ("LOT", "lot_no"), ("EXP", "expiry"),
                     ("OPEN", "opened_date"),
                     ("RCV", "received_date"), ("PO", "order_no"), ("STO", "storage_name"),
                     ("QC", "qc_status")):
        if key == "qc_status":  # status changes later; print only whether QC is needed
            parts.append("QC=" + ("Y" if lot["qc_required"] else "N"))
        elif _clean(lot[key]):
            parts.append(f"{tag}={_clean(lot[key])}")
    return "|".join(parts)


def item_payload(item):
    no = [f"ITEMNO={_clean(item['item_no'])}"] if item["item_no"] else []
    return "|".join(["HLA1", item["barcode"], f"ITEM={_clean(item['name'])}", *no, f"CAT={_clean(item['catalog_no'])}"])


def qr_matrix(text):
    return [list(row) for row in segno.make(text, error="m", micro=False, boost_error=False).matrix]


def parse_scan(text):
    """Barcode number from whatever the scanner typed, or None.

    Also understands scans typed while the Windows keyboard is in Korean mode
    (L -> ㅣ, I -> ㅑ) or with caps lock off.
    """
    s = (text or "").strip().replace("ㅣ", "L").replace("ㅑ", "I").upper()
    m = re.search(r"(?<![A-Z0-9])([LI])(\d{6,})(?!\d)", s)
    return m[1] + m[2] if m else None
