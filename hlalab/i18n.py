"""Two-language text helper. Korean and English sit side by side at the call site."""
_lang = "ko"


def set_lang(lang):
    global _lang
    _lang = "en" if lang == "en" else "ko"


def lang():
    return _lang


def T(ko, en):
    return en if _lang == "en" else ko


def status_label(code):
    return {
        "ordered": T("주문됨", "Ordered"),
        "partial": T("일부 수령", "Partial"),
        "received": T("수령 완료", "Received"),
        "cancelled": T("취소됨", "Cancelled"),
        "closed": T("일부 수령 후 종료", "Closed short"),
        "na": T("QC 불필요", "Not needed"),
        "pending": T("QC 대기", "QC pending"),
        "pass": T("QC 합격", "QC passed"),
        "fail": T("QC 불합격", "QC failed"),
        "receive": T("수령", "Received"),
        "use": T("사용", "Used"),
        "adjust": T("수량 조정", "Adjusted"),
        "dispose": T("폐기", "Disposed"),
        "split": T("개봉 분리", "Opened unit"),
        "low": T("부족", "Low"),
        "ok": T("충분", "OK"),
        "expired": T("만료", "Expired"),
        "soon": T("만료 임박", "Expiring"),
    }.get(code, code or "")
