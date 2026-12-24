# Plan

This document is the current engineering state and the working roadmap.
[`GOAL.md`](GOAL.md) defines the product and user stories,
[`DECISIONS.md`](DECISIONS.md) records architecture decisions, and
[`CHANGELOG.md`](../CHANGELOG.md) is the history. If this file disagrees with
the code, treat the code as the current state and update this file.

## 0. Where we stand

### Working today

- **LilyPond runner and probe** (`core/lilypond.py`, `core/probe.py`,
  `ly/komponist_probe.ly`): all LilyPond runs (probe, compile, render) go
  through one runner that feeds the score on **stdin**, writes outputs only
  into a private temporary directory, strips `KOMPONIST_SERVER_*` secrets from
  the environment, enforces a timeout, and logs exact commands and timings.
  The probe uses the versioned line protocol (`PROBE_VERSION = 3`), emits
  absolute rational moments, staff names, exact per-staff bar grids, marks,
  `LyricText` syllables with their associated staff, variable lengths (user
  definitions only), and the complete source-file list (`KSRC`). Every note,
  rest, skip, chord and lyric record carries its **origin file** as well as
  line/column. Non-rational probe values raise `ProbeError`; there is no float
  fallback.
- **Probe cache** (`core/cache.py`): raw probe stdout is stored under
  `$KOMPONIST_CACHE_DIR/probe` or `$XDG_CACHE_HOME/komponist/probe`, keyed by
  probe protocol version, probe file hash, LilyPond version, absolute score
  path, score text, and the content hash of every included file reported by
  `KSRC`. `KOMPONIST_NO_CACHE=1` disables it; entries are pruned by age/count.
- **Source discovery and workspace** (`core/parts.py`, `core/workspace.py`,
  `core/source.py`): part bindings, voices, lyrics, inline parts,
  `\addlyrics`/`\lyricsto`, and staff order are discovered from the source.
  `\include` files are resolved recursively (nested, missing, cyclic) and
  definitions/header values/lyrics may live there. `SourceFile` stores
  file-aware lookups (`token_for`, `offset_of`, `contains`): an event from an
  included file can never be matched against the same line in the main file.
- **Core analysis** (`core/model.py`, `core/bars.py`, `core/lyrics.py`,
  `core/scene.py`): exact `Fraction` timeline; combined and per-staff bar
  grids (`scene_for_staff`, `has_independent_timing`); part lengths from
  discovered voices rather than name suffixes; one implementation of rest
  spelling (`notated_value`, `rest_sequence`, `rest_for_bar`, `span_rests`,
  meter/bar helpers); token-based lyric source analysis (comments, quoted
  lyrics, `\lyricmode`, `\addlyrics`/`\lyricsto`, included files, “not
  engraved in this voice”); and `core.scene.analyse_scene` /
  `analyse_strip`, which produce rows, blocks, per-bar events, lyric
  fragments, click-to-source maps, and strip ragged-edge data. The Qt data
  layer is only a thin adapter to these core records.
- **Shared operation protocol** (`core/plan.py`, `core/validate.py`,
  `core/save.py`, `core/multifile.py`): all editing operations live in
  `core/ops/` (`assign`, `add_part`, `delete`, `duplicate`, `insert`,
  `meter`, `normalize`, `rename`, `reorder`, `export`) and return a plan with
  before/after text, diff, compile result, warnings, and operation-specific
  data. Plans that edit the source inherit `PlanMixin` / `apply_plan`, which
  re-checks that the on-disk files still equal the planned sources before
  atomic writes with timestamped backups. `PatchAccumulator` collects
  per-file patches across `\include` units, verifies through a temporary
  overlay tree without touching the real includes, and attaches
  `file_updates`/`original_files` to plans. `probe_checked` is the one-pass
  **A6 gate**: a single probe compiles the candidate and rejects any new
  warning that the original text did not have (diagnostics are compared as a
  number-normalised multiset). `save.py` owns atomic writes and prunes
  backups by count/age.
- **Structural operations** (`core/ops/`):
  - `assign.py`: move a bar range between parts or forward/backward within
    one part into silent bars; handles tuplets/`<< >>` groups, long rests,
    inherited durations, relative-pitch anchors, lyric travel, note-signature
    verification.
  - `delete.py`: delete a complete bar range from every active voice and lyric
    block; refuses notes/ties/groups crossing a boundary, splits crossing
    rests/skips, re-anchors the next `\relative` note/chord, removes/shifts
    lyrics and rehearsal marks, and restores the following meter when the
    deleted range contained a meter change.
  - `duplicate.py`: duplicate a complete single-meter bar range within the
    score after any target bar. Copies every active voice independently
    (including both piano hands), re-anchors `\relative` pitch, copies lyric
    blocks with alignment placeholders where needed, shifts later music/marks,
    and refuses crossing notes, partial bars and multi-meter ranges.
  - `meter.py`: change the written meter of existing bars. Same-duration
    changes (e.g. 4/4↔2/2, 3/4↔6/8) keep all moments; when the selected
    range's total duration divides evenly by a different new meter, the range
    is rebarred (interior bar checks removed, rests/skips respelled against the
    new grid, following meter restored). Non-divisible ranges are refused.
  - `add_part.py`: add an empty staff/part with the scene's exact meter map,
    instrument/clef/name templates, score-order placement and optional lyric
    placeholder; verifies the existing bar grid/notes/lyrics/marks unchanged.
    `core/project.py` stores scene registrations, cast/role metadata and
    saved export presets in `<score dir>/.komponist/project.json` without
    duplicating music.
  - `remove_part.py`: remove a named part reference and its unused part/
    voice/lyric definitions (including definitions in an `\include`), compile
    and verify the remaining notes/lyrics/marks; CLI/UI also drop the cast
    role.
  - `build_parts.py`: generate standalone `.ly` files for all or selected saved
    export presets, compiling every part before writing outputs.
  - `insert.py`: insert empty bars after any full bar (optional new meter,
    later meters restored), or copy a complete single-meter donor bar range
    from another score into mapped target parts (music + lyrics; unmapped
    parts receive rests; `\transpose` donors/partial bars/cross-meter ranges
    are refused).
  - `normalize.py`: pad, clip (with explicit note-loss confirmation), and
    shift a row's entrance within the meter grid. Cross-meter shifts that
    introduce bar-check warnings are refused by the A6 gate.
  - `rename.py`, `reorder.py`: token-aware identifier/display renaming and
    score staff reordering.
  - `export.py`: fresh standalone vocal/piano-vocal/cue sheets and general
    instrumental/combination sheets (`instrument`, `extra_staves`,
    `vocal_reduction`, `chords`, `transpose`, `keep_tags`, `remove_tags`),
    preserving transposing-instrument controls and part structure/marks, with
    verification against the source scene. Sliced exports keep whole
    `\repeat unfold` constructs, expand whole surrounding tag blocks, and
    refuse slicing through `\repeat volta`/`\alternative`; source operations
    use `core/repeats.py` to refuse crossing repeat/tag constructs clearly.
- **Desktop app** (`qt/app.py` plus `document.py`, `common.py`, `workers.py`,
  `timeline.py`, `pdf.py`, `widgets.py`, `dialogs.py`, `data.py`,
  `smoke.py`): packaged as the `komponist.qt` package with `komponist-gui`,
  the `qt` extra, a `.desktop` entry/icon/install helper under
  `packaging/linux/`, and an offscreen smoke test. Features: open/save/undo,
  external-change detection with a file watcher and disk-change banner,
  conflict dialog offering overwrite/reload plus a diff, timed recovery
  copies under `.komponist/recovery/` with restore prompts at open/startup
  (including staged included-file edits in a score-relative JSON snapshot),
  insert empty bars, insert-scene strip workflow with part mapping, range move
  dialog and drag moving (including forward/backward within a part), rename/
  reorder, add/remove part, delete/duplicate bars, change/rebar meter,
  insert-strip normalize preview, staged in-memory included-file edits saved
  with backups, cast/roles editor, scene library dialog with batch check, and
  export sheet dialog with vocal/instrumental tabs, transpose/tag filters and
  saved project presets. The timeline positions polymetric staff rows against
  their own bar grids on a shared musical-time axis.
- **CLI** (`cli.py`): `probe`, `check`, `rename-part`, `audit`, `logs`,
  `serve`, `assign`, `insert-bars`, `delete-bars`, `duplicate-bars`,
  `change-meter`, `add-part`, `remove-part`, `insert-scene`, `export`
  (including `--transpose`, `--keep-tag`, `--remove-tag`), `project`, `cast`,
  `export-preset`, `build-parts`, `check-library`.
  Preview is the default; `--apply` uses the shared transactional apply path.
- **Self-hosted render server** (`server/`, `deploy/komponist-server.service`,
  `docs/SERVER.md`): bearer-auth zip-bundle upload, async LilyPond render
  jobs, PDF cache/download, hardened systemd unit without Docker.
- **Android app** (`android/`): offline local projects, `.ly`/safe `.zip`
  import/editing, Keystore-encrypted server settings, server render polling
  and in-app PDF viewing.
- **Tests and CI**: public synthetic fixtures cover probe/model, operations,
  exports, normalization, rename/reorder, workspace/includes, multi-file
  editing, add-part/remove-part, transposition, repeats/tags, project
  presets/cast/library checks, multi-file recovery, server, save and scene
  data; `tests/test_public_corpus.py` probes/analyses every public fixture and
  runs seeded random edit attempts. CI also downloads a CC0 Mutopia score
  (Greensleaves, SHA-256 checked) and `tests/test_public_corpus_external.py`
  probes/analyses/checks it when `KOMPONIST_PUBLIC_CORPUS` is set. The
  gitignored private corpus drives property tests marked `slow` (skipped
  cleanly when absent). CI runs `ruff check src tests`, `mypy` on
  `src/komponist/core` (stricter flags: typed defs, return-any, strict
  equality, redundant casts), `pytest -m "not slow"`, a desktop wheel build
  plus offscreen smoke (structural/export/cast/library dialogs, include-file
  staging undo/save, polymetric rows), Android build, and a nightly
  `pytest -m slow` job.

### Known limits (be honest)

- `\repeat volta`/`\alternative` and `\repeat percent` inside a sliced
  voice are understood by LilyPond but not modelled by the edit/export
  splitters: operations refuse ranges crossing them and `komponist audit`
  names them. `\repeat unfold` is kept whole in exports; explicit tag
  selection works on export, and tag/repeat constructs are refused if sliced.
- Grouped or non-staff score entries (`\new StaffGroup` around inline staves,
  `\new ChordNames`) are not offered as parts; named parts inside still are.
- Included-file edits are staged in memory in the desktop app and saved with
  the main file. Recovery copies include staged include edits with relative
  paths; Save As still requires staged include edits to be saved first.
- Polymetric rows are drawn on a shared musical-time axis using each staff's
  own bar grid; interactions such as drag-move still operate in bar numbers
  and may refuse musically ambiguous cross-meter moves.
- Strip pad/clip is still preview-only before insertion: insertion chooses a
  complete donor bar range directly and fills gaps with rests; donor marks,
  keys and structure are not copied.
- Cast/role metadata is edited in the project sidecar (`cast` CLI, Cast &
  roles dialog) and part removal removes its cast entry, but metadata is not
  yet used to validate singer/role coverage in exports.
- Saved export presets build `.ly` sheets only; PDF rendering of a whole
  preset batch, MIDI playback, a bar cursor, and standalone AppImage/Flatpak
  bundles are not built yet.
- The external public-domain CI corpus currently has one small CC0 Mutopia
  score; richer public excerpts can be added behind the same env var.
- Android is still a thin `.ly` editor + remote renderer: projects are in app
  storage, no export/sync with desktop, no undo, downloaded PDFs/temp cache
  are not pruned, and renders cannot be cancelled.
- `mypy` is stricter now but still does not enable `disallow_any_generics`
  (python-ly tokens and a few legacy helpers remain deliberately loose).

## 1. Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│ Qt desktop app (PySide6: block timeline, QtPdf, dialogs)            │
│   qt/data.py (adapter)   qt/app.py + document/workers/timeline/…    │
└───────────────▲─────────────────────────────────────┬───────────────┘
                │ Python imports                      │ plan / apply
┌───────────────┴─────────────────────────────────────▼───────────────┐
│ Core (pure Python, no UI imports)                                   │
│                                                                     │
│  lilypond.py  single subprocess runner (stdin, temp outputs, env)   │
│  probe.py     protocol v3 parser + typed ProbeResult                │
│  cache.py     version/hash keyed probe stdout cache                 │
│  source.py    python-ly tokens, file-aware lookup, patches, diff    │
│  parts.py     part/voice/lyric discovery, score order               │
│  workspace.py include resolution, definitions, header, audit       │
│  project.py   scene registry, cast/roles, export presets (sidecar)  │
│  library.py   batch scene checks                                    │
│  model.py     Fraction timeline, Scene, Part, Issue                 │
│  bars.py      meter/bar grid helpers + all rest spelling            │
│  lyrics.py    token-based lyric words / not-engraved analysis       │
│  scene.py     UI-ready rows, blocks, click maps, strip analysis     │
│  validate.py  A6 compile gate + warning multiset comparison         │
│  plan.py      PlanLike protocol, PlanMixin, transactional apply     │
│  save.py      atomic writes, backups + pruning                      │
│  recovery.py  unsaved-work recovery copies                          │
│  ops/         assign, add_part, delete, duplicate, insert, meter,
               normalize, rename, reorder, export                    │
│  render.py    PDF render cache (versioned key), annotations         │
│  compile.py   compile gate wrapper                                   │
│  logging.py   per-run debug logs                                    │
│  server/      self-hosted authenticated render service              │
└───────────────▲─────────────────────────────────────┬───────────────┘
                │ subprocess (stdin, -I score dir)    │ files
┌───────────────┴─────────────────────────────────────▼───────────────┐
│ LilyPond 2.26+ · .ly/.ily sources · .komponist/ backups+recovery    │
└─────────────────────────────────────────────────────────────────────┘
```

Rules:

1. The UI never parses LilyPond and never computes musical time. Musical
   decisions come from the probe; source-only lyric text comes from
   `core.lyrics` tokens; UI-ready projections come from `core.scene`.
2. The core never imports Qt. Front ends use typed core APIs.
3. LilyPond is invoked only through `core.lilypond.run_lilypond` (stdin,
   private temp dir, timeout, sanitized env).
4. Every source edit is a plan: patch-based before/after text, unified diff,
   A6 compile gate, invariant checks, then transactional apply.

## 2. Data and probe contracts

Exact `fractions.Fraction` moments/durations in whole notes throughout core;
floats only at the UI edge. Current core dataclasses:

- `probe.ProbeResult`: source path, merged bars, per-staff `staff_bars`,
  `parts` of `Event`s, marks, lyrics (`file`, `staff`, line/column), variable
  `lengths`, `files` read, `stderr`, raw `stdout`, protocol version.
- `probe.Event`: kind, moment, staff, duration/duration_text, pitch/text/
  direction, line/column, **file**; `end` property.
- `model.Bar`/`Scene`/`Part`/`Issue`: rational bar grid, issue list, part
  projection, `musical_lengths`/`part_voices`/`discover_voices`.
- `scene.SceneAnalysis`: global bars, discovered `SceneRow`s with per-staff
  bars and blocks, block events/mini projection, lyric fragments,
  `not_engraved`, `line_to_block`/`line_col_to_block`, strip analysis.
- `lyrics.LyricWord`: token position + text; `not_engraved_words` compares
  source words to LilyPond's engraved syllable count for the part.

Probe line protocol (v3, tab-separated):

```text
KVER  3
KN    moment staff pitch durtext duration file line col
KR    moment staff durtext duration file line col
KSKIP moment staff durtext duration file line col
KCH   moment durtext duration file line col
KBAR  moment number numerator denominator staff
KMARK moment label line
LSYL  text moment file line col staff
KLEN  variable length                 (user definitions only)
KSRC  file                            (every source file LilyPond read)
```

`file` is percent-escaped; `-` is the main score when read from stdin. Bump
the protocol version in both `komponist_probe.ly` and `probe.py` whenever a
record shape changes; the cache key includes both the version and the probe
file bytes.

The earlier aspirational “full model” sketch (`Moment`, `Pitch`, `Syllable`
ids, etc.) was deleted rather than kept as a second spec. If the project needs
pitch spelling, event ids or a richer persistent project model later, add a
decision record and implement it with tests.

## 3. Editing protocol and safety

Every operation in `core/ops/` returns a plan with `source` (before text),
`updated`, `diff`, `compile`, `warnings`, plus operation-specific fields
(`candidate` probe when useful). Source-editing plans inherit `PlanMixin`:

1. **Plan** builds patches from tokens/spans (accumulated per source file for
   `\include` edits), applies them bottom-up, and runs one-pass
   `validate.probe_checked` (or the `core.multifile` overlay variant): LilyPond
   must compile and produce no new warning vs the original probe's stderr
   (numbers normalised, multiset comparison). Bar-check, no-longer-in-staff
   and similar warnings are failures.
2. **Verify** invariants: bar count/meters, note/lyric/mark signatures, voice
   lengths, target silence, structural balance, etc.
3. **Apply** uses `plan.apply_plan`: refuse if any disk file changed since the
   plan snapshot; otherwise `save.write_text_atomic` with backups under
   `.komponist/backups/` (pruned by count/age) for every changed file.
4. **Desktop app** keeps plans in memory, pushes text + staged include
   snapshots onto the undo stack, re-probes through an overlay, writes a timed
   recovery copy of the main text under `.komponist/recovery/`, and marks the
   PDF stale. Save re-checks that the
   disk file still matches `saved_text`; if not, the user chooses overwrite,
   reload, or cancel with a unified diff shown. A `QFileSystemWatcher` keeps a
   “Changed on disk” banner current.

One-pass validation is now implemented: `validate.probe_checked` (and
`multifile.compile_and_probe_overlay`) gets the compile gate and probe
candidate from one LilyPond run. Only generated-file export retains a separate
compile probe because it needs to retry after an instrument-sheet injection.

## 4. Current operations summary

| Operation | Core | CLI | Desktop UI | Notes |
| --- | --- | --- | --- | --- |
| insert empty bars | `ops/insert.plan_insert_bars` | `insert-bars` | Insert empty bars… | optional new meter, later meter restored |
| insert donor scene | `ops/insert.plan_insert_scene` | `insert-scene` | strip Insert into score… | complete single-meter bars, part mapping |
| delete bar range | `ops/delete.plan_delete_bars` | `delete-bars` | Delete bars… | every active voice/lyric; meter restored |
| duplicate bar range | `ops/duplicate.plan_duplicate_bars` | `duplicate-bars` | Duplicate bars… | all voices/piano hands, lyrics, relative anchors |
| change/rebar meter | `ops/meter.plan_change_meter` | `change-meter` | Change meter… | same-duration or evenly divisible rebar; following meter restored |
| add part | `ops/add_part.plan_add_part` | `add-part` | Add part… | meter-filled empty staff, templates, optional cast role |
| move/assign range | `ops/assign.plan_assign_range` | `assign` | drag + Move selected bars… | between parts or forward/backward in one |
| normalize strip | `ops/normalize.plan_normalize`, `plan_shift_start` | library/tests | Normalize… (preview) | pad/clip/shift; cross-meter shift refused |
| rename part/voice | `ops/rename.plan_rename` | `rename-part` | Rename part… | identifiers + display names |
| reorder staves | `ops/reorder.plan_reorder` | — | Reorder parts… | first `\score` part references |
| export vocal/cue | `ops/export.plan_export` | `export` | Export sheet… vocal tab | standalone `.ly` + optional PDF, transpose/tags |
| export general sheet | `ops/export.plan_export` | `export --instrument…` | Export sheet… sheet tab | extra staves, vocal reduction, chords, transpose/tags |
| probe/check/audit | `probe`, `model`, `workspace` | `probe`, `check`, `audit` | timeline/inspector | — |
| render server | `server/` | `serve` | — | Android client |

## 5. Testing and CI

- Public synthetic fixtures under `tests/fixtures/synthetic/` cover probe
  protocol/file origins, model/bars, add_part, delete/duplicate/meter/rebar,
  assign/insert/normalize/rename/reorder, includes editing, transposition,
  repeats/tags, export sheets, save/recovery/cache/diagnostics, polymetric
  scene analysis, server and logging. `tests/test_public_corpus.py` runs a
  probe/analysis sweep and seeded random edit attempts over every public
  score.
- Private corpus property tests (`tests/test_private_corpus.py`, marked
  `slow`) run when the gitignored corpus is present: random empty-bar
  insertion/new meters, cross-part and same-part moves, cross-file insertion,
  sheet exports, and condensed vocal sheets. They skip cleanly in public CI.
- `ruff check src tests` is clean and runs in CI.
- `mypy` runs on `src/komponist/core` with `check_untyped_defs`,
  `disallow_untyped_defs`, `warn_return_any`, `strict_equality`,
  `warn_redundant_casts`, `warn_unused_ignores`, `warn_unused_configs` and
  `no_implicit_optional`, missing imports ignored (no python-ly stubs), and
  passes. `disallow_any_generics` remains a future tightening step.
- `pytest -m "not slow"` runs in normal CI; nightly workflow runs slow tests.
- Desktop CI builds the wheel and runs `python -m komponist.qt.smoke` offscreen
  on synthetic `assign.ly`. There is no PySide6 on FreeBSD, so local Qt
  verification is syntax/compile plus CI.

## 6. Roadmap — detailed next steps

### Phase 0 — safety fixes (complete)

Done: save conflict + watcher/banner/diff, timed recovery copies and restore
prompts, file-aware probe origins and token lookups, strict rational parsing +
shared sanitized env, unified atomic writes + backup pruning, A6 warning gate,
ruff/stricter-mypy/slow-test CI, synthetic shift fixture and regression tests,
one-pass `probe_checked` in source operations, and a public synthetic stress
suite (`tests/test_public_corpus.py`).

Done in follow-up: CI downloads a CC0 Mutopia score with a pinned SHA-256 and
runs `tests/test_public_corpus_external.py`; recovery copies serialize staged
include edits with score-relative paths and restore/compare them on open.

Remaining / follow-ups:

- **Recovery UX**: add a dedicated “Recovered unsaved changes” banner/action
  and surface pending-include recovery copies in startup prompts.
- **Backup policy**: document `.komponist/` in the score-repo `.gitignore`
  guidance and expose backup keep/age constants if users want to change them.
- **External corpus**: grow the public-domain CI corpus beyond one CC0 score
  as suitable Mutopia/public-domain excerpts are verified against LilyPond
  2.26.

### Phase 1 — core cleanup (complete)

Done: `bars.py` one rest/meter implementation; `lyrics.py` token-based
analysis; `scene.py` core analysis used by Qt; `plan.py`/`validate.py`
shared protocol with one-pass `probe_checked`; probe cache; stdin/temp-dir
runner; operations under `core/ops/` with top-level compatibility shims
removed after migrating imports; per-row polymetric timeline display; staged
in-memory editing and transactional writes for `\include` files; stricter
mypy flags enabled on core.

### Phase 2 — split the desktop app (complete)

`qt/app.py` is split into `document.py` (document state, undo, staged include
texts), `common.py`, `workers.py`, `timeline.py` (items/ruler/view/strip),
`pdf.py`, `widgets.py`, and `dialogs.py`; `komponist.qt.app` re-exports public
names for smoke/tests. Continue splitting individual dialogs only when they
grow; protect behavior with the offscreen smoke run.

### Phase 3 — missing editing operations (complete)

Done in core, CLI and desktop UI with compile-gated tests:

1. **Delete bar range** across active voices (`delete.py`, `delete-bars`,
   Delete bars…), including crossing notes/ties/groups, relative anchors,
   chord re-anchoring, lyrics/marks, long rests and meter restoration.
2. **Duplicate/copy bar range** (`duplicate.py`, `duplicate-bars`) and
   **change/rebar meter** (`meter.py`, `change-meter`, Change meter…), with
   same-duration changes and divisible-range rebarring.
3. **`add_part`** with discovered meter map, instrument/clef/name templates,
   score-order insertion, optional lyric placeholder, and cast/role sidecar
   (`core/project.py`, `.komponist/project.json`).
4. **Included-file editing** through `core/multifile.py` overlays and staged
   desktop edits, plus **transposing instruments** (`\transposition`/
   `\transpose` preserved in sheets, explicit export transpose).
5. **Repeats and tags**: clear refusals for ranges crossing unmodelled
   constructs, `\repeat unfold` kept whole in exports, and explicit
   `keep_tags`/`remove_tags` export filtering.

Future extension: `\repeat volta`/`\alternative` slicing and silent-bar
resize meter policy.

### Phase 4 — rehearsal-prep workflow (in progress)

Done:

- Project sidecar (`.komponist/project.json`): registered scenes (relative
  paths), cast/roles, saved export presets; never a second copy of the music.
- Scene library dialog and CLI `project` / `check-library`: register/remove
  scenes, show cast/roles, batch-check all or selected scenes with optional
  strict warnings.
- Cast editor dialog and CLI `cast`, plus `remove-part` core/CLI/UI and cast
  role cleanup.
- Saved export presets in the export dialog/CLI and `build-parts` for all or
  selected presets, compiling every sheet before writing outputs.
- Multi-file recovery snapshots and expanded offscreen smoke coverage.

Remaining:

- Bar-number continuation and assembling a continuous full score; PDF
  rendering of a preset batch, multi-measure-rest compression and optional
  instrumental cues in sheets; PDF metadata.
- MIDI playback with bar cursor; undo history panel and “compare with last
  good render”.
- Standalone Linux bundles (AppImage or Flatpak) beyond wheel + desktop
  entry; keep PySide6/qt extra installation documented.

### Phase 5 — Android direction

Recommended path: make Android a companion (A) first, then a remote control
for core operations (B) after Phase 4:

- A: project export/import and folder/git sync with desktop, undo in editor,
  prune `cacheDir/renders`, cancel render, surface server warnings.
- B: server endpoints for audit, export presets and “build parts” so the
  phone can produce a part for rehearsal without structural editing.
- Server follow-ups: cache eviction policy, include LilyPond version in server
  PDF cache key (text hash already; confirm), persist job metadata if needed,
  log successful render warnings, bound job/log retention.

## 7. Repository layout

```
komponist/
  pyproject.toml              # hatchling package; extras: qt, server, dev
  README.md CHANGELOG.md CONTRIBUTING.md
  run-qt.sh                   # desktop launcher from a checkout
  packaging/linux/            # .desktop, SVG icon, install helper, README
  deploy/                     # systemd render-server unit
  docs/
    GOAL.md PLAN.md DECISIONS.md RESEARCH.md UI-OPTIONS.md SERVER.md
    SCORE-NOTES.md            # private notes, excluded from public snapshot
  src/komponist/
    cli.py
    ly/komponist_probe.ly
    core/
      lilypond.py probe.py cache.py source.py parts.py workspace.py
      model.py bars.py lyrics.py scene.py plan.py validate.py
      save.py recovery.py compile.py render.py logging.py
      multifile.py repeats.py project.py
      ops/{assign,add_part,delete,duplicate,insert,meter,normalize,rename,
           reorder,export,remove_part,build_parts}.py
    qt/                       # app.py, document.py, common.py, workers.py,
                              # timeline.py, pdf.py, widgets.py, dialogs.py,
                              # data.py (adapter), smoke.py
    server/
  android/                    # Kotlin + Jetpack Compose app
  prototypes/probe/           # historical feasibility probe
  tests/
    fixtures/synthetic/       # public synthetic compiling scores
    fixtures/private/         # gitignored private corpus
    test_*.py
```

Runtime sidecars: `.komponist/backups/` (atomic-write backups, pruned) and
`.komponist/recovery/` (unsaved working copies, removed on save/discard) live
next to scores and must be gitignored in score repos. `build/` is render cache
for CLI; the desktop app uses `$XDG_CACHE_HOME/komponist/render`.

## 8. Definition of done for contributors

For any change: add/adjust tests, run `ruff check src tests`, `mypy`, and
`pytest -m "not slow"` (plus slow/private tests when available), update
`CHANGELOG.md`, keep this file's inventory and roadmap current, and never
commit private scores/notes, keystores or build outputs. For a new operation,
land the core plan/apply + tests first, then CLI/UI; every write path must be
compile-gated with no new LilyPond warnings and leave the source untouched on
failure.
