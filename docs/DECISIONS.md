# Decisions

Current architecture decisions. No history: if a decision changes, this file is
rewritten and the change is recorded in `CHANGELOG.md`.

---

## D1 — LilyPond is the semantic oracle

**Status:** accepted

**Context:** Reimplementing `\relative`, `\tuplet`, `\repeat unfold`, ties, and
LilyPond's parser is a large project and would be wrong in subtle ways.
LilyPond already parses the file to engrave it.

**Decision:** A Scheme probe, loaded through `-dinclude-settings` before the
score, makes LilyPond emit a versioned tab-separated stream (`PROBE_VERSION =
3`) with absolute rational moments, pitches, durations, ties, dynamics,
key/meter changes, rehearsal marks, lyric syllables and **origin files** as
well as line/column. A small engraver emits the merged and per-staff bar grid.
`ly:music-length` is the authority for part lengths (user definitions only,
not built-in shortcuts). Lyrics come from `LyricText` grob acknowledgers with
their associated staff context. Source files read by LilyPond are reported
(`KSRC`), so the probe cache can invalidate when an `\include` changes. The
score is fed on stdin and all outputs go to private temporary directories.

**Consequences:**

- The model is exactly as correct as LilyPond's interpretation.
- Events in included files are never matched against the same line in the main
  file; `SourceFile.token_for` refuses cross-file positions.
- Probing requires a compilable file; parse/compile failure raises `ProbeError`
  (no float fallback for non-rational values).
- The probe is versioned and the cache key includes protocol version, probe
  file hash, LilyPond version, score path/text and included-file hashes.

**Rejected:** writing a LilyPond parser; importing with Abjad; a MusicXML/MEI
intermediate.

---

## D2 — The `.ly` file is canonical

**Status:** accepted

**Context:** Composers edit source by hand and in Frescobaldi. A generated
master file would either lock them in or drift immediately.

**Decision:** Analysis is derived and cached. Edits are surgical patches to the
original source. Only metadata LilyPond cannot express (future cast mapping,
colours, orchestration status, notes) belongs in a sidecar. No second editable
copy of the music. The desktop app watches the open file, suppresses blind
overwrites when disk text differs from the last loaded/saved text, and keeps
unsaved working text in `.komponist/recovery/` until save or discard.

**Consequences:**

- The composer can keep working in Frescobaldi; Komponist re-probes on change.
- Every operation produces a reviewable diff; external edits are surfaced
  before Save with overwrite/reload/diff choices.
- Formatting and comments survive outside the patched spans; a crash leaves a
  recovery copy to offer on next open.

**Rejected:** a database-backed score as the source of truth; a generated
master `.ly`.

---

## D3 — Exact rational time

**Status:** accepted

**Context:** Scores mix meters, tuplets, and partial bars. Floats accumulate
error and make bar boundaries ambiguous.

**Decision:** Use `fractions.Fraction` in whole notes throughout the core.
Convert to float only in the UI and in LilyPond-facing strings.

**Consequences:**

- Exact comparisons for bar boundaries, totals, and invariants.
- JSON uses `[numerator, denominator]` pairs.

**Rejected:** milliseconds or float beats.

---

## D4 — Native Qt UI with PySide6

**Status:** accepted

**Context:** The primary view is a dense parts × bars table plus a 2D scene:
range selection, drag ghosts, drop targets, a source strip, and a PDF pane.
HTML5 drag-and-drop is a poor fit for precise range selection. The core is
already Python.

**Decision:** A UI-independent Python core and a **PySide6 Qt Widgets** desktop
UI. `QGraphicsView` + custom `QGraphicsItem` blocks for the timeline;
`QTableView` where a table model is preferable; `QPdfDocument`/`QPdfView` for
the score; `QProcess` for LilyPond. The core is imported directly.

**Consequences:**

- Native selection, keyboard, drag/drop, menus, and file dialogs.
- One runtime; no IPC or second language for the UI.
- Qt Widgets needs styling; an orchestra-scale grid may need custom painting.
- Qt and PySide6 are LGPLv3; Qt PDF is LGPLv3.

**Rejected:** a local web UI as the primary UI; Electron/Tauri wrappers;
NiceGUI; C++ Qt and Rust Qt for v1 (slower iteration and/or a core port).

---

## D5 — Render PDF, not SVG or MusicXML

**Status:** accepted

**Context:** LilyPond PDF is much faster than full SVG and is the exact
engraving. MusicXML/MEI cannot represent the relevant LilyPond constructs
faithfully.

**Decision:** LilyPond PDF is the canonical render. `QPdfDocument`/`QPdfView`
displays it in the desktop app. pypdf extracts `textedit://` annotations for
click-to-source and bar highlighting. SVG is generated lazily only if crisp
vector zoom is needed.

**Consequences:**

- Fast, exact preview with clickable notes.
- Rasterisation for thumbnails via `pdftoppm`/`pdftocairo`.
- No MusicXML/MEI round-trip.

**Rejected:** Verovio/OSMD via MusicXML; MuseScore conversion; full SVG.

---

## D6 — Operate on bar ranges, not visual systems

**Status:** accepted

**Context:** “Move between systems” can mean staves, lines, or dramatic
sections. Musical correctness depends on bars and parts, not on where LilyPond
broke a line.

**Decision:** All selections and operations are expressed as
`(part, bar range)`. The UI may show systems, but the model never depends on
line breaks. “Assign bars to another singer” is
`assign_range(source_part, target_part, bars)`.

**Consequences:**

- Operations are immune to re-engraving and layout changes.
- The composer selects bars, not lines; the bar ruler is the primary control.
- Layout operations (`\break`) are a separate, non-semantic feature.

---

## D7 — Span-based patches with a compile gate

**Status:** accepted

**Context:** Regenerating a whole voice loses comments, formatting, and
hand-tuned layout, and makes review impossible. Writing directly invites
corruption on failure.

**Decision:** Every operation produces `Patch(start, end, replacement)` objects,
applied bottom-up. The result is compiled through the shared A6 gate: LilyPond
must exit 0 **and** introduce no warning that the original text did not have.
Invariants (bar grid, notes, lyrics, marks, lengths) are checked. Only then is
`apply_plan` allowed to write atomically, after re-checking that the disk file
still matches the reviewed source and making a pruned backup. A unified diff
is always shown.

**Consequences:**

- Safe failure: a bad edit or new warning never touches the source.
- Reviewable changes; git-friendly.
- Boundary analysis (ties, slurs, multi-measure rests) is required.
- `apply_assign`/`apply_rename` and CLI `_emit_plan` share `PlanMixin.apply` /
  `apply_plan`; plans are operation-specific dataclasses with the same core
  fields (`source`, `updated`, `diff`, `compile`, `warnings`).

**Rejected:** in-place editing; full-file regeneration.

---

## D8 — Absolute re-emission for moved music

**Status:** accepted

**Context:** Voices use different `\relative` anchors. Copying raw tokens between
them changes octaves silently.

**Decision:** When moving a bar range between parts, re-emit the events as
absolute LilyPond (`\absolute { … }`) with explicit octaves, durations, ties,
articulations, dynamics, and text. Inserting a complete source *variable* is
safe because it is already a resolved `\relative` expression.

**Consequences:**

- Sounding pitch is preserved; verified by a pitch-multiset invariant.
- The moved fragment's source formatting is canonicalised; accepted for a
  moved range.
- Transposition can be applied by LilyPond (`\transpose`) or in the emitted
  pitches.

**Rejected:** copying relative tokens; changing the target's `\relative` anchor.

---

## D9 — Exported parts and sheets are standalone files written on request

**Status:** accepted

**Context:** Extracted parts duplicate definitions and drift if hand-edited.
LilyPond cannot include only the definitions from a file that also contains a
`\score`. Performers need a self-contained file they can print, while the
composer's source must stay untouched.

**Decision:** **Score → Export sheet…** (vocal parts and general
instrumental/combination sheets) builds a fresh standalone file from
the understood structure, never by copying and editing the source: a
`\version` line, a top-level `\paper`/`\layout` block when the score has one, a
part header (title read from the source, subtitle = the singer(s),
subsubtitle = the kind of part), only the top-level definitions the generated
score references, and a new score. Tempo, metre changes, keys, and rehearsal
marks travel in a silent voice on the singer's staff, so there is no extra
conductor staff; time signatures stay visible. The export is compiled as a
gate, previewed in the dialog, and only written when the user chooses
**Save as…**; a PDF is rendered beside it on request. The original file is
never modified. The export may keep a singer on one staff with cue notes and
add a piano reduction.

Two singers who sound together share the staff as `Voice = "vocal"` and
`Voice = "second"`, with one lyric line each. When their clefs are far apart
the staff uses vocal tenor clef for the shared passage. Cue passages are quoted
one at a time so each cue singer's clef can be shown and the soloist's clef
restored at the passage end.

**Consequences:**

- No drift between the source and an export made from it.
- More than two simultaneous singers currently keep the first two and report a
  warning; automatic cue placement remains a roadmap item.
- A saved export is a disposable copy, not a second maintained source.

**Rejected:** writing generated parts into `build/parts/` automatically;
hand-maintained parts; a second copy of the music in the repository.

---

## D10 — Undo via snapshots and optional git

**Status:** accepted

**Context:** Structural edits are high-stakes; the composer needs a reliable
undo.

**Decision:** Every atomic write makes a timestamped backup under
`.komponist/backups/`; backups are pruned by count and age (defaults: keep 30,
max age 30 days). The desktop app keeps operation-sized in-memory undo
snapshots (last 100) and timed recovery copies under `.komponist/recovery/`.
If the scores folder is a git repo, a future optional “commit before/after”
setting stays off by default (never commit the composer's work without
consent).

**Consequences:**

- Undo works even without git.
- No surprise commits.
- Backups do not grow without bound; `.komponist/` must be added to a score
  repo's `.gitignore` (documented in README).

**Rejected:** relying solely on git; auto-committing.

---

## D11 — Insert source material as in-place mapped fragments

**Status:** accepted (implementation simplified from the original namespaced
block design)

**Context:** Inserting a scene cannot be a plain `\include`: the source file
contains its own `\score`, top-level names may collide with the target, and its
`\global` would resolve to the wrong context. The implemented operation instead
splices a complete single-meter bar range from the donor score into the target
score's existing voices, so the target stays self-contained and score order /
context structure are untouched.

**Decision:** `core/ops/insert.plan_insert_scene` resolves a target-part to
source-part mapping (explicit mapping or matching display names), slices each
mapped source voice with absolute-pitch-safe `\relative` anchors and lyric
syllables, inserts rests/skips into the remaining active target voices, and
inserts lyric placeholders where other verses need note slots. It refuses
ranges spanning time signatures, partial bars, `\transpose` donors, and
unsupported wrappers. Donor rehearsal marks/keys/structure are not copied
(yet). The target's meters after the inserted bars are restored, and the same
bar-grid/note/lyric/mark invariants plus the A6 compile gate are verified.

**Consequences:**

- No name collisions or nested scores; one target file remains the source of
  truth.
- Only complete same-meter donor ranges are supported; copying donor marks,
  keys and structure, or generating a namespaced block for large sources,
  remains future work.
- `plan_insert_bars` shares the same insertion machinery and refuses crossing
  notes/ties/tuplet interiors/partial bars rather than corrupting them.

**Rejected:** copying raw source definitions; including the source scene
directly; copying at the wrong pitch or meter.

---

## D12 — The block timeline is the primary view

**Status:** accepted

**Context:** The real question is “are these parts aligned, and where does each
one start and stop?” An engraved score answers it poorly; a bar matrix answers
it directly.

**Decision:** The main scene view is a block timeline: one row per part, one
block per bar, a shared column axis, plus lanes for rehearsal marks, meter
changes, bar numbers, and optional lyrics. A whole-scene mini-map and a 30–60
bar detail window handle long scenes. Blocks show note/rest state, a short
source or lyric fragment, and a part colour that is stable per character.

**Consequences:**

- Alignment and ragged ends are visible at a glance, before any edit.
- The UI is a structural view, not notation; the PDF remains authoritative.
- Large orchestra scenes need column/row virtualisation.
- The block projection is a server-side/core model, not derived in the widget.

**Rejected:** a notation-first editor; a piano-roll; a page-thumbnail grid.

---

## D13 — Ragged endings are surfaced, not auto-fixed

**Status:** accepted

**Context:** Rows may end at different bars. The extra bar may contain notes, be
a rest, or be an intentional solo ending. The app cannot know.

**Decision:** A ragged ending is an issue with musical content, not an automatic
error. The UI shows the extra block, its notes and lyrics, and offers
pad/clip/shift. Padding is the non-destructive default. Clipping a block with
notes is red, lists what will be lost, and requires explicit confirmation.
Scenes can be marked “strictly aligned” to make raggedness blocking.

**Consequences:**

- The composer decides; the app never silently truncates music.
- `normalize_source` is a first-class operation with a preview table.
- Leading offsets are handled by a separate “shift row”, not by padding.
- Alignment checks remain useful without being moralistic.

**Rejected:** treating unequal lengths as a hard error; auto-padding; trimming
notes by default.

---

## D14 — Lyrics come from LilyPond, and moves carry them

**Status:** accepted

**Context:** Moving a melody and leaving its text behind is the composer's main
fear. LilyPond stores lyrics in a separate stream, and source lyric blocks may
contain more text than a voice actually sings.

**Decision:** The probe emits one record per engraved `LyricText` grob: text,
absolute moment, origin file/line/column, and the associated staff reported by
LilyPond's voice context (`\addlyrics`/`\lyricsto`); the model attaches each
syllable to its part and the event at that moment. Source-only lyric analysis
lives in `core/lyrics.py` and uses python-ly tokens inside the real lyric
definition (in whichever included file defines it), not regular expressions;
it handles quotes, comments, skips, `\set`, and reports text LilyPond does
**not** engrave in a “not engraved in this voice” panel. A bar-range move
carries the engraved syllables whose moments lie in the range.

**Consequences:**

- Alignment is LilyPond's, not a reimplementation.
- Not-engraved text is visible but never drawn as sung or moved with the
  melody.
- Melisma is represented by the span to the next syllable; an edit that cuts a
  melisma must warn or extend the range.
- There is no “notes only” drag in v1.

**Rejected:** heuristic lyric alignment; moving notes and fixing lyrics
afterwards; treating lyrics as row metadata.

---

## D15 — Staff order, role assignment, renaming, and music moves are different gestures

**Status:** accepted

**Context:** “Which parts go where” can mean score order, who a staff
represents, what a part is called, or which music a staff contains. Conflating
them would let a drag silently reassign a character or overwrite music.

**Decision:** Distinct operations and affordances:

| Gesture | Operation | Effect |
| --- | --- | --- |
| Drag a row header | `move_part(reorder)` | staff order in the score |
| Drag a character chip | `move_part(assign_character)` | who the part represents |
| Rename a part | `rename_part` | display name, short name, role, and optionally variable identifiers |
| Drag blocks | `assign_range` | music and lyrics move |

**Consequences:**

- No accidental role changes while moving music.
- The cast panel and timeline share the same character IDs/colours.
- Each gesture has its own undo entry.
- Renaming is a token-aware source patch with a collision check and compile
  gate; it is not a drag.

**Rejected:** one generic drag that guesses the intent; renaming by search and
replace.

---

## D16 — Every run writes a self-contained debug log

**Status:** accepted

**Context:** Failures happen inside LilyPond subprocesses and Qt worker
threads, often on another machine or hours after the fact. Console output is
gone once the window closes, and “it hung” cannot be reconstructed from a bar
count.

**Decision:** `komponist.core.logging` writes one log file per run below
`$XDG_STATE_HOME/komponist/logs` (override with `KOMPONIST_LOG_DIR`,
`--log-dir`, or `XDG_STATE_HOME`) and keeps the newest 20. It records the
environment, exact LilyPond command lines, probe/compile/render timings,
LilyPond stderr, Qt messages, and full tracebacks from
`sys.excepthook`, `threading.excepthook`, and the Qt task worker.

**Consequences:**

- A report can include the whole run, not a screenshot.
- Logging is always on and cheap; users do not have to reproduce a failure
  with a special flag.
- The log is diagnostic only. It is never parsed as input, never written into
  the score, and never leaves the machine on its own.
- `komponist logs` and the app's **Log…** action read the newest file without
  creating another run.

**Rejected:** opt-in `--debug` only (the interesting failures are not
reproducible); log files inside the score directory (clutter next to the
canonical `.ly`).

---

## D17 — A bar range is moved by re-articulating the groups it crosses

**Status:** accepted

**Context:** Real vocal lines contain tuplets, grace notes, and `<< >>` blocks.
Requiring a "clean" bar boundary made ordinary ranges impossible: the cut
almost always lands inside some group, and refusing them pushed the user back
to hand-editing.

**Decision:** `assign_range` keeps the requested bars but repairs the seam:

- a group open at the cut is closed before the rest block and replayed around
  the moved fragment;
- a group that starts at the range boundary is moved whole instead of leaving
  an empty `tuplet { }` behind;
- a target rest that covers only part of the range, or extends past it, is
  split: the remainders are regenerated with the meter map, so a long
  `R1 * N` silence no longer blocks a move;
- comments and blank lines after the last event stay in the source;
- a `\relative` anchor is written from the previous note's absolute pitch, so
  the fragment is not transposed; a part with no earlier note uses its
  definition's `\relative` reference;
- a note that inherited its duration from before the range is given an
  explicit duration, so the rest block cannot change the continuation;
- LilyPond's compile gate and a voice-length check remain the final answer.

**Consequences:**

- Ordinary ranges move without manual cleanup.
- The source keeps one extra `\time` per bar in the rest block; that reads
  more explicitly than a compressed multi-measure rest and cannot drift when a
  meter changes inside the range.
- A **source** range whose edge cuts through a single note is still refused;
  that is a musical decision, not a syntactic one. Target rests are split.
- Beams are not reconstructed across the cut; LilyPond re-beams the fragment.
- Anything the repair removes (comments inside the target silence, a split
  group) is reported in the preview warnings.

**Rejected:** snapping the range outward to whole groups (silently moves more
music than requested); refusing grouped ranges (the original problem).

---

## D18 — Edits live in a working text; Save and Regenerate are explicit

**Status:** accepted

**Context:** Every prototype operation wrote the `.ly` file and re-rendered the
PDF immediately. That made each move slow, destroyed the previous state, and
left no room for undo. The user asked to decide when the score is rebuilt and
when the file is written.

**Decision:** The app owns a document:

- operations produce a new working text and apply it in memory;
- the timeline is re-probed from that text (the move plan already returns the
  candidate probe, so a move costs no extra probe);
- the PDF keeps showing the last render and is marked stale when the text
  changes;
- **Regenerate** renders the working text in the cache and shows it;
- **Save / Save As** write the text atomically with a backup, and also write a
  regenerated PDF next to the score when it matches the saved text;
- before Save, if the file on disk differs from the last loaded/saved text, the
  user chooses overwrite, reload from disk, or cancel (with a unified diff);
- a watcher shows a “Changed on disk” banner;
- timed recovery copies are written under `.komponist/recovery/` while dirty
  and removed on save/discard; opening/starting offers restore;
- undo/redo stores operation-sized text snapshots (last 100).

The CLI keeps its direct plan → apply → write behaviour.

**Consequences:**

- Closing, opening, or reverting with unsaved text prompts Save/Discard/Cancel.
- The app can show and edit a score that does not compile until Regenerate.
- Click-to-source is only enabled while the displayed PDF matches the working
  text.
- A crash leaves a recovery copy rather than silently losing the working text.

**Rejected:** auto-saving every operation (fights the user's vcs and backups);
re-rendering automatically (slow, and the user explicitly asked against it).

---

## D19 — Part structure is discovered from the source, not a project profile

**Status:** accepted

**Context:** The first prototype needed a private fixture profile to know which
LilyPond variable belonged to which staff and lyric block. **File → Open** must
work for any score, and renaming/reordering must not depend on local metadata.

**Decision:** `core/parts.py` reads:

- top-level `name = …` definitions whose value declares a `\new Staff`,
  `PianoStaff`, `StaffGroup`, `ChoirStaff`, or `GrandStaff`;
- `instrumentName`, the voice variable inside the staff, and the variable inside
  `\addlyrics`;
- the part references inside the first `\score { << … >> }` block, in order.

`core/workspace.py` resolves `\include` first, so definitions, header values,
voices, and lyrics may live in an included file, and a lyric block written
after a part (`\addlyrics` / `\lyricsto`) belongs to that part. A part written
directly in the `\score` (`\new Staff { … }` or `\new PianoStaff … << … >>`)
gets a binding too: its display comes from `instrumentName` or the first voice
variable, and its probe staff from that instrument name (or `-` when the staff
has none). `core/ops/reorder.py` rewrites the references. Part colours/voice
types are UI presentation choices, not project metadata.

**Consequences:**

- Rename and reorder work on any freshly opened score.
- A `\score` containing inline music (not part references) cannot be reordered;
  the dialog says so instead of guessing.
- Two parts with the same display name must be renamed before reordering.
- Indirections such as `\new Voice = "x"` that wrap a variable are followed only
  as far as the first referenced variable.

**Rejected:** asking the user to author a project metadata file; guessing the
mapping from staff order alone.

---

## D20 — A part is read against its own staff's bars

**Status:** accepted

**Context:** The private theatre scores are not all one shared timing grid.
Some give each staff its own meter stream (a `\layout` that removes
`Timing_translator` from `Score` and adds it to `Staff`), and a singer may enter
after a meter change that another staff introduced. Building a part from the
merged bar list put rests and `\time` commands at the wrong musical positions
and produced "bar check failed"/"mid-measure time signature" warnings even
though the source compiled cleanly.

**Decision:** The probe keeps the bars reported by every staff as well as the
merged list. `core.scene.analyse_scene` builds each row's blocks against that
staff's own extended grid (exposed as per-row bars); `model.scene_for_staff`
and `has_independent_timing` provide the same for exports and checks. An export
builds its scene from the selected singer's staff bars and that staff's own
ending. Meter changes that fall inside a copied passage are inserted there as
`\time n/d` markers, so the generated part reproduces the bar lines the score
actually had.

**Consequences:**

- Solo, cue, and piano-vocal parts compile without meter warnings in scores
  with per-staff timing.
- A part runs to the end of the whole score: after the singer's own last bar
  the staff's last meter extends the grid and the remaining bars are rests, so
  every part has the same length.
- The core scene exposes per-row grids; the Qt timeline positions each row's
  blocks, bar numbers, meters and marks at their actual musical moments on a
  shared time axis when `independent_timing` is true (regular scores keep
  uniform columns). The export path uses the staff grid.

**Rejected:** treating the merged grid as authoritative for every part; asking
the composer to normalise the score first.


## D21 — One LilyPond subprocess boundary

**Status:** accepted

**Decision:** `core/lilypond.py` is the single place that starts LilyPond.
Probe, compile and render pass the score text on stdin with the score's
directory as working directory and `-I <score dir>`, write outputs to a
private temporary directory, sanitize `KOMPONIST_SERVER_*` environment
variables, apply timeouts, and log commands/timings. Point-and-click/event
origins report the stdin file as `-`; `origin_path` maps it back to the real
score path. Diagnostics are parsed and compared as a number-normalised
multiset (`Diagnostic.key`, `new_diagnostics`).

**Consequences:**

- No scratch files land next to the score, even on crash or in read-only
  folders; includes still resolve relative to the score.
- Compile and render share one robust runner; `run_probe` also gets sanitized
  env/timeout/logging.
- File origins in the probe must be resolved through `origin_path` before
  source lookups.

## D22 — Core owns scene and lyric analysis; Qt is an adapter

**Status:** accepted

**Decision:** UI-ready scene analysis lives in `core/scene.py` (`analyse_scene`,
`analyse_strip`, `SceneAnalysis`, `SceneRow`, `SceneBlock`) and token-based
lyric source analysis lives in `core/lyrics.py`. `qt/data.py` only maps those
records to lightweight Qt dataclasses. Part lengths come from discovered voice
variables (`part_voices`, `discover_voices`), not variable-name suffixes; each
staff can use its own probe bar grid (`scene_for_staff`,
`has_independent_timing`).

**Consequences:**

- The UI does not parse LilyPond or guess lyric ownership from regular
  expressions; `\addlyrics`/`\lyricsto`, quotes/comments, and included files
  are handled in core.
- CLI/export/UI share the same bar and lyric semantics.
- The remaining UI work for polymetric display is presentation only, using
  per-row grids already in core.

## D23 — Operations live under `core/ops/` with a shared plan protocol

**Status:** accepted

**Decision:** Editing operations are modules under `src/komponist/core/ops/`
(`assign`, `add_part`, `delete`, `duplicate`, `insert`, `meter`, `normalize`,
`rename`, `reorder`, `export`); the old top-level compatibility shims were
removed and all imports use `core.ops.*`. Plans expose the same core fields
(`source`, `updated`, `diff`, `compile`, `warnings`), use
`validate.probe_checked` (one probe pass enforcing the A6 warning gate) and
editing plans inherit `PlanMixin`/`apply_plan` for stale checks + atomic
backup writes. Multi-file plans additionally carry `file_updates`/
`original_files` from `core.multifile.PatchAccumulator`. `export.py` is a
generated-file plan (`ExportPlan`), not an in-place edit.

**Consequences:**

- Front ends can rely on one plan/apply shape while operation-specific data
  stays in its own dataclass.
- New operations should add a module under `core/ops/`, cover A6 + invariants in
  tests, and then wire CLI/UI.
- Source operations no longer compile and probe separately; `probe_checked`
  performs one LilyPond probe pass with the same warning-gate semantics.

## D24 — Save conflicts and recovery are explicit

**Status:** accepted

**Decision:** The app tracks `saved_text` as the last text known to match the
disk file. `QFileSystemWatcher` updates a banner when the disk differs.
Before Save, divergence opens a dialog with Overwrite disk / Reload from disk /
Cancel and a detailed unified diff. Dirty working text is periodically written
to `.komponist/recovery/<name>.recovery` (not the source); save/discard clears
it, and open/startup offers restore vs discard. Backups live in
`.komponist/backups/` and are pruned by count (30) and age (30 days).

**Consequences:**

- Concurrent Frescobaldi edits are not silently overwritten.
- Recovery files never masquerade as canonical source; `.komponist/` should be
  gitignored in score repositories.


## D25 — Included-file edits use an overlay and staged multi-file plans

**Status:** accepted

**Context:** Voices and lyrics may live in `\include` files. Editing only the
main score would either refuse those parts or silently write the wrong file;
writing includes during preview would violate the "never touch source before
apply" rule and break multi-file rollback/undo.

**Decision:** `PatchAccumulator` collects independent patches per source unit.
`compile_and_probe_overlay` verifies candidate edits inside a temporary
symlink-mirror tree containing updated copies of only the edited files, so
LilyPond sees the exact candidate while real files stay untouched. Plans carry
`file_updates` and `original_files`; `apply_plan` stale-checks every original
and writes changed files atomically with backups. `load_workspace` /
`analyse_scene` accept `file_texts` overlays, and `probe_with_updates` previews
staged includes. The desktop document tracks staged include texts in undo
snapshots and saves them with the main file, refusing conflicting external
changes and Save As while staged edits are pending.

**Consequences:**

- Included voices/lyrics can be edited, previewed, undone and saved with the
  same A6 compile gate as main-file edits.
- CLI `--apply` updates all changed files transactionally with stale checks.
- Recovery copies currently serialize the main file only; staged include edits
  are saved explicitly and this limitation is documented in PLAN.


## D26 — Project workflows live in a sidecar; scene checks are core

**Status:** accepted

**Context:** Phase 4 needs registrations of scenes in a project folder, cast
and role metadata, saved export presets, batch checks and a build-all-parts
path. Putting those in LilyPond files would duplicate music or invent a second
editable score; hard-coding roles in the UI would lose them when files move.

**Decision:** `core/project.py` stores only metadata in
``<project>/.komponist/project.json``: scene paths relative to the project
directory, cast members (role, part, voice type, colour, notes), and named
`ExportSpec` presets with validated JSON fields. The desktop cast editor and
CLI `cast` edit this sidecar without touching music. `core/library.py` checks
registered scenes through the normal probe/workspace/scene path;
`core/ops/build_parts.py` plans every selected preset through the A6 gate
before atomically writing generated `.ly` outputs. Part removal is a normal
compile-gated source plan (`core/ops/remove_part.py`) that can patch included
definitions; CLI/UI remove the corresponding cast role after apply.

Recovery snapshots (`core/recovery.py`) use plain text for main-only work and a
versioned JSON envelope with project-relative include paths when staged
include edits are pending; the app restores both main and include texts via
the overlay probe.

**Consequences:**

- Project metadata is portable with the score folder and never becomes a
  second copy of the music.
- Batch checks, preset builds and cast edits have core APIs, CLI commands, and
  desktop dialogs; generated parts remain disposable outputs.
- Cast coverage is metadata only and does not yet gate exports; persisted
  recovery remains file-based under `.komponist/recovery/`.
