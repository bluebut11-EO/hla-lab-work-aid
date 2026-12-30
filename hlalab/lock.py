"""One-editor-at-a-time lock kept as a small file next to the shared database.

The file is created atomically, so two computers can never both succeed. The
holder rewrites it every few seconds; a lock that has not moved for STALE_AFTER
seconds belongs to a crashed or disconnected computer and may be taken over.
Ages are measured with the file server's clock, never by comparing two PCs.
"""
import json
import os
import socket
import threading
import time
import uuid
from pathlib import Path

HEARTBEAT = 15
STALE_AFTER = 120
TAKEOVER_PATIENCE = 3
_SIZE = 1024


class LockHeld(Exception):
    def __init__(self, info):
        super().__init__("locked")
        self.info = info


class LockLost(Exception):
    pass


class EditLock:
    def __init__(self, db_path, user=""):
        self.path = Path(db_path).with_suffix(".lock")
        self.token = uuid.uuid4().hex
        self.user = user
        self.held = False
        self._since = None
        self._stop = threading.Event()
        self._thread = None
        self._io = threading.Lock()

    def _payload(self):
        data = {"token": self.token, "user": self.user, "pc": socket.gethostname(),
                "since": self._since, "beat": time.time()}
        raw = json.dumps(data).encode("ascii")
        return raw.ljust(_SIZE)

    def read(self, path=None):
        """Lock contents, None if there is no lock, {} if it exists but is unreadable."""
        for _ in range(4):
            try:
                return json.loads(Path(path or self.path).read_bytes())
            except FileNotFoundError:
                return None
            except (ValueError, OSError):
                time.sleep(0.05)
        return {}

    def age(self, path=None):
        probe = self.path.with_name(f".probe-{self.token}")
        try:
            probe.write_bytes(b"x")
            return max(0.0, probe.stat().st_mtime - Path(path or self.path).stat().st_mtime)
        except OSError:
            return 0.0
        finally:
            try:
                probe.unlink()
            except OSError:
                pass

    def status(self):
        info = self.read()
        if info is None:
            return None
        info = dict(info)
        info["age"] = self.age()
        info["stale"] = info["age"] > STALE_AFTER
        return info

    def acquire(self):
        self._since = time.strftime("%Y-%m-%d %H:%M")
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        for attempt in range(5):
            try:
                fd = os.open(self.path, flags)
                break
            except (FileExistsError, PermissionError) as e:
                info = self.status()
                if info is not None:
                    raise LockHeld(info) from None
                # Just released (Windows may still be deleting it), or no right to write here
                if attempt == 4:
                    if isinstance(e, PermissionError):
                        raise
                    raise LockHeld({}) from None
                time.sleep(0.1)
        with os.fdopen(fd, "wb") as f:
            f.write(self._payload())
        self.held = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._beat, daemon=True)
        self._thread.start()

    def takeover(self):
        """Replace a lock whose owner has gone quiet. Raises LockHeld if it is alive.

        A second exclusive file lets only one computer at a time do this, so
        nobody can remove a lock that another one has just taken over.
        """
        guard = self.path.with_name(self.path.name + ".takeover")
        try:
            os.close(os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except (FileExistsError, PermissionError):
            if self.age(guard) > STALE_AFTER:  # left by a crash; the next try will work
                guard.unlink(missing_ok=True)
            raise LockHeld(self.status() or {}) from None
        try:
            # Windows refuses to delete a file while another PC is reading it, and a
            # deleted one can linger for a moment. Neither means somebody is editing.
            give_up = time.monotonic() + TAKEOVER_PATIENCE
            while True:
                old = self.status()
                if old and old.get("token") and not old["stale"]:
                    raise LockHeld(old)
                try:
                    if old is None:
                        return self.acquire()
                    if old["stale"]:
                        self.path.unlink()
                        continue
                except LockHeld as e:
                    if e.info.get("token"):
                        raise
                except OSError:
                    pass
                if time.monotonic() > give_up:
                    raise LockHeld(self.status() or {})
                time.sleep(0.05)
        finally:
            for _ in range(10):
                try:
                    guard.unlink(missing_ok=True)
                    break
                except OSError:
                    time.sleep(0.05)

    def verify(self):
        """Raise LockLost unless this process still owns the lock file."""
        if not self.held or (self.read() or {}).get("token") != self.token:
            self.held = False
            raise LockLost()

    def refresh(self):
        with self._io:
            if not self.held:
                return
            try:
                with open(self.path, "r+b") as f:
                    if json.loads(f.read()).get("token") != self.token:
                        self.held = False
                        return
                    f.seek(0)
                    f.write(self._payload())
            except FileNotFoundError:
                # The lock was removed, or the share is gone. verify() decides on the next write.
                pass
            except (OSError, ValueError):
                pass

    def _beat(self):
        while not self._stop.wait(HEARTBEAT):
            self.refresh()

    def release(self):
        self._stop.set()
        with self._io:
            if not self.held:
                return
            self.held = False
            for _ in range(10):
                if (self.read() or {}).get("token") != self.token:
                    return
                try:
                    self.path.unlink()
                    return
                except OSError:
                    time.sleep(0.05)
