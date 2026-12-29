"""The pixel mascot as data: 23 wake frames of 20 x 10 cells, each cell two stacked pixels.

The frames live in `assets/mascot.json` (a palette, 22 distinct rows and the frames as row indexes).
The paper tile the drawing was made on is already gone (those pixels are None, so the terminal's
own ground shows through) and its ink is charcoal, which still reads on a near-black ground.
Frame order: shut 4, lift 3, hop 3, open 8, blink 2, open 3 (a 25 fps reel); the last is the
finished pose.
"""

import json
from pathlib import Path

Pixel = tuple[int, int, int] | None
Cell = tuple[Pixel, Pixel]  # (top pixel, bottom pixel); None draws nothing

ASSET = Path(__file__).parent.parent / "assets" / "mascot.json"
FPS = 25
CHARCOAL = (0x2F, 0x2B, 0x28)


def _rgb(hexcode: str) -> tuple[int, int, int]:
    return int(hexcode[0:2], 16), int(hexcode[2:4], 16), int(hexcode[4:6], 16)


def load() -> tuple[list[list[list[Cell]]], int, int]:
    """(frames, wide, high): frames[i][row][col] is a Cell."""
    doc = json.loads(ASSET.read_text(encoding="utf-8"))
    palette: dict[str, Pixel] = {k: _rgb(v) for k, v in doc["palette"].items()} | {".": None}
    table = [
        [(palette[r[i]], palette[r[i + 1]]) for i in range(0, len(r), 2)] for r in doc["rows_table"]
    ]
    return [[table[i] for i in f] for f in doc["frames"]], doc["cols"], doc["rows"]


WAKE, WIDE, HIGH = load()
OPEN = WAKE[-1]  # the finished pose
BLINK = WAKE[18]
