"""Write the app's .icns from core.icon_image: every size macOS asks for, the tile at Apple's
824 of 1024 with clear space around it, packed by iconutil. usage: python make_icns.py OUT.icns"""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PIL import Image  # noqa: E402

from snipper import core  # noqa: E402


def main(out):
    with tempfile.TemporaryDirectory() as folder:
        iconset = Path(folder) / "snipper.iconset"
        iconset.mkdir()
        for points in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                size = points * scale
                canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                tile = core.icon_image(max(8, round(size * 824 / 1024)))
                canvas.paste(tile, ((size - tile.width) // 2, (size - tile.height) // 2), tile)
                canvas.save(iconset / f"icon_{points}x{points}{'@2x' if scale == 2 else ''}.png")
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
    print(f"wrote {out}")


if __name__ == "__main__":
    main(sys.argv[1])
