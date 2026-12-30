"""Draw the app icon and the small arrows: python tools/make_assets.py (needs pillow)."""
from pathlib import Path

from PIL import Image, ImageDraw

out = Path(__file__).resolve().parents[1] / "hlalab" / "assets"
for name, pts in (("down", [(12, 24), (32, 44), (52, 24)]), ("up", [(12, 42), (32, 22), (52, 42)])):
    im = Image.new("RGBA", (64, 64))
    ImageDraw.Draw(im).line(pts, fill="#3c4c5a", width=9, joint="curve")
    im.resize((32, 32), Image.LANCZOS).save(out / f"{name}.png")
im = Image.new("RGBA", (512, 512))
d = ImageDraw.Draw(im)
d.rounded_rectangle((16, 16, 496, 496), 96, fill="#14344c")
d.rounded_rectangle((176, 96, 336, 136), 14, fill="#8fc1e6")  # vial cap
d.rounded_rectangle((192, 136, 320, 416), 40, fill="#ffffff")
d.rounded_rectangle((192, 270, 320, 416), 40, fill="#1f6aa5")
d.rectangle((192, 270, 320, 330), fill="#1f6aa5")
for x, w in ((208, 10), (226, 5), (240, 14), (262, 6), (276, 10), (294, 12)):  # barcode on the vial
    d.rectangle((x, 170, x + w, 240), fill="#14344c")
im.resize((256, 256), Image.LANCZOS).save(out / "icon.png")
im.save(out / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
