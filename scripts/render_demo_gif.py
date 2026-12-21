#!/usr/bin/env python3
"""Render ``docs/demo.gif`` from the real ``macops demo`` output.

The GIF is a short terminal recording of the synthetic demo tour (no host is
probed, every value is made up). It is checked in so the README needs no
animated image host; re-run this script after changing ``macops demo`` output:

    python scripts/render_demo_gif.py

Pillow is needed for this script only; the package itself stays standard library
only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mac_headless_ops.demo import render_demo  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageFont
except ModuleNotFoundError as exc:  # pragma: no cover - dev tool only
    raise SystemExit("render_demo_gif: Pillow is required (python3 -m pip install pillow)") from exc

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consola.ttf",
)

# GitHub dark palette, flat so the GIF palette stays tiny.
BG = (13, 17, 23)
TITLE_BG = (22, 27, 34)
TEXT = (201, 209, 217)
MUTED = (139, 148, 158)
GREEN = (63, 185, 80)
RED = (248, 81, 73)
YELLOW = (210, 153, 34)
CYAN = (88, 166, 255)
WHITE = (240, 246, 252)
DOT_RED = (255, 95, 86)
DOT_YELLOW = (255, 189, 46)
DOT_GREEN = (39, 201, 63)

PALETTE = (
    BG,
    TITLE_BG,
    TEXT,
    MUTED,
    GREEN,
    RED,
    YELLOW,
    CYAN,
    WHITE,
    DOT_RED,
    DOT_YELLOW,
    DOT_GREEN,
)

PROMPT = "$ macops demo"
STATUS_COLORS = {"OK": GREEN, "WARN": YELLOW, "FAIL": RED, "SKIP": MUTED}
VERDICT_COLORS = {"ALLOW": GREEN, "TIGHT": YELLOW, "WAIT": YELLOW, "REJECT": RED}


def _pick_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise SystemExit("render_demo_gif: no monospace TrueType font found")


def _segments(line: str) -> list[tuple[str, tuple[int, int, int]]]:
    """Split a line into coloured runs."""
    status = line[:4].rstrip()
    if status in STATUS_COLORS and line[4:5] == " ":
        return [(line[:4], STATUS_COLORS[status]), (line[4:], TEXT)]
    if line.startswith("Verdict  "):
        verdict = line[9:].split(" ", 1)[0]
        return [(line, VERDICT_COLORS.get(verdict, TEXT))]
    if line.startswith("[") and "] " in line[:8]:
        return [(line, CYAN)]
    if line.startswith("Summary:") or line.startswith("macops demo"):
        return [(line, WHITE)]
    if line.startswith("Demo finished"):
        return [(line, GREEN)]
    if line.startswith("$ "):
        return [("$", GREEN), (line[1:], WHITE)]
    if line.startswith("macops ") or line.startswith("== "):
        return [(line, WHITE)]
    return [(line, TEXT)]


class Terminal:
    def __init__(self, font_size: int, rows: int, cols: int) -> None:
        self.font = _pick_font(font_size)
        self.advance = max(1, round(self.font.getlength("M")))
        self.line_height = round(font_size * 1.35)
        self.rows = rows
        self.pad_x = 14
        self.title_height = 28
        self.pad_top = 8
        self.pad_bottom = 10
        self.width = self.pad_x * 2 + cols * self.advance
        self.height = self.title_height + self.pad_top + rows * self.line_height + self.pad_bottom

    def _draw_titlebar(self, draw: ImageDraw.ImageDraw) -> None:
        draw.rectangle((0, 0, self.width, self.title_height), fill=TITLE_BG)
        for index, color in enumerate((DOT_RED, DOT_YELLOW, DOT_GREEN)):
            cx = 14 + index * 18
            cy = self.title_height // 2
            draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=color)
        title = "macops demo - synthetic data only"
        title_x = (self.width - self.font.getlength(title)) // 2
        draw.text(
            (title_x, (self.title_height - self.line_height) // 2),
            title,
            font=self.font,
            fill=MUTED,
        )

    def _draw_line(
        self, draw: ImageDraw.ImageDraw, y: int, line: str, cursor: bool = False
    ) -> None:
        text = line.expandtabs(4)
        x = self.pad_x
        for segment, color in _segments(text):
            draw.text((x, y), segment, font=self.font, fill=color)
            x += self.font.getlength(segment)
        if cursor:
            top = y + 2
            draw.rectangle(
                (round(x) + 1, top, round(x) + self.advance - 1, top + self.line_height - 4),
                fill=WHITE,
            )

    def frame(self, lines: list[str], cursor: bool = False) -> Image.Image:
        image = Image.new("RGB", (self.width, self.height), BG)
        draw = ImageDraw.Draw(image)
        self._draw_titlebar(draw)
        visible = lines[-self.rows :]
        y = self.title_height + self.pad_top
        for index, line in enumerate(visible):
            is_last = index == len(visible) - 1
            self._draw_line(draw, y, line, cursor=cursor and is_last)
            y += self.line_height
        return image


def build_frames(
    output_lines: list[str], terminal: Terminal
) -> tuple[list[Image.Image], list[int]]:
    frames: list[Image.Image] = []
    durations: list[int] = []

    frames.append(terminal.frame([PROMPT], cursor=True))
    durations.append(800)

    revealed = 0
    while revealed < len(output_lines):
        revealed = min(revealed + 2, len(output_lines))
        lines = [PROMPT, *output_lines[:revealed]]
        frames.append(terminal.frame(lines, cursor=True))
        last = output_lines[revealed - 1]
        durations.append(750 if last.startswith("[") else 180)

    frames.append(terminal.frame([PROMPT, *output_lines], cursor=False))
    durations.append(4500)
    return frames, durations


def render(output: Path, font_size: int, rows: int) -> None:
    output_lines = render_demo().splitlines()
    cols = max(80, max(len(line.expandtabs(4)) for line in (PROMPT, *output_lines)))
    terminal = Terminal(font_size=font_size, rows=rows, cols=cols)
    frames, durations = build_frames(output_lines, terminal)

    palette_image = Image.new("P", (1, 1))
    flat = [channel for color in PALETTE for channel in color]
    palette_image.putpalette(flat + [0] * (3 * (256 - len(PALETTE))))
    indexed = [frame.quantize(palette=palette_image, dither=Image.Dither.NONE) for frame in frames]

    output.parent.mkdir(parents=True, exist_ok=True)
    indexed[0].save(
        output,
        save_all=True,
        append_images=indexed[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "demo.gif"),
        help="GIF path to write (default: docs/demo.gif)",
    )
    parser.add_argument("--font-size", type=int, default=12, help="monospace font size in px")
    parser.add_argument("--rows", type=int, default=24, help="visible terminal rows")
    args = parser.parse_args(argv)

    target = Path(args.output)
    render(target, font_size=args.font_size, rows=args.rows)
    print(f"wrote {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
