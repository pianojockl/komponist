# Research

Everything below was checked on the reference machine: **LilyPond 2.26.0**,
**Python 3.14.10**, Linux, using representative multi-page theatre scores.
Project-specific measurements and names live only in
[`SCORE-NOTES.md`](SCORE-NOTES.md).

These findings are implemented: the production probe ships as
`src/komponist/ly/komponist_probe.ly` with its reader in `core/probe.py`, and
the bar-grid and lyric findings drive `core/model.py` and the timeline.

## Executive summary

1. **Do not write a LilyPond parser.** LilyPond already has one. A small Scheme
   probe can make LilyPond emit an authoritative event stream with absolute
   rational times and source locations. This is the single most important
   technical finding.
2. **Use `python-ly` for source text, not for musical semantics.** It gives
   reliable tokens and spans for surgical edits; LilyPond gives the meaning.
3. **A native Qt UI is the best fit.** The block timeline is a dense table plus
   a 2D scene, and HTML5 drag-and-drop is its weak part. PySide6 Qt Widgets
   (`QGraphicsView`/`QTableView` + `QPdfView`) reuses the Python core and gives
   native selection/drag. The local web UI remains the fallback.
4. **Render PDF, not SVG.** A full multi-page SVG render took **~64 s**; the
   PDF took **~4 s**, and the PDF already contains `textedit://` link
   annotations that give click-to-source for free.
5. **Abjad is the wrong tool for importing a hand-written score.** It is a
   generator and its parser covers a subset; it cannot round-trip a large
   hand-edited opera file.
6. **The real risk is silent drift.** Voices can end at different bars without
   LilyPond complaining; making that visible is the product idea.

## 1. Using LilyPond as the semantic engine

### 1.1 The stock `event-listener.ly`

LilyPond ships `ly/event-listener.ly`, a Scheme engraver originally written for
Vivi (Virtual Violinist). Including it before a score makes LilyPond write one
`<output>-<instrument>.notes` file per staff. Each line is tab-separated:

```
38.12500000  note  75  8  0.12500000  point-and-click 5 362
39.00000000  note  75  2  0.50000000  point-and-click 32 362
39.50000000  rest  4. 0.37500000
```

Fields: absolute moment in whole notes, event type, MIDI pitch, LilyPond
duration string, duration in whole notes, and source position. It also emits
`dynamic`, `script`, `slur`, `tie`, `text`, `gliss`, `breathe`, and `tempo`.

On a full multi-page scene, a probe including a complete parse and
interpretation takes **~4–5 s** and emits thousands of events. Source positions
are present for every note.

Caveat: staves hidden by `\RemoveEmptyStaves` stop emitting rest events, so the
last event in a `.notes` file can be earlier than the end of the voice. Do not
infer a part's length from its last event; use `ly:music-length` (below).

### 1.2 `ly:music-length` as an alignment oracle

Appending

```scheme
#(display (ly:music-length voice))
```

to the scene prints a `Moment` such as `#<Mom 123/4>`. Running it for every
voice gives the exact total duration of the parsed music, including repeats and
tuplets, *before* layout.

If all voices agree, the implicit timeline is intact. If one differs, the app
must surface the extra bar(s) before attempting an insertion. Whether the
difference is a mistake or an intentional solo ending is a musical decision;
the point is that it is invisible today.

### 1.3 A six-line bar-grid engraver

The stock listener does not report meter or bar numbers. This engraver does:

```scheme
#(define (kp-bar-watch context)
   (let ((last #f))
     (make-engraver
       ((process-music engraver)
        (let* ((ctx (ly:translator-context engraver))
               (bar (ly:context-property ctx 'currentBarNumber))
               (ts  (ly:context-property ctx 'timeSignatureFraction)))
          (unless (equal? (list bar ts) last)
            (set! last (list bar ts))
            (display "KBAR\t")
            (display (ly:context-current-moment ctx))
            (display "\t") (display bar)
            (display "\t") (display (car ts))
            (display "\t") (display (cdr ts))
            (newline)))))))
```

The resulting bar numbers and meter changes match LilyPond's own bar grid,
including 3/8, 5/4, and 6/4 passages.

A second listener captures `ad-hoc-mark-event` and `markup->string`, which gives
the real rehearsal marks and their moments. Marks may live on only one staff
(for example, a piano staff); extracted vocal parts then need them copied
explicitly. This matters for the block timeline: marks are real data, not
guessed from source comments.

Notes:

- `make-engraver` uses clause forms, not dotted pairs with inline lambdas.
  `(cons 'process-music (lambda …))` and `(lyric-event . (lambda …))` do **not**
  work; use named procedures or `((process-music engraver) …)` clauses.
- Add the engraver to `\Staff`, not `\Voice`, to get one grid per staff.
- The final bar can be partial. Derive the scene end from `ly:music-length`,
  not from the last bar start plus its nominal meter.

### 1.4 Lyrics: solved with a grob acknowledger

The stock listener does not expose lyrics, and a listener for `lyric-event`
does not fire in a Lyrics context. But an **acknowledger for the
`lyric-syllable-interface` grob** does. This is the authoritative alignment:
LilyPond has already decided which text goes on which note.

```scheme
#(define (kp-lyric-ack engraver grob source-engraver)
   (let* ((ctx (ly:translator-context engraver))
          (cause (ly:grob-property grob 'cause))
          (loc (and cause (ly:event-property cause 'origin)))
          (orig (and loc (ly:input-file-line-char-column loc))))
     (kp-print "LSYL\t" (ly:grob-property grob 'text)
               "\t" (ly:context-current-moment ctx)
               "\t" (cadr orig) "\t" (caddr orig))))

#(define (kp-lyric-watch context)
   (make-engraver
     (acknowledgers
       ((lyric-syllable-interface engraver grob source-engraver)
        (kp-lyric-ack engraver grob source-engraver)))))
```

Add `\context { \Lyrics \consists #kp-lyric-watch }` to the probe layout
**before** the score. Every engraved syllable then arrives with its absolute
moment and source line. In the tested corpus, all engraved syllables start
exactly on a note onset in their part; the mapping is exact.

Source `\lyricmode` blocks can contain **more text than the voice sings**.
LilyPond silently ignores the surplus; it may be another character's lines,
stage directions, or a draft. Those syllables are *not engraved in this voice*
and must not be drawn as sung or moved with the melody. Exact per-example
counts live in [`SCORE-NOTES.md`](SCORE-NOTES.md).

A prototype once undercounted notes by dropping tuplet durations such as
`4*2/3` from the event stream, which made the mismatch look much larger. Fixed.

Consequences:

- **Do not reimplement lyric alignment.** Use `LSYL` records from the probe,
  attach each syllable to the event at its moment, and map the source line to
  its `\lyricmode` block for the part.
- Source parsing is still needed for hyphenation/extenders/comments and for
  text that is *not* engraved.
- Text that LilyPond does not engrave is shown in a separate “not engraved in
  this voice” panel, grouped by its `% Character:` comments. It never moves
  with a melody and is never drawn as sung.
- Melisma and ties are handled by LilyPond's chosen start moment; the app only
  needs to know the starting event and warn when a moved range cuts a melisma.

Lyric mapping is solved. The remaining work is mapping the syllable's source
line to a part and handling melisma across edit boundaries.

### 1.5 Point-and-click already exists

LilyPond's PDF contains link annotations with URIs like:

```
textedit:///path/to/score.ly:527:2:3
```

with a `/Rect` in PDF coordinates. `pypdf` reads them without extra tooling:

```
pages 18
textedit:///path/to/score.ly:527:2:3 [174.015, 570.928, 181.487, 574.042]
```

This gives:

- click a note in the Qt PDF pane (or PDF.js in the web fallback) → jump to the
  source line;
- map a bar range to page/rectangle regions for highlighting;
- a visual sanity check independent of the probe.

Caveat: the meaning of the four URI numbers and the byte/character distinction
must be pinned down (UTF-8). Prefer our own probe's explicit
`(file, line, column, byte-offset)` record for canonical positions, and treat
the PDF annotation as a display aid.

### 1.6 What the probe must emit (production)

The production probe is a bundled Scheme listener that emits a tab-separated
line protocol. Moments and durations are exact rationals (`numerator/denominator`);
the core parses them into typed dataclasses.

```text
KN    0/1      part-id  60  4   1/4   15  2
KR    1/4      part-id  4   1/4   16  2
KBAR  0/1      1        4   4     part-id
KMARK 0/1      [A]      2258
LSYL  syl      0/1      20  2
KLEN  voice-id 2/1
```

`KN` / `KR` are notes and rests; `KBAR` is the bar/meter grid; `KMARK` is a
rehearsal mark; `LSYL` is an engraved lyric syllable; `KLEN` is
`ly:music-length`. This is the contract between the probe and the core; the UI
never parses LilyPond itself.

## 2. Python libraries

| Library | What it is | Verdict |
| --- | --- | --- |
| **python-ly** | Frescobaldi's LilyPond tokenizer/AST, pure Python, `ly.lex`, `ly.document`, `ly.music`; transposition and rhythm helpers; GPL-3.0 | **Use for source text and spans.** Mature, installs on Python 3.14, handles a full scene’s tokens. Maintenance mode. |
| **quickly** (+ `parce`) | Declared successor to python-ly; cleaner DOM; GPL-3.0 | Watch, don't depend yet. Early development (pre-1.0), install on 3.14 needed extra build dependencies. Revisit once stable. |
| **Abjad 3.31** | Python API for *building* LilyPond; strong rhythmic/structural containers; requires Python 3.12 and LilyPond ≥ 2.25.26 | **Not an importer.** Excellent for generative work, not for round-tripping a large hand-written score. Do not put it on the critical path. |
| **music21** | Musicology/analysis toolkit; MusicXML/MIDI import, no LilyPond import; BSD-3 | Not useful for the core. Could be useful for range/analysis later, but we already have MIDI pitches. |
| **ly2 / ly2.3** | Older Abjad parser | Subset only; no. |
| **pypdf** | Read PDF annotations | Use for click-to-source and page mapping. |
| **PySide6 / Qt 6** | Native Qt Widgets/Qt Quick, QGraphicsView, QtPdf | **Chosen UI toolkit.** Reuses the Python core; native drag/drop and selection. |
| **FastAPI + Uvicorn** | Local HTTP API and server | Web fallback only. |
| **Jinja2 + HTMX + Alpine.js** | Server-rendered interactive UI, no build step | Web fallback only. |
| **watchfiles** | File watching / debounce | Re-probe on save. |
| **Pydantic** | Typed JSON models and validation | Good for project metadata and sidecar JSON. |
| **pytest** | Tests | Golden/property tests on the real scenes. |
| **ruff / mypy** | Lint and types | Standard hygiene. |

The important split:

- **python-ly** answers “where is this text, and what tokens are here?”
- **LilyPond** answers “what does this music mean?”
- **Our model** answers “which bar, which part, which lyric, which span?”

No third-party library is allowed to become the source of musical truth.

## 3. GUI systems

| Option | Strengths | Weaknesses | Fit |
| --- | --- | --- | --- |
| **PySide6 / Qt Widgets** | True native selection and drag/drop; `QGraphicsView`/`QTableView` fit the table-plus-scene UI; `QPdfView`; reuses the Python core; one language | Qt Widgets styling; Python item scenes at extreme scale; installer size | **Recommended** |
| **Local web app** (FastAPI + HTMX/Alpine, PDF.js) | Excellent PDF; CSS grid is good for the timeline; fast iteration; easy click-to-source | HTML5 drag/drop is clunky; webview feel; needs a local server | **Fallback** (with pointer-event dragging) |
| **NiceGUI** | Python-only, local web UI, fast MVP | Custom bar-grid behaviour and large data views hit framework limits | Good for a throwaway prototype, not the long-term UI |
| **Svelte/React + FastAPI** | Best long-term UI control; component ecosystem | Build toolchain, more code, more moving parts | Upgrade path if the UI outgrows HTMX |
| **Tauri / Electron wrapper** | Real desktop packaging around the web UI | Extra layer; Tauri needs Rust; Electron is heavy | Packaging phase only |
| **Flet / Textual / Tkinter** | Simple | Poor fit for notation preview and dense score grids | No |

**Decision:** a UI-agnostic Python core and a **PySide6 Qt Widgets
desktop UI**. The packaged Qt app (`src/komponist/qt/`) confirms that native range
selection and drag/drop are materially better for this interaction than HTML5
DnD. The local web UI stays as the fallback; its interaction layer would have
to use pointer events rather than HTML5 drag-and-drop.

### 3.1 The block timeline (primary view)

The composer's sketch is the right model:

```
         A       B
Part 1   |A|B|C|D|E|F
Part 2   |A|B|C|
Part 3   |A|B|C|
Part 4   |A|B|C|
```

One row per part, one block per bar, one shared column axis, marks above. This
is a **structural** view, not notation: it shows alignment, density, lyrics,
and ragged ends at a glance, which a page of engraved music cannot.

Design findings:

- **Borrow the video-editor/DAW metaphor, not the notation metaphor.** A source
  scene is a clip strip with rows; its right edge can be dragged to extend or
  clip; a ragged edge is obvious. The same strip can be dragged into a target
  timeline at a bar. This is exactly the interaction the composer described.
- **One block per bar is the right unit.** It maps directly to the bar grid and
  to the edit operations. A block can show a note count, a density bar, a short
  source fragment (`a4. g8`), and a lyric fragment; hovering reveals the full
  source and events.
- **Colour must be stable per character**, not per row index, so the same role
  keeps its colour in every scene. Rests are neutral/hatched; conflicts are red outlines;
  clip-destructive blocks are red-hatched. Always pair colour with text or an
  icon (accessibility).
- **Two ragged edges, not one.** A row can start late (leading rests) or end
  early. The timeline must show both. "Normalize length" does not fix a leading
  offset; a separate "shift row" operation is needed.
- **Lyrics are a lane, not a tooltip.** A toggle shows one lyric lane per part,
  aligned under the blocks. When a block range is dragged, its lyric lane moves
  with it. The composer's core fear — melody without text — is addressed
  visually, not just by a validation message.
- **Rehearsal marks are a top lane.** They span from their bar to the next mark;
  clicking one selects the section. Meter changes are a second top lane.
- **Two zoom levels.** A whole-scene mini-map (one thin row per part) for
  navigation, plus a detail window of 30–60 bars. A few hundred bars × ten
  parts is a few thousand blocks; an orchestra at 30 × several hundred bars is
  tens of thousands, so virtualise columns/rows or use custom painting.
- **Drag states must be explicit.** While dragging a range, target cells show
  green (silent, valid), amber (occupied, would overwrite), red (invalid:
  polyphony, boundary, lyric conflict). The drop is a preview, not a commit.
- **Keyboard parity.** Arrow keys move the selected bar, shift+arrows extend the
  range, `[`/`]` move the range by one bar, Enter opens the block inspector.
  Drag-and-drop is not the only way to do anything.

Implementation: in the desktop app, `QGraphicsView` with one custom
`QGraphicsItem` per block for the detail window, plus a `QGraphicsView` or
custom-painted mini-map. In the web fallback, CSS grid with pointer-event
dragging and a virtualised column window. The PDF preview stays separate
(Qt PDF in the desktop app; PDF.js in the web fallback).

**Chosen:** **Python + PySide6 Qt Widgets** (`QGraphicsView`/`QTableView` +
`QPdfView`), which keeps the Python core and gives native selection/drag. A
working app is in `src/komponist/qt/`; see [`UI-OPTIONS.md`](UI-OPTIONS.md) for
the comparison and the spike notes.

## 4. Rendering

| Approach | Quality | Speed | Fidelity to this source | Verdict |
| --- | --- | --- | --- | --- |
| **LilyPond → PDF** | Perfect | **~4–5 s** for a full multi-page scene (incl. probe) | Exact | **Canonical** |
| LilyPond → SVG | Perfect | **~64 s** for a full multi-page scene | Exact | Only on demand, per page/system |
| LilyPond → PNG | Perfect | Similar to PDF | Exact | Thumbnails via `pdftoppm` instead |
| MusicXML → Verovio/OSMD | Good | Fast | Lossy: `\xNotesOn`, `\markup`, `\relative`, `\tuplet`, layout | No |
| MuseScore import/export | Good | Medium | No reliable `.ly` import | No |
| Text/source rendering (`a4. g8`) | None | Instant | Exact source | **Always available fallback** |

Plan:

1. Render PDF with LilyPond; cache by source hash + LilyPond version + probe
   version.
2. Display with Qt PDF (`QPdfDocument`/`QPdfView`) in the desktop app; PDF.js is
   the web fallback: page navigation, zoom, fit width, keyboard.
3. Extract `textedit://` annotations with pypdf into a hotspot map; overlay
   clickable regions; highlight the selected bar range.
4. Use `pdftoppm`/`pdftocairo` to rasterise a single page for thumbnails or
   when a lightweight image is needed (fast, no full SVG).
5. For per-bar previews, render a **small temporary score** containing only the
   relevant staves and a bar range if feasible; otherwise crop the page image.
   Do not block v1 on this.
6. Keep a source/description view for every bar, so the app is useful even
   before the PDF finishes rendering.

Measured SVG cost is the reason not to embed SVG for the whole score. If SVG
is needed for crisp zoom, generate it lazily for the visible page only and
cache it.

## 5. Storage and formats

- **`.ly` files remain canonical.** Never store a second editable copy of the
  music.
- **Sidecar JSON** in `.komponist/` for project data that LilyPond cannot
  express: cast/role mapping, part colours, orchestration status, UI
  preferences, notes.
- **Analysis cache** keyed by `sha256(source) + lilypond --version + probe
  version`; disposable.
- **SQLite** only if the library grows to thousands of scenes; not needed for
  one opera.
- **No MusicXML/MEI as an intermediate.** It would lose the constructs that
  make this score what it is.
- **Generated artifacts** (parts, PDFs, thumbnails) live under `build/` and are
  never hand-edited.

## 6. Reuse and prior art

- **Frescobaldi** is the mature LilyPond editor. python-ly is its parser. There
  is no need to compete with it for text editing; Komponist should coexist
  (open the same file, preserve formatting).
- **LilyPond's `event-listener.ly`** is a proven extraction tool; adapting it
  is faster and safer than starting from zero. It is GPL, which is compatible
  with a GPL app.
- **Vivi** uses the same event stream for performance; it is evidence that the
  approach scales.
- **Abjad's** corpus and rhythmic tools are inspiration for later generative
  features, not for import.
- **Verovio/OSMD** are excellent renderers, but only for formats we do not
  want to introduce.

## 7. Licensing and security

- python-ly, quickly, Abjad, and LilyPond are **GPL**. If Komponist is
  distributed, it must be GPL-compatible. Decide early; it does not affect
  local use.
- LilyPond source is a **program** (Guile/Scheme). Compiling an untrusted `.ly`
  file executes code. For a personal local tool this is acceptable; if the app
  ever accepts files from others, run LilyPond in a sandbox (container,
  bubblewrap, restricted user) and impose a timeout.
- LilyPond 2.26 has no `--safe` switch on this system. Do not assume one.
- Always compile to a temporary directory; never let a failed edit overwrite
  the source.

## 8. Open research spikes

These are cheap and should be done early:

1. **Lyric spans**: the grob acknowledger solves alignment. Remaining: map the
   source line to a part, derive melisma spans (syllable start to next
   syllable), and decide how to split a melisma at an edit boundary.
2. **Source positions**: replace the stock listener's ambiguous `char line`
   output with explicit file/line/column/byte fields; verify against UTF-8
   (German umlauts) in the scene.
3. **Tie crossing**: find real tie-crossing barlines in the corpus; decide
   whether to refuse, split, or extend an edit boundary.
4. **Insertion prototype**: generate an insert into a copy of a target scene
   with a script (no UI), compile, and diff the bar grid.
5. **Bar-range reassignment prototype**: move a short range between two
   `\relative` voices using absolute re-emission; verify sounding pitch.
6. **PDF hotspot mapping**: map a bar number to page/rect using the probe and
   the PDF annotations; measure accuracy.
