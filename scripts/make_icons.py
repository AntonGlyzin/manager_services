"""Сгенерировать иконки «МС» (тёмный фон, синие буквы) в assets/ и web/static/."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
TEXT = "МС"
BG = (15, 23, 42, 255)
FG = (56, 189, 248, 255)

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size)
                # убедиться, что шрифт умеет рисовать кириллицу
                if font.getbbox(TEXT)[2] > 0:
                    return font
            except OSError:
                continue
    raise SystemExit("Не найден шрифт с поддержкой кириллицы")


def make_icon(size: int = 256) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    radius = int(size * 0.22)
    draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=BG)
    font = _font(int(size * 0.45))
    bbox = draw.textbbox((0, 0), TEXT, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (size - w) / 2 - bbox[0]
    y = (size - h) / 2 - bbox[1] - size * 0.01
    draw.text((x, y), TEXT, font=font, fill=FG)
    return img


def main() -> int:
    (ROOT / "assets").mkdir(parents=True, exist_ok=True)
    (ROOT / "web" / "static").mkdir(parents=True, exist_ok=True)
    icon = make_icon(256)
    icon.save(ROOT / "assets" / "icon.png")
    icon.save(
        ROOT / "assets" / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    small = icon.resize((64, 64), Image.Resampling.LANCZOS)
    small.save(ROOT / "web" / "static" / "favicon.png")
    small.save(
        ROOT / "web" / "static" / "favicon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64)],
    )
    print("icons generated:", ROOT / "assets" / "icon.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
