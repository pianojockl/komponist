#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

args=()
if [[ $# -gt 0 && "$1" != -* ]]; then
  # A positional score wins over the environment, so `./run-qt.sh scene.ly`
  # and the environment launcher both work.
  args+=(--score "$1")
  shift
elif [[ -n "${KOMPONIST_SCORE:-}" ]]; then
  score="$KOMPONIST_SCORE"
  pdf="${KOMPONIST_PDF:-${score%.ly}.pdf}"
  args+=(--score "$score" --pdf "$pdf")
fi
if [[ -n "${KOMPONIST_INSERT_SCORE:-}" ]]; then
  args+=(--insert-score "$KOMPONIST_INSERT_SCORE")
fi

export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m komponist.qt "${args[@]}" "$@"
