# Changelog

All notable changes to Komponist. This is the only place where project history
lives; the other documents describe the current state only.

The project is pre-release, so changes accumulate under `[Unreleased]`.

## [Unreleased]

### 2026-12-23

#### Added

- Phase 3 editing operations completed:
  - **Rebarring meter changes** (`core/ops/meter.py`): besides same-duration
    changes, a selected range whose total duration divides evenly into the
    new meter is rebarred — interior bar checks are removed, rests/skips are
    respelled against the new grid, and the following meter is restored.
    `tests/test_meter.py` covers the rebar path.
  - **`add_part`** (`core/ops/add_part.py`, CLI `add-part`, desktop
    **Edit → Add part…**): inserts an empty staff/part with the scene's exact
    meter map, instrument/clef/name templates, score-order placement, optional
    lyric-mode placeholder, and compile-gated verification that existing
    notes/lyrics/marks/bar grid did not change. Cast/role metadata is stored
    in the `.komponist/project.json` sidecar (`core/project.py`); added
    `tests/test_add_part.py`.
  - **Included-file editing** (`core/multifile.py`, `core/plan.py`): all
    source operations accumulate per-file patches, verify through a temporary
    symlink-mirror overlay (`PatchAccumulator`, `compile_and_probe_overlay`),
    and attach transactional multi-file updates with stale checks and atomic
    backups (`apply_plan`). `load_workspace`/`analyse_scene` accept in-memory
    `file_texts`, and `probe_with_updates` previews staged includes without
    writing. The desktop app stages include edits in its undo snapshots,
    re-probes them through the overlay, saves them with backups, and refuses
    conflicting external include edits; added `tests/test_includes_edit.py`.
  - **Transposing instruments and export transpose**: `ExportSpec.transpose`,
    CLI `export --transpose`, desktop export transpose field; vocal/instrument
    sheets preserve `\transposition`/`\transpose` controls; probe/export
    tests cover Clarinet/Horn/Shifted parts. Added
    `tests/fixtures/synthetic/transposing.ly` and `tests/test_transpose.py`.
  - **Repeats and tags**: new `core/repeats.py` detects repeat/alternative/tag
    constructs; operations refuse ranges crossing unsupported constructs;
    exports keep whole `\repeat unfold` constructs, expand surrounding tag
    blocks, and support `keep_tags`/`remove_tags` (CLI `--keep-tag` /
    `--remove-tag`, desktop export fields). Added
    `tests/test_repeats_tags.py`.
- Parallel foundations cleanup:
  - Split the Qt desktop app from monolithic `qt/app.py` into
    `qt/document.py`, `qt/common.py`, `qt/workers.py`, `qt/timeline.py`,
    `qt/pdf.py`, `qt/widgets.py`, and `qt/dialogs.py`; `komponist.qt.app`
    re-exports the public names used by smoke/tests.
  - Polymetric timeline display: `qt/data.py` carries per-row bar grids and
    timeline end; `TimelineView`/`RulerItem` position blocks, bar numbers,
    meters and marks by actual musical moments on a shared time axis when
    `independent_timing` is true (regular scores keep uniform columns). Fixed
    Qt bar-duration units (whole notes) for mini music sketches. Added
    `tests/fixtures/synthetic/polymetric.ly` and scene-data coverage.
  - One-pass validation: `core/validate.probe_checked` folds compile + probe
    into one LilyPond pass with the same A6 warning gate; used across source
    operations (`assign`, `delete`, `duplicate`, `meter`, `insert`,
    `normalize`, `rename`, `reorder`, `add_part`).
  - Public stress suite: `tests/test_public_corpus.py` probes/analyses every
    public synthetic score and runs seeded random edit attempts, asserting
    refusals and plans never touch source files.
  - Removed the top-level `core/{assign,delete,duplicate,export,insert,meter,
    normalize,rename,reorder}.py` compatibility shims and migrated all
    imports to `core.ops.*`; tightened mypy with `disallow_untyped_defs`,
    `warn_return_any`, `strict_equality`, `warn_redundant_casts` and
    `warn_unused_configs` (still clean).

#### Changed

- Multi-file recovery copies (`core/recovery.py`): pending staged include
  edits are serialized in a versioned JSON snapshot with score-relative paths
  and saved-baseline text (plain text remains the format when only the main
  file is dirty). The desktop app compares/restores included edits on open and
  startup recovery prompts, probes restored includes through the overlay, and
  writes periodic recovery copies with staged files included.
- Phase 4 project workflow started:
  - Project sidecar (`core/project.py`): registered scene paths relative to
    the project directory, cast/role editing/removal/replacement, and validated
    export presets (`save_export_preset`, `export_presets`). CLI `project`,
    `cast`, and `export-preset`.
  - Scene library/batch check (`core/library.py`, CLI `check-library`, desktop
    Project → Scene library…): probes every registered scene, reports bars,
    notes, issues and errors, and supports `--strict`; can register/remove
    scenes and show cast and saved presets.
  - Full cast editor dialog (Project → Cast & roles…) and CLI cast editing;
    `remove-part` operation (`core/ops/remove_part.py`, CLI/UI) removes a part
    reference and its unused part/voice/lyric definitions (including in
    `\include` files) with compile/invariant checks and cleans up its cast
    entry.
  - Export presets in the desktop export dialog (load/save/delete), and
    `build-parts` (`core/ops/build_parts.py`, CLI) to compile and write all or
    selected saved presets as standalone `.ly` files.
- Expanded headless desktop smoke coverage: structural dialogs (add/remove
  part, delete/duplicate bars, change/rebar meter), export transpose/tag
  previews, cast and scene-library dialogs, staged include edits with
  undo/redo/save, and optional polymetric row placement. Desktop CI runs the
  smoke against include and polymetric fixtures.
- CI downloads a public-domain Mutopia CC0 score (Greensleaves, pinned
  SHA-256) and runs `tests/test_public_corpus_external.py` against it when
  `KOMPONIST_PUBLIC_CORPUS` is set. Added
  `tests/test_project_workflow.py`, recovery round-trip tests, and docs for
  project workflows.

### 2026-12-22

#### Added

- Phase 0 safety work: the desktop app watches the open score, shows a
  “Changed on disk” banner, and refuses to blindly overwrite external edits
  before Save (overwrite/reload/cancel with a unified diff); dirty working
  text gets a timed recovery copy under `.komponist/recovery/` with restore
  prompts on open/startup; backups are pruned by count and age; every write
  goes through `core.save` and `core.plan.apply_plan`.
- Unified LilyPond runner (`core/lilypond.py`) feeding score text on **stdin**
  with outputs in private temp dirs, sanitized server environment for probe
  too, versioned diagnostics (`Diagnostic.key`, `new_diagnostics`), and
  strict rational probe parsing (`ProbeError`, no float fallback).
- Probe protocol v3 with origin **files** on events and lyrics, associated
  lyric staff (`\addlyrics`/`\lyricsto`), user-only variable lengths, and
  `KSRC` source-file list; probe cache (`core/cache.py`) keyed by protocol,
  probe bytes, LilyPond version, absolute score path/text and included-file
  content hashes (`KOMPONIST_CACHE_DIR`, `$XDG_CACHE_HOME/komponist/probe`,
  `KOMPONIST_NO_CACHE=1`).
- Core analysis modules: `core/bars.py` (single rest/meter/bar-grid
  implementation), `core/lyrics.py` (token-based lyric source analysis,
  comments/quotes/`\set`/includes aware), and `core/scene.py` (rows, blocks,
  events, lyric fragments, click maps, per-staff grids, strip analysis);
  `qt/data.py` is now a thin adapter and no longer parses LilyPond with
  regular expressions.
- Shared operation protocol: `core/plan.py` (`PlanMixin`, `apply_plan`) and
  `core/validate.py` (`compile_checked`, `reject_new_warnings`) enforcing the
  A6 gate — LilyPond must exit 0 and introduce no new warnings versus the
  original (numbers normalised, multiset comparison). Operations moved to
  `core/ops/{assign,insert,normalize,rename,reorder,export}.py` with
  compatibility shims at the old module paths.
- Part lengths now come from discovered voice variables rather than `…Voice`
  suffix guessing; `core.scene` keeps per-staff bar grids and
  `has_independent_timing`.
- CI/tooling: `ruff check src tests` is clean and runs in CI; `mypy` checks
  `src/komponist/core` (non-strict baseline, `check_untyped_defs`); slow
  private-corpus tests are marked `slow` and run in a nightly workflow; unused
  `web` extra removed and duplicate `pypdf` dependency removed.
- Export fragments now balance cut slurs, ties and crescendo/decrescendo
  hairpins (including combined python-ly tokens such as `(~`); render cache
  keys include LilyPond version and included-file contents without depending
  on the temporary project directory, preserving server content-cache hits.
- Tests for probe origins/cache/strict fractions, warning-gate rejection,
  token lyric parsing, scene analysis on includes/not-engraved text, recovery
  round-trip, and backup pruning; new `shift.ly` synthetic fixture for valid
  same-meter shift round-trips. Cross-meter normalize shifts that introduce
  bar-check warnings are now refused by the A6 gate (tests updated).
- Delete bar range (`core/ops/delete.py`, CLI `delete-bars`, desktop
  **Edit → Delete bars…**): removes complete bars from every active timed
  voice and lyric block; refuses crossing notes/ties/tuplet/simultaneous
  groups; splits crossing rests/skips; re-anchors the next `\relative` note or
  chord to preserve sounding pitch; removes/shifts rehearsal marks and lyric
  syllables (cleaning adjacent hyphens); restores the following meter when a
  meter change was deleted; compile/A6 gate and probe invariants verified.
  Added `tests/fixtures/synthetic/delete.ly` and `tests/test_delete.py`.
- Duplicate bar range (`core/ops/duplicate.py`, CLI `duplicate-bars`,
  desktop **Edit → Duplicate bars…**): copies a complete single-meter range
  after any bar across every active voice independently (including both piano
  hands), re-anchors `\relative` notes/chords, copies chordmode and lyric
  blocks (inserting `_` placeholders when earlier notes lack lyrics to keep
  alignment), shifts later music/marks, refuses multi-meter/partial ranges and
  crossing notes, and verifies the full note/lyric/meter/bar-count invariants.
  Added `tests/test_duplicate.py`.
- Change meter (`core/ops/meter.py`, CLI `change-meter`, desktop
  **Edit → Change meter…**): changes existing bars to a same-duration meter
  (4/4↔2/2, 3/4↔6/8, …), updating/restoring meter commands across all
  affected definitions without moving notes, lyrics or marks; refuses
  different bar lengths, partial bars, mixed-meter ranges and crossing notes;
  A6 compile gate plus bar-grid/note/lyric/mark/length invariants.
  Added `tests/test_meter.py`.
- Documentation rewrite: `PLAN.md` now describes the real architecture and a
  phased contributor roadmap; `GOAL.md`, `DECISIONS.md` (new D21–D24),
  `README.md` and `CHANGELOG.md` agree with the implementation.

### 2026-12-21

#### Added

- Desktop app promoted from the prototype into the installable
  `komponist.qt` package with the `komponist-gui` entry point, wheel `qt`
  extra, `.desktop` menu entry, scalable icon, `packaging/linux/install-desktop.sh`,
  and a headless Linux desktop CI job that builds the wheel and runs the
  offscreen smoke test.
- Desktop UI for the structural operations: **Insert empty bars…** (count and
  optional new meter), **Move selected bars…** and drag moves with arbitrary
  target bars including forward/backward within one part, an **Insert into
  score…** strip workflow with donor bar-range selection and target-part
  mapping, and the export sheet dialog's instrumental/combination tab
  (primary part, extra staves, condensed vocal reduction, chord symbols).

### 2026-12-20

#### Added

- `core/insert.py` and CLI `insert-bars`/`insert-scene`: insert empty bars
  (optionally in a new time signature) after any full bar, and copy complete
  single-meter bar ranges from another score with part mapping, music, lyric
  syllables, relative-pitch anchors, bar-grid/note/lyric/mark verification, and
  safe refusal for ties, crossing notes, tuplet interiors, partial bars,
  unsupported wrappers, and `\transpose` donors.
- `assign` CLI and `target_first_bar`/`target_last_bar` support: move a range
  between parts or forward/backward within one part into silent bars. Moved
  fragment extraction now handles all voices in multi-voice bindings, chord
  starts/ends, relative-octave anchors, and verifies note pitches, durations,
  and positions before accepting a plan.
- General sheet export (`ExportSpec(instrument=…, extra_staves=…,
  vocal_reduction=…, chords=…)`) and CLI `export`: export any discovered part
  from its original staff expression (preserving structure, meters, keys,
  rehearsal marks, clefs, multi-voice/piano parts), add complete extra staves,
  include chordmode chord symbols, and condense selected singers onto one
  lyric staff for instrumentalists/pianists. Vocal and piano-vocal exports
  also handle tuplets/groups split across copy boundaries, chord boundaries,
  and multi-voice source blocks.
- Probe improvements: only the first `\score`/book is analysed, unnamed Staff
  contexts receive unique labels remapped to discovered part names by source
  spans, skip events and drum notes are emitted, and chord names emit origin
  events; workspace definitions for ``\new ... \with`` part expressions keep
  their full span; orphan lyric-mode braces no longer swallow following parts.
- Fixed export definition closure for single-line command assignments
  (`\time`, `\key`, `\clef`) and non-ASCII/unicode instrument names in probe
  output/workspace discovery; condensed vocal exports now retain lyrics for
  scores with unicode staff names.
- Instrumental sheets now verify their generated bar grid and rehearsal marks
  against the source scene and inject a silent meter-map/mark voice into the
  primary staff when the part expression did not include the shared
  structure voice; all discovered active parts in the corpus export cleanly.
- Public regression tests for unicode part names, single-line command
  definitions, and sheets missing meter maps/rehearsal marks; private corpus
  tests now fail strictly on export bar-grid/mark or condensed-lyric loss
  instead of skipping scores.
- Private score corpus property tests (`tests/test_private_corpus.py`, skipped
  when the gitignored corpus is absent) for random empty-bar insertion, meter
  changes, range moves between and within parts, cross-file insertion, and
  solo/piano/vocal-condensed/band sheet exports; new synthetic fixture
  `sheet.ly` and public tests for the same operations. Updated `docs/GOAL.md`
  (user stories US-11–US-13) and `docs/PLAN.md` inventory.

### 2026-12-20

#### Added

- Self-hosted render service (`komponist serve`, `src/komponist/server/`, extra
  `server`): authenticated bearer-token API for zip project bundles, async
  render jobs, job status/error/log, PDF download, and content-hash PDF cache.
  Zip extraction rejects traversal, hidden paths, symlinks, duplicates, and
  enforces entry/size limits; queue capacity returns `429`; uploads are
  limited before extraction. LilyPond subprocesses no longer inherit
  `KOMPONIST_SERVER_*` environment variables.
- Systemd unit `deploy/komponist-server.service` and `docs/SERVER.md` for a
  lean Linux VPS install behind a TLS reverse proxy (no Docker): unprivileged
  user, read-only system, private tmp/devices, state directory, memory/task
  limits, and loopback-only network access.
- Android Compose app under `android/` (Catppuccin theme, minSdk 33):
  local projects as ordinary LilyPond folders, import single `.ly` or `.zip`
  bundles, edit main/included files offline, save, delete, and render through
  a configured `https://` server. Server token is encrypted with an Android
  Keystore key; PDFs render in-app page by page. Includes JVM tests for zip
  safety, project naming, and URL validation, plus an Android CI workflow that
  builds/tests/lints, uploads a versioned debug APK, and publishes releases on
  `v*` tags.
- Project license chosen as GPL-3.0-or-later (`LICENSE`), compatible with
  python-ly/LilyPond; `docs/SCORE-NOTES.md` and private examples must stay out
  of the public repository.

### 2026-12-15

#### Added

- `core/normalize.py`: `plan_normalize` pads rows to a bar count with
  meter-correct rests (reserved empty staves and bars beyond the grid
  included), clips trailing bars — refusing note loss without confirmation
  and removing engraved syllables with their notes — and `plan_shift_start`
  moves a row's entrance by adding or trimming leading rests, splitting a
  crossing long rest and restating the boundary meter. Every plan is
  compile-gated and re-probed to check lengths and note counts.
- The insert strip gains a **Normalize…** dialog: target bar count,
  note-loss confirmation, per-row change table, and the unified diff, all
  preview-only (the strip stays inspection-only).
- `normalize.ly` fixture (short/long/destructive/late/empty rows, mixed
  meters) and twelve tests covering pad, clip refusal and confirmation,
  shift both directions, and the empty-staff case.
- Exports keep music that shares a line with a rehearsal mark: only
  `\mark` and its markup argument are stripped, never the whole line
  (fixture has a mark between two chords).
- Unknown singer names in an export are reported, a singer may no longer be
  Vocal and Cue at once, and trio overlaps are reported as one ranged warning.
- The second voice's rests are hidden during overlap passages, so the shared
  staff shows both melodies without copied rests.
- The timeline's bar sketch places noteheads on staff steps (diatonic
  mapping) instead of a linear pitch axis.
- New trio fixture and tests for a third simultaneous singer, cue/vocal
  validation, unknown names, and inline marks.
- `core/workspace.py` resolves `\include` files for the probe, header reading,
  definition indexing, voice/lyric discovery, piano inlining, and export
  dependency closure. Nested includes are followed, missing files and cycles
  are reported, and a definition may live in any included file.
- `komponist audit <score>` (also `--json`) lists the main file and includes,
  every top-level definition with its file and line, and constructs the tools
  do not model (`\midi`, `\book`, embedded Scheme, unknown top-level commands,
  `\transpose`, tag filters). It also reports grouped or non-staff score
  entries (such as `\new ChordNames`) and `\repeat percent`/`\repeat volta`
  in a voice that would be sliced; a piano voice is inlined whole, so its
  repeats are safe.
- Discovery understands lyrics written after a part (`\addlyrics`,
  `\lyricsto`), as used by the sketch-style scores, and attaches them to the
  preceding part. `\include`, `\addlyrics`, `\lyricsto`, `\lyricmode`, and
  `\chordmode` are recognised top-level constructs.
- Parts written directly in the `\score` as `\new Staff { … }` or
  `\new PianoStaff … << … >>` are discovered without a named part variable.
  Their display comes from `instrumentName` or the first voice variable, and
  their probe staff from the instrument name or `-`, so an unnamed staff and
  an inline piano are both selectable and exportable.
- New fixtures and tests: include definitions, an included voice, trailing
  `\addlyrics`, inline parts (named, unnamed, and piano), audit notes, and
  rest spelling (`tests/test_workspace.py`, `tests/test_rests.py`).

#### Changed

- Part exports are rebuilt as fresh, standalone files instead of appending a
  score to the source: the export reads the source's `\header` for the title
  and writes a part header (`subtitle` = singer(s), `subsubtitle` =
  "Solo part"/"Voice and piano"/"Piano-vocal score"/cue variant), carries a
  top-level `\paper`/`\layout` block when the score has one, emits only
  the top-level definitions the generated score references, and drops the
  rest of the source. The extra empty "global" staff is gone: tempo, meter
  changes, keys, and rehearsal marks travel in a silent voice on the singer's
  staff, and time signatures are no longer hidden. Piano voices are inlined
  with their `\relative` context.
- Copied vocal fragments close or drop slurs and ties cut by a singer or
  overlap boundary, so a part no longer prints "unterminated tie" or
  "cannot end slur".
- Exports follow the singer's own staff bars instead of the merged bar list,
  and restate meter changes that another staff introduced inside a copied
  passage. Scores with per-staff timing (custom `\layout`) now export without
  "bar check failed" or "mid-measure time signature" warnings.
- A part runs to the end of the whole score: after the singer's own last bar,
  the staff's last meter extends the grid and the remaining bars are rests, so
  every exported part has the score's full length.
- Rests are spelled with real note values: `r4`, `r2`, `r4.` instead of
  `r1*1/4`; whole-bar rests follow the meter (`R1`, `R2`, `R2.`, `R4.`), with
  `R1*5/4` only for irregular meters. Normalize and move use the same helpers.
- Empty lyric lines no longer emit `\new Lyrics \lyricsto "vocal"`; that
  produced "cannot find context: Voice = vocal" warnings in parts without
  lyrics.
- Header titles that are `\markup` values fall back to their plain text, and
  a non-literal value falls back to the file name rather than printing
  `\markup` as the title.

#### Fixed

- A missing import crashed any export whose segment boundary falls mid-bar
  (partial rests); regression test added.
- Multi-measure rests are no longer written into a partial final bar or a
  mid-bar segment (the source's ¼-bar ending), which caused LilyPond's
  "Multi measure rest seems misplaced" errors in solo and cue parts. Those
  places use plain rests now; the shared rest helper fixes moves as well.
- Inlining the piano had dropped its `\relative` context and changed the
  octave reading; the whole definition right-hand side is preserved.
- Overlap clef changes are now inline before the first note of the new
  passage, so ties crossing the change keep one phrase instead of splitting
  the voice; the kept-tie warning says the voice may shift.
- A quoted lyric (`"Hello world!"`) is sliced with both quotes; LilyPond
  reports such a syllable at its closing quote, which previously produced an
  unterminated string in the exported lyrics.
- The export dialog dropped its stale plan when Piano or Global line was
  toggled after Preview, and Close no longer hides the dialog while a
  LilyPond job is still running.
- A score without a piano no longer claims that keys and tempo were read from
  the first vocal part when a `\global` definition already carries them.

#### Changed

- Two-voice overlaps appear as information, not warnings, in the export
  preview.
- Documentation re-anchored to reality: `docs/PLAN.md` opens with
  "Where we stand", every milestone and write operation carries a status
  note, the repository layout matches the tree, and the first-sprint
  checklist became a build order from here; `docs/GOAL.md` and `README.md`
  state the current scope and the shipped PySide6 app; `docs/RESEARCH.md`
  notes its findings are implemented.
- The plan's inventory, milestone M4, operation 5.7, and build order now record
  row normalization as built; insert-scene splicing is the next step.

### 2026-12-13

#### Added

- Two singers who sound together are engraved as two voices on the exported
  staff, with both lyric lines and a compromise clef when their clefs are far
  apart. Three or more simultaneous singers still keep the first two and warn.
- Cue exports keep one aligned cue line and start a separate cue call for each
  passage, so every cue singer gets a suitable cue clef and the soloist's clef
  is restored immediately afterwards.
- The timeline can sketch the bar's notes and rests in each box (**View → Show
  music in bars**, `Ctrl+M`); taller rows make the sketch easier to read.

### 2026-12-06

#### Added

- The app starts empty; **File → Open** loads a score, a command-line path opens
  it on startup, and recent files are remembered. **Save / Save As / Revert /
  Close / Quit** prompt before discarding unsaved work.
- An in-memory **document model**: moves, renames, and reorders change the
  working text only. Undo/redo keeps the last 100 operations.
- **Regenerate score** (`F5`) renders the working text in a cache and displays
  that PDF; the pane marks itself stale after a later edit. Save writes the
  regenerated PDF next to the score (with a backup) when it matches the text.
- **Rename part** and **Reorder parts** are now driven by source discovery
  (`core/parts.py`, `core/reorder.py`): part definitions supply the display
  name, voice and lyric variables, and the `\score` block supplies staff order.
  The private fixture profile is no longer required for structure.
- **Insert from File…** loads a second score into an inspection strip.
- Wheel zoom around the pointer (Shift+wheel pans) plus zoom in/out shortcuts.
- Text-first core API: `probe_text`, `render_text`, and `plan_assign_range` /
  `plan_rename` accept unsaved text; `core/save.py` writes atomically with a
  backup.
- Moving a range whose start or end falls inside a tuplet, grace group, or
  `<< >>` block now works: the group is closed before the rest block and
  replayed around the moved music. Groups that begin at the range boundary are
  removed and replayed instead of leaving an empty `{ }` behind.
- Move previews name what moves (event and note counts), how many bars become
  rests, and warn when comments inside the target range are replaced or a group
  is split.
- **Score → Export part…** saves a standalone singer part as a `.ly` file with
  an optional PDF. A clickable grid assigns each singer to **Vocal**, **Cue**,
  or **Omit**, with piano-vocal, solo, and solo-with-cues presets.
- Piano-vocal exports merge the singers onto one staff, keep each singer's
  name as an italic entrance mark, and add a global line for tempo, metre, key
  changes, and rehearsal marks. Solo exports can quote the other singers with
  `\cueDuring`.
- Export previews compile with LilyPond before saving and report overlapping
  singers; the source file is never touched.

#### Changed

- `run-qt.sh` no longer requires `KOMPONIST_SCORE`; a positional score works,
  and with no argument the app starts empty.
- Exported parts are now standalone files written where the user chooses
  (decision D9), rather than generated under `build/parts/`.

#### Fixed

- Moving into a part whose silence is one long `R1 * N` rest no longer fails
  with “target event crosses the boundary”. The target rest is split around the
  moved music; the remainders are regenerated from the meter map.
- Source spans now include a trailing dot and a spaced `* N` multiplier, so a
  range that ends on a dotted rest or a multi-measure rest is cut cleanly.
- A note that inherited its duration from before the moved range keeps that
  duration (it is written explicitly at the seam); without this the rest block
  changed the continuation and the length check rejected the move.
- A part whose range starts before its first note anchors on the definition's
  `\relative` reference instead of failing with “could not find a pitch
  anchor”.
- PDF click-to-source picks the page by source line **and column**. A note
  whose line is also linked from an instrument name on page 1 no longer jumps
  to the first page (e.g. Arzt in bar 98).
- The PDF pane now loads the PDF it is given (the regenerated cache file)
  instead of the score's old sibling PDF, and re-renders when Qt finishes
  loading it.
- Closing during a LilyPond job no longer aborts: the window closes when the
  job finishes. Starting an insert probe from a finished open no longer races
  the worker's teardown.
- A naming test (`tests/test_naming.py`) and a ground rule in
  `CONTRIBUTING.md` guard the project name `komponist`; the misspelling is
  never valid.

#### Fixed

- Moved music is no longer transposed by an octave. The `\relative` anchor now
  carries the octave marks of the previous note's absolute pitch instead of
  reusing its source spelling.
- A comment at the end of the range no longer comments out the closing brace of
  the moved fragment. Comments and whitespace after the last event stay in the
  source; section markers are preserved.

### 2026-12-01

#### Added

- A per-run debug log (`core/logging.py`): one file below
  `~/.local/state/komponist/logs`, the last 20 kept. Records the environment,
  LilyPond command lines, probe/compile/render timings, LilyPond stderr, Qt
  messages, and tracebacks from the main thread, worker threads, and the Qt
  task worker.
- `komponist logs [--list]` and a **Log…** action (`Ctrl+Shift+L`) that show the
  newest log without starting a new one. `--log-dir`, `--verbose`, `--no-log`,
  `KOMPONIST_LOG_DIR`, and `XDG_STATE_HOME` control where it goes.

### 2026-11-30

#### Added

- Initial repository: goal, research, plan, score notes, and decision records.
- A LilyPond probe that emits absolute moments, pitches, durations, bars,
  meters, keys, rehearsal marks, and lyric syllables with source locations.
- A bar-block design mockup generated from probe data: parts × bars, colours,
  ruler lanes, fit-all view, and a source strip with pad/clip.
- A PySide6 interaction spike: native `QGraphicsView` timeline, range
  selection, drag-to-move preview with green/red targets, Qt PDF pane with
  click-to-source, inspector, and source-strip pad/clip.
- Headless smoke test for selection, drop validation, and strip actions; it
  discovers a valid free range in the fixture instead of hardcoding one.
- `CONTRIBUTING.md` with repository ground rules.
- This changelog.
- `rename_part` as a v1 operation: display name, short name, role, and
  optionally LilyPond variable identifiers, with a collision check and compile
  gate.
- A planned P2 feature for selecting part of a bar and dragging only those
  notes/syllables; v1 moves whole bars.
- The first production command: `komponist rename-part`. It performs
  token-aware identifier and staff-display-name renames, refuses collisions,
  compiles the candidate, writes atomically, and keeps a backup.
- Core modules `source.py`, `compile.py`, `rename.py`, and `probe.py`, plus
  generic synthetic fixtures and tests.
- `komponist probe`: exact rational moments, notes/rests, bars, meters, marks,
  lyrics, and voice lengths from the bundled Scheme probe.
- A read-only scene model (`Scene`, `Bar`, `Part`, `Issue`) with exact bar
  durations and ragged-ending analysis.
- `komponist check`, with `--strict` for CI checks; ragged endings are warnings
  by default.
- The PySide6 spike now uses the production core probe, and has a **Rename
  part** dialog: diff preview, compile gate, atomic apply with backup,
  re-probe, and automatic PDF re-render.
- A content-hashed PDF renderer (`core/render.py`) used by the GUI and
  available to the CLI.
- First `assign_range` implementation: moves a bar range between parts,
  re-emits the music with an absolute/relative anchor, moves engraved lyrics,
  compiles, and writes atomically with a backup.
- A **Move bars** dialog in the Qt app, using the same compile gate. Complex
  multi-measure-rest spans that cannot be located safely are refused; no
  source is written.
- Asynchronous Qt move planning and reloads, so the window stays responsive
  while LilyPond runs.
- A fast structural balance check before compilation, and indexed source
  positions, so malformed ranges fail in seconds instead of blocking.
- `run-qt.sh`, a generic launcher that reads `KOMPONIST_SCORE`,
  `KOMPONIST_PDF`, and `KOMPONIST_INSERT_SCORE`; private example launchers are
  ignored via `*.local.sh`.

#### Changed

- UI decision: the local web UI was replaced by **Python + PySide6 Qt
  Widgets**. HTML5 drag-and-drop was the weak point; the Qt spike confirmed
  native selection and drag are a better fit. The web UI remains a documented
  fallback.
- Lyrics decision: alignment now comes from LilyPond's `LyricText` grobs, not
  from a Python reimplementation. Every engraved syllable carries its exact
  moment and source line.
- Ragged-ending policy: unequal row extents are surfaced with their musical
  content and pad/clip/shift choices; they are not automatically treated as
  errors.
- Main documentation is now project-neutral. Private example material is
  isolated in `docs/SCORE-NOTES.md`; no score names, paths, character names, or
  lyrics appear elsewhere.
- The Qt spike takes `--score`, `--pdf`, and `--insert-score` (or matching
  environment variables) instead of hardcoded paths; the smoke test takes the
  same arguments.
- Documentation no longer records decision history or “superseded” prose; the
  current documents are rewritten in place and history lives here.
- The HTML mockup README describes a private fixture adapter rather than naming
  the example material.

#### Fixed

- The probe parser dropped tuplet duration strings such as `4*2/3`, which
  undercounted notes and made lyric alignment look wrong. Duration parsing now
  accepts arbitrary LilyPond duration tokens.
- Tempo/meter accessors in the probe use the current `timeSignature` property,
  avoiding a LilyPond 2.26 deprecation warning.
- PySide6 teardown no longer leaves Python wrappers referencing deleted
  scene-owned items; the window clears the scene before closing.
- Qt 6.12 scoped enum usage (`Qt.ScrollBarPolicy.*`) in the spike.

#### Removed

- Private example screenshots from `docs/`.
- Decision-history prose such as “superseded by” from the main documentation;
  that history now lives here.
- The `docs/images/` exception in `.gitignore`; screenshots and private fixtures
  are ignored by default.
- The root-level example sketch; its content is preserved in
  `docs/SCORE-NOTES.md`, the only file allowed to hold private example notes.
- The HTML mockup and its generator from version control; the local prototype
  remains available but is gitignored because it embeds private fixture data.
