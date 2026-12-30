"""Run the whole demo and keep pictures and exports: python tools/screenshots.py OUT [ko|en]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hlalab.selfcheck import main  # noqa: E402

code = main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "ko")
print((Path(sys.argv[1]) / "result.json").read_text("utf-8"))
sys.exit(code)
