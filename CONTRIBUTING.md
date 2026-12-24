# Repository ground rules

Komponist is a general LilyPond score workbench. These rules keep the
repository honest and keep one project's private material out of the product.

## Naming

The project is **Komponist** (with a **p**), the package is `komponist`, and
the command is `komponist`. There is no `komonist`; `tests/test_naming.py`
scans the source, tests, prototypes, docs, and root files and fails if the
misspelling appears. (This paragraph is the one deliberate exception.)

## 1. Documentation describes the present

- `README.md` and everything in `docs/` describe **how the project works now**.
- Do not write “superseded by”, “previously”, “under review”, “proposed”, or
  decision-history prose in those files. If a decision changes, rewrite the
  affected document so it states the new decision and its current rationale.
- `CHANGELOG.md` is the **only** place where history lives. It records what
  changed and when, including changed decisions.
- If code and docs disagree, the docs are wrong. Fix them in the same change.

## 2. CHANGELOG.md is always current

- Every commit that changes behaviour, architecture, tooling, or a documented
  decision updates `CHANGELOG.md` under `[Unreleased]`.
- Use the Keep a Changelog categories: `Added`, `Changed`, `Deprecated`,
  `Removed`, `Fixed`, `Security`.
- Write for a reader who wants to know what changed, not a list of commits.
- Do not rewrite published history; add a new entry instead.

## 3. Prototypes and spikes stay separate

- Experimental work lives under `prototypes/` only.
- `src/komponist/` must never import from `prototypes/`.
- Prototypes may be incomplete, may use hardcoded fixture paths, and must say
  what is mock. They are not shipped and not covered by the product API.
- A prototype that becomes production code moves into `src/` with tests and a
  CHANGELOG entry.

## 4. Private example material stays in one place

- The composer's scores, score names, paths, lyrics, character names, and
  bar-specific notes are **private**.
- The only documentation file allowed to contain them is
  [`docs/SCORE-NOTES.md`](docs/SCORE-NOTES.md).
- Every other document, README, test name, commit message, and changelog entry
  uses generic placeholders (`a scene`, `part A`, `bar N`, `path/to/score.ly`).
- Do not hardcode a private project path or character names in production
  defaults. Production code takes paths and profiles as configuration.
- A prototype may have a private fixture adapter under `prototypes/`; it must
  not leak that fixture into the core or the docs.

## 5. Code and architecture

- Keep a UI-independent core. The UI imports the core; the core does not know
  about Qt, HTTP, or widgets.
- LilyPond is the semantic authority. Do not reimplement its parser,
  `\relative`, tuplets, repeats, meter, or lyric alignment.
- Musical time is exact rational time (whole notes); floats only at the UI edge.
- Every source edit is a patch with a preview, a validation gate, and an atomic
  write. A failed operation must leave the source byte-identical.
- Generated parts, PDFs, and caches are disposable and rebuildable.
- Prefer small, reviewable commits and surgical patches.

## 6. Tests and checks

- Run `ruff`, `pytest`, and the relevant prototype smoke test before committing.
- Every write operation needs a test that compiles the result with LilyPond.
- Keep the private example fixtures out of the public test tree; use synthetic
  fixtures or a local, gitignored fixture directory for private material.

## 7. Licensing

- LilyPond, python-ly, quickly, and Abjad are GPL-licensed. Komponist is
  intended to be GPL-compatible if distributed.
- Qt/PySide6 and Qt PDF are LGPLv3; use dynamic linking.
- Check new dependencies before adding them.

## 8. Commit messages

- Start with a short imperative summary.
- Explain the user-visible or architectural change, not the file list.
- Reference the CHANGELOG entry when the change is significant.
