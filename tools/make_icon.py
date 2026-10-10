"""Downsample the supplied artwork without changing its composition."""
from pathlib import Path

from PIL import Image


root = Path(__file__).resolve().parents[1]
assets = root / "assets"
with Image.open(assets / "velum_icon_source.png") as source:
    source = source.convert("RGBA")
    # Preserve aspect ratio; non-square artwork receives transparent padding.
    square = Image.new("RGBA", (max(source.size),) * 2)
    square.alpha_composite(source, ((square.width - source.width) // 2, (square.height - source.height) // 2))
    square.resize((512, 512), Image.Resampling.LANCZOS).save(assets / "velum_icon.png")
    square.save(assets / "velum.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
print("Generated assets/velum_icon.png and assets/velum.ico")
