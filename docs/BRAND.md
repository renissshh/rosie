# Rosie's identity

![Rosie](brand/wordmark.svg)

The look is the orb itself (approved Nov 29, 2026, from `docs/images/orb-looks.png`):
a dark core with a teal inner ring, and the Day Ring around it showing a day's blocks
and the clock hand. Nothing is drawn by hand: `scripts/brand.py` draws every file below
from one list of shapes, so the docs, the app icons and the orb always agree.

| File | What it's for |
| --- | --- |
| [brand/emblem.svg](brand/emblem.svg) | The emblem: docs, README, anything 48 px and up |
| [brand/emblem-small.svg](brand/emblem-small.svg) | The simpler mark for 32 px and below (tray, small taskbar) |
| [brand/wordmark.svg](brand/wordmark.svg) | "rosie" for dark backgrounds, the emblem as the "o" |
| [brand/wordmark-dark.svg](brand/wordmark-dark.svg) | The same for light backgrounds |
| `ui/src-tauri/icons/*.png`, `icon.ico` | The app, tray and installer icons (ICO: 16, 24, 32, 48, 64, 256 px) |
| `ui/public/favicon.svg` | The small mark as the browser tab icon of the orb page and Command Deck |

## The emblem

| Part | Colour | Meaning |
| --- | --- | --- |
| Core | `#0d1117` | The orb's body |
| Inner ring | teal `#2dd4bf` | Rosie, idle and well (the orb's resting look) |
| Day Ring track | slate `#2a3140` | Today, midnight at the top, clockwise |
| Blue arc, 08:30 to 15:30 | `#60a5fa` | College |
| Pink arc, 17:30 to 18:30 | `#f472b6` | Gym |
| Teal arc, 19:00 to 21:30 | `#2dd4bf` | Study |
| White hand at 21:30 | `#f8fafc` | Now |

The colours are the orb's own (`ui/src/styles.css`, `ui/src/ringGeometry.ts`); a test
fails if they drift apart.

At 32 px and below the full emblem turns to mush, so the small mark keeps only what
reads: two thick blocks and a bolder inner ring, no hand. The `.ico` holds a separately
drawn image for every size instead of letting Windows shrink one.

The wordmark is lowercase and drawn with one even stroke, like the Day Ring. The dot on
the "i" is teal. It is drawn as paths, not text, so it looks the same without any font
installed.

## Changing it

Edit the shapes or `PALETTE` in `scripts/brand.py`, then:

```powershell
python scripts/brand.py            # rewrites docs/brand/, ui/src-tauri/icons/, the favicon
python scripts/brand.py --check    # what CI checks (tests/test_brand.py)
```

Images are compared by pixels, not bytes, because Pillow on Windows and Linux can write
the same picture as different PNG bytes.
