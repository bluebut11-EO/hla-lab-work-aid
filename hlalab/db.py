"""Shared database: schema, one-writer access, and every change the program can make."""
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from . import docs
from .barcodes import item_barcode, lot_barcode
from .errors import Invalid
from .i18n import T
from .lock import EditLock

SCHEMA_VERSION = 2
DEFAULT_PARTS = ["Molecular sequencing", "CrossMatch", "Luminex screening", "Universal items"]
DEFAULT_STORAGE = ["Room Temp", "4°C", "-20°C", "-80°C"]
KEEP_BACKUPS = 30

TABLES = """
CREATE TABLE parts(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE storage(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE vendors(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  contact TEXT, phone TEXT, email TEXT, website TEXT, account_no TEXT, notes TEXT,
  active INTEGER NOT NULL DEFAULT 1, doc_url TEXT);
CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  initials TEXT, title TEXT, email TEXT, phone TEXT, part_id INTEGER REFERENCES parts(id),
  active INTEGER NOT NULL DEFAULT 1);
-- item_no: the unique Item # the billing department gives; empty until the item is registered there
CREATE TABLE items(id INTEGER PRIMARY KEY AUTOINCREMENT, barcode TEXT UNIQUE, name TEXT NOT NULL,
  vendor_id INTEGER NOT NULL REFERENCES vendors(id), catalog_no TEXT NOT NULL COLLATE NOCASE,
  part_id INTEGER NOT NULL REFERENCES parts(id), storage_id INTEGER NOT NULL REFERENCES storage(id),
  unit TEXT NOT NULL DEFAULT 'ea', qc_required INTEGER NOT NULL DEFAULT 0, min_stock REAL NOT NULL DEFAULT 0,
  open_days INTEGER, notes TEXT, active INTEGER NOT NULL DEFAULT 1, item_no TEXT COLLATE NOCASE,
  qc_form_id INTEGER REFERENCES qc_forms(id), UNIQUE(vendor_id, catalog_no));
CREATE UNIQUE INDEX ux_items_item_no ON items(item_no) WHERE item_no IS NOT NULL;
CREATE TABLE orders(id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT NOT NULL,
  item_id INTEGER NOT NULL REFERENCES items(id), part_id INTEGER NOT NULL REFERENCES parts(id),
  qty REAL NOT NULL CHECK(qty > 0), order_date TEXT NOT NULL, ordered_by INTEGER REFERENCES users(id),
  cancelled INTEGER NOT NULL DEFAULT 0, notes TEXT);
CREATE TABLE lots(id INTEGER PRIMARY KEY AUTOINCREMENT, barcode TEXT UNIQUE,
  order_id INTEGER REFERENCES orders(id), item_id INTEGER NOT NULL REFERENCES items(id),
  part_id INTEGER NOT NULL REFERENCES parts(id), lot_no TEXT, expiry TEXT, opened_date TEXT, received_date TEXT NOT NULL,
  received_by INTEGER REFERENCES users(id), storage_id INTEGER NOT NULL REFERENCES storage(id),
  qty_received REAL NOT NULL CHECK(qty_received > 0), qty_current REAL NOT NULL CHECK(qty_current >= 0),
  qc_required INTEGER NOT NULL DEFAULT 0, qc_status TEXT NOT NULL DEFAULT 'na', qc_date TEXT,
  qc_by INTEGER REFERENCES users(id), notes TEXT);
CREATE TABLE moves(id INTEGER PRIMARY KEY AUTOINCREMENT, lot_id INTEGER NOT NULL REFERENCES lots(id),
  ts TEXT NOT NULL, kind TEXT NOT NULL, delta REAL NOT NULL, user_id INTEGER REFERENCES users(id), run_ref TEXT, note TEXT);
CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, user TEXT, pc TEXT,
  action TEXT NOT NULL, detail TEXT);
CREATE INDEX ix_orders_item ON orders(item_id);
CREATE INDEX ix_lots_item ON lots(item_id);
CREATE INDEX ix_lots_order ON lots(order_id);
-- docs: files under documents/, tied to the item and lot number so every delivery of that lot shares them
-- qc_records: filled-in QC forms, each with a copy of the criteria (spec) it was judged by
CREATE TABLE qc_forms(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  version INTEGER NOT NULL DEFAULT 1, spec TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE docs(id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL REFERENCES items(id),
  lot_no TEXT NOT NULL COLLATE NOCASE, kind TEXT NOT NULL, name TEXT NOT NULL, file TEXT NOT NULL UNIQUE,
  sha256 TEXT NOT NULL, source TEXT, added_at TEXT NOT NULL, added_by INTEGER REFERENCES users(id),
  removed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX ix_docs_lot ON docs(item_id, lot_no);
CREATE TABLE qc_records(id INTEGER PRIMARY KEY AUTOINCREMENT, lot_id INTEGER NOT NULL REFERENCES lots(id),
  form_id INTEGER NOT NULL REFERENCES qc_forms(id), form_name TEXT NOT NULL, form_version INTEGER NOT NULL,
  spec TEXT NOT NULL, vals TEXT NOT NULL, result TEXT NOT NULL, notes TEXT,
  performed_by INTEGER REFERENCES users(id), performed_date TEXT NOT NULL,
  reviewed_by INTEGER REFERENCES users(id), reviewed_date TEXT, doc_id INTEGER REFERENCES docs(id));
CREATE INDEX ix_qc_records_lot ON qc_records(lot_id);
CREATE INDEX ix_moves_lot ON moves(lot_id);
"""

VIEWS = """
-- use_by: the printed expiration date, or sooner once opened (items.open_days after opening)
CREATE VIEW v_use_by AS SELECT l.id lot_id,
  CASE WHEN l.opened_date IS NULL OR i.open_days IS NULL THEN l.expiry
       ELSE MIN(COALESCE(l.expiry, '9999-12-31'), date(l.opened_date, '+' || i.open_days || ' days')) END use_by
  FROM lots l JOIN items i ON i.id = l.item_id;
CREATE VIEW v_orders AS SELECT o.*, i.name item_name, i.barcode item_barcode, i.item_no, i.catalog_no, i.unit,
  i.vendor_id, v.name vendor_name, p.name part_name, u.name ordered_by_name, i.qc_required,
  s.name storage_name, COALESCE(r.q, 0) qty_received, r.last_received,
  CASE WHEN COALESCE(r.q, 0) >= o.qty THEN 'received'
       WHEN o.cancelled AND COALESCE(r.q, 0) > 0 THEN 'closed'
       WHEN o.cancelled THEN 'cancelled'
       WHEN COALESCE(r.q, 0) > 0 THEN 'partial' ELSE 'ordered' END status
  FROM orders o JOIN items i ON i.id = o.item_id JOIN vendors v ON v.id = i.vendor_id
  JOIN parts p ON p.id = o.part_id JOIN storage s ON s.id = i.storage_id
  LEFT JOIN users u ON u.id = o.ordered_by
  LEFT JOIN (SELECT order_id, SUM(qty_received) q, MAX(received_date) last_received FROM lots GROUP BY order_id) r
    ON r.order_id = o.id;
CREATE VIEW v_lots AS SELECT l.*, i.name item_name, i.barcode item_barcode, i.item_no, i.catalog_no, i.unit,
  i.vendor_id, v.name vendor_name, p.name part_name, s.name storage_name, o.order_no, o.order_date,
  ob.name ordered_by_name, ru.name received_by_name, qu.name qc_by_name,
  i.qc_form_id, COALESCE(l.lot_no, l.barcode) doc_key,
  (SELECT COUNT(*) FROM docs d WHERE d.item_id = l.item_id AND d.lot_no = COALESCE(l.lot_no, l.barcode) AND NOT d.removed) docs,
  ub.use_by, CAST(julianday(ub.use_by) - julianday(date('now', 'localtime')) AS INTEGER) days_left
  FROM lots l JOIN v_use_by ub ON ub.lot_id = l.id JOIN items i ON i.id = l.item_id JOIN vendors v ON v.id = i.vendor_id
  JOIN parts p ON p.id = l.part_id JOIN storage s ON s.id = l.storage_id
  LEFT JOIN orders o ON o.id = l.order_id LEFT JOIN users ob ON ob.id = o.ordered_by
  LEFT JOIN users ru ON ru.id = l.received_by LEFT JOIN users qu ON qu.id = l.qc_by;
CREATE VIEW v_qc_records AS SELECT q.*, l.barcode, l.lot_no, l.item_id, i.name item_name, i.part_id, u.name performed_name,
  r.name reviewed_name FROM qc_records q JOIN lots l ON l.id = q.lot_id JOIN items i ON i.id = l.item_id
  LEFT JOIN users u ON u.id = q.performed_by LEFT JOIN users r ON r.id = q.reviewed_by;
CREATE VIEW v_items AS SELECT i.*, v.name vendor_name, p.name part_name, s.name storage_name,
  COALESCE(q.stock, 0) stock, COALESCE(q.usable, 0) usable, COALESCE(q.lots, 0) lots, q.next_expiry,
  COALESCE(oo.on_order, 0) on_order,
  CASE WHEN i.min_stock > 0 AND COALESCE(q.usable, 0) <= i.min_stock THEN 'low' ELSE 'ok' END level
  FROM items i JOIN vendors v ON v.id = i.vendor_id JOIN parts p ON p.id = i.part_id
  JOIN storage s ON s.id = i.storage_id
  LEFT JOIN (SELECT item_id, SUM(qty_current) stock, COUNT(*) lots, MIN(use_by) next_expiry,
     SUM(CASE WHEN qc_status = 'fail' OR use_by < date('now', 'localtime') THEN 0 ELSE qty_current END) usable
     FROM lots JOIN v_use_by ON lot_id = lots.id WHERE qty_current > 0 GROUP BY item_id) q ON q.item_id = i.id
  LEFT JOIN (SELECT item_id, SUM(MAX(qty - qty_received, 0)) on_order FROM v_orders
     WHERE status IN ('ordered', 'partial') GROUP BY item_id) oo ON oo.item_id = i.id;
"""

# Steps from each released schema to the next one. The views are always rebuilt afterwards.
UPGRADES = {
    1: """ALTER TABLE items ADD COLUMN item_no TEXT COLLATE NOCASE;
CREATE UNIQUE INDEX ux_items_item_no ON items(item_no) WHERE item_no IS NOT NULL;
ALTER TABLE vendors ADD COLUMN doc_url TEXT;
CREATE TABLE qc_forms(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  version INTEGER NOT NULL DEFAULT 1, spec TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE docs(id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL REFERENCES items(id),
  lot_no TEXT NOT NULL COLLATE NOCASE, kind TEXT NOT NULL, name TEXT NOT NULL, file TEXT NOT NULL UNIQUE,
  sha256 TEXT NOT NULL, source TEXT, added_at TEXT NOT NULL, added_by INTEGER REFERENCES users(id),
  removed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX ix_docs_lot ON docs(item_id, lot_no);
CREATE TABLE qc_records(id INTEGER PRIMARY KEY AUTOINCREMENT, lot_id INTEGER NOT NULL REFERENCES lots(id),
  form_id INTEGER NOT NULL REFERENCES qc_forms(id), form_name TEXT NOT NULL, form_version INTEGER NOT NULL,
  spec TEXT NOT NULL, vals TEXT NOT NULL, result TEXT NOT NULL, notes TEXT,
  performed_by INTEGER REFERENCES users(id), performed_date TEXT NOT NULL,
  reviewed_by INTEGER REFERENCES users(id), reviewed_date TEXT, doc_id INTEGER REFERENCES docs(id));
CREATE INDEX ix_qc_records_lot ON qc_records(lot_id);
ALTER TABLE items ADD COLUMN qc_form_id INTEGER REFERENCES qc_forms(id);""",
}


def upgrade(conn, version):
    """Bring an older file (or a copy of one in memory) up to SCHEMA_VERSION, all or nothing."""
    if not 1 <= version < SCHEMA_VERSION:
        return False
    drop = "".join(f"DROP VIEW {n};" for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall())
    steps = "".join(UPGRADES[v] for v in range(version, SCHEMA_VERSION))
    try:
        conn.executescript(f"BEGIN IMMEDIATE;{drop}{steps}{VIEWS}PRAGMA user_version={SCHEMA_VERSION};COMMIT;")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return True


MASTER = {
    "parts": ["name", "active"],
    "storage": ["name", "active"],
    "vendors": ["name", "contact", "phone", "email", "website", "doc_url", "account_no", "notes", "active"],
    "users": ["name", "initials", "title", "email", "phone", "part_id", "active"],
    "items": ["name", "item_no", "vendor_id", "catalog_no", "part_id", "storage_id", "unit", "qc_required", "min_stock",
              "open_days", "qc_form_id", "notes", "active"],
}
_REFS = {
    "parts": [("items", "part_id"), ("orders", "part_id"), ("lots", "part_id"), ("users", "part_id")],
    "storage": [("items", "storage_id"), ("lots", "storage_id")],
    "vendors": [("items", "vendor_id")],
    "users": [("orders", "ordered_by"), ("lots", "received_by"), ("lots", "qc_by"), ("moves", "user_id"),
              ("docs", "added_by"), ("qc_records", "performed_by"), ("qc_records", "reviewed_by")],
    "items": [("orders", "item_id"), ("lots", "item_id"), ("docs", "item_id")],
    "qc_forms": [("items", "qc_form_id"), ("qc_records", "form_id")],
}


class ReadOnly(Exception):
    pass


def today():
    return date.today().isoformat()


def check_date(value, label, required=False):
    if value in (None, ""):
        if required:
            raise Invalid(T(f"{label}을(를) 입력하세요.", f"Enter {label}."))
        return None
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        raise Invalid(T(f"{label} 날짜 형식이 올바르지 않습니다: {value}", f"{label} is not a valid date: {value}")) from None


def check_qty(value, label, allow_zero=False):
    try:
        n = round(float(value), 4)
    except (TypeError, ValueError):
        n = -1
    if not (n > 0 or (allow_zero and n == 0)) or n > 1e9:
        raise Invalid(T(f"{label}을(를) 올바르게 입력하세요.", f"Enter a valid {label}."))
    return n


def fmt_qty(n):
    return f"{n:,.4f}".rstrip("0").rstrip(".") if n is not None else ""


def sqlite_uri(path, mode):
    p = Path(path).absolute().as_posix()
    # //server/share must keep an empty authority: file:////server/share
    prefix = "file://" if p.startswith("/") else "file:///"
    return f"{prefix}{quote(p, safe='/:')}?mode={mode}"


class Store:
    """The open database.

    Editing: works directly on the shared file while holding the edit lock.
    Viewing: works on an in-memory copy, so viewers never block the editor.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.lock = None
        self.conn = None
        self.actor = ""
        self.actor_id = None
        self.changed = False
        self._stamp = None

    # --- opening -----------------------------------------------------------
    @property
    def editing(self):
        return bool(self.lock and self.lock.held)

    def _connect(self, mode):
        conn = sqlite3.connect(sqlite_uri(self.path, mode), uri=True, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _check_version(self, conn):
        v = conn.execute("PRAGMA user_version").fetchone()[0]
        if v > SCHEMA_VERSION:
            raise Invalid(T("이 데이터는 더 새로운 버전의 프로그램에서 만들어졌습니다. 프로그램을 업데이트하세요.",
                            "This data was made by a newer version. Update the program."))
        return v

    def open_edit(self, takeover=False):
        """Take the edit lock and open the shared file. Raises LockHeld if someone has it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = EditLock(self.path, self.actor)
        (lock.takeover if takeover else lock.acquire)()
        try:
            new = not self.path.exists() or self.path.stat().st_size == 0
            conn = self._connect("rwc")
            try:
                conn.execute("PRAGMA journal_mode=DELETE")
                conn.execute("PRAGMA synchronous=FULL")
                old = self._check_version(conn)
                if 0 < old < SCHEMA_VERSION:
                    self.backup_to(self.backup_dir() / f"{self.path.stem}_before-upgrade_v{old}_{time.strftime('%Y%m%d-%H%M%S')}.db", conn)
                    upgrade(conn, old)
                elif old == 0:
                    if not new and conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]:
                        raise Invalid(T("HLA Lab Work Aid 데이터 파일이 아닙니다.", "Not an HLA Lab Work Aid data file."))
                    self._create(conn)
            except BaseException:
                conn.close()
                raise
        except BaseException:
            lock.release()
            raise
        self._swap(conn, lock)
        self.changed = False
        if not new:
            self.daily_backup()

    def _create(self, conn):
        conn.executescript("BEGIN;" + TABLES + VIEWS + f"PRAGMA user_version={SCHEMA_VERSION};COMMIT;")
        conn.executemany("INSERT INTO parts(name) VALUES(?)", [(n,) for n in DEFAULT_PARTS])
        conn.executemany("INSERT INTO storage(name) VALUES(?)", [(n,) for n in DEFAULT_STORAGE])

    def open_view(self):
        """Load a private copy of the shared file for viewing."""
        stamp = self._file_stamp()
        src = self._connect("ro")
        try:
            version = self._check_version(src)
            mem = sqlite3.connect(":memory:", isolation_level=None)
            src.backup(mem)
            # File locks on network drives can misbehave: never show a half-written copy.
            if mem.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise OSError("inconsistent copy, will retry")
            upgrade(mem, version)  # only this private copy; the shared file changes when somebody edits
        finally:
            src.close()
        mem.row_factory = sqlite3.Row
        self._swap(mem, None)
        self._stamp = stamp

    def _swap(self, conn, lock):
        old_conn, old_lock = self.conn, self.lock
        self.conn, self.lock = conn, lock
        if old_conn:
            old_conn.close()
        if old_lock:
            old_lock.release()

    def _file_stamp(self):
        st = self.path.stat()
        return st.st_mtime_ns, st.st_size

    def refresh_view(self):
        """Reload the viewing copy if the shared file changed. True if reloaded."""
        if self.editing or self._file_stamp() == self._stamp:
            return False
        self.open_view()
        return True

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None
        if self.lock:
            self.lock.release()
            self.lock = None

    # --- backups -----------------------------------------------------------
    def backup_to(self, dest, conn=None):
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".partial")
        tmp.unlink(missing_ok=True)
        out = sqlite3.connect(tmp)
        try:
            (conn or self.conn).backup(out)
        finally:
            out.close()
        os.replace(tmp, dest)
        return dest

    def backup_dir(self):
        return self.path.parent / "backups"

    def daily_backup(self):
        dest = self.backup_dir() / f"{self.path.stem}_{today()}.db"
        if not dest.exists():
            try:
                self.backup_to(dest)
                for old in sorted(self.backup_dir().glob(f"{self.path.stem}_????-??-??.db"))[:-KEEP_BACKUPS]:
                    old.unlink()
            except (OSError, sqlite3.Error):
                return None
        return dest

    def restore_from(self, source):
        """Replace all data with a backup. The current data is backed up first."""
        self._require_edit()
        src = sqlite3.connect(sqlite_uri(source, "ro"), uri=True)
        try:
            ok = src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not ok or not {"items", "lots", "orders", "audit"} <= tables or (version := self._check_version(src)) < 1:
                raise Invalid(T("올바른 백업 파일이 아닙니다.", "This is not a valid backup file."))
            safety = self.backup_to(self.backup_dir() / f"{self.path.stem}_before-restore_{time.strftime('%Y%m%d-%H%M%S')}.db")
            used = self.rows("SELECT name, seq FROM sqlite_sequence")
            src.backup(self.conn)
            upgrade(self.conn, version)
        except sqlite3.DatabaseError:
            raise Invalid(T("올바른 백업 파일이 아닙니다.", "This is not a valid backup file.")) from None
        finally:
            src.close()
        with self.write():
            # Labels printed since the backup still exist: never hand out their numbers again.
            for r in used:
                self.conn.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (r["seq"], r["name"]))
                self.conn.execute("INSERT INTO sqlite_sequence(name, seq) SELECT ?, ? WHERE NOT EXISTS "
                                  "(SELECT 1 FROM sqlite_sequence WHERE name=?)", (r["name"], r["seq"], r["name"]))
            self.log("restore", Path(source).name)
        return safety

    # --- reading -----------------------------------------------------------
    def rows(self, sql, args=()):
        return [dict(r) for r in self.conn.execute(sql, args)]

    def row(self, sql, args=()):
        r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    def value(self, sql, args=()):
        r = self.conn.execute(sql, args).fetchone()
        return r[0] if r else None

    def lot(self, lot_id):
        return self.row("SELECT * FROM v_lots WHERE id=?", (lot_id,))

    def order(self, order_id):
        return self.row("SELECT * FROM v_orders WHERE id=?", (order_id,))

    def item(self, item_id):
        return self.row("SELECT * FROM v_items WHERE id=?", (item_id,))

    def next_order_no(self):
        prefix = f"PO-{date.today():%Y%m%d}-"
        n = self.value("SELECT MAX(CAST(substr(order_no, ?) AS INTEGER)) FROM orders WHERE order_no LIKE ?",
                       (len(prefix) + 1, prefix + "%")) or 0
        return f"{prefix}{n + 1:02d}"

    # --- writing -----------------------------------------------------------
    def _require_edit(self):
        if not self.editing:
            raise ReadOnly()

    @contextmanager
    def write(self):
        """One all-or-nothing change, allowed only while this PC owns the edit lock."""
        self._require_edit()
        if self.conn.in_transaction:  # joined into an outer change (imports)
            yield
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.lock.verify()
            yield
            self.lock.verify()
            self.conn.execute("COMMIT")
            self.changed = True
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def log(self, action, detail):
        import socket
        self.conn.execute("INSERT INTO audit(ts, user, pc, action, detail) VALUES(?,?,?,?,?)",
                          (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), self.actor, socket.gethostname(), action, detail))

    def _update(self, table, row_id, data):
        self.conn.execute(f"UPDATE {table} SET {', '.join(k + '=?' for k in data)} WHERE id=?", (*data.values(), row_id))

    def _insert(self, table, data):
        return self.conn.execute(f"INSERT INTO {table}({', '.join(data)}) VALUES({', '.join('?' * len(data))})",
                                 tuple(data.values())).lastrowid

    @staticmethod
    def _diff(old, new):
        return "; ".join(f"{k}: {old.get(k)} → {v}" for k, v in new.items() if old.get(k) != v)

    def save(self, table, data, row_id=None):
        """Add or edit a part, storage place, vendor, user or item."""
        data = {k: (v.strip() or None if isinstance(v, str) else v) for k, v in data.items() if k in MASTER[table]}
        if (row_id is None or "name" in data) and not data.get("name"):
            raise Invalid(T("이름을 입력하세요.", "Enter a name."))
        if table == "items":
            for key, ko, en in (("catalog_no", "카탈로그 번호", "the catalog number"), ("vendor_id", "벤더", "a vendor"),
                                ("part_id", "파트", "a part"), ("storage_id", "보관 장소", "a storage place")):
                if (row_id is None or key in data) and not data.get(key):
                    raise Invalid(T(f"{ko}을(를) 입력하세요.", f"Enter {en}."))
            if data.get("item_no"):
                other = self.row("SELECT name, active FROM items WHERE item_no=? AND id IS NOT ?", (data["item_no"], row_id))
                if other:
                    hidden = "" if other["active"] else T(" (숨긴 항목)", " (hidden)")
                    raise Invalid(T(f"Item # {data['item_no']}은(는) 이미 다른 아이템의 번호입니다: {other['name']}{hidden}",
                                    f"Item # {data['item_no']} already belongs to another item: {other['name']}{hidden}"))
            if "min_stock" in data:
                data["min_stock"] = check_qty(data["min_stock"] or 0, T("최소 재고", "minimum stock"), True)
            if data.get("open_days") is not None:
                data["open_days"] = int(check_qty(data["open_days"], T("개봉 후 사용 기한", "days usable after opening"), True)) or None
            if "unit" in data:
                data["unit"] = data["unit"] or "ea"
        if data.get("doc_url"):
            docs.check_address(data["doc_url"])
        with self.write():
            try:
                if row_id is None:
                    row_id = self._insert(table, data)
                    if table == "items":
                        self._update("items", row_id, {"barcode": item_barcode(row_id)})
                    self.log(f"add {table}", data["name"])
                else:
                    old = self.row(f"SELECT * FROM {table} WHERE id=?", (row_id,))
                    diff = self._diff(old, data)
                    if diff:
                        self._update(table, row_id, data)
                        self.log(f"edit {table}", f"{old['name']}: {diff}")
            except sqlite3.IntegrityError:
                raise Invalid(T("같은 벤더에 같은 카탈로그 번호가 이미 있습니다.", "This vendor already has that catalog number.")
                              if table == "items" else
                              T("같은 이름이 이미 있습니다.", "That name already exists.")) from None
        return row_id

    def in_use(self, table, row_id):
        return any(self.value(f"SELECT 1 FROM {t} WHERE {c}=? LIMIT 1", (row_id,)) for t, c in _REFS[table])

    def remove(self, table, row_id):
        """Delete if nothing refers to it; otherwise hide it so past records stay intact."""
        name = self.value(f"SELECT name FROM {table} WHERE id=?", (row_id,))
        with self.write():
            if self.in_use(table, row_id):
                self._update(table, row_id, {"active": 0})
                self.log(f"hide {table}", name)
                return "hidden"
            self.conn.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
            self.log(f"delete {table}", name)
            return "deleted"

    def save_order(self, data, row_id=None):
        d = {"order_no": (data.get("order_no") or "").strip(), "item_id": data.get("item_id"),
             "part_id": data.get("part_id"), "qty": check_qty(data.get("qty"), T("주문 수량", "order quantity")),
             "order_date": check_date(data.get("order_date"), T("주문일", "order date"), True),
             "ordered_by": data.get("ordered_by"), "notes": (data.get("notes") or "").strip() or None}
        if not d["order_no"]:
            raise Invalid(T("주문 번호를 입력하세요.", "Enter the order number."))
        item = self.item(d["item_id"]) if d["item_id"] else None
        if not item:
            raise Invalid(T("아이템을 선택하세요.", "Choose an item."))
        d["part_id"] = d["part_id"] or item["part_id"]
        with self.write():
            if row_id is None:
                row_id = self._insert("orders", d)
                self.log("add order", f"{d['order_no']}: {item['name']} × {fmt_qty(d['qty'])}")
            else:
                old = self.row("SELECT * FROM orders WHERE id=?", (row_id,))
                if old["item_id"] != d["item_id"] and self.value("SELECT 1 FROM lots WHERE order_id=?", (row_id,)):
                    raise Invalid(T("이미 수령한 주문은 아이템을 바꿀 수 없습니다.", "Items on a received order cannot be changed."))
                diff = self._diff(old, d)
                if diff:
                    self._update("orders", row_id, d)
                    self.log("edit order", f"{old['order_no']}: {diff}")
        return row_id

    def set_cancelled(self, order_id, cancelled=True):
        o = self.order(order_id)
        with self.write():
            self._update("orders", order_id, {"cancelled": int(cancelled)})
            self.log("cancel order" if cancelled else "reopen order", f"{o['order_no']}: {o['item_name']}")

    def receive(self, data, order_id=None, per_unit=False):
        """Record a delivery. Returns the new lot ids (one, or one per unit)."""
        order = self.order(order_id) if order_id else None
        if order and order["status"] == "cancelled":
            raise Invalid(T("취소된 주문입니다.", "This order was cancelled."))
        item = self.item(order["item_id"] if order else data.get("item_id"))
        if not item:
            raise Invalid(T("아이템을 선택하세요.", "Choose an item."))
        qty = check_qty(data.get("qty"), T("수령 수량", "received quantity"))
        current = check_qty(data["qty_current"], T("현재 수량", "current quantity"), True) if "qty_current" in data else qty
        if current > qty:
            raise Invalid(T("현재 수량이 수령 수량보다 많습니다.", "Current quantity is larger than received."))
        if per_unit and (qty != int(qty) or qty > 500):
            raise Invalid(T("개별 바코드는 1~500의 정수 수량에만 만들 수 있습니다.",
                            "Individual barcodes need a whole quantity from 1 to 500."))
        received = check_date(data.get("received_date"), T("수령일", "received date"), True)
        if order and received < order["order_date"]:
            raise Invalid(T("수령일이 주문일보다 빠릅니다.", "Received date is before the order date."))
        qc = int(bool(data.get("qc_required", item["qc_required"])))
        qc_status = data.get("qc_status") or ("pending" if qc else "na")
        base = {"order_id": order_id, "item_id": item["id"],
                "part_id": data.get("part_id") or (order["part_id"] if order else item["part_id"]),
                "lot_no": (data.get("lot_no") or "").strip() or None,
                "expiry": check_date(data.get("expiry"), T("유효기간", "expiration date")),
                "opened_date": check_date(data.get("opened_date"), T("개봉일", "opened date")),
                "received_date": received, "received_by": data.get("received_by"),
                "storage_id": data.get("storage_id") or item["storage_id"], "qc_required": qc, "qc_status": qc_status,
                "qc_date": data.get("qc_date"), "qc_by": data.get("qc_by"),
                "notes": (data.get("notes") or "").strip() or None}
        ids = []
        with self.write():
            for _ in range(int(qty) if per_unit else 1):
                q = 1 if per_unit else qty
                c = 1 if per_unit else current
                lot_id = self._insert("lots", {**base, "qty_received": q, "qty_current": c})
                self._update("lots", lot_id, {"barcode": lot_barcode(lot_id)})
                self._move(lot_id, "receive", q, data.get("received_by"), None)
                if c != q:
                    self._move(lot_id, "adjust", c - q, None, "import")
                ids.append(lot_id)
            self.log("receive", f"{item['name']} × {fmt_qty(qty)} ({lot_barcode(ids[0])}"
                     + (f"–{lot_barcode(ids[-1])})" if len(ids) > 1 else ")"))
        return ids

    def _move(self, lot_id, kind, delta, user_id, note, run_ref=None):
        self._insert("moves", {"lot_id": lot_id, "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "kind": kind,
                               "delta": round(delta, 4), "user_id": user_id, "run_ref": (run_ref or "").strip() or None,
                               "note": (note or "").strip() or None})

    def update_lot(self, lot_id, data):
        d = {k: data[k] for k in ("lot_no", "received_by", "storage_id", "part_id", "notes") if k in data}
        for k in ("lot_no", "notes"):
            if k in d:
                d[k] = (d[k] or "").strip() or None
        if "expiry" in data:
            d["expiry"] = check_date(data["expiry"], T("유효기간", "expiration date"))
        if "opened_date" in data:
            d["opened_date"] = check_date(data["opened_date"], T("개봉일", "opened date"))
        if "received_date" in data:
            d["received_date"] = check_date(data["received_date"], T("수령일", "received date"), True)
        if "qc_required" in data:
            d["qc_required"] = int(bool(data["qc_required"]))
        old = self.lot(lot_id)
        if "qc_required" in d and d["qc_required"] != old["qc_required"]:
            d.update(qc_status="pending" if d["qc_required"] else "na", qc_date=None, qc_by=None)
        diff = self._diff(old, d)
        if diff:
            with self.write():
                self._update("lots", lot_id, d)
                key = self.lot(lot_id)["doc_key"]
                if key != old["doc_key"] and not self.value("SELECT 1 FROM v_lots WHERE item_id=? AND doc_key=? COLLATE NOCASE",
                                                            (old["item_id"], old["doc_key"])):
                    self.conn.execute("UPDATE docs SET lot_no=? WHERE item_id=? AND lot_no=?", (key, old["item_id"], old["doc_key"]))
                self.log("edit lot", f"{old['barcode']}: {diff}")

    def set_qc(self, lot_id, status, user_id=None, when=None, note=None):
        if status not in ("pending", "pass", "fail"):
            raise ValueError(status)
        old = self.lot(lot_id)
        done = status != "pending"
        with self.write():
            self._update("lots", lot_id, {"qc_required": 1, "qc_status": status, "qc_by": user_id if done else None,
                                          "qc_date": (when or today()) if done else None})
            self.log("qc", f"{old['barcode']} {old['item_name']}: {old['qc_status']} → {status}"
                     + (f" ({note.strip()})" if note and note.strip() else ""))

    def change_stock(self, lot_id, kind, qty, user_id=None, note=None, run_ref=None):
        """kind 'use'/'dispose' take qty away; 'adjust' sets the counted quantity."""
        with self.write():
            lot = self.lot(lot_id)
            if kind == "adjust":
                new = check_qty(qty, T("실제 수량", "counted quantity"), True)
            else:
                n = check_qty(qty, T("수량", "quantity"))
                if n > lot["qty_current"]:
                    raise Invalid(T(f"현재 수량({fmt_qty(lot['qty_current'])})보다 많습니다.",
                                    f"More than the current quantity ({fmt_qty(lot['qty_current'])})."))
                new = round(lot["qty_current"] - n, 4)
            delta = round(new - lot["qty_current"], 4)
            if delta:
                self._update("lots", lot_id, {"qty_current": new})
                self._move(lot_id, kind, delta, user_id, note, run_ref)
                self.log(kind, f"{lot['barcode']} {lot['item_name']}: {fmt_qty(lot['qty_current'])} → {fmt_qty(new)}")
        return new

    def open_unit(self, lot_id, when=None, user_id=None):
        """Mark one unit as opened. If more are left sealed, the opened one gets its own barcode."""
        when = check_date(when or today(), T("개봉일", "opened date"), True)
        with self.write():
            lot = self.row("SELECT * FROM lots WHERE id=?", (lot_id,))
            if not lot["qty_current"]:
                raise Invalid(T("남은 수량이 없습니다.", "Nothing left in stock."))
            if lot["opened_date"]:
                raise Invalid(T("이미 개봉한 항목입니다.", "Already opened."))
            if when < lot["received_date"]:
                raise Invalid(T("개봉일이 수령일보다 빠릅니다.", "Opened date is before the received date."))
            new_id = lot_id
            if lot["qty_current"] > 1:
                new_id = self._insert("lots", {**{k: v for k, v in lot.items() if k not in ("id", "barcode")},
                                               "qty_received": 1, "qty_current": 1})
                self._update("lots", new_id, {"barcode": lot_barcode(new_id)})
                self._update("lots", lot_id, {"qty_received": round(lot["qty_received"] - 1, 4),
                                              "qty_current": round(lot["qty_current"] - 1, 4)})
                self._move(lot_id, "split", -1, user_id, f"→ {lot_barcode(new_id)}")
                self._move(new_id, "split", 1, user_id, f"← {lot['barcode']}")
            self._update("lots", new_id, {"opened_date": when})
            self.log("open", f"{lot['barcode']} → {lot_barcode(new_id)} ({when})")
        return new_id

    def is_new_lot(self, item_id, lot_no):
        """True if this lot number has not been received for the item before."""
        return bool(lot_no) and not self.value("SELECT 1 FROM lots WHERE item_id=? AND lot_no=? COLLATE NOCASE", (item_id, lot_no))

    def use_first(self, lot):
        """A usable lot of the same item that runs out sooner than this one, if any."""
        return self.row("SELECT * FROM v_lots WHERE item_id=? AND id<>? AND qty_current>0 AND days_left>=0 AND qc_status IN "
                        "('na','pass') AND use_by < COALESCE(?, '9999') ORDER BY use_by LIMIT 1",
                        (lot["item_id"], lot["id"], lot["use_by"]))

    def undo_receive(self, lot_id):
        """Remove a delivery entered by mistake, only while nothing has happened to it."""
        lot = self.lot(lot_id)
        if self.value("SELECT COUNT(*) FROM moves WHERE lot_id=?", (lot_id,)) > 1 or lot["qc_status"] in ("pass", "fail") \
                or self.value("SELECT 1 FROM qc_records WHERE lot_id=?", (lot_id,)):
            raise Invalid(T("이미 사용하거나 QC를 기록한 항목은 수령 취소할 수 없습니다. 수량 조정이나 폐기를 사용하세요.",
                            "Already used or QC-recorded. Adjust the quantity or dispose of it instead."))
        with self.write():
            self.conn.execute("DELETE FROM moves WHERE lot_id=?", (lot_id,))
            self.conn.execute("DELETE FROM lots WHERE id=?", (lot_id,))
            self.log("undo receive", f"{lot['barcode']} {lot['item_name']} × {fmt_qty(lot['qty_received'])}")

    # --- documents ---------------------------------------------------------
    def lot_docs(self, lot):
        return self.rows("SELECT d.*, u.name added_name FROM docs d LEFT JOIN users u ON u.id=d.added_by "
                         "WHERE d.item_id=? AND d.lot_no=? AND NOT d.removed ORDER BY d.id DESC", (lot["item_id"], lot["doc_key"]))

    def add_doc(self, lot_id, name, data, kind, source=None, user_id=None):
        """Keep a file under documents/ and tie it to the lot number."""
        docs.check_file(name, data)
        lot, sha = self.lot(lot_id), docs.digest(data)
        if any(d["sha256"] == sha for d in self.lot_docs(lot)):
            raise Invalid(T(f"이 Lot에 이미 저장된 문서입니다: {name}", f"Already filed for this lot: {name}"))
        name = docs.clean_name(name)
        folder = Path("documents") / docs.clean_name(f"{lot['item_barcode']} {lot['item_name']}".replace(".", " "), 50) \
            / docs.clean_name(lot["doc_key"].replace(".", "_"), 40)
        with self.write():
            base = self.path.parent
            (base / folder).mkdir(parents=True, exist_ok=True)
            rel, n = folder / name, 1
            while (base / rel).exists():
                n += 1
                rel = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
            tmp = base / folder / f"~{os.getpid()}.partial"
            try:
                tmp.write_bytes(data)
                if docs.digest(tmp.read_bytes()) != sha:
                    raise OSError(T("문서를 저장하는 중 내용이 달라졌습니다. 다시 시도하세요.", "The file changed while it was being saved. Try again."))
                os.rename(tmp, base / rel)
            finally:
                tmp.unlink(missing_ok=True)
            try:
                doc_id = self._insert("docs", {"item_id": lot["item_id"], "lot_no": lot["doc_key"], "kind": kind, "name": name,
                                               "file": rel.as_posix(), "sha256": sha, "source": source, "added_by": user_id,
                                               "added_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                self.log("add document", f"{lot['item_name']} Lot {lot['doc_key']}: {name}")
            except BaseException:
                (base / rel).unlink(missing_ok=True)
                raise
        return doc_id

    def read_doc(self, doc_id):
        """(row, content), refusing a file that is missing or no longer what was filed."""
        d = self.row("SELECT * FROM docs WHERE id=?", (doc_id,))
        try:
            data = (self.path.parent / d["file"]).read_bytes()
        except FileNotFoundError:
            raise Invalid(T(f"공유 폴더에 파일이 없습니다: {d['file']}", f"The file is missing from the shared folder: {d['file']}")) from None
        if docs.digest(data) != d["sha256"]:
            raise Invalid(T(f"저장한 뒤에 파일 내용이 바뀌었습니다. 원본을 다시 받아 저장하세요: {d['file']}",
                            f"The file was changed after it was filed. File the original again: {d['file']}"))
        return d, data

    def remove_doc(self, doc_id):
        """Take a document off the lot. The file and its history entry stay."""
        d = self.row("SELECT * FROM docs WHERE id=?", (doc_id,))
        with self.write():
            self._update("docs", doc_id, {"removed": 1})
            self.log("remove document", f"Lot {d['lot_no']}: {d['name']} ({d['file']})")

    # --- QC forms and records ----------------------------------------------
    def save_qc_form(self, name, spec, row_id=None, item_ids=None, active=1):
        """Add or change a form. A form that has records gets a new version, so old records keep theirs."""
        from .qcform import check_spec, dumps
        name = (name or "").strip()
        if not name:
            raise Invalid(T("양식 이름을 입력하세요.", "Enter a name for the form."))
        if self.value("SELECT 1 FROM qc_forms WHERE name=? AND id IS NOT ?", (name, row_id)):
            raise Invalid(T("같은 이름의 양식이 이미 있습니다.", "A form with that name already exists."))
        text = dumps(check_spec(spec))
        with self.write():
            if row_id is None:
                row_id = self._insert("qc_forms", {"name": name, "spec": text, "active": active})
                self.log("add qc form", name)
            else:
                old = self.row("SELECT * FROM qc_forms WHERE id=?", (row_id,))
                changed = old["spec"] != text
                used = self.value("SELECT 1 FROM qc_records WHERE form_id=? AND form_version=?", (row_id, old["version"]))
                version = old["version"] + (1 if changed and used else 0)
                self._update("qc_forms", row_id, {"name": name, "spec": text, "version": version, "active": active})
                if changed or old["name"] != name or old["active"] != active:
                    self.log("edit qc form", f"{old['name']} v{old['version']} → {name} v{version}")
            if item_ids is not None:
                for i in self.rows("SELECT id, name, qc_form_id FROM items"):
                    want = row_id if i["id"] in item_ids else None if i["qc_form_id"] == row_id else i["qc_form_id"]
                    if want != i["qc_form_id"]:
                        self._update("items", i["id"], {"qc_form_id": want})
                        self.log("edit items", f"{i['name']}: qc form → {name if want else '-'}")
        return row_id

    def qc_record(self, record_id):
        import json
        r = self.row("SELECT * FROM v_qc_records WHERE id=?", (record_id,))
        r["spec"], r["vals"] = json.loads(r["spec"]), json.loads(r["vals"])
        return r

    def save_qc_record(self, lot_id, form_id, values, performed_by, day, notes=None):
        """Judge a filled-in form, keep it, and set the lot's QC status from it."""
        import json

        from .qcform import dumps, overall
        form = self.row("SELECT * FROM qc_forms WHERE id=?", (form_id,))
        result, missing = overall(json.loads(form["spec"]), values)
        if missing:
            raise Invalid(T("아직 비어 있습니다: ", "Still empty: ") + ", ".join(missing))
        if not performed_by:
            raise Invalid(T("수행자를 선택하세요.", "Choose who performed the QC."))
        day = check_date(day, T("QC 날짜", "QC date"), True)
        with self.write():
            rid = self._insert("qc_records", {"lot_id": lot_id, "form_id": form_id, "form_name": form["name"], "form_version": form["version"],
                                              "spec": form["spec"], "vals": dumps(values), "result": result, "performed_by": performed_by,
                                              "performed_date": day, "notes": (notes or "").strip() or None})
            self.set_qc(lot_id, result, performed_by, day, f"{form['name']} v{form['version']}, record {rid}")
        return rid

    def review_qc_record(self, record_id, user_id, day):
        r = self.qc_record(record_id)
        if not user_id:
            raise Invalid(T("검토자를 선택하세요.", "Choose the reviewer."))
        if r["reviewed_by"]:
            raise Invalid(T("이미 검토한 기록입니다.", "This record has already been reviewed."))
        day = check_date(day, T("검토일", "review date"), True)
        if day < r["performed_date"]:
            raise Invalid(T("검토일이 QC 날짜보다 빠릅니다.", "The review date is before the QC date."))
        with self.write():
            self._update("qc_records", record_id, {"reviewed_by": user_id, "reviewed_date": day})
            self.log("review qc", f"{r['barcode']} {r['item_name']}: record {record_id}")

    def file_qc_record(self, record_id, data):
        """File the finished PDF of a record with its lot, in place of an earlier one."""
        r = self.qc_record(record_id)
        with self.write():
            new = self.add_doc(r["lot_id"], f"QC {r['lot_no'] or r['barcode']} {r['form_name']} no {record_id}.pdf", data, "qc", None, r["performed_by"])
            if r["doc_id"]:
                self.remove_doc(r["doc_id"])
            self._update("qc_records", record_id, {"doc_id": new})
        return new
