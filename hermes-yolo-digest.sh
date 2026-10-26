#!/usr/bin/env bash
# Deliver the YOLO daily trading report. Installed on vm-225 at
# $HERMES_HOME/scripts/, run daily by:
#
#   export HERMES_HOME=/home/leif/projects/hermes   # NOT the CLI default
#   hermes cron create '0 11 * * *' --no-agent \
#     --script hermes-yolo-digest.sh --deliver telegram:<chat_id>
#
# vm-222 (yolo) pushes ~/.hermes/yolo-daily.md after the daily run, from
# `daily_report.py --push`; its first line is `*YOLO <date>: OK|PROBLEM*`.
#
# Unlike the estate watchdog this never stays silent: the report is wanted
# every day, so --no-agent's empty-stdout silence would only ever hide a
# failure. A missing, stale, empty or other-day report means the run on
# vm-222 did not happen or did not push, and says so.
#
# Author: Leif Naess
set -uo pipefail

REPORT="${HOME}/.hermes/yolo-daily.md"
# The daily run is after 09:00 UTC and this at 11:00 UTC, so today's report is
# at most two hours old here; six leaves room for a late run and none for
# yesterday's (24 h). A bound wider than the interval would miss one morning.
MAX_AGE_HOURS="${YOLO_MAX_AGE_HOURS:-6}"
TODAY="$(date -u +%Y-%m-%d)"

if [ ! -f "$REPORT" ]; then
  echo "*YOLO: NO REPORT ARRIVED*"
  echo
  echo "Expected $REPORT, pushed from vm-222 after the daily run. On vm-222:"
  echo "  cd ~/projects/yolo && uv run --frozen python daily_report.py --push"
  exit 0
fi

# GNU stat and date here, BSD ones when the tests run on the Mac.
mtime_of() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1"; }

mtime=$(mtime_of "$REPORT")
age_hours=$(( ( $(date +%s) - mtime ) / 3600 ))

if [ "$age_hours" -gt "$MAX_AGE_HOURS" ]; then
  echo "*YOLO: REPORT IS STALE*"
  echo
  written=$(date -d "@$mtime" '+%Y-%m-%d %H:%M' 2>/dev/null || date -r "$mtime" '+%Y-%m-%d %H:%M')
  printf 'Last report is %dh old (limit %dh), written %s.\n' \
    "$age_hours" "$MAX_AGE_HOURS" "$written"
  echo "Today's run on vm-222 was not booked or not pushed. The accounts are"
  echo "not necessarily wrong, but nothing has checked them today."
  exit 0
fi

if [ ! -s "$REPORT" ]; then
  echo "*YOLO: REPORT IS EMPTY*"
  echo "$REPORT arrived with no content. Check the run on vm-222."
  exit 0
fi

first=$(head -1 "$REPORT")
if [[ "$first" != *"YOLO $TODAY:"* ]]; then
  echo "*YOLO: REPORT IS NOT TODAY'S*"
  echo
  echo "Today is $TODAY (UTC); the report's first line is: $first"
  echo "A fresh file for another day: a push with --date, or a clock problem."
  exit 0
fi

cat "$REPORT"
