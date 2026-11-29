"""scripts/brand.py: the emblem, icons and wordmark are drawn from code and stay in step."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("brand", ROOT / "scripts" / "brand.py")
brand = importlib.util.module_from_spec(_spec)
sys.modules["brand"] = brand  # dataclasses look their module up here
_spec.loader.exec_module(brand)


def test_committed_files_match_the_script() -> None:
    """Edit scripts/brand.py, then run it: a hand-edited or forgotten icon fails here."""
    assert brand.stale(brand.outputs()) == []


def test_colours_are_the_orbs_colours() -> None:
    ring = (ROOT / "ui" / "src" / "ringGeometry.ts").read_text(encoding="utf-8")
    css = (ROOT / "ui" / "src" / "styles.css").read_text(encoding="utf-8")
    assert f'study: "{brand.PALETTE["teal"]}"' in ring
    assert f'college: "{brand.PALETTE["college"]}"' in ring
    assert f'gym: "{brand.PALETTE["gym"]}"' in ring
    assert f"--ring: {brand.PALETTE['teal']}" in css
    assert f"--core: {brand.PALETTE['core']}" in css


def test_clock_hours_go_round_like_the_day_ring() -> None:
    top, right = brand.point(100, 0), brand.point(100, 6)
    bottom, left = brand.point(100, 12), brand.point(100, 18)
    assert top == pytest.approx((256, 156))
    assert right == pytest.approx((356, 256))
    assert bottom == pytest.approx((256, 356))
    assert left == pytest.approx((156, 256))


@pytest.mark.parametrize("name", ["emblem.svg", "emblem-small.svg", "wordmark.svg"])
def test_svgs_are_valid_and_titled(name: str) -> None:
    root = ET.fromstring((ROOT / "docs" / "brand" / name).read_text(encoding="utf-8"))
    ns = "{http://www.w3.org/2000/svg}"
    assert root.tag == f"{ns}svg"
    assert root.get("viewBox")
    assert root.find(f"{ns}title").text == "Rosie"


def test_long_arcs_use_the_large_arc_flag() -> None:
    short = brand.svg_shape(brand.Arc(100, 10, 8, 16, "#fff"))
    long = brand.svg_shape(brand.Arc(100, 10, 6, 22, "#fff"))
    assert " 0 0 1 " in short
    assert " 0 1 1 " in long


def test_wordmark_has_the_emblem_as_its_o_in_both_inks() -> None:
    light = brand.wordmark(brand.PALETTE["ink"])
    dark = brand.wordmark(brand.PALETTE["ink_dark"])
    for svg, ink in ((light, brand.PALETTE["ink"]), (dark, brand.PALETTE["ink_dark"])):
        assert f'stroke="{ink}"' in svg
        assert "<g transform=" in svg  # the emblem
    assert light != dark


def test_icon_sizes() -> None:
    icons = ROOT / "ui" / "src-tauri" / "icons"
    for name, size in {
        "32x32.png": 32,
        "128x128.png": 128,
        "128x128@2x.png": 256,
        "icon.png": 512,
    }.items():
        assert Image.open(icons / name).size == (size, size)
    ico = Image.open(icons / "icon.ico")
    assert sorted(s[0] for s in ico.ico.sizes()) == brand.ICO_SIZES


def test_small_icons_use_the_simpler_mark() -> None:
    """16 px is redrawn from the small mark, not the full emblem shrunk."""
    small = brand.icon_image(16).tobytes()
    shrunk = brand.to_png(brand.emblem(), 16).tobytes()
    assert small != shrunk
    assert brand.icon_image(48).tobytes() == brand.to_png(brand.emblem(), 48).tobytes()


def test_icons_are_round_with_transparent_corners() -> None:
    img = brand.icon_image(128)
    assert img.getpixel((0, 0))[3] == 0
    assert img.getpixel((64, 64))[3] == 255


def test_same_picture_ignores_encoding_but_not_changes() -> None:
    img = brand.icon_image(64)
    a = brand.png_bytes(img)
    other_encoding = io.BytesIO()
    img.save(other_encoding, format="PNG", compress_level=1)
    assert a != other_encoding.getvalue()
    assert brand.same_picture(a, other_encoding.getvalue())
    changed = img.copy()
    changed.paste((255, 0, 0, 255), (0, 0, 64, 20))
    assert not brand.same_picture(a, brand.png_bytes(changed))
    assert not brand.same_picture(a, brand.png_bytes(brand.icon_image(32)))


def test_tauri_uses_the_generated_icons() -> None:
    conf = json.loads((ROOT / "ui" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    listed = conf["bundle"]["icon"]
    assert listed
    for rel in listed:
        assert (ROOT / "ui" / "src-tauri" / rel).is_file()
        assert re.sub(r"^icons/", "", rel) in {p.name for p in brand.outputs()}


def test_svgs_checked_out_with_windows_line_endings_still_match() -> None:
    """Windows CI caught this: Git's autocrlf turns the SVGs' LF into CRLF on checkout."""
    svg = brand.to_svg(brand.emblem(), "Rosie").encode("utf-8")
    assert brand.same_text(svg.replace(b"\n", b"\r\n"), svg)
    assert not brand.same_text(svg.replace(b"#2dd4bf", b"#000000"), svg)


def test_check_mode_reports_stale_files(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(brand, "ROOT", tmp_path)
    monkeypatch.setattr(brand, "BRAND_DIR", tmp_path / "docs" / "brand")
    monkeypatch.setattr(brand, "ICON_DIR", tmp_path / "icons")
    monkeypatch.setattr(brand, "PUBLIC_DIR", tmp_path / "public")
    assert brand.main(["--check"]) == 1
    assert "out of date: docs/brand/emblem.svg" in capsys.readouterr().out
    assert brand.main([]) == 0
    assert brand.main(["--check"]) == 0


def test_the_orb_page_has_the_small_mark_as_its_favicon() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    assert '<link rel="icon" type="image/svg+xml" href="/favicon.svg" />' in html
    favicon = (ROOT / "ui" / "public" / "favicon.svg").read_text(encoding="utf-8")
    assert favicon == brand.to_svg(brand.small_mark(), "Rosie")


def test_readme_shows_the_wordmark_for_both_themes() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/brand/wordmark.svg" in readme
    assert "docs/brand/wordmark-dark.svg" in readme
