"""Generate the multi-size Windows icon for Codex: Stellaris.

Matches the palette of ``workshop/thumbnail.png``: dark-navy rounded square
(``#0b1630`` to ``#1a2d5a``), steel-blue tilted orbit ellipse, and warm amber
star (``#f5b041``) in the center.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "packaging" / "windows" / "codex.ico"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

_BG_TOP = (0x0B, 0x16, 0x30, 255)
_BG_BOTTOM = (0x1A, 0x2D, 0x5A, 255)
_BORDER = (0x3B, 0x62, 0x99, 210)
_ORBIT = (0x5B, 0x9B, 0xD5, 235)
_STAR_GLOW = (0xF5, 0xB0, 0x41, 75)
_STAR_CORE = (0xF5, 0xB0, 0x41, 255)
_STAR_HIGHLIGHT = (0xFF, 0xDF, 0x9A, 255)


def _lerp_color(
    c1: tuple[int, int, int, int],
    c2: tuple[int, int, int, int],
    t: float,
) -> tuple[int, int, int, int]:
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2, strict=True))  # type: ignore[return-value]


def render_icon(size: int = 512) -> Image.Image:
    """Render a crisp anti-aliased RGBA emblem at ``size``×``size`` pixels."""
    scale = 2
    canvas_size = size * scale

    # Rounded-square gradient background.
    grad = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    grad_draw = ImageDraw.Draw(grad)
    for y in range(canvas_size):
        t = y / max(1, canvas_size - 1)
        color = _lerp_color(_BG_TOP, _BG_BOTTOM, t)
        grad_draw.line([(0, y), (canvas_size, y)], fill=color)

    margin = int(canvas_size * 0.04)
    radius = int(canvas_size * 0.20)
    mask = Image.new("L", (canvas_size, canvas_size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        [margin, margin, canvas_size - margin, canvas_size - margin],
        radius=radius,
        fill=255,
    )

    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    # Subtle outer rim.
    border_draw = ImageDraw.Draw(img)
    border_draw.rounded_rectangle(
        [margin, margin, canvas_size - margin, canvas_size - margin],
        radius=radius,
        outline=_BORDER,
        width=max(2, int(canvas_size * 0.012)),
    )

    # Small background stars for subtle depth.
    star_points = (
        (0.20, 0.22, 0.008),
        (0.78, 0.24, 0.010),
        (0.82, 0.72, 0.007),
        (0.24, 0.78, 0.009),
        (0.68, 0.16, 0.006),
        (0.15, 0.56, 0.006),
    )
    for sx, sy, sr in star_points:
        cx, cy = sx * canvas_size, sy * canvas_size
        r = sr * canvas_size
        border_draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(220, 232, 255, 190))

    # Tilted steel-blue orbit ellipse.
    orbit_layer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    orbit_draw = ImageDraw.Draw(orbit_layer)
    cx = canvas_size / 2
    cy = canvas_size / 2
    rx = canvas_size * 0.36
    ry = canvas_size * 0.16
    orbit_width = max(4, int(canvas_size * 0.036))
    orbit_draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=_ORBIT, width=orbit_width)
    orbit_rotated = orbit_layer.rotate(-22, resample=Image.Resampling.BICUBIC)
    img = Image.alpha_composite(img, orbit_rotated)

    # Warm amber star in the center with a soft glow and pale highlight.
    star_layer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    star_draw = ImageDraw.Draw(star_layer)

    glow_r = canvas_size * 0.21
    star_draw.ellipse([cx - glow_r, cy - glow_r, cx + glow_r, cy + glow_r], fill=_STAR_GLOW)

    core_r = canvas_size * 0.125
    star_draw.ellipse([cx - core_r, cy - core_r, cx + core_r, cy + core_r], fill=_STAR_CORE)

    hl_r = canvas_size * 0.068
    hl_offset = canvas_size * 0.022
    star_draw.ellipse(
        [
            cx - hl_r - hl_offset,
            cy - hl_r - hl_offset,
            cx + hl_r - hl_offset,
            cy + hl_r - hl_offset,
        ],
        fill=_STAR_HIGHLIGHT,
    )

    img = Image.alpha_composite(img, star_layer)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def generate_ico(output_path: Path = DEFAULT_OUTPUT) -> Path:
    """Render and write the multi-size Windows ``.ico`` file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    master = render_icon(512)
    sizes = [(s, s) for s in ICON_SIZES]
    master.save(output_path, format="ICO", sizes=sizes)
    return output_path


def main() -> int:
    out = generate_ico()
    print(f"Wrote {out} ({', '.join(str(s) for s in ICON_SIZES)} px)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
