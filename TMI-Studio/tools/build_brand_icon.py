"""Create a Windows icon and compact sidebar mark from the owner's supplied logo."""

from pathlib import Path
from PIL import Image, ImageChops


brand = Path(__file__).resolve().parents[1] / "brand"
source = Image.open(brand / "Trend Mintt Logo with Lime Accent.png").convert("RGB")
white = Image.new("RGB", source.size, "white")
bounds = ImageChops.difference(source, white).getbbox()
if not bounds:
    raise SystemExit("Logo is blank")
left, top, right, bottom = bounds
art = source.crop((left, top, right, bottom))
art.thumbnail((580, 360), Image.Resampling.LANCZOS)
art.save(brand / "trend_mintt_sidebar.png")

# The monogram and lime dot occupy the upper part of the supplied artwork.
monogram = source.crop((left, top, right, top + int((bottom - top) * 0.80)))
monogram.thumbnail((232, 232), Image.Resampling.LANCZOS)
icon = Image.new("RGBA", (256, 256), "white")
icon.alpha_composite(monogram.convert("RGBA"), ((256 - monogram.width) // 2, (256 - monogram.height) // 2))
icon.save(brand / "trend_mintt_icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
