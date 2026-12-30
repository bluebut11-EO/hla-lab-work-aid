"""Per-computer settings (folders, language, last user). Never stored in the shared file."""
import json
import os
import sys
from pathlib import Path

DB_NAME = "HLA_Lab_Aid.db"

DEFAULTS = {
    "lang": "", "local_dir": "", "shared_dir": "", "user_id": None, "setup_done": False,
    "idle_minutes": 15, "label_size": "57x32", "publish": ["xlsx"], "expiry_days": 60,
}


def config_path():
    env = os.environ.get("HLALAB_CONFIG")
    if env:
        return Path(env)
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "HLALabWorkAid" / "config.json"


def documents_dir():
    if sys.platform == "win32":
        import ctypes
        buf = ctypes.create_unicode_buffer(520)
        # CSIDL_PERSONAL: follows OneDrive / IT folder redirection
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    return Path.home() / "Documents"


def installer_defaults():
    """Folders chosen on the installer's page (key=value lines beside the exe)."""
    out = {}
    path = Path(sys.executable).parent / "install_defaults.txt"
    if getattr(sys, "frozen", False) and path.exists():
        for line in path.read_text("utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            if key in ("local_dir", "shared_dir") and value.strip():
                out[key] = value.strip()
    return out


class Config(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        self.path = config_path()
        self.update(installer_defaults())
        try:
            self.update(json.loads(self.path.read_text("utf-8")))
        except (OSError, ValueError):
            pass
        if not self["local_dir"]:
            self["local_dir"] = str(documents_dir() / "HLA Lab Work Aid")
        if not self["shared_dir"]:
            self["shared_dir"] = str(Path(self["local_dir"]) / "Shared")

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(self), ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, self.path)

    def local(self, sub):
        path = Path(self["local_dir"]) / sub
        path.mkdir(parents=True, exist_ok=True)
        return path
