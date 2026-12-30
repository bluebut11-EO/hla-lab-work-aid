import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hlalab import lock
from hlalab.db import ReadOnly, Store
from hlalab.lock import EditLock, LockHeld, LockLost

ROOT = Path(__file__).resolve().parents[1]


def make_stale(path):
    old = time.time() - lock.STALE_AFTER - 60
    os.utime(path, (old, old))


def test_second_person_is_refused_and_told_who(store):
    other = Store(store.path)
    with pytest.raises(LockHeld) as e:
        other.open_edit()
    assert e.value.info["user"] == "Tester" and e.value.info["pc"] and not e.value.info["stale"]
    other.open_view()
    assert other.value("SELECT COUNT(*) FROM parts") == 4
    with pytest.raises(ReadOnly):
        other.save("parts", {"name": "X"})
    other.close()


def test_viewer_sees_saved_changes_after_refresh(store):
    viewer = Store(store.path)
    viewer.open_view()
    assert viewer.refresh_view() is False
    store.save("parts", {"name": "Added"})
    assert viewer.refresh_view() is True
    assert viewer.value("SELECT COUNT(*) FROM parts") == 5
    viewer.close()


def test_handover(store):
    other = Store(store.path)
    other.open_view()
    store.open_view()  # first person stops editing
    other.open_edit()
    other.save("parts", {"name": "By other"})
    store.refresh_view()
    assert store.value("SELECT 1 FROM parts WHERE name='By other'")
    other.close()


def test_live_lock_cannot_be_taken_over(store):
    with pytest.raises(LockHeld):
        Store(store.path).open_edit(takeover=True)


def test_crashed_editor_can_be_replaced_and_cannot_write_afterwards(store):
    make_stale(store.lock.path)
    other = Store(store.path)
    with pytest.raises(LockHeld) as e:
        other.open_edit()
    assert e.value.info["stale"]
    other.open_edit(takeover=True)
    # The first PC wakes from sleep still believing it holds the lock.
    with pytest.raises(LockLost):
        store.save("parts", {"name": "Late"})
    assert not other.value("SELECT 1 FROM parts WHERE name='Late'")
    assert store.editing is False
    other.save("parts", {"name": "OK"})
    store.close()
    assert other.lock.path.exists(), "the loser must not delete the winner's lock"
    other.close()


def test_leftover_takeover_file_heals(store):
    make_stale(store.lock.path)
    guard = store.lock.path.with_name(store.lock.path.name + ".takeover")
    guard.write_bytes(b"")
    make_stale(guard)
    other = Store(store.path)
    with pytest.raises(LockHeld):
        other.open_edit(takeover=True)
    other.open_edit(takeover=True)
    assert not guard.exists()
    other.close()


def test_heartbeat_keeps_lock_fresh_and_updates_name(store):
    make_stale(store.lock.path)
    store.lock.user = "Renamed"
    store.lock.refresh()
    info = store.lock.status()
    assert info["age"] < 5 and info["user"] == "Renamed"


def test_unreadable_lock_counts_as_held(tmp_path):
    p = tmp_path / "a.db"
    p.with_suffix(".lock").write_text("")
    with pytest.raises(LockHeld):
        EditLock(p).acquire()


def test_takeover_waits_for_someone_who_is_only_reading_the_lock(tmp_path):
    db = tmp_path / "a.db"
    lock = db.with_suffix(".lock")
    lock.write_bytes(json.dumps({"token": "dead", "user": "x"}).encode().ljust(1024))
    make_stale(lock)
    reader = open(lock, "rb")  # Windows refuses to delete the file until this is closed
    timer = threading.Timer(0.5, reader.close)
    timer.start()
    mine = EditLock(db, "me")
    mine.takeover()
    mine.verify()
    mine.release()
    timer.join()
    assert not list(tmp_path.glob("*.takeover"))


def test_takeover_gives_up_when_the_old_lock_cannot_be_removed(tmp_path, monkeypatch):
    db = tmp_path / "a.db"
    lock = db.with_suffix(".lock")
    lock.write_bytes(json.dumps({"token": "dead", "user": "x"}).encode().ljust(1024))
    make_stale(lock)
    monkeypatch.setattr("hlalab.lock.TAKEOVER_PATIENCE", 0.2)
    real = Path.unlink

    def refuse(self, missing_ok=False):
        if self == lock:
            raise PermissionError(13, "in use")
        return real(self, missing_ok)
    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(LockHeld) as e:
        EditLock(db, "me").takeover()
    assert e.value.info["user"] == "x" and not list(tmp_path.glob("*.takeover"))


RACE = """
import sys, time
sys.path.insert(0, sys.argv[1])
from hlalab.lock import EditLock, LockHeld
while time.time() < float(sys.argv[3]): pass
l = EditLock(sys.argv[2], sys.argv[4])
try:
    getattr(l, sys.argv[5])(); print("WON", flush=True); time.sleep(3); l.verify(); l.release()
except LockHeld: print("LOST")
"""


@pytest.mark.parametrize("mode", ["acquire", "takeover"])
def test_race_between_real_processes_has_one_winner(tmp_path, mode):
    db = tmp_path / "a.db"
    if mode == "takeover":
        db.with_suffix(".lock").write_bytes(json.dumps({"token": "dead", "user": "x"}).encode().ljust(1024))
        make_stale(db.with_suffix(".lock"))
    at = str(time.time() + 2)
    procs = [subprocess.Popen([sys.executable, "-c", RACE, str(ROOT), str(db), at, f"p{n}", mode], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) for n in range(6)]
    outs = [p.communicate(timeout=60) for p in procs]
    assert [p.returncode for p in procs] == [0] * 6, outs
    assert sorted(o.strip() for o, _ in outs) == ["LOST"] * 5 + ["WON"], outs


def test_killed_program_loses_nothing_saved(tmp_path):
    db = tmp_path / "HLA_Lab_Aid.db"
    code = ("import sys,os;sys.path.insert(0,sys.argv[1]);from hlalab.db import Store;s=Store(sys.argv[2]);s.open_edit();"
            "s.save('parts',{'name':'Saved'});s.conn.execute('BEGIN IMMEDIATE');"
            "s.conn.execute(\"INSERT INTO parts(name) VALUES('Half')\");os._exit(1)")
    subprocess.run([sys.executable, "-c", code, str(ROOT), str(db)])
    make_stale(db.with_suffix(".lock"))
    s = Store(db)
    s.open_edit(takeover=True)
    names = [r["name"] for r in s.rows("SELECT name FROM parts")]
    assert "Saved" in names and "Half" not in names
    assert s.value("PRAGMA integrity_check") == "ok"
    s.close()
