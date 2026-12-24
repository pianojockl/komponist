# Goal

## One sentence

**Komponist is a local-first workbench for large LilyPond theatre scores: it keeps
a bar-accurate model of a score, and lets the composer reorganise material —
insert a scene at a bar, give a range of bars to another singer, rename a part,
add an instrument, extract a part — through previewable and validated edits to
the original LilyPond source.**

**Where it stands:** the read model, probe cache, file-aware source analysis,
structural operations (insert empty bars with optional meter, insert a donor
scene strip, move/assign a bar range between or within parts, rename, reorder,
normalize pad/clip/shift), and standalone sheet exports (solo, piano-vocal,
cue, and general instrumental/combination sheets with extra staves, vocal
reduction and chord symbols) work today in the packaged **PySide6** desktop
app, CLI, and library. The desktop app now protects saves against external
file changes, keeps recovery copies, and has a Linux wheel/desktop-entry
package. Section 0 of [`docs/PLAN.md`](PLAN.md) is the current inventory and
the detailed roadmap; [`CHANGELOG.md`](../CHANGELOG.md) is the history.

Implemented user stories: US-1 to US-13. The bar-range deletion, duplication,
part removal and meter/rebar operations (not among the original numbered
stories) are also built in core/CLI/UI. Included-file editing, transposition/
tag exports, clear repeat/tag handling, the project scene library with cast
editing and batch check, saved export presets and `build-parts` are in place;
missing v1/v2 pieces are MIDI playback, a bar cursor, and standalone Linux
bundles; see the roadmap in `PLAN.md`.

## The problem

A large theatre score is a living document. LilyPond is good at engraving it,
but it has no concept of the *organisation* of the piece:

- Each scene is one `.ly` file with one variable per voice, each voice
  independently padded with rests so that all voices line up.
- Nothing checks that the padding is right. LilyPond happily compiles a score
  whose voices end at different moments.
- Time signatures change frequently. A bar number is not a multiple of 4/4, and
  inserting material shifts every subsequent bar.
- Lyrics live in separate `\lyricmode` blocks. Cutting music without cutting
  the matching syllables silently moves every later syllable.
- Variable names, staff names, and character names drift apart.
- Creating a part, renaming a voice, or adding an instrument to the score is
  manual boilerplate that must be repeated whenever the music changes.

The result is that structural work is avoided, or done by copy-paste under time
pressure, and mistakes surface only at rehearsal.

## What the app is for

Komponist is a **structural editor and librarian** on top of LilyPond, not a
notation editor. It is the place where the composer answers questions like:

- What scenes exist, how long are they, who sings in them, what is orchestrated?
- Where exactly is bar 137 in this scene, and what is happening there?
- Can I insert this number after bar N, and what breaks if I do?
- A singer is ill; can another take a range of bars?
- I need a part for tomorrow, transposed down a third, with cues.
- I am starting to orchestrate; add a flute, clarinet, horn, and strings with
  the correct rests for the whole scene.
- This voice variable is called `fooVoice`, but the character is called
  “Baritone”; rename it everywhere safely.

## What “understand the score perfectly” means

For this project, “understand” is a testable list. The model must know, for
every part and every bar:

1. **Absolute time** as exact rational numbers (whole notes), never floats.
2. **Meter map**: every `\time` change, including 3/8, 5/4, 6/4, and partial
   bars; bar boundaries and bar numbers exactly as LilyPond assigns them.
3. **Pitches**: written pitch and sounding MIDI pitch, including `\relative`,
   octave marks, accidentals, key signatures, `\ottava`, and transposing
   instruments/clefs.
4. **Rhythm**: durations, dots, ties (including ties across barlines), tuplets,
   `\repeat unfold`, and grace notes.
5. **Polyphony**: `<< … \\ … >>`, multiple voices on one staff, chords.
6. **Lyrics**: syllable text, source span, hyphenation, melisma/extender,
   and which note each syllable is attached to.
7. **Dynamics and articulation**: `\f`, `\pp`, hairpins, slurs, accents,
   fermata, text scripts, `\xNotesOn/\xNotesOff`.
8. **Structure**: rehearsal marks, cue labels (`\markup \rounded-box "Name"`),
   double barlines, section comments, repeated sections.
9. **Grouping**: `Staff`, `PianoStaff`, `StaffGroup`, `Dynamics` contexts,
   instrument names and short names, score order.
10. **Provenance**: a byte/line/column span in the original `.ly` for every
    event, so every edit and every click in the rendered score can be traced
    back to source.

“Perfectly” does **not** mean reimplementing LilyPond. It means using
LilyPond as the semantic authority, checking the result, and refusing to write
an edit that invalidates the model.

## Core concepts

| Concept | Meaning |
| --- | --- |
| **Project** | A folder of scenes, plus cast and metadata. |
| **Scene** | One `.ly` file with a shared timeline. |
| **Part / staff** | One notated line: a singer, a piano hand, an instrument. |
| **Role** | A character or function (`Baritone`, `Piano right`). A role maps to a staff; a staff may serve several roles over time. |
| **Bar grid** | The scene's exact sequence of bars with start moment, duration, meter, and bar number. |
| **Bar block** | The visual unit for one bar of one part: a coloured block showing notes/rests, a lyric fragment, and a state (plays, rests, cue, problem). |
| **Block timeline** | Rows of bar blocks on a shared column axis, with meter and rehearsal-mark lanes above. Ragged starts/ends are immediately visible. |
| **Section mark** | A rehearsal mark anchored to a bar and shown above the block timeline. |
| **Event** | A note, chord, rest, dynamic, mark, etc. with start, duration, pitches, and source location. |
| **Span** | A contiguous range of source text that implements an event or a musical segment. |
| **Edit operation** | A named, previewable transformation of the source (`insert_scene`, `insert_bars`, `assign_range`, `add_part`, `rename_part`, `extract_part`, `normalize_source`, `move_part`). |
| **Probe** | A LilyPond run that emits the analysed event stream, bar grid, marks, and lyric records. |

## User stories

### P0 — must exist for v1

**US-1. See the whole scene as a block timeline.**
As the composer, I open a scene and see one row per part and one coloured block
per bar, on a shared horizontal axis. Above the blocks are the bar numbers,
meter changes, and rehearsal marks. Each block shows whether the part plays or
rests, a short lyric/source fragment, and its part colour. A row that starts
late or ends early is visible immediately. I can click any block to see the
exact LilyPond source for that part and bar.

*Acceptance:* the block timeline agrees with LilyPond's bar numbers and marks;
all parts share the same column axis; a ragged start/end is visually obvious;
clicking a block reveals its source span.

**US-2. Trust the analysis without being policed.**
As the composer, I see structural facts clearly: rows of unequal length, a bar
that exists in one part but not another, lyrics that run out or overflow, notes
crossing an edit boundary. A ragged ending is presented as a **choice**, not
automatically as an error — it may be an intentional solo ending or a draft.

*Acceptance:* when a source scene's rows end at different bars, the app shows
the extra block and whether it contains notes or rests; it offers pad/clip/shift
and never silently changes the music. When a lyric block contains text LilyPond
does not engrave, that text is shown separately, not drawn as if it were sung.

**US-3. Insert a scene at a bar.**
As the composer, I choose “Insert scene”, pick a bar in the target, choose a
source scene, map its parts to the target cast, and see the source as a block
strip. The strip visibly has a ragged end. I drag its edge to extend or clip it
(pad the short rows with rests, or remove trailing bars), then drag the
normalized strip into the target timeline at the chosen bar. I preview the
timeline, diff, and bar remap, and apply. Every part gets either the inserted
music or exactly the right rests; meters and keys are restored; lyrics stay
attached.

*Acceptance:* the source strip shows its row extents and the content of any
extra bar; clipping notes requires confirmation; after insertion all target
voices have equal length; the inserted music appears at the chosen bar for every
mapped role; the source compiles; a PDF can be rendered; the diff is
human-readable; the operation can be undone.

**US-4. Move bars between singers.**
As the composer, I select a bar range on one row (or drag across the blocks) and
drag the range onto another row. The target row highlights green where it is
silent and red where it is occupied. On drop, I preview the result: the source
range becomes rests, the target's rests become the music, and **the lyric
syllables travel with the notes**. Both rows stay aligned; I am warned if the
range is uncomfortable for the target voice.

*Acceptance:* music and engraved lyrics move together; text not engraved in the
source voice stays put; the target's drop zones show silent/occupied before the
drop; both parts still align; the moved fragment keeps its sounding pitches (no
`\relative` octave accident); range warnings are shown; the source compiles.

**US-5. Add an instrument while orchestrating.**
As the composer, I add “Flute” with a treble clef and a place in the score
order. Komponist generates an empty part with exactly the scene's meter map,
adds it to the score block, and leaves a clearly marked place to write notes.

*Acceptance:* the generated part has the same total length as every other
voice; it compiles; it appears in the correct score group and row order.

**US-6. Rename a part or voice.**
As the composer, I rename a part's display name, short name, character/role, and
(optionally) its LilyPond variable identifiers. Every reference — staff name,
`\addlyrics`, score block, helper variables — updates consistently, or the app
refuses and shows what could not be renamed.

*Acceptance:* renaming is a previewed patch; all references update; the source
compiles; a name collision is refused; the operation is undoable.

**US-7. Extract a part.**
As the composer, I select a role, choose “Extract part”, optionally transpose,
and get a standalone `.ly` and PDF with only the needed definitions, lyrics,
rehearsal marks, and layout — without touching the scene file.

*Acceptance:* the part compiles independently, contains no other staves, and is
regenerated (not hand-edited) when the scene changes.

**US-8. See the real score.**
As the composer, I see the engraved PDF next to the block timeline, can jump to
the bar I selected, and can click a note to reveal its source line.

*Acceptance:* PDF preview, page navigation, click-to-source, and bar
highlighting work on a multi-page scene.

**US-9. Normalize a source block before inserting.**
As the composer, when a source scene ends ragged, I can drag the strip's edge or
use a “Normalize to N” control. The app previews exactly what changes: which
rows get a rest, which bars/notes/syllables would be removed, and what the
resulting bar count and remap will be. I can also shift a row left/right by
adding or removing leading rests when the mismatch is an offset rather than a
length difference.

*Acceptance:* extending adds rests only; clipping a bar with notes is a red,
confirmed action listing the lost notes/lyrics; shifting preserves all sounding
notes; the normalized strip is a clean rectangle before insertion.

**US-11. Insert empty bars, optionally in a new meter.**
As the composer, I choose a bar in a scene and insert one or more empty bars,
with the current meter or a different time signature. All sounding voices,
shared structure/control voices, chord symbols, and dynamics receive the
inserted rests/skips; later notes, lyrics, and rehearsal marks move by exactly
the inserted duration; meters after the inserted block are restored. A
boundary that cuts a note, tie, tuplet, simultaneous group, reverse repeat, or
unmodelled construct is refused with a clear message instead of being
corrupted. The operation is previewed as a diff, compile-gated, verified
against the probe, and undoable.

*Acceptance:* the edited file compiles; the probe's bar grid gains exactly the
inserted bars with the requested meters; every original note keeps its pitch,
duration, and relative position; lyrics and rehearsal marks follow the music;
no voice length changes unexpectedly; the source file is untouched on preview
or failure.

**US-12. Insert bars from another score file.**
As the composer, I choose a complete bar range from a donor scene and splice
it at a bar in the target, mapping donor parts to target parts. Donor music
and its lyric syllables are copied into the mapped target voices at the
inserted position with absolute-pitch-safe `\relative` anchors; unmapped
target parts receive empty bars. Ranges that span several time signatures,
partial bars, or transposed donor definitions are refused rather than copied
at the wrong meter or pitch.

*Acceptance:* both files compile; target bar count grows by the donor range;
mapped target parts contain the donor notes and lyrics at the new position
while their own later music shifts intact; unmapped parts remain aligned;
source and target files are never modified by a preview.

**US-13. Extract sheets for any player, omitting or including other staves.**
As the composer, I export a standalone sheet for an instrumentalist or band
member from any discovered part, not only singers. The primary staff carries
its own voice, clef, structure, time and key changes, tempo, and rehearsal
marks from the original part expression. I can add complete extra staves
(another instrument, piano, band parts), request chord symbols from the
source's `\chordmode`, and add a condensed vocal reduction staff that places
all selected singers' music on one staff with lyrics and clefs/meters that
follow who is singing. For the pianist, the natural sheet combines the piano
part with every singer condensed onto one vocal staff, showing the currently
singing singer at each bar (with overlap handling), lyrics, time changes, and
optionally chord symbols.

*Acceptance:* every generated sheet compiles independently from its source,
has a clean part header, contains no unused source wrappers or includes, and
preserves the selected parts' notes, lyrics, meters, keys, rehearsal marks,
and chord symbols; the source is unchanged.

**US-10. Decide which parts go where — in the GUI.**
As the composer, I manage the cast and staff layout directly: drag row headers
to reorder staves, drag a character chip onto a row to assign a role, add or
remove a part, rename it, and group staves (e.g. piano, strings). Moving a
*staff*, assigning a *role*, renaming a *part*, and moving *music* are clearly
different gestures.

*Acceptance:* reordering rows updates the score order; assigning a role updates
the model and staff name; renaming a part updates all references; moving music
does not silently reassign the character; all operations are previewed and
undoable.

### P1 — next

- ~~Delete a bar range across parts~~ — **built** (`delete-bars`).
- ~~Duplicate/copy a bar range~~ — **built** (`duplicate-bars`).
- ~~Change the meter of existing bars (same-duration policy)~~ — **built**
  (`change-meter`); different bar lengths/rebarring remain planned.
- `add_part` and a saved cast/role model; staff groups and instrument
  templates (woodwinds, brass, strings, percussion).
- Edit voices/lyrics that live in `\include` files.
- Transposing instruments (`\transposition` / `\transpose`) for exports and
  range transposition.
- Repeats (`\repeat volta`/`\alternative`) and `\tag` editions in sliced
  parts; multi-verse lyrics and `associatedVoice` switches.
- Library view of all scenes: duration, cast, instrumentation, status, last
  PDF; batch “check all scenes” report of ragged endings/lyric issues.
- Saved export presets and a “build all parts” command (multi-measure-rest
  compression, page-turn hints, instrumental cues, PDF output).
- More than two simultaneous singers in piano-vocal exports, and fully
  automatic cue placement.
- MIDI playback of a bar range with a moving cursor; undo history and
  “compare with last good render”.
- Edit rehearsal marks, section colours and bar-number text references in the
  timeline.

### P2 — later

- **Drag part of a block**: select a beat range within a bar, split a block, and
  move only those notes/syllables. v1 only moves whole bars.
- Assemble a continuous opera score from scene files.
- Orchestration planning board (density/role per instrument per bar).
- Divisi, doubling, and automatic cue extraction.
- Collaborative review / comments anchored to bars.
- Web publication of per-role practice pages.

## v1 scope

v1 is a **single-user, local app** whose primary view is the block timeline. It
has these operations:

1. `insert_scene` — **built** (`core/ops/insert.py`, CLI, strip dialog).
2. `insert_bars` — **built** (optional meter; CLI/dialog).
3. `assign_range` — **built** (between/within parts; CLI/drag/dialog).
4. `add_part` — not built.
5. `rename_part` — **built** (CLI/dialog).
6. `extract_part` / sheet export — **built** (vocal, cue, instrumental/
   combination sheets; CLI/dialog).
7. `normalize_source` — **built** pad/clip/shift preview (`core/ops/normalize.py`).
8. `move_part` — reorder **built**; assign character/add/remove/group not built.

It targets LilyPond theatre-score conventions (one file per scene, one staff per
role, `\relative` voices, separate lyric blocks). It must degrade gracefully on
other LilyPond files but is not required to edit arbitrary LilyPond.

## Non-goals (explicit)

- **Not a WYSIWYG notation editor.** No dragging noteheads, no piano-roll
  composition, no playback-first workflow. Dragging whole bars is a structural
  operation, not note editing.
- **Partial-block editing is not v1.** Dragging part of a bar is planned for a
  later version.
- **Not a replacement for LilyPond or Frescobaldi.** The `.ly` file remains
  editable by hand and canonical.
- **No MusicXML/MEI round-trip.** Those formats cannot represent the score's
  LilyPond-specific constructs faithfully, and a lossy conversion would
  undermine the whole premise.
- **Not a cloud/collaboration product.** Local files, local git.
- **No automatic orchestration.** Komponist helps manage the orchestra, it does
  not compose it.
- **No silent rewrites.** Every change is previewed, validated, and reversible.

## Success criteria for v1

1. Opening a scene takes a few seconds and produces the same bar grid, meter
   map, and rehearsal marks as LilyPond.
2. The block timeline shows all parts on one axis, with colours, marks, lyric
   fragments, and ragged starts/ends.
3. Normalizing a source strip (pad/clip/shift) shows exactly what changes;
   clipping notes requires confirmation; the normalized strip can be dragged
   into a target at a chosen bar and compiles.
4. Dragging a bar range between two parts moves the music and its engraved
   syllables, leaves not-engraved text behind, shows silent/occupied drop
   zones, preserves sounding pitch, and compiles.
5. Renaming a part updates every reference or refuses with a clear reason.
6. All voices in a strict-alignment scene are proven equal-length.
7. An extracted part compiles standalone and matches the scene's notes and
   lyrics.
8. A failed edit never touches the source file; the composer can always see a
   diff and undo.
9. Reordering parts, assigning a character, renaming a part, and moving music
   are separate gestures and all are previewed and undoable.

## Design principles

1. **The source is the truth.** Analysis is derived; edits are patches, not
   regenerated files. No parallel editable copy of the music.
2. **LilyPond is the semantic oracle.** Do not reimplement `\relative`,
   tuplets, repeats, meter, or lyric alignment when LilyPond can tell us the
   answer. Lyric syllables are read from LilyPond's `LyricText` grobs.
3. **Exact time.** Rational whole notes everywhere; floats only at the UI edge.
4. **Prove it before writing.** Every operation is a dry run: probe, compare
   invariants, compile, diff, then write.
5. **Small, reviewable patches.** Prefer a surgical span edit over rewriting a
   voice.
6. **Show, don't silently fix.** A ragged ending, a tie crossing an edit
   boundary, or a lyric mismatch is surfaced with its musical content and an
   explicit choice — never auto-corrected and never buried in a warning log.
7. **Attached lyrics belong to the music.** A note range and the syllables
   attached to its events are one movable unit. Text not engraved in that voice
   is visible but does not travel with a melody.
8. **The composer's formatting matters.** Preserve comments, blank lines, and
   hand layout outside the edited span.
9. **Generated artifacts are disposable.** Parts, PDFs, and caches can always
   be rebuilt from source.

## Glossary

- **Whole note (WN):** the unit of time. 4/4 bar = 1 WN; 3/4 bar = 3/4 WN.
- **Moment:** an exact position measured in WN from the start of the scene.
- **Probe:** LilyPond run with the Komponist probe included, producing events,
  bars, marks, and lyric records.
- **Engraved lyric:** a syllable LilyPond actually sets on a note; text that
  LilyPond ignores is “not engraved in this voice”.
- **Implicit timeline:** the convention that every voice independently spans
  the same total duration using rests.
