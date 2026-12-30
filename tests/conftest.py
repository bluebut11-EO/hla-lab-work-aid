import os
import sys
from pathlib import Path

if sys.platform != "win32":  # the offscreen screen has no fonts on Windows, so every width would be wrong
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from hlalab import demo, i18n  # noqa: E402
from hlalab.db import DEFAULT_PARTS, Store  # noqa: E402, F401


@pytest.fixture(autouse=True)
def english():
    i18n.set_lang("en")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "share" / "HLA_Lab_Aid.db")
    s.actor = "Tester"
    s.open_edit()
    yield s
    s.close()


@pytest.fixture
def stocked(store):
    """One vendor, one user, one QC item with an order of 5."""
    v = store.save("vendors", {"name": "V"})
    u = store.save("users", {"name": "U"})
    i = store.save("items", {"name": "Kit", "vendor_id": v, "catalog_no": "C-1", "part_id": 1, "storage_id": 2, "qc_required": 1,
                             "min_stock": 2, "open_days": 30})
    o = store.save_order({"order_no": "PO-1", "item_id": i, "qty": 5, "order_date": "2026-01-05", "ordered_by": u})
    store.ids = {"v": v, "u": u, "i": i, "o": o}
    return store


@pytest.fixture
def full(store):
    demo.seed(store)
    return store
