#!/usr/bin/env bash
# Deliver the Claude Code insights summary at 08:30 UTC on the 1st and 15th.
# Installed on vm-225 at $HERMES_HOME/scripts/, run by:
#
#   export HERMES_HOME=/home/leif/projects/hermes   # NOT the CLI default ~/.hermes
#   hermes cron create '30 8 1,15 * *' --no-agent \
#     --script hermes-insights-digest.sh --deliver telegram:<chat_id>
#
# Without that export the job lands in the CLI's own store, which the gateway
# never reads: it lists as healthy and silently never fires. See README.
#
# Hermes cron runs in UTC; bb pushes at 09:07 Oslo time (08:07 UTC in winter,
# 07:07 in summer). At 08:00 UTC the job ran before the winter push
# (2026-12-01: delivered 08:00:35, file written 08:08:15), so it found the
# fortnight-old file; 08:30 UTC follows the push all year.
#
# `--no-agent` means stdout is delivered verbatim and EMPTY STDOUT IS SILENT.
# That is the trap this script exists to avoid: bb generates the summary and
# scp's it here, so a dead MacMini, a broken ssh key or a failed report would
# all produce no file -- and silence on the phone is indistinguishable from a
# quiet fortnight. So absence is reported, never swallowed.
#
# Author: Leif Naess
set -uo pipefail

SUMMARY="${HOME}/.hermes/insights-latest.md"
MAX_AGE_HOURS="${INSIGHTS_MAX_AGE_HOURS:-36}"

if [ ! -f "$SUMMARY" ]; then
  echo "Claude insights: NO REPORT ARRIVED"
  echo
  echo "Expected $SUMMARY, pushed from bb after the 09:07 run on the 1st/15th."
  echo "Check on bb: tail ~/Library/Logs/claude-insights.log"
  exit 0
fi

# Reject a stale file rather than re-delivering a fortnight-old summary as if
# it were new -- the failure mode where the push breaks but the last good file
# stays behind, and every briefing looks fine.
# GNU stat on the Ubuntu host, BSD stat when the tests run this on the Mac.
mtime_of() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1"; }

mtime=$(mtime_of "$SUMMARY")
age_seconds=$(( $(date +%s) - mtime ))
max_seconds=$(( MAX_AGE_HOURS * 3600 ))

if [ "$age_seconds" -gt "$max_seconds" ]; then
  echo "Claude insights: REPORT IS STALE"
  echo
  written=$(date -d "@$mtime" '+%Y-%m-%d %H:%M' 2>/dev/null || date -r "$mtime" '+%Y-%m-%d %H:%M')
  printf 'Last summary is %d hours old (limit %d) -- last written %s.\n' \
    "$(( age_seconds / 3600 ))" "$MAX_AGE_HOURS" "$written"
  echo "The push from bb has probably been failing. Check ~/Library/Logs/claude-insights.log there."
  exit 0
fi

if [ ! -s "$SUMMARY" ]; then
  echo "Claude insights: SUMMARY FILE IS EMPTY"
  echo "$SUMMARY exists but has no content. Check the run on bb."
  exit 0
fi

cat "$SUMMARY"
