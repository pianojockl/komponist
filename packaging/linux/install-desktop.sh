#!/usr/bin/env bash
# Install the Komponist menu entry and icon for the current user.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
apps="$data_home/applications"
icons="$data_home/icons/hicolor/scalable/apps"
mkdir -p "$apps" "$icons"
install -m 0644 "$here/komponist.desktop" "$apps/komponist.desktop"
install -m 0644 "$here/komponist.svg" "$icons/komponist.svg"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$apps" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t "$data_home/icons/hicolor" >/dev/null 2>&1 || true
fi
echo "Installed desktop entry and icon under $data_home"
