#!/usr/bin/env bash
# Daily fast-forward pull of the AIOS context hub.
# Run by `hermes cron` with --no-agent: stdout is delivered verbatim, and
# empty stdout = silent. So stay quiet on a no-op; speak only on change/error.
set -uo pipefail

repo="$HOME/projects/hermes/context/aios-context"

if ! out="$(git -C "$repo" pull --ff-only 2>&1)"; then
  echo "aios-context pull FAILED:"
  echo "$out"
  exit 1
fi

if ! grep -q "Already up to date" <<<"$out"; then
  echo "aios-context updated:"
  echo "$out"
fi
