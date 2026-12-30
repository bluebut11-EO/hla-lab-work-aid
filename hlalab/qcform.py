"""QC forms: what a form asks for, when a result passes, and the finished document's content.

A form is plain data (the "spec"), so a record keeps the exact criteria it was judged by:
  purpose, steps      text
  info                keys of INFO printed at the top
  fields              [{name, required}]          extra things to write down (instrument, lots of other reagents)
  tests               [{name, rule, a, b, unit}]  one line per check, judged by RULES
  review              a second person signs
"""
import json

from .db import fmt_qty
from .errors import Invalid
from .i18n import T

INFO = {"item": ("아이템", "Item"), "item_no": ("Item #", "Item #"), "vendor": ("벤더", "Vendor"), "catalog": ("Catalog #", "Catalog #"),
        "lot": ("Lot #", "Lot #"), "expiry": ("유효기간", "Expiration date"), "received": ("수령일", "Received date"),
        "storage": ("보관 장소", "Storage"), "barcode": ("바코드", "Barcode"), "order": ("주문 번호", "Order number"),
        "part": ("파트", "Part")}
ALWAYS = ("item", "lot")  # a QC document that does not name these is useless
DEFAULT_INFO = ["item", "vendor", "catalog", "lot", "expiry", "received", "storage"]

# key: (Korean, English, names of the limits to enter)
RULES = {
    "ge": ("이상", "At least", ("최소", "Minimum"), None),
    "le": ("이하", "At most", ("최대", "Maximum"), None),
    "between": ("범위 안", "Between", ("최소", "Minimum"), ("최대", "Maximum")),
    "tol": ("목표값 ± %", "Target ± %", ("목표값", "Target"), ("허용 %", "Allowed %")),
    "diff": ("기존 Lot과 비교", "Close to current lot", ("최대 차이 %", "Largest % difference"), None),
    "text": ("정해진 결과와 일치", "Expected result", ("기대 결과", "Expected result"), None),
    "yes": ("예여야 함", "Must be yes", None, None),
    "note": ("기록만 (판정 안 함)", "Record only (not judged)", None, None),
}
NUMERIC = ("ge", "le", "between", "tol", "diff")


def number(value, name):
    try:
        n = float(str(value).replace(",", "").strip())
        if n != n or abs(n) == float("inf"):
            raise ValueError
        return n
    except ValueError:
        raise Invalid(T(f"'{name}'에 숫자를 입력하세요: {value}", f"'{name}' needs a number: {value}")) from None


def _empty(v):
    return v is None or not str(v).strip()


def check_test(t):
    """A cleaned copy of one line, or Invalid."""
    name, rule = (t.get("name") or "").strip(), t.get("rule")
    if not name:
        raise Invalid(T("검사 항목 이름을 입력하세요.", "Enter the name of the check."))
    if rule not in RULES:
        raise Invalid(T("판정 방법을 고르세요.", "Choose how it is judged."))
    out = {"name": name, "rule": rule, "a": None, "b": None, "unit": (t.get("unit") or "").strip()}
    for key, title in zip("ab", RULES[rule][2:]):
        if not title:
            continue
        if _empty(t.get(key)):
            raise Invalid(T(f"'{name}'의 패스 조건({title[0]})을 입력하세요.", f"Enter the pass criterion ({title[1]}) of '{name}'."))
        out[key] = number(t[key], f"{name}: {T(*title)}") if rule in NUMERIC else str(t[key]).strip()
    if rule == "between" and out["a"] > out["b"]:
        raise Invalid(T(f"'{name}'의 최소가 최대보다 큽니다.", f"The minimum of '{name}' is larger than the maximum."))
    if (rule == "tol" and out["b"] <= 0) or (rule == "diff" and out["a"] < 0):
        raise Invalid(T(f"'{name}'의 허용 %는 0보다 커야 합니다.", f"The allowed % of '{name}' must be above 0."))
    if rule == "tol" and out["a"] == 0:
        raise Invalid(T(f"'{name}'의 목표값이 0이면 %로 판정할 수 없습니다. '범위 안'을 쓰세요.",
                        f"'{name}' cannot use % with a target of 0. Use 'Between'."))
    return out


def check_spec(spec):
    tests = [check_test(t) for t in spec.get("tests", ())]
    if not any(t["rule"] != "note" for t in tests):
        raise Invalid(T("패스 조건이 있는 검사 항목을 하나 이상 넣으세요.", "Add at least one check with a pass criterion."))
    names = [t["name"].lower() for t in tests]
    double = next((t["name"] for t in tests if names.count(t["name"].lower()) > 1), None)
    if double:
        raise Invalid(T(f"같은 이름의 검사 항목이 있습니다: {double}", f"Two checks have the same name: {double}"))
    fields = [{"name": f["name"].strip(), "required": bool(f.get("required"))} for f in spec.get("fields", ()) if f["name"].strip()]
    names = [f["name"].lower() for f in fields]
    if len(set(names)) != len(names):
        raise Invalid(T("같은 이름의 기록 칸이 있습니다.", "Two entries to fill in have the same name."))
    return {"purpose": (spec.get("purpose") or "").strip(), "steps": (spec.get("steps") or "").strip(),
            "info": [k for k in INFO if k in ALWAYS or k in spec.get("info", ())],
            "fields": fields, "tests": tests, "review": bool(spec.get("review"))}


def criterion(t, note=""):
    """The pass criterion in words, as printed on the document."""
    u = f" {t['unit']}" if t.get("unit") else ""
    a, b = ((fmt(t[k]) if t["rule"] in NUMERIC else t[k] or "") for k in "ab")
    return {"ge": f"≥ {a}{u}", "le": f"≤ {a}{u}", "between": f"{a} – {b}{u}", "tol": f"{a}{u} ± {b}%",
            "diff": T(f"기존 Lot과 차이 ≤ {a}%", f"≤ {a}% from current lot"), "text": T(f"결과: {a}", f"Result: {a}"),
            "yes": T("예", "Yes"), "note": "–"}[t["rule"]]


def fmt(n):
    return "" if n is None else fmt_qty(n)


def judge(t, value):
    """'pass', 'fail', 'na' (record only) or None while something is missing. Raises Invalid for text where a number belongs."""
    rule = t["rule"]
    if rule == "diff":
        pair = list(value or ()) + [None, None]
        if _empty(pair[0]) or _empty(pair[1]):
            return None
        d = difference(t, pair)
        return "pass" if d <= t["a"] + 1e-9 else "fail"
    if _empty(value):
        return "na" if rule == "note" else None
    if rule == "note":
        return "na"
    if rule == "yes":
        return "pass" if value == "yes" else "fail"
    if rule == "text":
        return "pass" if " ".join(str(value).lower().split()) == " ".join(t["a"].lower().split()) else "fail"
    n, eps = number(value, t["name"]), 1e-9
    low, high = {"ge": (t["a"], None), "le": (None, t["a"]), "between": (t["a"], t["b"]),
                 "tol": sorted((t["a"] * (1 - (t["b"] or 0) / 100), t["a"] * (1 + (t["b"] or 0) / 100)))}[rule]
    return "pass" if (low is None or n >= low - eps) and (high is None or n <= high + eps) else "fail"


def difference(t, pair):
    """Percent difference of the new lot from the current one."""
    old, new = (number(v, t["name"]) for v in pair[:2])
    if old == 0:
        if new == 0:
            return 0.0
        raise Invalid(T(f"'{t['name']}': 기존 Lot 값이 0이면 차이를 %로 계산할 수 없습니다.",
                        f"'{t['name']}': no % difference can be calculated from a current-lot value of 0."))
    return abs(new - old) / abs(old) * 100


def overall(spec, values):
    """(result, names still missing). Passes only when every judged line passes and everything required is filled in."""
    marks = [(t["name"], judge(t, values.get("tests", {}).get(t["name"]))) for t in spec["tests"]]
    missing = [n for n, m in marks if m is None]
    missing += [f["name"] for f in spec["fields"] if f["required"] and _empty(values.get("fields", {}).get(f["name"]))]
    if missing:
        return None, missing
    return ("fail" if any(m == "fail" for _, m in marks) else "pass"), []


def value_text(t, value):
    if t["rule"] == "diff":
        pair = list(value or ()) + ["", ""]
        if _empty(pair[0]) or _empty(pair[1]):
            return ""
        return T(f"기존 {pair[0]} → 새 {pair[1]} ({difference(t, pair):.1f}%)", f"current {pair[0]} → new {pair[1]} ({difference(t, pair):.1f}%)")
    if t["rule"] == "yes":
        return {"yes": T("예", "Yes"), "no": T("아니요", "No")}.get(value, "")
    return str(value if value is not None else "") + (f" {t['unit']}" if t["unit"] and not _empty(value) else "")


def info_values(lot):
    if not lot:
        return {}
    return {"item": lot["item_name"], "item_no": lot["item_no"], "vendor": lot["vendor_name"], "catalog": lot["catalog_no"],
            "lot": lot["lot_no"], "expiry": lot["expiry"], "received": lot["received_date"], "storage": lot["storage_name"],
            "barcode": lot["barcode"], "order": lot["order_no"], "part": lot["part_name"]}


MARK = {"pass": ("합격", "PASS"), "fail": ("불합격", "FAIL"), "na": ("–", "–"), None: ("", "")}


def document(name, version, spec, lot=None, record=None):
    """The document as plain blocks; the PDF, the Word file and the preview are all made from this.

    Blocks: ("title", text, small) ("head", text) ("text", text) ("pairs", [(name, value)]) ("table", header, rows, marks) ("result", mark)
    """
    facts, values = info_values(lot), (record or {}).get("vals") or {}
    out = [("title", name, T(f"QC 양식 버전 {version}", f"QC form version {version}")
            + (T(f" · 기록 번호 {record['id']}", f" · record no. {record['id']}") if record else ""))]
    if record:
        out.append(("result", record["result"]))
    out.append(("head", T("시약 정보", "Reagent")))
    out.append(("pairs", [(T(*INFO[k]), facts.get(k) or ("-" if lot else "")) for k in spec["info"]]))
    for key, title in (("purpose", T("목적", "Purpose")), ("steps", T("방법", "Procedure"))):
        if spec[key]:
            out += [("head", title), ("text", spec[key])]
    if spec["fields"]:
        out.append(("head", T("검사 기록", "Test details")))
        out.append(("pairs", [(f["name"] + (" *" if f["required"] and not record else ""), values.get("fields", {}).get(f["name"], ""))
                              for f in spec["fields"]]))
    out.append(("head", T("결과와 패스 조건", "Results and pass criteria")))
    marks = [judge(t, values.get("tests", {}).get(t["name"])) if record else None for t in spec["tests"]]
    out.append(("table", [T("검사 항목", "Check"), T("패스 조건", "Pass criterion"), T("결과", "Result"), T("판정", "Pass / fail")],
                [[t["name"], criterion(t), value_text(t, values.get("tests", {}).get(t["name"])) if record else "",
                  T(*MARK[m]) if record else ("–" if t["rule"] == "note" else T("□\u00a0합격  □\u00a0불합격", "□\u00a0Pass  □\u00a0Fail"))]
                 for t, m in zip(spec["tests"], marks)], marks))
    if not record:
        out += [("head", T("최종 판정", "Final result")), ("text", T("□ 합격    □ 불합격    (모든 항목이 합격해야 합격)", "□ Pass    □ Fail    (every check must pass)"))]
    if not record or record.get("notes"):
        out += [("head", T("메모", "Notes")), ("text", (record or {}).get("notes") or "\n")]
    out.append(("head", T("확인", "Sign-off")))
    who = [(T("수행자", "Performed by"), (record or {}).get("performed_name") or ""), (T("날짜", "Date"), (record or {}).get("performed_date") or "")]
    if spec["review"]:
        waiting = T("검토 대기", "Waiting for review") if record else ""
        who += [(T("검토자", "Reviewed by"), (record or {}).get("reviewed_name") or waiting), (T("날짜", "Date"), (record or {}).get("reviewed_date") or "")]
    out.append(("pairs", who))
    return out


def dumps(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True)


def starters():
    """Outlines to begin with. Limits are left empty on purpose: the laboratory has to set them."""
    t = lambda ko, en, rule, unit="", a=None, b=None: {"name": T(ko, en), "rule": rule, "a": a, "b": b, "unit": unit}  # noqa: E731
    f = lambda ko, en, req=True: {"name": T(ko, en), "required": req}  # noqa: E731
    sight = [t("포장과 용기 이상 없음", "Package and containers intact", "yes"), t("도착 온도가 보관 조건에 맞음", "Arrived at the right temperature", "yes"),
             t("유효기간이 남아 있음", "Within its expiration date", "yes")]
    base = {"steps": "", "info": DEFAULT_INFO, "review": True}
    return [
        (T("빈 양식", "Empty form"), {**base, "purpose": "", "fields": [], "tests": []}),
        (T("새 Lot 비교", "New lot comparison"), {**base, "purpose": T(
            "새 Lot을 지금 쓰는 Lot과 같은 검체로 함께 검사해 결과가 같은지 확인한다.",
            "Run the new lot side by side with the lot in use, on the same samples, and confirm the results agree."),
            "fields": [f("비교한 기존 Lot #", "Current lot # compared"), f("장비", "Instrument"), f("검사 / Run 이름", "Assay / run")],
            "tests": [t("양성 대조", "Positive control", "diff"), t("음성 대조", "Negative control", "le"), t("모든 판독 결과가 기존 Lot과 같음", "All calls agree with the current lot", "yes")]}),
        (T("Luminex 항체 시약", "Luminex antibody reagent"), {**base, "purpose": T("항체 검출 시약과 비드의 대조 반응을 확인한다.", "Confirm the control reactions of beads and antibody reagents."),
            "fields": [f("장비", "Instrument"), f("검사 / Run 이름", "Assay / run"), f("함께 쓴 시약 Lot #", "Lots of other reagents used", False)],
            "tests": [t("양성 대조 비드", "Positive control bead", "ge", "MFI"), t("음성 대조 비드", "Negative control bead", "le", "MFI"),
                      t("비드당 최소 개수", "Lowest bead count", "ge", "beads"), t("양성 대조 혈청의 특이성", "Specificity of the positive control serum", "text")]}),
        (T("분자 검사 키트", "Molecular typing kit"), {**base, "purpose": T("결과를 아는 대조 DNA로 키트가 올바른 결과를 내는지 확인한다.", "Confirm the kit gives the right result with control DNA of known type."),
            "fields": [f("장비", "Instrument"), f("검사 / Run 이름", "Assay / run"), f("대조 DNA 이름", "Control DNA")],
            "tests": [t("대조 DNA 타이핑 결과", "Typing of the control DNA", "text"), t("음성 대조에서 증폭 없음", "No amplification in the negative control", "yes"),
                      t("최소 리드 깊이", "Lowest read depth", "ge", "reads")]}),
        (T("CrossMatch 시약", "Crossmatch reagent"), {**base, "purpose": T("CrossMatch 시약의 대조 반응을 확인한다.", "Confirm the control reactions of crossmatch reagents."),
            "fields": [f("장비", "Instrument", False), f("검사 / Run 이름", "Assay / run"), f("세포 종류", "Cells used")],
            "tests": [t("양성 대조", "Positive control", "ge"), t("음성 대조", "Negative control", "le"), t("세포 생존율", "Cell viability", "ge", "%")]}),
        (T("수령 점검", "Receiving check"), {**base, "purpose": T("도착한 물품의 상태와 문서를 확인한다.", "Check the condition and documents of a delivery."),
            "fields": [], "review": False, "tests": [*sight, t("벤더 성적서(CoA)를 확인하고 저장함", "Vendor certificate (CoA) checked and filed", "yes")]}),
    ]
