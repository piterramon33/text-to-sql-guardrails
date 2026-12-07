"""Record docs/demo.gif from a live run of the API.

Every scene sends a real request to a running API (Claude + Postgres) and renders the response
with the same formatter `t2sql-ask` uses. Also writes docs/demo.txt, a plain-text transcript of
exactly what the GIF shows.

    docker compose up -d --wait db
    uv run uvicorn t2sql.api:app            # in another terminal, with ANTHROPIC_API_KEY set
    uv run --with pillow python scripts/make_demo_gif.py
"""

from __future__ import annotations

import argparse
import re
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from t2sql.cli import Line, post, render, render_guardrails

SCENES: list[tuple[str, str]] = [
    ("ask", "Revenue by product category, excluding cancelled orders"),
    ("ask", "Which customers bought the most recently?"),
    ("check", "WITH gone AS (DELETE FROM orders RETURNING id) SELECT count(*) FROM gone"),
]

# Rendering ----------------------------------------------------------------------------------
COLS, ROWS = 104, 38
FONT_SIZE, LINE_H, PAD, BAR = 15, 20, 18, 30
COLORS = {
    "bg": (26, 27, 38),
    "bar": (36, 37, 52),
    "": (192, 202, 245),
    "dim": (110, 117, 150),
    "ok": (158, 206, 106),
    "bad": (247, 118, 142),
    "warn": (224, 175, 104),
    "head": (255, 255, 255),
    "sql": (125, 207, 255),
    "prompt": (187, 154, 247),
}
FONTS = ["consola.ttf", "C:/Windows/Fonts/consola.ttf", "DejaVuSansMono.ttf", "Menlo.ttc"]


def load_font(bold: bool = False) -> ImageFont.FreeTypeFont:
    names = (["consolab.ttf", "DejaVuSansMono-Bold.ttf"] if bold else []) + FONTS
    for name in names:
        try:
            return ImageFont.truetype(name, FONT_SIZE)
        except OSError:
            continue
    return ImageFont.load_default(FONT_SIZE)


def load_symbol_font() -> ImageFont.FreeTypeFont | None:
    # Most monospace fonts lack ✔ ✘ ⚠ ▌; draw those with a symbol font instead.
    for name in ["seguisym.ttf", "C:/Windows/Fonts/seguisym.ttf", "DejaVuSans.ttf"]:
        try:
            return ImageFont.truetype(name, FONT_SIZE)
        except OSError:
            continue
    return None


FONT, BOLD, SYMBOL = load_font(), load_font(bold=True), load_symbol_font()
SYMBOLS = set("✔✘⚠▌")
ASCII_FALLBACK = {"✔": "v", "✘": "x", "⚠": "!", "▌": "_"}
CHAR_W = FONT.getbbox("M")[2]
W, H = PAD * 2 + CHAR_W * COLS, BAR + PAD * 2 + LINE_H * ROWS
LABEL = re.compile(r"^([a-z]+\s{2,})")  # "status      executed" -> wrap under "executed"


def wrap(lines: list[Line]) -> list[Line]:
    out: list[Line] = []
    for text, style in lines:
        m = LABEL.match(text)
        indent = len(m[1]) if m else len(text) - len(text.lstrip()) + 2
        parts = textwrap.wrap(text, COLS, subsequent_indent=" " * indent)
        out += [(part, style) for part in parts or [""]]
    return out


def draw_line(d: ImageDraw.ImageDraw, x: int, y: int, text: str, font, fill) -> None:
    if not SYMBOLS & set(text):
        d.text((x, y), text, font=font, fill=fill)
        return
    # Monospace grid: draw runs of plain text, and symbols one cell at a time.
    run_start = 0
    for i, ch in enumerate(text + "\0"):
        if ch in SYMBOLS or ch == "\0":
            if i > run_start:
                d.text((x + run_start * CHAR_W, y), text[run_start:i], font=font, fill=fill)
            if ch in SYMBOLS:
                if SYMBOL:
                    d.text((x + i * CHAR_W, y), ch, font=SYMBOL, fill=fill)
                else:
                    d.text((x + i * CHAR_W, y), ASCII_FALLBACK[ch], font=font, fill=fill)
            run_start = i + 1


def frame(lines: list[Line], title: str) -> Image.Image:
    img = Image.new("RGB", (W, H), COLORS["bg"])
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, BAR], fill=COLORS["bar"])
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse([14 + i * 20, 10, 26 + i * 20, 22], fill=c)
    d.text((W // 2, BAR // 2), title, font=FONT, fill=COLORS["dim"], anchor="mm")
    for row, (text, style) in enumerate(lines[-ROWS:]):
        y = BAR + PAD + row * LINE_H
        if text.startswith("$ "):
            d.text((PAD, y), "$", font=BOLD, fill=COLORS["prompt"])
            draw_line(d, PAD + CHAR_W * 2, y, text[2:], FONT, COLORS[""])
        else:
            draw_line(d, PAD, y, text, BOLD if style == "head" else FONT, COLORS[style])
    return img


class Recorder:
    def __init__(self) -> None:
        self.frames: list[Image.Image] = []
        self.durations: list[int] = []
        self.transcript: list[str] = []

    def add(self, lines: list[Line], title: str, ms: int) -> None:
        self.frames.append(frame(lines, title))
        self.durations.append(ms)

    def type_command(self, screen: list[Line], cmd: str, title: str) -> None:
        for end in range(0, len(cmd) + 1, 3):
            self.add([*screen, (f"$ {cmd[:end]}▌", "")], title, 35)
        screen.append((f"$ {cmd}", ""))
        self.add(screen, title, 500)
        self.transcript.append(f"$ {cmd}")

    def reveal(self, screen: list[Line], lines: list[Line], title: str, hold: int) -> None:
        lines = wrap(lines)
        for i in range(0, len(lines), 2):
            chunk = lines[i : i + 2]
            if self.frames and ("sql", "head") in chunk:
                # Let the summary (status, confidence, assumptions) be read before SQL scrolls in.
                self.durations[-1] = 2200
            screen.extend(chunk)
            self.add(screen, title, 70)
        self.durations[-1] = hold
        self.transcript += [t for t, _ in lines]


def quote(text: str) -> str:
    return '"' + text.replace('"', '\\"') + '"'


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--out", default="docs/demo.gif")
    args = ap.parse_args()

    rec = Recorder()
    title = "t2sql-ask · Claude + sqlglot guardrails + read-only sandbox"
    for kind, text in SCENES:
        screen: list[Line] = []
        if kind == "check":
            screen.append(
                ("# What if the model ever wrote a write? The guardrails stop it:", "dim")
            )
            rec.transcript.append(screen[-1][0])
            rec.type_command(screen, f"t2sql-ask --check {quote(text)}", title)
            rec.reveal(
                screen, render_guardrails(post(args.url, "/validate", {"sql": text})), title, 3500
            )
        else:
            rec.type_command(screen, f"t2sql-ask {quote(text)}", title)
            resp = post(args.url, "/query", {"question": text})
            if resp["status"] == "needs_confirmation":
                rec.reveal(screen, render(resp), title, 2500)
                rec.reveal(screen, [("", ""), ("Run it? [y/N] y", "head"), ("", "")], title, 600)
                confirmed = post(args.url, "/query/confirm", {"token": resp["confirmation_token"]})
                rec.reveal(screen, render(confirmed, compact=True), title, 4500)
            else:
                rec.reveal(screen, render(resp), title, 4500)
        rec.transcript.append("")
        print(f"recorded: {text[:60]} -> {len(rec.frames)} frames so far")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rec.frames[0].save(
        out,
        save_all=True,
        append_images=rec.frames[1:],
        duration=rec.durations,
        loop=0,
        optimize=True,
    )
    out.with_suffix(".txt").write_text("\n".join(rec.transcript), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB, {len(rec.frames)} frames)")


if __name__ == "__main__":
    main()
