#!/usr/bin/env python3
"""Prototype: extract an authoritative timeline from a LilyPond score.

Usage: python3 probe.py <score.ly> [--json]

This is a feasibility spike, not the product. It demonstrates:
  * LilyPond itself resolves \\relative, \\time, tuplets, repeats, ties...
  * the stock event-listener engraver gives absolute moments + source positions
  * a 6-line engraver gives the bar grid

Requires LilyPond 2.24+ on PATH.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent


@dataclass
class Event:
    start: float
    kind: str
    pitch: int | None
    duration: float
    line: int | None
    column: int | None


@dataclass
class Part:
    name: str
    events: list[Event] = field(default_factory=list)

    @property
    def end(self) -> float:
        return max((e.start + e.duration for e in self.events), default=0.0)

    @property
    def notes(self) -> int:
        return sum(1 for e in self.events if e.kind == "note")


@dataclass
class Bar:
    moment: float
    number: int
    numerator: int
    denominator: int
    staff: str


@dataclass
class Mark:
    moment: float
    label: str
    line: int | None


@dataclass
class Lyric:
    text: str
    moment: float
    line: int
    char: int
    column: int


NOTE_RE = re.compile(
    r"^(?P<start>[0-9.]+)\t(?P<kind>\w+)\t(?P<pitch>[-\w.]+)\t"
    r"(?P<durstr>\S+)\t(?P<dur>[0-9.]+)"
    r"(?:\tpoint-and-click (?P<line>\d+) (?P<col>\d+))?$"
)


def run_lilypond(score: Path, workdir: Path) -> tuple[str, str]:
    wrapper = workdir / "score.ly"
    source = score.read_text(encoding="utf-8")
    match = re.search(r'\\version\s+"([^"]+)"', source)
    version = f'\\version "{match.group(1)}"\n' if match else ""
    include = score.as_posix().replace("\\", "\\\\").replace('"', '\\"')
    wrapper.write_text(
        version
        + '\\include "komponist_probe.ly"\n'
        + f'\\include "{include}"\n'
        + "\n#(kp-print-lengths)\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            "lilypond",
            "-dno-print-pages",
            "-I",
            str(HERE),
            "-I",
            str(score.parent),
            "-o",
            str(workdir / "out"),
            str(wrapper),
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"LilyPond failed with exit code {proc.returncode}")
    return proc.stdout, proc.stderr


def parse_stdout(stdout: str) -> list[Bar]:
    bars: list[Bar] = []
    for line in stdout.splitlines():
        if not line.startswith("KBAR\t"):
            continue
        _, moment, number, num, den, staff = line.split("\t", 5)
        bars.append(Bar(float(moment), int(number), int(num), int(den), staff))
    # The engraver runs on every staff; keep one global grid (they must agree).
    seen: set[tuple[int, float]] = set()
    unique: list[Bar] = []
    for bar in bars:
        key = (bar.number, bar.moment)
        if key not in seen:
            seen.add(key)
            unique.append(bar)
    unique.sort(key=lambda b: b.moment)
    return unique


def parse_lengths(stdout: str) -> dict[str, float]:
    lengths: dict[str, float] = {}
    for line in stdout.splitlines():
        if line.startswith("KLEN\t"):
            _, name, value = line.split("\t", 2)
            lengths[name] = float(value)
    return lengths


def parse_marks(stdout: str) -> list[Mark]:
    marks: list[Mark] = []
    seen: set[tuple[float, str]] = set()
    for line in stdout.splitlines():
        if not line.startswith("KMARK\t"):
            continue
        _, moment, label, source_line = line.split("\t", 3)
        value = float(moment)
        key = (value, label)
        if key in seen:
            continue
        seen.add(key)
        marks.append(Mark(value, label.strip("[]"), int(source_line) or None))
    marks.sort(key=lambda m: m.moment)
    return marks


def parse_lyrics(stdout: str) -> list[Lyric]:
    lyrics: list[Lyric] = []
    for line in stdout.splitlines():
        if not line.startswith("LSYL\t"):
            continue
        _, text, moment, source_line, char, column = line.split("\t", 5)
        lyrics.append(Lyric(text, float(moment), int(source_line), int(char), int(column)))
    lyrics.sort(key=lambda l: (l.moment, l.column))
    return lyrics


def bar_of(moment: float, bars: list[Bar]) -> int:
    """Bar number containing a moment (the last bar whose start is <= moment)."""
    result = bars[0].number if bars else 1
    for bar in bars:
        if bar.moment <= moment + 1e-9:
            result = bar.number
        else:
            break
    return result


def notes_per_bar(parts: list[Part], bars: list[Bar]) -> dict[str, dict[int, list[Event]]]:
    table: dict[str, dict[int, list[Event]]] = {}
    for part in parts:
        per: dict[int, list[Event]] = {}
        for event in part.events:
            if event.kind == "note":
                per.setdefault(bar_of(event.start, bars), []).append(event)
        table[part.name] = per
    return table


def print_blocks(parts: list[Part], bars: list[Bar], first: int, last: int) -> None:
    table = notes_per_bar(parts, bars)
    names = [p.name for p in parts]
    width = max(7, *(len(n) + 2 for n in names))
    print("bar  " + "".join(f"{n[:width-2]:>{width}}" for n in names))
    print("     " + "-" * (width * len(names)))
    for number in range(first, last + 1):
        cells = []
        for name in names:
            events = table[name].get(number, [])
            cells.append(f"{len(events) if events else '.':>{width}}")
        print(f"{number:>3}  " + "".join(cells))


def parse_notes(workdir: Path) -> list[Part]:
    parts: list[Part] = []
    for path in sorted(workdir.glob("out-*.notes")):
        name = path.name[len("out-") : -len(".notes")]
        part = Part(name)
        for raw in path.read_text(encoding="utf-8").splitlines():
            m = NOTE_RE.match(raw)
            if not m:
                continue
            pitch = m.group("pitch")
            part.events.append(
                Event(
                    start=float(m.group("start")),
                    kind=m.group("kind"),
                    pitch=int(pitch) if pitch.isdigit() else None,
                    duration=float(m.group("dur")),
                    line=int(m.group("col")) if m.group("col") else None,
                    column=int(m.group("line")) if m.group("line") else None,
                )
            )
        part.events.sort(key=lambda e: e.start)
        parts.append(part)
    return parts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("score", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--blocks", metavar="FIRST-LAST",
                    help="print a bar-block table, e.g. 140-210")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="komponist-probe-") as tmp:
        workdir = Path(tmp)
        stdout, _ = run_lilypond(args.score.resolve(), workdir)
        bars = parse_stdout(stdout)
        lengths = parse_lengths(stdout)
        marks = parse_marks(stdout)
        lyrics = parse_lyrics(stdout)
        parts = parse_notes(workdir)

    if args.json:
        print(
            json.dumps(
                {
                    "score": str(args.score),
                    "bars": [b.__dict__ for b in bars],
                    "marks": [
                        {"label": m.label, "bar": bar_of(m.moment, bars), **m.__dict__}
                        for m in marks
                    ],
                    "lyrics": [
                        {"bar": bar_of(l.moment, bars), **l.__dict__}
                        for l in lyrics
                    ],
                    "parts": [
                        {
                            "name": p.name,
                            "end": p.end,
                            "notes": p.notes,
                            "events": [e.__dict__ for e in p.events],
                        }
                        for p in parts
                    ],
                },
                indent=2,
            )
        )
        return

    print(f"\n{args.score}\n")
    print(f"{'part':16} {'notes':>6} {'first':>8} {'last event':>11}")
    print("-" * 46)
    for part in parts:
        first = part.events[0].start if part.events else 0.0
        print(f"{part.name:16} {part.notes:>6} {first:>8.3f} {part.end:>11.3f}")

    print(f"\nlyrics: {len(lyrics)} syllables engraved by LilyPond")

    if marks:
        print("\nrehearsal marks:")
        for mark in marks:
            print(f"  {mark.label:3} bar {bar_of(mark.moment, bars):>3}  "
                  f"(source line {mark.line})")

    if len(bars) >= 2:
        last = bars[-1]
        print(f"\nbar grid: {len(bars)} boundaries, last bar {last.number} "
              f"({last.numerator}/{last.denominator}), "
              f"starts at {last.moment:.3f} whole notes")
        meters = sorted({f"{b.numerator}/{b.denominator}" for b in bars})
        print(f"time signatures: {', '.join(meters)}")

    if args.blocks:
        first_s, last_s = args.blocks.split("-", 1)
        print()
        print_blocks(parts, bars, int(first_s), int(last_s))
        return

    # Authoritative lengths come from LilyPond itself (ly:music-length).
    # event-listener omits rests on staves hidden by \RemoveEmptyStaves,
    # so "last event" can be earlier than the true end of the voice.
    voices = {n: v for n, v in lengths.items() if n.endswith("Voice") and v > 0}
    if voices:
        print("\nvoice lengths (ly:music-length, whole notes):")
        for name, value in sorted(voices.items()):
            print(f"  {name:16} {value:.3f}")
        uniq = {round(v, 6) for v in voices.values()}
        if len(uniq) == 1:
            print(f"\nOK: all {len(voices)} voices end at {uniq.pop():.3f} whole notes")
        else:
            print(f"\n!! voices end at different moments: {sorted(uniq)}")
            print("!! ragged ending: inspect the extra bar(s) before inserting")


if __name__ == "__main__":
    main()
