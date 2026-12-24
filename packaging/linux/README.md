# Linux desktop packaging

The desktop app is the production package `komponist.qt`, installed with the
`qt` extra (PySide6 + pypdf). The `komponist-gui` script starts the app.

## Install from a checkout or wheel

```bash
python3 -m venv ~/.local/share/komponist-venv
~/.local/share/komponist-venv/bin/pip install '.[qt]'
ln -s ~/.local/share/komponist-venv/bin/komponist-gui ~/.local/bin/komponist-gui
./packaging/linux/install-desktop.sh
```

From a downloaded wheel, install the `qt` extra from the wheel path and use
the same desktop-entry script:

```bash
~/.local/share/komponist-venv/bin/pip install './komponist-0.0.0-py3-none-any.whl[qt]'
```

LilyPond 2.26 must be on `PATH` (or set `KOMPONIST_LILYPOND`).

## Desktop entry

`install-desktop.sh` copies `komponist.desktop` and `komponist.svg` under
`$XDG_DATA_HOME` (default `~/.local/share`) without needing root. The menu
entry launches `komponist-gui %f`, so opening a `.ly` file from a file manager
works directly.
