"""Share data as Excel, XML or Microsoft Access files, and read them back.

All three formats carry the same tables with the same English column names, so
a file from one format can be edited and imported from another.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .db import Invalid, check_date, check_qty, today
from .i18n import T

# table -> (columns as (name, type), query). Types: t text, n number, d date, b yes/no
TABLES = {
    "Parts": ([("Part", "t"), ("Active", "b")], "SELECT name, active FROM parts ORDER BY id"),
    "Vendors": ([("Vendor", "t"), ("Contact", "t"), ("Phone", "t"), ("Email", "t"), ("Website", "t"),
                 ("QC Document Address", "t"), ("Account No", "t"), ("Notes", "t"), ("Active", "b")],
                "SELECT name, contact, phone, email, website, doc_url, account_no, notes, active FROM vendors ORDER BY name"),
    "Users": ([("Name", "t"), ("Initials", "t"), ("Title", "t"), ("Email", "t"), ("Phone", "t"), ("Part", "t"),
               ("Active", "b")],
              "SELECT u.name, initials, title, email, phone, p.name, u.active FROM users u "
              "LEFT JOIN parts p ON p.id=u.part_id ORDER BY u.name"),
    "Items": ([("Item Barcode", "t"), ("Item No", "t"), ("Item Name", "t"), ("Vendor", "t"), ("Catalog No", "t"), ("Part", "t"),
               ("Storage", "t"), ("Unit", "t"), ("QC Required", "b"), ("Min Stock", "n"),
               ("Days After Opening", "n"), ("Current Qty", "n"),
               ("On Order", "n"), ("Next Expiration", "d"), ("Notes", "t"), ("Active", "b")],
              "SELECT barcode, item_no, name, vendor_name, catalog_no, part_name, storage_name, unit, qc_required, min_stock, "
              "open_days, stock, on_order, next_expiry, notes, active FROM v_items ORDER BY part_id, name"),
    "Orders": ([("Order No", "t"), ("Item No", "t"), ("Item Name", "t"), ("Vendor", "t"), ("Catalog No", "t"), ("Part", "t"),
                ("Ordered Qty", "n"), ("Received Qty", "n"), ("Ordered Date", "d"), ("Received Date", "d"),
                ("Ordered By", "t"), ("Status", "t"), ("Notes", "t")],
               "SELECT order_no, item_no, item_name, vendor_name, catalog_no, part_name, qty, qty_received, order_date, "
               "last_received, ordered_by_name, status, notes FROM v_orders ORDER BY id"),
    "Received": ([("Barcode", "t"), ("Order No", "t"), ("Item No", "t"), ("Item Name", "t"), ("Vendor", "t"), ("Catalog No", "t"),
                  ("Part", "t"), ("Lot No", "t"), ("Received Date", "d"), ("Expiration Date", "d"),
                  ("Opened Date", "d"),
                  ("Received Qty", "n"), ("Current Qty", "n"), ("Storage", "t"), ("QC Required", "b"),
                  ("QC Status", "t"), ("QC Date", "d"), ("QC By", "t"), ("Received By", "t"), ("Notes", "t")],
                 "SELECT barcode, order_no, item_no, item_name, vendor_name, catalog_no, part_name, lot_no, received_date, expiry, opened_date, "
                 "qty_received, qty_current, storage_name, qc_required, qc_status, qc_date, qc_by_name, received_by_name, "
                 "notes FROM v_lots ORDER BY id"),
    "Transactions": ([("Date Time", "t"), ("Barcode", "t"), ("Item Name", "t"), ("Type", "t"), ("Qty Change", "n"),
                      ("Assay Run", "t"), ("User", "t"), ("Note", "t")],
                     "SELECT m.ts, l.barcode, l.item_name, m.kind, m.delta, m.run_ref, u.name, m.note FROM moves m "
                     "JOIN v_lots l ON l.id=m.lot_id LEFT JOIN users u ON u.id=m.user_id ORDER BY m.id"),
    "QCRecords": ([("Record No", "n"), ("Barcode", "t"), ("Item Name", "t"), ("Lot No", "t"), ("Form", "t"), ("Form Version", "n"),
                   ("Result", "t"), ("Performed By", "t"), ("Performed Date", "d"), ("Reviewed By", "t"), ("Reviewed Date", "d"), ("Notes", "t")],
                  "SELECT id, barcode, item_name, lot_no, form_name, form_version, result, performed_name, performed_date, reviewed_name, "
                  "reviewed_date, notes FROM v_qc_records ORDER BY id"),
    "Documents": ([("Item Name", "t"), ("Lot No", "t"), ("Kind", "t"), ("File Name", "t"), ("Location", "t"), ("Source", "t"), ("Added", "t")],
                  "SELECT i.name, d.lot_no, d.kind, d.name, d.file, d.source, d.added_at FROM docs d JOIN items i ON i.id=d.item_id "
                  "WHERE NOT d.removed ORDER BY d.id"),
}
FILE_FILTER = {"xlsx": "Excel (*.xlsx)", "xml": "XML (*.xml)", "mdb": "Microsoft Access (*.mdb)"}

_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def collect(store, empty=False):
    return {name: (cols, [] if empty else [list(r) for r in store.conn.execute(sql)])
            for name, (cols, sql) in TABLES.items()}


def export(store, path, empty=False):
    path = Path(path)
    data = collect(store, empty)
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = path.suffix.lower()
    writer = {".xlsx": write_xlsx, ".xml": write_xml, ".mdb": write_access, ".accdb": write_access}.get(fmt)
    if not writer:
        raise Invalid(T("지원하지 않는 파일 형식입니다.", "Unsupported file type."))
    # Write beside the target first, so a failed export never damages the old copy.
    tmp = path.with_name(f"~{os.getpid()}-{path.name}")
    try:
        writer(data, tmp)
        try:
            os.replace(tmp, path)
        except PermissionError:
            raise Invalid(T(f"파일이 다른 프로그램에서 열려 있습니다: {path.name}",
                            f"The file is open in another program: {path.name}")) from None
    finally:
        tmp.unlink(missing_ok=True)
    return path


# --- Excel -----------------------------------------------------------------
def fill_sheet(ws, header, rows, dates=()):
    ws.append(header)
    for r in rows:
        ws.append([_BAD_XML.sub("", v) if isinstance(v, str) else v for v in r])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, str):
                c.data_type = "s"  # never let typed text run as a formula
            elif c.column - 1 in dates and c.value:
                c.number_format = "yyyy-mm-dd"
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="17486B")
        c.alignment = Alignment(vertical="center")
    for n in range(1, len(header) + 1):
        longest = max((len(str(c.value or "")) for c in ws[get_column_letter(n)][:200]), default=8)
        ws.column_dimensions[get_column_letter(n)].width = min(max(longest + 3, 10), 48)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def write_xlsx(data, path):
    wb = Workbook()
    wb.remove(wb.active)
    for name, (cols, rows) in data.items():
        dates = {n for n, (_, t) in enumerate(cols) if t == "d"}
        out = [[_excel_value(v, cols[n][1]) for n, v in enumerate(r)] for r in rows]
        fill_sheet(wb.create_sheet(name), [c for c, _ in cols], out, dates)
    wb.save(path)


def _excel_value(v, kind):
    if kind == "b":
        return "Yes" if v else "No"
    if kind == "d" and v:
        return date.fromisoformat(v)
    return v


def read_xlsx(path):
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception:
        raise Invalid(T("Excel 파일을 읽을 수 없습니다.", "Could not read the Excel file.")) from None
    out = {}
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(v not in (None, "") for v in r)]
        if rows:
            out[ws.title] = [dict(zip([str(h or "") for h in rows[0]], r)) for r in rows[1:]]
    wb.close()
    return out


# --- XML -------------------------------------------------------------------
def _tag(name):
    return name.replace(" ", "")


def write_xml(data, path):
    root = ET.Element("HLALabWorkAid", version="1", exported=datetime.now().isoformat(timespec="seconds"))
    for name, (cols, rows) in data.items():
        table = ET.SubElement(root, name)
        for r in rows:
            row = ET.SubElement(table, "Row")
            for (col, kind), v in zip(cols, r):
                if v is not None:
                    text = ("Yes" if v else "No") if kind == "b" else f"{v:g}" if isinstance(v, float) and v == int(v) \
                        and abs(v) < 1e6 else str(v)
                    ET.SubElement(row, _tag(col)).text = _BAD_XML.sub("", text)
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def read_xml(path):
    raw = Path(path).read_bytes()
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise Invalid(T("안전하지 않은 XML 파일입니다 (DOCTYPE 포함).", "Unsafe XML file (contains a DOCTYPE)."))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise Invalid(T("XML 파일을 읽을 수 없습니다.", "Could not read the XML file.")) from None
    return {table.tag: [{c.tag: c.text for c in row} for row in table] for table in root}


# --- Microsoft Access ------------------------------------------------------
_PS = r"""
param([string]$Mode, [string]$File, [string]$Json)
$ErrorActionPreference = 'Stop'
function Connect($file) {
  $names = 'Microsoft.Jet.OLEDB.4.0','Microsoft.ACE.OLEDB.16.0','Microsoft.ACE.OLEDB.12.0'
  if ($file -like '*.accdb') { $names = $names[1..2] }
  $last = $null
  foreach ($p in $names) {
    $cs = "Provider=$p;Data Source=$file"
    try {
      if ($Mode -eq 'write' -and -not (Test-Path -LiteralPath $file)) {
        $cat = New-Object -ComObject ADOX.Catalog
        [void]$cat.Create($cs)
        $cat.ActiveConnection.Close()
      }
      $c = New-Object -ComObject ADODB.Connection
      $c.Open($cs)
      return $c
    } catch { $last = $_; [Console]::Error.WriteLine("${p}: " + $_.Exception.Message) }
  }
  throw $last
}
$conn = Connect $File
try {
  if ($Mode -eq 'write') {
    $data = Get-Content -LiteralPath $Json -Raw -Encoding UTF8 | ConvertFrom-Json
    $types = @{ t = 'MEMO'; n = 'DOUBLE'; d = 'DATETIME'; b = 'YESNO' }
    foreach ($t in $data) {
      $defs = @($t.columns | ForEach-Object { "[$($_[0])] $($types[$_[1]])" }) -join ', '
      [void]$conn.Execute("CREATE TABLE [$($t.name)] ($defs)")
      $rs = New-Object -ComObject ADODB.Recordset
      $rs.Open("[$($t.name)]", $conn, 1, 3, 2)
      foreach ($r in $t.rows) {
        $rs.AddNew()
        for ($i = 0; $i -lt $t.columns.Count; $i++) {
          $v = $r[$i]
          if ($null -eq $v) { continue }
          switch ($t.columns[$i][1]) {
            'd' { $v = [datetime]::ParseExact("$v".Substring(0, 10), 'yyyy-MM-dd', $null) }
            'b' { $v = [bool]$v }
            'n' { $v = [double]$v }
            default { $v = [string]$v }
          }
          # Not ".Value = $v": PowerShell remembers the first value's type and then rejects others
          [void][System.__ComObject].InvokeMember('Value', [Reflection.BindingFlags]::SetProperty, $null, $rs.Fields.Item($i), @($v))
        }
        $rs.Update()
      }
      $rs.Close()
    }
  } else {
    $out = [ordered]@{}
    $schema = $conn.OpenSchema(20)
    $names = @()
    while (-not $schema.EOF) {
      if ($schema.Fields.Item('TABLE_TYPE').Value -eq 'TABLE') { $names += [string]$schema.Fields.Item('TABLE_NAME').Value }
      $schema.MoveNext()
    }
    $schema.Close()
    foreach ($n in $names) {
      $rs = New-Object -ComObject ADODB.Recordset
      $rs.Open("SELECT * FROM [$n]", $conn, 0, 1)
      $rows = New-Object System.Collections.ArrayList
      while (-not $rs.EOF) {
        $row = [ordered]@{}
        for ($i = 0; $i -lt $rs.Fields.Count; $i++) {
          $f = $rs.Fields.Item($i)
          $v = $f.Value
          if ($v -is [DBNull]) { $v = $null }
          elseif ($v -is [datetime]) { $v = $v.ToString('yyyy-MM-dd') }
          $row[$f.Name] = $v
        }
        [void]$rows.Add($row)
        $rs.MoveNext()
      }
      $rs.Close()
      $out[$n] = $rows
    }
    [IO.File]::WriteAllText($Json, (ConvertTo-Json $out -Depth 5), (New-Object Text.UTF8Encoding $false))
  }
} finally { $conn.Close() }
"""


def access_available():
    return sys.platform == "win32"


def _access(mode, path, payload=None):
    if not access_available():
        raise Invalid(T("Access 파일은 Windows에서만 사용할 수 있습니다.", "Access files work on Windows only."))
    root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    # Every Windows ships a 32-bit engine for .mdb, so Office is not required.
    shells = [root / d / r"WindowsPowerShell\v1.0\powershell.exe" for d in ("SysWOW64", "System32")]
    detail = []
    # The engine only knows the PC's own code page, so a Korean name fails on English Windows.
    # Work on a plainly named copy in a plainly named folder instead.
    base = tempfile.gettempdir()
    if not base.isascii():
        base = os.environ.get("PUBLIC", r"C:\Users\Public")
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        work = Path(tmp) / f"data{Path(path).suffix.lower()}"
        if mode == "read":
            shutil.copyfile(path, work)
        script, data = Path(tmp) / "access.ps1", Path(tmp) / "data.json"
        script.write_text(_PS, "utf-8-sig")
        if payload is not None:
            data.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
        for shell in shells:
            if not shell.exists():
                continue
            if mode == "write":
                work.unlink(missing_ok=True)
            r = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                                str(script), "-Mode", mode, "-File", str(work), "-Json", str(data)],
                               capture_output=True, timeout=300, creationflags=0x08000000)
            if r.returncode == 0:
                if mode == "read":
                    return json.loads(data.read_text("utf-8"))
                shutil.copyfile(work, path)
                return None
            text = r.stderr.decode(errors="replace").strip()
            detail.append(f"{shell.parts[-4]}: {text[:500]}")
    raise Invalid(T("이 PC에서 Access 파일을 처리하지 못했습니다. .mdb 형식이나 Excel을 사용해 보세요.\n\n",
                    "This PC could not handle the Access file. Try .mdb or Excel instead.\n\n") + "\n\n".join(detail))


def write_access(data, path):
    _access("write", path, [{"name": n, "columns": [list(c) for c in cols], "rows": rows}
                            for n, (cols, rows) in data.items()])


def read_access(path):
    out = _access("read", path)
    return {n: rows if isinstance(rows, list) else [rows] for n, rows in out.items()}


# --- Import ----------------------------------------------------------------
def read_file(path):
    fmt = Path(path).suffix.lower()
    reader = {".xlsx": read_xlsx, ".xlsm": read_xlsx, ".xml": read_xml, ".mdb": read_access,
              ".accdb": read_access}.get(fmt)
    if not reader:
        raise Invalid(T("지원하지 않는 파일 형식입니다.", "Unsupported file type."))
    return reader(path)


def _norm(s):
    return re.sub(r"[^0-9a-z가-힣]", "", str(s).lower())


# Column names people already use in their own spreadsheets
_ALIASES = {
    "itemno": ("itemnumber", "itemid", "ordereditemno", "ordereditemnumber", "billingno", "billingnumber", "billingitemno",
               "billingitemnumber", "아이템번호", "품목번호", "물품번호", "빌링번호", "청구번호"),
    "itemname": ("item", "name", "itemdescription", "description", "아이템", "품명", "품목", "물품명", "이름"),
    "vendor": ("vender", "vendorname", "supplier", "벤더", "업체", "공급업체"),
    "catalogno": ("catalog", "catalognumber", "cat", "catno", "카탈로그번호", "카탈로그"),
    "orderno": ("ordernumber", "orderednumber", "po", "pono", "주문번호"),
    "orderedqty": ("qtyordered", "qty", "quantity", "주문수량", "수량"),
    "receivedqty": ("qtyreceived", "수령수량"), "currentqty": ("currentstock", "instock", "현재수량", "재고"),
    "ordereddate": ("orderdate", "주문일"), "receiveddate": ("receivedate", "수령일"),
    "expirationdate": ("expireddate", "expirydate", "expiry", "expdate", "exp", "유효기간", "만료일"),
    "orderedby": ("orderedperson", "주문자"), "receivedby": ("수령자",), "lotno": ("lot", "lotnumber", "로트"),
    "storage": ("storageplace", "보관장소", "보관"), "part": ("section", "department", "파트"),
    "qcrequired": ("qc", "qcneed", "qcneeded", "qcneedornot"), "unit": ("단위",), "minstock": ("최소재고",),
    "notes": ("note", "비고", "메모"), "name": ("username", "이름", "사용자"),
}
_SHEETS = {"parts": "Parts", "vendors": "Vendors", "users": "Users", "items": "Items", "orders": "Orders",
           "received": "Received", "ordereditems": "Orders", "receiveditems": "Received", "vender": "Vendors",
           "아이템": "Items", "벤더": "Vendors", "사용자": "Users", "주문": "Orders", "수령": "Received", "파트": "Parts"}


_KNOWN = {*_ALIASES, *(a for names in _ALIASES.values() for a in names)}


def _column(header):
    """"Item #" is the item number, not the item: read # as "no" where that is a known column."""
    numbered = _norm(re.sub(r"(?:no\.?\s*)?#", "no", str(header).lower()))
    return numbered if numbered in _KNOWN else _norm(header)


class _Row:
    def __init__(self, raw):
        self.raw = {_column(k): v for k, v in raw.items() if v not in (None, "")}

    def get(self, col, default=None):
        for key in (col, *_ALIASES.get(col, ())):
            if key in self.raw:
                return self.raw[key]
        return default

    def text(self, col):
        v = self.get(col)
        if isinstance(v, float) and v == int(v):
            v = int(v)  # Excel turns catalog number 12345 into 12345.0
        return str(v).strip() if v is not None else ""

    def day(self, col):
        v = self.get(col)
        if isinstance(v, (datetime, date)):
            return v.strftime("%Y-%m-%d")
        s = str(v or "").strip()
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?: .*)?", s)
        return f"{m[3]}-{int(m[1]):02d}-{int(m[2]):02d}" if m else check_date(s, col)

    def yes(self, col, default=False):
        v = self.get(col)
        if v is None:
            return default
        return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "1.0", "-1", "yes", "y", "true", "need", "needed",
                                                                        "required", "예", "필요")

    def number(self, col, default=0):
        v = self.get(col)
        try:
            return default if v is None else float(str(v).replace(",", ""))
        except ValueError:
            raise Invalid(T(f"숫자가 아닙니다: {v}", f"Not a number: {v}")) from None


class _Cancel(Exception):
    pass


def import_data(store, tables, apply=False):
    """Bring rows in. With apply=False everything is tried and rolled back (preview).

    Lists (parts, vendors, users, items) are added or updated. Orders and
    received items already present are left alone, so importing the same file
    twice never doubles the stock.
    """
    result = {}
    found = {}
    for name, rows in tables.items():
        table = _SHEETS.get(_norm(name))
        if table and rows:
            found.setdefault(table, []).extend(rows)
    if not found:
        raise Invalid(T("가져올 표를 찾지 못했습니다. 시트 이름은 Items, Vendors, Users, Orders, Received 중 하나여야 합니다.",
                        "No tables to import. Sheets must be named Items, Vendors, Users, Orders or Received."))

    def lookup(table, name, create=True, **extra):
        if not name:
            return None
        rid = store.value(f"SELECT id FROM {table} WHERE name=?", (name,))
        if rid is None and create:
            rid = store.save(table, {"name": name, **extra})
        return rid

    def upsert(table, key_id, data):
        if key_id is None:
            store.save(table, data)
            return "added"
        old = store.row(f"SELECT * FROM {table} WHERE id=?", (key_id,))
        data = {k: v for k, v in data.items() if v not in (None, "")}
        if all(old[k] == v for k, v in data.items()):
            return "same"
        store.save(table, data, key_id)
        return "updated"

    def find_item(r, create):
        vendor, cat, name, no = r.text("vendor"), r.text("catalogno"), r.text("itemname"), r.text("itemno")
        if no and not cat:
            rid = store.value("SELECT id FROM items WHERE item_no=?", (no,))
            if rid:
                return rid
        rows = store.rows("SELECT i.id, i.name, i.item_no FROM items i JOIN vendors v ON v.id=i.vendor_id "
                          "WHERE i.catalog_no=? AND (?='' OR v.name=?)", (cat, vendor, vendor)) if cat else \
            store.rows("SELECT id, name, item_no FROM items WHERE name=? COLLATE NOCASE", (name,))
        if len(rows) == 1:
            have = rows[0]["item_no"]
            if create and no and (have or "").lower() != no.lower():  # an order or delivery naming a different number
                if have or not cat:
                    raise Invalid(T(f"Item # {no}이(가) 등록된 아이템과 다릅니다: {rows[0]['name']} (Item # {have or '없음'})",
                                    f"Item # {no} does not match the registered item: {rows[0]['name']} (Item # {have or 'none'})"))
                store.save("items", {"item_no": no}, rows[0]["id"])
            return rows[0]["id"]
        if rows:
            raise Invalid(T("같은 이름이나 번호의 아이템이 여러 개입니다. 벤더와 카탈로그 번호를 적어 주세요.",
                            "Several items match. Give the vendor and catalog number."))
        if not create:
            return None
        if not (vendor and cat and name):
            raise Invalid(T("아이템 이름, 벤더, 카탈로그 번호가 필요합니다.", "Item name, vendor and catalog number are needed."))
        return store.save("items", item_fields(r))

    def item_fields(r, update=False):
        d = {"name": r.text("itemname"), "item_no": r.text("itemno") or None, "vendor_id": lookup("vendors", r.text("vendor")),
             "catalog_no": r.text("catalogno"), "notes": r.text("notes") or None, "unit": r.text("unit") or None}
        d["part_id"] = lookup("parts", r.text("part") or (None if update else "Universal items"))
        d["storage_id"] = lookup("storage", _storage_name(r.text("storage")) or (None if update else "Room Temp"))
        if r.get("qcrequired") is not None:
            d["qc_required"] = int(r.yes("qcrequired"))
        if r.get("minstock") is not None:
            d["min_stock"] = check_qty(r.number("minstock"), T("최소 재고", "minimum stock"), True)
        if r.get("daysafteropening") is not None:
            d["open_days"] = r.number("daysafteropening")
        if r.get("active") is not None:
            d["active"] = int(r.yes("active"))
        return d

    def do_simple(table, r):
        name = r.text({"parts": "part", "vendors": "vendor", "users": "name"}[table]) or r.text("name")
        d = {"name": name}
        fields = {"vendors": {"contact": "contact", "phone": "phone", "email": "email", "website": "website",
                              "doc_url": "qcdocumentaddress", "account_no": "accountno", "notes": "notes"},
                  "users": {k: k for k in ("initials", "title", "email", "phone")}}.get(table, {})
        d.update({f: r.text(col) or None for f, col in fields.items()})
        if table == "users":
            d["part_id"] = lookup("parts", r.text("part"))
        if r.get("active") is not None:
            d["active"] = int(r.yes("active"))
        return upsert(table, lookup(table, name, False), d)

    def do_item(r):
        if not r.text("catalogno"):
            raise Invalid(T("카탈로그 번호가 없습니다.", "Catalog number is missing."))
        item_id = find_item(r, False)
        return upsert("items", item_id, item_fields(r, item_id is not None))

    def do_order(r):
        no = r.text("orderno")
        item_id = find_item(r, True)
        qty, day = r.number("orderedqty"), r.day("ordereddate") or today()
        # The number and item identify a line. Without a number, the same item, quantity and day do.
        key = (no.lower(), item_id) if no else (item_id, qty, day)
        if had_orders[key] > 0:
            had_orders[key] -= 1
            return "same"
        oid = store.save_order({"order_no": no or store.next_order_no(), "item_id": item_id, "qty": qty,
                                "part_id": lookup("parts", r.text("part")), "order_date": day,
                                "ordered_by": lookup("users", r.text("orderedby")), "notes": r.text("notes")})
        if r.text("status").lower() in ("cancelled", "closed"):
            to_cancel.append(oid)  # after deliveries are in, or they would be refused
        return "added"

    # Spreadsheet rows without a barcode are recognised by everything written on them
    sig_sql = ("SELECT l.barcode, l.item_id, COALESCE(l.lot_no,''), l.received_date, COALESCE(l.expiry,''), l.qty_received, "
               "COALESCE(o.order_no,'') FROM lots l LEFT JOIN orders o ON o.id=l.order_id")
    present = Counter()
    had_orders = Counter()
    for o in store.rows("SELECT order_no, item_id, qty, order_date FROM orders"):
        had_orders[(o["order_no"].lower(), o["item_id"])] += 1
        had_orders[(o["item_id"], o["qty"], o["order_date"])] += 1
    unmatched = {}
    to_cancel = []

    def do_lot(r):
        item_id = find_item(r, True)
        no, day, exp = r.text("orderno"), r.day("receiveddate") or today(), r.day("expirationdate")
        qty = r.number("receivedqty", r.number("currentqty"))
        known = store.row("SELECT barcode, lot_no, item_id, received_date FROM lots WHERE barcode=?", (r.text("barcode"),))
        if known and (known["item_id"], known["lot_no"] or "", known["received_date"]) == (item_id, r.text("lotno"), day):
            if known["barcode"] in unmatched:
                present[unmatched.pop(known["barcode"])] -= 1
            return "same"
        sig = (item_id, r.text("lotno"), day, exp or "", qty, no)
        if present[sig] > 0:
            present[sig] -= 1
            return "same"
        orders = store.rows("SELECT id FROM orders WHERE order_no=? AND item_id=? ORDER BY id", (no, item_id)) if no else []
        status = r.text("qcstatus").lower()
        d = {"item_id": item_id, "qty": qty, "qty_current": r.number("currentqty", qty), "lot_no": r.text("lotno"),
             "expiry": exp, "opened_date": r.day("openeddate"), "received_date": day, "received_by": lookup("users", r.text("receivedby")),
             "storage_id": lookup("storage", _storage_name(r.text("storage"))), "part_id": lookup("parts", r.text("part")),
             "notes": r.text("notes")}
        if r.get("qcrequired") is not None:
            d["qc_required"] = r.yes("qcrequired")
        if status in ("pass", "fail", "pending"):
            d.update(qc_required=True, qc_status=status)
            if status != "pending":
                d.update(qc_date=r.day("qcdate"), qc_by=lookup("users", r.text("qcby")))
        store.receive(d, orders[0]["id"] if orders else None)
        return "added"

    steps = {"Parts": lambda r: do_simple("parts", r), "Vendors": lambda r: do_simple("vendors", r),
             "Users": lambda r: do_simple("users", r), "Items": do_item, "Orders": do_order, "Received": do_lot}
    try:
        with store.write():
            for table, step in steps.items():
                if table not in found:
                    continue
                if table == "Received":
                    unmatched.update((x[0], tuple(x[1:])) for x in store.conn.execute(sig_sql))
                    present.update(unmatched.values())
                res = result[table] = {"added": 0, "updated": 0, "same": 0, "errors": []}
                for n, raw in enumerate(found[table], 2):
                    store.conn.execute("SAVEPOINT r")
                    try:
                        res[step(_Row(raw))] += 1
                    except (Invalid, ValueError) as e:
                        store.conn.execute("ROLLBACK TO r")
                        res["errors"].append((n, str(e)))
                    store.conn.execute("RELEASE r")
            for oid in to_cancel:
                if store.order(oid):
                    store.set_cancelled(oid)
            if not apply:
                raise _Cancel
            store.log("import", ", ".join(f"{t} +{v['added']} ~{v['updated']}" for t, v in result.items()))
    except _Cancel:
        pass
    return result


def _storage_name(s):
    """Match the many ways people write a storage temperature."""
    if not s:
        return None
    n = s.lower().replace(" ", "").replace("−", "-").replace("–", "-")
    if n in ("rt", "roomtemp", "roomtemp.", "roomtemperature", "실온", "상온"):
        return "Room Temp"
    m = re.fullmatch(r"([+-]?\d+)(?:°|º|℃)?(?:c|degrees?c?|cdegrees?)?", n)
    return f"{int(m[1])}°C" if m else s
