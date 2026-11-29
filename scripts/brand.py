"""Rosie's identity, drawn from code: emblem, icon set and wordmark.

The emblem is the approved orb look (docs/images/orb-looks.png): a dark core with the
teal inner ring, and the Day Ring around it with a day's blocks (college blue, gym pink,
study teal) and the white clock hand. One list of shapes is drawn two ways, as SVG for
docs and as PNG/ICO (Pillow) for the app, so the two can never drift apart. Small icons
(32 px and below) use a simpler mark with thicker strokes that stays readable.

    python scripts/brand.py            # rewrite docs/brand/, ui/src-tauri/icons/, the favicon
    python scripts/brand.py --check    # exit 1 if any committed file is out of date (CI)
"""

from __future__ import annotations

import argparse
import io
import math
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BRAND_DIR = ROOT / "docs" / "brand"
ICON_DIR = ROOT / "ui" / "src-tauri" / "icons"
PUBLIC_DIR = ROOT / "ui" / "public"  # Vite copies this into the built page as-is

# The same colours as the orb (ui/src/styles.css) and the Day Ring (ui/src/ringGeometry.ts).
PALETTE = {
    "core": "#0d1117",
    "track": "#2a3140",
    "teal": "#2dd4bf",
    "college": "#60a5fa",
    "gym": "#f472b6",
    "hand": "#f8fafc",
    "ink": "#e2e8f0",  # wordmark letters on a dark background
    "ink_dark": "#0d1117",  # wordmark letters on a light background
}

VIEW = 512  # every shape is in a 512 x 512 box, centre (256, 256)
C = VIEW / 2


# -- shapes ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Disc:
    r: float
    color: str


@dataclass(frozen=True)
class Ring:
    r: float  # centre line of the stroke
    width: float
    color: str


@dataclass(frozen=True)
class Arc:
    """Part of the Day Ring, in clock hours: midnight at the top, clockwise (like the orb)."""

    r: float
    width: float
    start_h: float
    end_h: float
    color: str


@dataclass(frozen=True)
class Hand:
    hour: float
    r_in: float
    r_out: float
    width: float
    color: str


Shape = Disc | Ring | Arc | Hand


def angle(hour: float) -> float:
    """Clock hour -> radians in screen coordinates (0 = 3 o'clock, y grows downwards)."""
    return hour / 24 * 2 * math.pi - math.pi / 2


def point(r: float, hour: float) -> tuple[float, float]:
    a = angle(hour)
    return C + r * math.cos(a), C + r * math.sin(a)


def emblem() -> list[Shape]:
    """The full emblem, for 48 px and up."""
    ring_r, ring_w = 222, 30
    return [
        Disc(250, PALETTE["core"]),
        Ring(ring_r, ring_w, PALETTE["track"]),
        Arc(ring_r, ring_w, 8.5, 15.5, PALETTE["college"]),
        Arc(ring_r, ring_w, 17.5, 18.5, PALETTE["gym"]),
        Arc(ring_r, ring_w, 19.0, 21.5, PALETTE["teal"]),
        Hand(21.5, ring_r - 30, ring_r + 22, 12, PALETTE["hand"]),
        Ring(92, 26, PALETTE["teal"]),
    ]


def small_mark() -> list[Shape]:
    """32 px and below: fewer, thicker parts (two blocks, no hand, a bolder inner ring)."""
    ring_r, ring_w = 204, 72
    return [
        Disc(250, PALETTE["core"]),
        Ring(ring_r, ring_w, PALETTE["track"]),
        Arc(ring_r, ring_w, 8.0, 16.0, PALETTE["college"]),
        Arc(ring_r, ring_w, 18.5, 22.0, PALETTE["teal"]),
        Ring(86, 54, PALETTE["teal"]),
    ]


# -- SVG ------------------------------------------------------------------------------


def _n(x: float) -> str:
    """Short, stable numbers in the SVG (so --check compares exactly)."""
    return f"{x:.2f}".rstrip("0").rstrip(".")


def svg_shape(shape: Shape) -> str:
    if isinstance(shape, Disc):
        return f'<circle cx="{_n(C)}" cy="{_n(C)}" r="{_n(shape.r)}" fill="{shape.color}"/>'
    if isinstance(shape, Ring):
        return (
            f'<circle cx="{_n(C)}" cy="{_n(C)}" r="{_n(shape.r)}" fill="none" '
            f'stroke="{shape.color}" stroke-width="{_n(shape.width)}"/>'
        )
    if isinstance(shape, Arc):
        (x1, y1), (x2, y2) = point(shape.r, shape.start_h), point(shape.r, shape.end_h)
        large = 1 if (shape.end_h - shape.start_h) % 24 > 12 else 0
        return (
            f'<path d="M{_n(x1)} {_n(y1)}A{_n(shape.r)} {_n(shape.r)} 0 {large} 1 '
            f'{_n(x2)} {_n(y2)}" fill="none" stroke="{shape.color}" '
            f'stroke-width="{_n(shape.width)}"/>'
        )
    (x1, y1), (x2, y2) = point(shape.r_in, shape.hour), point(shape.r_out, shape.hour)
    return (
        f'<line x1="{_n(x1)}" y1="{_n(y1)}" x2="{_n(x2)}" y2="{_n(y2)}" '
        f'stroke="{shape.color}" stroke-width="{_n(shape.width)}" stroke-linecap="round"/>'
    )


def to_svg(shapes: list[Shape], title: str) -> str:
    body = "\n".join(f"  {svg_shape(s)}" for s in shapes)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {VIEW} {VIEW}" '
        f'role="img" aria-label="{title}">\n  <title>{title}</title>\n{body}\n</svg>\n'
    )


# -- PNG ------------------------------------------------------------------------------

SUPERSAMPLE = 4  # draw 4x bigger, then shrink: smooth edges without an SVG renderer


def to_png(shapes: list[Shape], size: int) -> Image.Image:
    big = size * SUPERSAMPLE
    k = big / VIEW
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def box(r: float) -> tuple[float, float, float, float]:
        return (C - r) * k, (C - r) * k, (C + r) * k, (C + r) * k

    for s in shapes:
        if isinstance(s, Disc):
            draw.ellipse(box(s.r), fill=s.color)
        elif isinstance(s, Ring):
            # Pillow strokes inwards from the box, so the box is the stroke's outer edge.
            draw.ellipse(box(s.r + s.width / 2), outline=s.color, width=round(s.width * k))
        elif isinstance(s, Arc):
            start, end = (math.degrees(angle(h)) for h in (s.start_h, s.end_h))
            draw.arc(box(s.r + s.width / 2), start, end, fill=s.color, width=round(s.width * k))
        else:
            (x1, y1), (x2, y2) = point(s.r_in, s.hour), point(s.r_out, s.hour)
            w = round(s.width * k)
            draw.line((x1 * k, y1 * k, x2 * k, y2 * k), fill=s.color, width=w)
            for x, y in ((x1, y1), (x2, y2)):  # round caps, as in the SVG
                draw.ellipse((x * k - w / 2, y * k - w / 2, x * k + w / 2, y * k + w / 2), s.color)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def icon_image(size: int) -> Image.Image:
    return to_png(small_mark() if size <= 32 else emblem(), size)


def png_bytes(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


ICO_SIZES = [16, 24, 32, 48, 64, 256]


def ico_bytes() -> bytes:
    """One .ico with a hand-made image per size (not one image scaled by Windows)."""
    images = [icon_image(s) for s in ICO_SIZES]
    out = io.BytesIO()
    images[-1].save(out, format="ICO", sizes=[(s, s) for s in ICO_SIZES], append_images=images[:-1])
    return out.getvalue()


# -- wordmark -------------------------------------------------------------------------

# Lowercase "rosie", one even stroke like the Day Ring, with the emblem as the "o".
# Letters sit on a baseline at y=0 with an x-height of 100 (y grows downwards).
STROKE = 17
GAP = 30


def _letters(ink: str) -> tuple[list[str], float]:
    parts: list[str] = []
    x = STROKE / 2

    def stroke(d: str) -> None:
        parts.append(
            f'<path d="{d}" fill="none" stroke="{ink}" stroke-width="{STROKE}" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
        )

    # r: a stem and a shoulder
    stroke(f"M{_n(x)} 0V-100M{_n(x)} -48A48 52 0 0 1 {_n(x + 52)} -100")
    x += 52 + GAP - 12  # the shoulder leaves air under it already

    # o: the emblem, a little taller than the x-height like any round letter
    d = 118
    scale = d / VIEW
    parts.append(
        f'<g transform="translate({_n(x - 4)} {_n(-50 - d / 2)}) scale({_n(scale)})">'
        + "".join(svg_shape(s) for s in emblem())
        + "</g>"
    )
    x += d - 8 + GAP

    # s: two bowls, each an elliptical arc
    w, rx, ry = 62, 31, 25
    cx = x + w / 2
    ax, ay = cx + rx * math.cos(math.radians(-35)), -75 + ry * math.sin(math.radians(-35))
    bx, by = cx + rx * math.cos(math.radians(145)), -25 + ry * math.sin(math.radians(145))
    stroke(f"M{_n(ax)} {_n(ay)}A{rx} {ry} 0 1 0 {_n(cx)} -50A{rx} {ry} 0 1 1 {_n(bx)} {_n(by)}")
    x += w + GAP

    # i: stem and dot
    stroke(f"M{_n(x)} 0V-100")
    parts.append(
        f'<circle cx="{_n(x)}" cy="-138" r="{_n(STROKE * 0.65)}" fill="{PALETTE["teal"]}"/>'
    )
    x += GAP

    # e: the bar, then round the top and back under to the right
    rx, ry = 42, 50
    cx = x + rx
    ex, ey = cx + rx * math.cos(math.radians(42)), -50 + ry * math.sin(math.radians(42))
    stroke(f"M{_n(x)} -50H{_n(x + 2 * rx)}A{rx} {ry} 0 1 0 {_n(ex)} {_n(ey)}")
    x += 2 * rx + STROKE / 2
    return parts, x


def wordmark(ink: str) -> str:
    parts, width = _letters(ink)
    top, height = -160, 180
    body = "\n".join(f"  {p}" for p in parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-6 {top} {_n(width + 12)} {height}" '
        f'role="img" aria-label="Rosie">\n  <title>Rosie</title>\n{body}\n</svg>\n'
    )


# -- files ----------------------------------------------------------------------------


def outputs() -> dict[Path, bytes]:
    """Every file this script owns, and what it should contain."""
    files = {
        BRAND_DIR / "emblem.svg": to_svg(emblem(), "Rosie"),
        BRAND_DIR / "emblem-small.svg": to_svg(small_mark(), "Rosie"),
        BRAND_DIR / "wordmark.svg": wordmark(PALETTE["ink"]),
        BRAND_DIR / "wordmark-dark.svg": wordmark(PALETTE["ink_dark"]),
        PUBLIC_DIR / "favicon.svg": to_svg(small_mark(), "Rosie"),  # the deck's browser tab
    }
    out: dict[Path, bytes] = {p: s.encode("utf-8") for p, s in files.items()}
    for name, size in {
        "32x32.png": 32,
        "128x128.png": 128,
        "128x128@2x.png": 256,
        "icon.png": 512,
    }.items():
        out[ICON_DIR / name] = png_bytes(icon_image(size))
    out[ICON_DIR / "icon.ico"] = ico_bytes()
    return out


def _frames(data: bytes) -> dict[int, Image.Image]:
    """Every size in a PNG or ICO, as RGBA images."""
    img = Image.open(io.BytesIO(data))
    if img.format == "ICO":
        return {s[0]: img.ico.getimage(s).convert("RGBA") for s in img.ico.sizes()}
    return {img.width: img.convert("RGBA")}


def same_picture(a: bytes, b: bytes, tolerance: float = 2.0) -> bool:
    """Images match when every size is there and pixels differ by under `tolerance` on average.

    PNG bytes can differ between Pillow versions and between Windows and Linux even when
    the picture is the same, so images are compared by their pixels, SVGs exactly.
    """
    fa, fb = _frames(a), _frames(b)
    if fa.keys() != fb.keys():
        return False
    for size, ia in fa.items():
        pa, pb = ia.tobytes(), fb[size].tobytes()
        if (
            len(pa) != len(pb)
            or sum(abs(x - y) for x, y in zip(pa, pb, strict=True)) / len(pa) > tolerance
        ):
            return False
    return True


def same_text(a: bytes, b: bytes) -> bool:
    """SVGs match exactly, except that Git on Windows may check them out with CRLF."""
    return a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def stale(files: dict[Path, bytes]) -> list[str]:
    bad = []
    for path, data in files.items():
        ok = path.is_file() and (
            same_text(path.read_bytes(), data)
            if path.suffix == ".svg"
            else same_picture(path.read_bytes(), data)
        )
        if not ok:
            bad.append(path.relative_to(ROOT).as_posix())
    return bad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report out-of-date files")
    args = parser.parse_args(argv)
    files = outputs()
    if args.check:
        bad = stale(files)
        for rel in bad:
            print(f"out of date: {rel} (run python scripts/brand.py)")
        return 1 if bad else 0
    for path, data in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(f"wrote {path.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
