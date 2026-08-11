#!/usr/bin/env bash
# Deliver the estate watchdog report. Installed on vm-225 at
# $HERMES_HOME/scripts/, run daily by:
#
#   export HERMES_HOME=/home/leif/projects/hermes   # NOT the CLI default
#   hermes cron create '0 7 * * *' --no-agent \
#     --script hermes-watchdog-digest.sh --deliver telegram:<chat_id>
#
# --no-agent delivers stdout verbatim and treats EMPTY stdout as silence. That
# is used deliberately here -- but only for the one case that genuinely means
# "nothing to say": a fresh report with zero problems on a non-heartbeat day.
#
# Every other quiet-looking case speaks, because bb writes this file and bb can
# die. A missing or stale report means the watchdog itself stopped, which is
# strictly worse news than anything the watchdog could have reported.
#
# Author: Leif Naess
set -uo pipefail

REPORT="${HOME}/.hermes/estate-watchdog.md"
MAX_AGE_HOURS="${WATCHDOG_MAX_AGE_HOURS:-30}"
HEARTBEAT_DOW="${WATCHDOG_HEARTBEAT_DOW:-1}"   # Monday

if [ ! -f "$REPORT" ]; then
  echo "*Estate watchdog: NO REPORT ARRIVED*"
  echo
  echo "Expected $REPORT, pushed from bb after its 06:40 run."
  echo "The watchdog itself has stopped. Check on bb:"
  echo "  tail ~/Library/Logs/estate-watchdog.log"
  exit 0
fi

mtime=$(stat -c %Y "$REPORT")
age_hours=$(( ( $(date +%s) - mtime ) / 3600 ))

if [ "$age_hours" -gt "$MAX_AGE_HOURS" ]; then
  echo "*Estate watchdog: REPORT IS STALE*"
  echo
  printf 'Last report is %dh old (limit %dh), written %s.\n' \
    "$age_hours" "$MAX_AGE_HOURS" "$(date -d "@$mtime" '+%Y-%m-%d %H:%M')"
  echo "bb has stopped pushing. The estate is unwatched, not necessarily unhealthy."
  exit 0
fi

if [ ! -s "$REPORT" ]; then
  echo "*Estate watchdog: REPORT IS EMPTY*"
  echo "$REPORT arrived with no content. Check the run on bb."
  exit 0
fi

# Problems always go out.
if head -1 "$REPORT" | grep -q "PROBLEM"; then
  cat "$REPORT"
  exit 0
fi

# Clean report: speak once a week so that silence stays meaningful, and prove
# the whole chain -- bb, the push, this script, Telegram -- still works.
if [ "$(date +%u)" = "$HEARTBEAT_DOW" ]; then
  cat "$REPORT"
  exit 0
fi

# The one legitimate silence: fresh report, no problems, not heartbeat day.
exit 0
