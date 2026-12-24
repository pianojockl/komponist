# UI toolkit options

Status: **PySide6 Qt Widgets.** The packaged desktop app is in
`src/komponist/qt/`. The local web UI remains the fallback. This document records why the native path is
the choice and what the alternatives cost.

## The actual complaint

The block timeline needs:

- click a block, shift-click or drag a **rectangular range** of bars;
- drag that range onto another row, with live green/amber/red drop targets;
- drag the edge of a source strip to pad/clip;
- drag row headers to reorder staves;
- drag character chips onto rows;
- keyboard equivalents for all of it;
- 3,000–10,000 blocks with hover tooltips, zoom, and “fit all”.

HTML5 drag-and-drop is a separate event protocol with awkward drag images,
limited drop-target feedback, and poor coexistence with text selection. The
rest of the web stack (CSS grid, PDF.js) is fine. If we keep the web UI, the
fix is to **not use HTML5 DnD**: implement pointer-event dragging with a custom
drag layer and a virtualised grid. That can feel good, but it is still a
webview.

## What the UI really is

A table: parts × bars. Plus a 2D scene for drag ghosts, drop targets, and
selection. Plus a PDF pane. Qt's model/view and graphics frameworks are a very
direct fit:

- `QAbstractTableModel` + `QTableView` for the grid;
- or `QGraphicsScene`/`QGraphicsView` for rubber-band selection, custom blocks,
  drag ghosts, zoom, and a minimap;
- `QAbstractItemModel.mimeData` / `dropMimeData` for native drag/drop;
- `QPdfDocument` + `QPdfView` (Qt 6, LGPLv3) for the score;
- `QProcess` for LilyPond, same probe, same JSON contract.

No IPC is needed if the UI stays in Python. The core is already Python.

## Options

### A. Python + PySide6 / Qt Widgets — recommended

**Shape:** `QMainWindow`, a `QGraphicsView` timeline (or `QTableView` +
delegate), a `QPdfView`/custom PDF page pane, dock widgets for parts,
inspector, and issues. The existing Python core is imported directly.

**Pros**

- Native selection, keyboard, drag/drop, menus, file dialogs, tooltips.
- `QGraphicsView` gives rubber-band selection, item-level hover, drag ghosts,
  and zoom/fit-all with very little code.
- `QTableView` + `QAbstractTableModel` gives virtualised painting, range
  selection, model-driven drag/drop, and accessibility for the table variant.
- Qt PDF is LGPLv3 in Qt 6, and `QtPdf`/`QtPdfWidgets` are available in
  PySide6; no PDF.js.
- Reuses the Python probe/model/ops unchanged; one runtime.
- Packaging: PyInstaller/Nuitka/AppImage; PySide6 is LGPLv3.
- Mature, predictable, well documented.

**Cons**

- Qt Widgets looks like a desktop app from 2015 unless styled; QSS helps but is
  not QML.
- A Python `QGraphicsItem` per block is fine at 3k–10k, but an orchestra-sized
  30k+ grid needs a custom-painted item or a C++ widget to stay smooth.
- Installer size (~150–250 MB with Qt).
- QGraphicsView drag/drop and selection are code you write, but the primitives
  are native and predictable (unlike HTML5 DnD).

**Best for:** the fastest route to a native-feeling app without leaving Python.

### B. Python + PySide6 / Qt Quick (QML)

**Shape:** QML scene for the timeline, Python models exposed as
`QAbstractItemModel`/`QObject` properties, `DragHandler`/`DropArea`,
animations.

**Pros**

- The most fluid interaction model: drag ghosts, animated drop zones, touch.
- Modern styling; good for zooming, inertia, and transitions.
- Still Python for the core; QML is declarative, not HTML.
- Qt PDF has QML integration (or render pages to images).

**Cons**

- Range selection across a grid, keyboard navigation, and model-driven
  drag/drop are custom QML work; `QTableView`'s selection model does not come
  for free.
- Dense text/lyrics in small cells is harder to lay out than in Widgets.
- QML debugging/profiling is a separate skill; tooling is good but different.
- More work than A for the same functional result.

**Best for:** animation/touch-forward UI, or if you want a more modern look and
accept the custom selection code.

### C. C++ + Qt Widgets

**Shape:** same as A, in C++; the Python core either ported or run as a
JSON-RPC sidecar.

**Pros**

- Maximum control and performance; no Python GIL/runtime in the UI.
- Mature `QAbstractItemModel`, `QTableView`, `QGraphicsView`, `QDrag`.
- Single native binary; best long-term distribution story.
- Easy to mix a custom-painted timeline with native widgets.

**Cons**

- Slowest iteration; CMake/build/deploy; memory management.
- The core model/ops are Python; porting is substantial, and a sidecar adds
  two runtimes and an IPC contract.
- More code for the same UI; harder to experiment with the plan’s many
  open questions.

**Best for:** a long-lived native product with a known UI and large scores.

### D. Rust + CXX-Qt (Qt 6 / QML)

**Shape:** Rust model/logic + QML UI via KDAB’s CXX-Qt; CMake/Corrosion build.

**Pros**

- Rust’s safety and performance; single binary.
- CXX-Qt supports Qt 5.15 and all Qt 6; safe QObject/QML interop.
- Good if you specifically want Rust and Qt.

**Cons**

- CXX-Qt is QML-centric; you do not get Qt Widgets.
- Build stack: Rust + C++ + CMake + Corrosion + QML; more moving parts.
- Smaller ecosystem and fewer examples for dense table/scene UIs.
- Debugging crosses Rust, generated C++, and QML.
- Python core must be ported or run as a sidecar.

**Best for:** Rust expertise and a long-term Qt/QML product.

### E. Rust native: Slint / egui / Iced

**Shape:** pure Rust UI; no Qt.

- **Slint 1.17** added in-app drag/drop (`DragArea`/`DropArea`), system
  tray, tooltips, and two-way model bindings; desktop readiness is improving
  quickly. Still no OS-native file drag/drop.
- **egui** is immediate-mode: excellent for a custom block canvas and pointer
  interactions, but you rebuild tables, text input, accessibility, and menus.
- **Iced** is Elm-like; smaller ecosystem.

**Pros**

- Single binary, fast, no Qt licensing, modern Rust.
- Total control over the block canvas and drag layer.

**Cons**

- PDF rendering is external (`pdfium-render`, MuPDF); text layout, IME,
  accessibility, and native menus are weaker.
- You rebuild the model/view behaviour Qt gives you.
- Smaller ecosystem; more risk for a personal tool with a large score.

**Best for:** a Rust-native experiment, not the shortest path to this app.

### F. C# / Avalonia (wildcard)

**Pros:** XAML/MVVM, DataGrid, native-ish cross-platform, MIT, good drag/drop
and keyboard handling; strong typed UI.

**Cons:** new runtime; PDF via third-party (PDFium); Python core as a sidecar;
less music-notation ecosystem; Linux packaging is good but less common.

**Best for:** if you already like C#/XAML.

### G. Keep the web UI, replace HTML5 DnD (fallback)

Implement pointer-event dragging, a custom drag layer, range selection, and a
virtualised grid; keep PDF.js. This can remove most of the clunkiness without a
new toolkit.

**Pros:** reuse the mockup and core; cross-platform; fastest iteration; PDF.js
is excellent.

**Cons:** still a webview; text/IME/accessibility and desktop integration are
weaker; you own the interaction layer; the “feel” may still be slightly off.

## Comparison

Scores are for this app, not general-purpose.

| Option | DnD/selection | Dense grid | PDF | Lyrics/text | Dev speed | Reuse Python | Native feel | Risk |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **A. PySide6 Widgets** | 5 | 5 | 5 | 5 | 5 | 5 | 4 | Low |
| B. PySide6 QML | 5 | 4 | 4 | 4 | 3 | 5 | 5 | Medium |
| C. C++ Qt Widgets | 5 | 5 | 5 | 5 | 2 | 1 | 5 | Medium |
| D. Rust + CXX-Qt | 4 | 4 | 4 | 4 | 2 | 1 | 5 | High |
| E. Rust native | 3–4 | 4 | 2–3 | 3 | 2 | 1 | 3 | High |
| F. C# Avalonia | 4 | 5 | 3 | 4 | 4 | 1 | 4 | Medium |
| G. Web + pointer DnD | 3–4 | 5 | 5 | 4 | 5 | 5 | 2 | Low |

## Spike result

The PySide6 app in `src/komponist/qt/` is built and runnable. It confirms:

- rubber-band and shift-click range selection feel native;
- a drag pixmap with live green/red target cells is straightforward;
- `QGraphicsView` handles a full scene’s grid and fit-all zoom without lag;
- `QPdfDocument` + `pypdf` hotspots give click-to-source without PDF.js;
- the Python core is imported directly; no IPC or second runtime.

## Recommendation

**Decision: A. Python + PySide6 Qt Widgets.** Reasons:

1. The core is already Python; no IPC, no port, no second runtime.
2. This UI is a table plus a 2D scene, which Qt handles natively.
3. Drag/drop and selection are built on Qt events, not the HTML5 DnD protocol.
4. Qt PDF is LGPLv3 and available in PySide6; the PDF pane is solved.
5. If the Python timeline gets slow at orchestra scale, the timeline widget can
   be replaced by a C++/QML component later without changing the core.

**Timeline widget choice:** start with `QGraphicsView` + custom `QGraphicsItem`
blocks, because rubber-band selection and drag ghosts are natural in scene
coordinates. Keep `QTableView` for the parts list/inspector. If the table
variant feels better for keyboard work, the delegate approach is a drop-in
alternative.

**If you want a more fluid/modern feel:** B (PySide6 + QML). It costs more
custom selection/model work, but the drag animations can be nicer.

**If you want C++ or Rust:** C is the strongest native option; D is the only
credible Rust+Qt path, but it is QML-only and adds a large build/debug surface.
Do not choose D just to “use Rust” unless that is a goal in itself.

## Spike (built)

The PySide6 desktop app exists and is packaged (`komponist-gui`):

- `QMainWindow` with a splitter: block timeline | PDF page | inspector.
- `QGraphicsScene` with a full scene’s colored blocks, custom item painting, hover
  tooltips, bar/mark rulers.
- Rubber-band selection; shift-click range; keyboard arrows.
- Drag a selected range onto another row; green/red drop targets; a ghost
  label (“8 bars · 23 syllables”).
- Fit-all zoom and detail zoom.
- Source strip with a draggable edge for pad/clip and a red destructive state.
- Render one PDF page with `QPdfDocument`, overlay clickable hotspots from
  `pypdf` annotations.
- Load real probe JSON; no handwritten mock data.

The Qt version feels materially better for selection and drag, which is why
PySide6 is the choice. The web option remains the documented fallback.

## Licensing notes

- Qt and PySide6: LGPLv3 (dynamic linking); Qt PDF is LGPLv3 in Qt 6.
- CXX-Qt: permissive (check the current crate license).
- Slint: GPLv3/commercial/royalty-free depending on use; check before
  distribution.
- Avalonia/.NET: MIT.
- Rust crates: generally MIT/Apache-2.0.
- For a local personal tool this is mostly academic; decide before distributing.

## Architecture impact

- **A/B:** none for the core; the UI imports `komponist.core`.
- **C/D/E/F:** keep the Python core as a sidecar process speaking JSON-RPC over
  stdin/stdout (the probe line protocol and plan/diff JSON would be a clean contract), or port the model
  and ops. Porting is a project of its own; a sidecar is the pragmatic bridge.
- The renderer stays LilyPond → PDF regardless of UI toolkit. Do not move
  engraving into the UI.
