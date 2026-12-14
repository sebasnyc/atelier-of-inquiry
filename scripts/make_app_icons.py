"""Generate high-DPI Atelier of Inquiry / J.A.R.V.I.S. desktop & PWA icons."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT_DIR = Path(__file__).resolve().parent.parent
ART_DIR = ROOT_DIR / "static" / "art"


def render_icon(size: int = 512) -> Image.Image:
    # Supersample 2x for crisp anti-aliased strokes
    s = size * 2
    img = Image.new("RGBA", (s, s), (10, 8, 16, 255))
    draw = ImageDraw.Draw(img)
    cx = cy = s / 2

    # Soft radial plum-violet halo behind the ferrofluid core
    for step in range(42, 0, -1):
        r = (s * 0.44) * (step / 42.0)
        alpha = int(42 * (1 - step / 42.0) ** 1.4)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(176, 138, 230, alpha))

    # Van Gogh swirl brushstroke arcs
    arcs = [
        (0.41, 18, 118, (123, 98, 166, 215), 11),
        (0.41, 145, 258, (176, 138, 230, 225), 12),
        (0.41, 282, 354, (123, 98, 166, 215), 10),
        (0.32, 40, 175, (216, 195, 247, 195), 9),
        (0.32, 205, 330, (176, 138, 230, 215), 10),
    ]
    for frac, a0, a1, col, w in arcs:
        r = s * frac
        draw.arc((cx - r, cy - r, cx + r, cy + r), start=a0, end=a1, fill=col, width=max(3, int(w * (s / 1024))))

    # Ferrofluid glossy obsidian core & satellite symbiote droplets
    core_r = s * 0.19
    draw.ellipse((cx - core_r, cy - core_r, cx + core_r, cy + core_r), fill=(3, 2, 6, 255), outline=(216, 195, 247, 235), width=max(2, s // 140))

    satellites = [
        (-0.17, -0.13, 0.085),
        (0.18, 0.11, 0.072),
        (0.14, -0.17, 0.048),
        (-0.15, 0.16, 0.052),
    ]
    for dx, dy, rf in satellites:
        sx, sy, sr = cx + dx * s, cy + dy * s, rf * s
        draw.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(4, 3, 8, 255), outline=(176, 138, 230, 210), width=max(2, s // 180))

    # Inner glowing lavender iris nucleus
    ir = s * 0.068
    draw.ellipse((cx - ir, cy - ir, cx + ir, cy + ir), fill=(216, 195, 247, 240))
    ir2 = s * 0.032
    draw.ellipse((cx - ir2, cy - ir2, cx + ir2, cy + ir2), fill=(10, 8, 16, 255))

    # Crisp corner accent ticks
    tick = int(s * 0.065)
    pad = int(s * 0.08)
    draw.line([(pad, pad + tick), (pad, pad), (pad + tick, pad)], fill=(176, 138, 230, 175), width=max(2, s // 160))
    draw.line([(s - pad - tick, s - pad), (s - pad, s - pad), (s - pad, s - pad - tick)], fill=(176, 138, 230, 175), width=max(2, s // 160))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def render_from_brand_source(source_path: Path, size: int = 512) -> Image.Image:
    """Crop the Option 1 centered squircle crest cleanly and apply rounded alpha mask."""
    raw = Image.open(source_path).convert("RGBA")
    w, h = raw.size
    # Tightly frame the rounded-square tile (~18.5% outer margin on 1024x1024 generated tile)
    margin_x = int(round(w * 0.185))
    margin_y = int(round(h * 0.185))
    cropped = raw.crop((margin_x, margin_y, w - margin_x, h - margin_y))
    resized = cropped.resize((size, size), Image.Resampling.LANCZOS)

    mask = Image.new("L", (size, size), 0)
    radius = int(round(size * 0.21))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(resized, (0, 0), mask)
    return out


def main() -> None:
    ART_DIR.mkdir(parents=True, exist_ok=True)
    brand_src = ART_DIR / "atelier_brand_source.jpg"
    if brand_src.exists():
        img_512 = render_from_brand_source(brand_src, 512)
    else:
        img_512 = render_icon(512)
    img_512.save(ART_DIR / "atelier_logo.png")
    img_512.save(ART_DIR / "icon-512.png")
    img_512.resize((192, 192), Image.Resampling.LANCZOS).save(ART_DIR / "icon-192.png")
    img_512.save(
        ART_DIR / "atelier_icon.ico",
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"Generated icons in {ART_DIR} (source={brand_src.name if brand_src.exists() else 'fallback'})")


if __name__ == "__main__":
    main()
