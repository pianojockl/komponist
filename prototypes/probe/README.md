# Probe spike

A small, working demonstration of the core technical claim in the plan:
**LilyPond itself can provide an authoritative timeline and bar grid**, so the
app does not need to reimplement LilyPond's parser.

## Run

```bash
python3 probe.py path/to/scene.ly
python3 probe.py --json path/to/scene.ly          # full event stream
python3 probe.py --blocks 140-210 path/to/scene.ly # bar-block table
```

Requires `lilypond` on `PATH` (2.24+; 2.26 tested).

## What it does

1. Wraps the score with `komponist_probe.ly`, which includes LilyPond's stock
   `event-listener.ly` and adds a tiny bar/meter engraver.
2. Runs `lilypond -dno-print-pages` in a temporary directory.
3. Parses the per-staff `.notes` files (absolute moments, MIDI pitch, duration,
   source line/column), the `KBAR` bar/meter lines, `KMARK` rehearsal marks,
   and `LSYL` lyric syllables from LilyPond's `LyricText` grobs.
4. Prints a per-part summary, the bar grid, the marks, the lyric count, a
   bar-block table, and the exact `ly:music-length` of every voice.

On the tested corpus, one full scene reports equal `ly:music-length` for every
voice; another reveals a ragged ending where the long row's extra bar contains
sounding notes, not a rest. That is a musical decision, not a parser error.
Project-specific measurements live only in `docs/SCORE-NOTES.md`.

## Known limitations (deliberate, for the spike)

- Event-listener output is float-based and uses a `char line` point-and-click
  order; the production probe emits rationals and explicit
  file/line/column/byte.
- Staves hidden by `\RemoveEmptyStaves` stop emitting rest events, so “last
  event” is not a part length. The spike uses `ly:music-length` for that.
- Lyrics **are** extracted through the `lyric-syllable-interface` grob
  acknowledger; the stock event listener alone does not expose them.
- It writes nothing and does not modify the input file.

The production version of this code is milestone M1 in `docs/PLAN.md`.
