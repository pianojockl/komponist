# Komponist

A local-first workbench for large **LilyPond** scores — for composing an opera
scene by scene, adding instruments as orchestration grows, and extracting clean
parts for individual singers and players.

**Status:** working core, CLI, packaged Linux desktop app, self-hosted render
server, and Android app. A validated LilyPond probe, a bar-accurate in-memory
document model with a versioned probe cache, structural operations (insert
empty bars with optional meter change, insert a scene strip, move a range
between or within parts, add a part, delete/duplicate bars, change or rebar
the meter of existing bars, rename a part, reorder staves, normalize a strip)
with compile-gated previews and undo, and standalone sheet exports — solo,
piano-vocal with two-voice overlaps, cue scores, and instrumental/combination
sheets with extra staves, vocal reduction, chord symbols, transposition and
tag filtering — all run today in the **PySide6** app under
`src/komponist/qt/`. Every edit is checked by LilyPond for compile success
**and** no new warnings. Parts written directly in the score (not only named
part variables) are discovered too; `\include` files are resolved for
discovery, export, and staged in-memory editing with file-aware event/lyric
origins; the timeline draws polymetric staff rows against their own grids.
`komponist audit` reports what the tools understand and what they do not. The
CLI installs `komponist` (`probe`, `check`, `rename-part`, `audit`, `logs`,
`serve`, `assign`, `insert-bars`, `delete-bars`, `duplicate-bars`,
`change-meter`, `add-part`, `remove-part`, `insert-scene`, `export`,
`project`, `cast`, `export-preset`, `build-parts`, `check-library`) and
`komponist-gui`. The **Android app** under `android/` edits local `.ly`
projects and renders PDFs through your own self-hosted server; the lean Python
service for a Linux VPS is described in [`docs/SERVER.md`](docs/SERVER.md). See
[`CHANGELOG.md`](CHANGELOG.md) for history and
[“Where we stand” in the plan](docs/PLAN.md) for the current inventory and
detailed roadmap.

## Why

Large theatre scores accumulate the same problems:

- several independent voices padded with rests so that they share a timeline;
- frequent meter changes, so bar numbers are not simple multiples;
- lyrics in separate `\lyricmode` blocks, where cutting music without cutting
  text silently shifts every later syllable;
- character names that do not match variable names or staff names;
- adding a number, moving a range between singers, adding an instrument, or
  extracting a part by hand is slow and error-prone.

Komponist keeps a **bar-accurate model** of a score, lets you perform structural
edits as **previewable, validated source changes**, and never turns the
LilyPond file into an opaque generated artifact.

## Read the plan

| Document | Contents |
| --- | --- |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Repository ground rules |
| [`CHANGELOG.md`](CHANGELOG.md) | The only project history |
| [`docs/GOAL.md`](docs/GOAL.md) | Vision, user stories, scope, success criteria, non-goals |
| [`docs/RESEARCH.md`](docs/RESEARCH.md) | Library, GUI, and rendering research |
| [`docs/PLAN.md`](docs/PLAN.md) | Architecture, data model, edit algorithms, milestones, risks |
| [`docs/UI-OPTIONS.md`](docs/UI-OPTIONS.md) | Why PySide6, and what the alternatives cost |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | Current architecture decisions |
| [`docs/SERVER.md`](docs/SERVER.md) | Self-hosted Android render server: install, sandbox, API |
| [`docs/SCORE-NOTES.md`](docs/SCORE-NOTES.md) | Private notes on example material (the only file allowed to reference it) |

Read order for a newcomer: **GOAL → PLAN (start at “Where we stand”) →
DECISIONS**; everything else is reference.

## Install and run the PySide6 desktop app

For a packaged install with the desktop menu entry:

```bash
python3 -m venv ~/.local/share/komponist-venv
~/.local/share/komponist-venv/bin/pip install '.[qt]'
ln -s ~/.local/share/komponist-venv/bin/komponist-gui ~/.local/bin/komponist-gui
./packaging/linux/install-desktop.sh
```

From a checkout without installing, use the launcher:

```bash
./run-qt.sh
```

The app starts empty. Use **File → Open** (`Ctrl+O`) for a `.ly` file, or pass
one on the command line:

```bash
./run-qt.sh path/to/scene.ly
# or keep the environment launcher:
KOMPONIST_SCORE=path/to/scene.ly \
KOMPONIST_PDF=path/to/scene.pdf \
KOMPONIST_INSERT_SCORE=path/to/insert-scene.ly \
./run-qt.sh
```

`run-qt.sh` is the generic launcher (no private paths). For local example
material, a gitignored `*.local.sh` can still export `KOMPONIST_SCORE`,
`KOMPONIST_PDF`, and `KOMPONIST_INSERT_SCORE`, then `exec ./run-qt.sh "$@"`.

`--pdf` defaults to the score's sibling `.pdf`; `--insert-score` is optional
and loads the source strip. Requires PySide6 6.8+ and pypdf 7+ (the `qt`
extra; see [`packaging/linux/README.md`](packaging/linux/README.md) for the
wheel/desktop-entry install). Useful flags: `--fit`, `--lyrics`, `--no-pdf`,
`--screenshot PATH`.

### Editing model

- **Edits stay in memory.** Inserting empty bars (with optional meter),
  deleting or duplicating a bar range, changing or rebarring a bar range,
  adding a part (with optional cast role), splicing a donor scene strip,
  moving bars between or within parts, renaming a part, and reordering parts
  preview their diff and compile gate, then change the working text only.
  Drag a selected range onto a silent range on another row or further along
  the same row; **Move selected bars…** edits the source range, target part,
  and destination bar directly. Edits whose source lives in an `\include`
  file are staged in memory too, previewed through a temporary overlay
  without touching the include, and saved atomically with backups; undo/redo
  restores both the main and included texts. Save As asks you to save staged
  include edits to their files first.
- **File → Save / Save As** write the `.ly` atomically with a backup under
  `.komponist/backups` (pruned by count/age). If a regenerated PDF exists for
  that text, it is written next to the score too (the old PDF is backed up).
  If the score changed on disk since it was opened or saved (for example in
  Frescobaldi), the app shows a **Changed on disk** banner and Save asks
  whether to overwrite, reload from disk, or cancel with a diff.
- **Recovery copies**: unsaved working text is periodically written to
  `.komponist/recovery/`; opening the score or starting the app offers to
  restore it after a crash. When staged included-file edits are pending, the
  recovery copy also stores them with score-relative paths, so a crash restore
  brings back the main text and included-file edits together. Add
  `.komponist/` to your score repository's `.gitignore`.
- **View → Regenerate score** (`F5`) runs LilyPond on the working text in the
  cache and displays that PDF. No file is written. The PDF pane marks itself
  stale after a later edit.
- **Edit → Undo/Redo** steps through the last 100 operations.
- **Edit → Insert empty bars…** inserts one or more bars after the selected
  bar, optionally changing the meter and restoring the old meter afterwards.
- **Edit → Delete bars…** removes a complete bar range from every active
  voice and lyric block, shifts later music/marks earlier, re-anchors relative
  pitches, and restores the following meter; crossing notes/ties/groups are
  refused.
- **Edit → Duplicate bars…** copies a complete single-meter bar range after a
  chosen bar, including all active voices (both piano hands), chord symbols,
  lyrics and pitch anchors; rehearsal marks are not duplicated.
- **Edit → Change meter…** changes the written meter of a bar range when the
  new meter has the same bar duration (e.g. 4/4→2/2 or 3/4→6/8), preserving
  all note/lyric/mark moments and restoring the following meter. When the
  selected range's total duration divides evenly by a different new meter,
  the operation rebarrings it: interior bar checks are removed, rests/skips
  are respelled against the new grid, and the following meter is restored.
  Ranges that cannot be rebarred are refused explicitly.
- **Edit → Add part…** creates an empty staff with the scene's exact meter
  map, chosen clef/name/short name/placement, optional lyric-mode placeholder
  and optional `.komponist/project.json` cast role; existing notes, lyrics,
  marks and the bar grid are verified unchanged.
- **Edit → Remove part…** removes a named part reference from the score and
  deletes its part/voice/lyric definitions when no other part uses them
  (including definitions in an `\include`), then removes its cast role. It is
  compile-gated and verifies the remaining parts' notes, lyrics and marks are
  unchanged.
- **Project → Cast & roles…** edits the project sidecar's cast/role table
  (part, role, voice type, colour, notes) without touching the score.
  **Project → Scene library…** registers project scenes, shows cast/roles and
  saved export presets, removes registrations, and runs a batch check across
  all or selected scenes with optional strict warnings.
- **Edit → Insert from File…** loads a second score into a source strip. Click
  or shift-click strip columns to choose the donor bar range, then **Insert
  into score…** maps donor parts to target parts, previews the diff and
  compile gate, and applies it to the working text. **Normalize…** previews a
  real pad/clip plan against the meter map (compile-gated, per-row table,
  note-loss confirmation).

The app has a native block timeline with wheel zoom (Shift+wheel pans), range
selection, drag-to-move, Qt PDF with click-to-source, part rename/reorder
dialogs, and **Score → Export sheet…**: a Vocal/Cue/Omit grid with
piano-vocal/solo presets that compiles a fresh standalone `.ly` (and
optionally a PDF) without touching the scene. The file is rebuilt, not copied:
a part header (title from the score, singer and part kind), only the
definitions the music needs, tempo/meter/keys/rehearsal marks on the singer's
staff, and no leftover source wrappers. Overlapping singers are engraved as
two voices with separate lyric lines; cue passages carry their own cue clefs.
**Score → Export sheet…** has a general sheet tab: choose any primary part,
add complete extra staves, condense selected singers onto one lyric staff, and
include `\chordmode` chord symbols. Exports can apply an explicit transpose
and keep/remove `\tag` music, and preserve transposing instruments'
`\transposition`/`\transpose` controls. Export options can be saved as named
project presets in `.komponist/project.json` and loaded again in the dialog;
the CLI's `build-parts` builds all (or selected) presets into standalone `.ly`
files. Sliced exports keep whole
`\repeat unfold` constructs, expand whole surrounding tag blocks, and refuse
slicing through `\repeat volta`/`\alternative` constructs clearly.
**View → Show music in bars** (`Ctrl+M`) sketches each bar's notes and rests
in its timeline box on taller rows. Scores with per-staff timing (polymetric
rows) draw each row's bars at their actual musical moments on the shared time
axis. Rename and reorder are discovered from the source, not from a
per-project profile: a part definition's `instrumentName`, voice variable, and
lyric variable are read from `\new Staff …`, `\addlyrics`, and the staff order
comes from the `\score` block. Tuplets and `<< >>` groups that cross a move
boundary are split and replayed. A target rest that extends past the range
(a long `R1 * N`) is split around the moved music, and a note that inherited
its duration gets an explicit one at the seam. The *source* range still needs
clean event edges: a move whose source edge cuts through a note is refused.

Headless checks (also exercise structural/export/cast/library dialogs,
staged include edits, undo/redo/save, and optional polymetric row placement):

```bash
QT_QPA_PLATFORM=offscreen python3 -m komponist.qt.smoke \
    --score tests/fixtures/synthetic/assign.ly \
    --insert-score tests/fixtures/synthetic/assign.ly \
    --include-score tests/fixtures/synthetic/include_voice_main.ly \
    --polymetric-score tests/fixtures/synthetic/polymetric.ly
```

## Android app

The native app lives in `android/` (Kotlin + Jetpack Compose, Catppuccin
theme). It stores projects as ordinary folders under the app's files
directory, imports single `.ly` files or `.zip` bundles, edits `main.ly` and
included files offline, and uploads a zip bundle to your private Komponist
server only when you press **Render**. The returned PDF is viewed in-app.

- **Settings** holds the server URL and bearer token. The URL must be
  `https://`; the token is encrypted with a key in the Android Keystore.
- Projects can be created, imported, edited, saved, rendered, and deleted.
  The render status and LilyPond errors appear above the editor.
- Builds run on GitHub Actions (`.github/workflows/android.yml`): each
  green build on `main` produces a minified release APK
  (`komponist-<version>.apk`, `komponist.apk`, `mapping.txt.gz`) and updates
  the rolling `latest` release; tags `v*` publish a versioned GitHub release.
  Latest APK:
  [komponist.apk](https://github.com/pianojockl/komponist/releases/download/latest/komponist.apk)
- Local Gradle needs JDK 21 and Android SDK `platforms;android-37.2` and
  `build-tools;36.0.0`. There is no local Android SDK on this FreeBSD host;
  push and let CI verify.

## Self-hosted render server

For an Android phone, rendering happens on a server you control — no hosted
service and no Docker required. Install the wheel plus the small `server`
extra on a Linux VPS with LilyPond, run `komponist serve` behind a TLS reverse
proxy, and give the app the server URL and a bearer token. Uploads are
zip-validated and size-limited, jobs are queued, PDFs are cached by content
hash, and the systemd unit confines LilyPond to an unprivileged loopback-only
sandbox. Full setup, environment variables, API, and security notes are in
[`docs/SERVER.md`](docs/SERVER.md).

```bash
python3 -m venv /opt/komponist/venv
/opt/komponist/venv/bin/pip install '/opt/komponist/app[server]'
KOMPONIST_SERVER_TOKEN="$(openssl rand -hex 32)" \
    /opt/komponist/venv/bin/komponist serve --data-dir /var/lib/komponist
```

## Debug log

Every launch writes one plain-text log and keeps the last 20 runs:

```text
~/.local/state/komponist/logs/komponist-<date>-<pid>.log
```

It records the command line, Python/Qt/LilyPond versions, probe/compile/render
timings, the exact LilyPond commands, LilyPond's own errors, Qt warnings, and
full tracebacks from worker threads.

Move it with `XDG_STATE_HOME` or `KOMPONIST_LOG_DIR`, or per run with
`--log-dir PATH`. `--verbose` also mirrors it to stderr, `--no-log` skips it.

In the app, **Log…** (`Ctrl+Shift+L`) shows the current log. From a shell:

```bash
PYTHONPATH=src python3 -m komponist.cli logs            # newest log
PYTHONPATH=src python3 -m komponist.cli logs --list    # all kept logs
```

## Production CLI

Print the exact bar/event/lyric model:

```bash
PYTHONPATH=src python3 -m komponist.cli probe path/to/scene.ly
PYTHONPATH=src python3 -m komponist.cli probe path/to/scene.ly --json
```

Report structural issues:

```bash
PYTHONPATH=src python3 -m komponist.cli check path/to/scene.ly
PYTHONPATH=src python3 -m komponist.cli check path/to/scene.ly --strict
```

`check` reports ragged endings as warnings; `--strict` makes them fail.

Audit the whole input, including `\include` files:

```bash
PYTHONPATH=src python3 -m komponist.cli audit path/to/scene.ly
PYTHONPATH=src python3 -m komponist.cli audit path/to/scene.ly --json
```

The audit lists the main file and its includes, every top-level definition with
file and line, and constructs the tools do not model (embedded Scheme, unknown
top-level commands, `\midi`/`\book`, `\transpose`, tag filters, grouped or
non-staff score entries, and repeats in a voice that would be sliced). It
exits non-zero only for real problems such as a missing include.

Rename a part. The first compile-gated operation:

```bash
# Preview: prints a unified diff; writes nothing.
PYTHONPATH=src python3 -m komponist.cli rename-part path/to/scene.ly \
    --rename oldVoice=newVoice \
    --old-name "Old" --new-name "New"

# Apply: compiles first, backs up, then writes atomically.
PYTHONPATH=src python3 -m komponist.cli rename-part path/to/scene.ly \
    --rename oldVoice=newVoice \
    --rename oldLyrics=newLyrics \
    --old-name "Old" --new-name "New" \
    --old-short "O" --new-short "N" --apply
```

The rename is token-aware: comments and unrelated strings are untouched,
collisions are refused, and a failed LilyPond compile leaves the source
byte-identical. `--rename` is repeatable. Tests live in `tests/test_rename.py`.

Project workflows:

```bash
PYTHONPATH=src python3 -m komponist.cli project path/to/scene.ly --add-scene path/to/other.ly
PYTHONPATH=src python3 -m komponist.cli cast path/to/scene.ly --part Singer --role Hero
PYTHONPATH=src python3 -m komponist.cli export-preset path/to/scene.ly \
    --name "Solo Hero" --vocal "Singer" --no-piano --transpose d
PYTHONPATH=src python3 -m komponist.cli build-parts path/to/scene.ly --out parts/
PYTHONPATH=src python3 -m komponist.cli check-library path/to/scene.ly --strict
PYTHONPATH=src python3 -m komponist.cli remove-part path/to/scene.ly \
    --part "Old Part" --apply
```

The project sidecar stores registered scene paths relative to the project
directory, cast/role metadata and saved export presets; never a second copy of
the music. Generated parts and check results are disposable outputs.

## Try the LilyPond probe

The probe demonstrates that LilyPond itself can provide an authoritative
timeline with source positions — no LilyPond parser needs to be reimplemented.

```bash
python3 prototypes/probe/probe.py path/to/scene.ly
```

It prints note counts, the bar grid, meter changes, rehearsal marks, lyric
count, and the exact `ly:music-length` of every voice.

## Repository layout

```
docs/                 current documentation
src/komponist/        production core, CLI, server, and PySide6 desktop app (qt/)
android/              Android Compose app (own Gradle build)
deploy/               systemd unit for the render server
packaging/linux/      .desktop entry, icon, and Linux install helper
prototypes/probe/     LilyPond event/bar-grid/lyric probe
```

The production layout is described in [`docs/PLAN.md`](docs/PLAN.md).

## Requirements

- LilyPond 2.26 (scores declare `\version "2.26.0"`)
- Python 3.11+ (3.14 tested)
- PySide6 6.8+ for the desktop app (`pip install '.[qt]'`); pypdf 7+ is a base dependency
- FastAPI and Uvicorn for the optional `server` extra (`pip install '.[server]'`)
- Linux is the primary target; everything except path handling is portable
- Development checks: `ruff check src tests`, `mypy` (core only), and
  `pytest -m "not slow"` (slow/private corpus tests: `pytest -m slow`)
- Android app: JDK 21, Android SDK 37.2 (built on GitHub Actions)

## Licensing note

Komponist is licensed under **GPL-3.0-or-later** (see [`LICENSE`](LICENSE)),
compatible with GPL-licensed LilyPond, python-ly, quickly, and Abjad.
Qt/PySide6 and Qt PDF are LGPLv3 via dynamic linking. Running LilyPond as a
subprocess is not affected by LilyPond's licence. Do not commit private scores
or [`docs/SCORE-NOTES.md`](docs/SCORE-NOTES.md) to the public repository.
