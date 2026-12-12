# hermes-scripts

The scripts behind the Hermes cron jobs on **vm-225**. This directory *is*
`$HERMES_HOME/scripts/`, where `HERMES_HOME=/home/leif/projects/hermes` — the jobs load them from
here by filename, so the working tree is live. An edit takes effect on the next run; there is no
deploy step and no staging copy.

## How Hermes runs these

`cron/scheduler.py` resolves a job's `script` against this directory, refuses anything outside it,
and picks the interpreter **by file extension**:

| Extension | Interpreter |
| --- | --- |
| `.sh` / `.bash` | `/bin/bash` |
| anything else | `sys.executable` — the gateway's venv python, **not** the shebang |

The subprocess environment is sanitised, so provider credentials are *not* inherited. A script that
needs the Anthropic key reads it from `$HERMES_HOME/.env` itself.

Two job shapes use a script, and they differ in an important way:

- **`--no-agent`** — the script *is* the job. Its stdout is delivered verbatim. Zero tokens, no LLM.
- **agent mode** (no `--no-agent`) — the script runs first and its stdout is injected into the
  prompt under `## Script Output`. This is the only unbounded cross-run recall a cron job has:
  `scheduler.py:3517` passes `skip_memory=True` unconditionally ("Cron system prompts would corrupt
  user representations"), so the memory tool is dead for cron by design and no `memory.provider`
  setting revives it.

**A script that prints nothing makes the scheduler skip the AI call entirely** (`scheduler.py:2481`).
For a `--no-agent` job that means silence; for an agent job it means the job does not run at all.
Every script here therefore treats empty output as a deliberate decision, never a fallthrough.

## The scripts

| File | Job | Mode |
| --- | --- | --- |
| `hermes_news_digest.py` | Topic news digest, weekdays 18:00 | `--no-agent` + one direct API call |
| `hermes_lesson_history.py` | Daily learning drip, 08:30 | agent-mode pre-run context |
| `hermes-watchdog-digest.sh` | Estate watchdog, 07:00 | `--no-agent` |
| `hermes-yolo-digest.sh` | YOLO daily report, 11:00 UTC, every day | `--no-agent`, never silent |
| `hermes-insights-digest.sh` | Insights digest, 1st & 15th 08:30 UTC (after bb's 09:07 push) | `--no-agent` |
| `pull-aios-context.sh` | — | helper |
| `hermes_cockpit_shim.py` | AIS-OS PromptBox endpoint, always on | systemd user unit `hermes-cockpit-shim` |
| `yolo_receive.py` | — | forced command: takes yolo's report, ledger copy and alert |

`hermes_news_digest.py` replaced an agent-loop job that cost ~27 API calls per run: with
`approvals.cron_mode: deny` and an empty `command_allowlist`, every `curl … | python` it tried was
auto-denied — no human is present in a cron session to approve one — and it burned a full round trip
per refusal before routing around it with scratch files. Fetching never needed a model; only
curation does, and that is one call.

The shim listens on `COCKPIT_SHIM_HOST` (or `--host`), which the unit sets as an `Environment=` line.
There is no default: with neither set it exits 1 and says so. The address is a fact about vm-225,
not about the code.

`yolo_receive.py` is written to be a key's forced command (`restrict,command=`). It takes
`report <bytes>`, `backup <YYYY-MM-DD> <bytes>` (today only, the newest 30 kept) and `alert` (the
YOLO job on its next tick), and refuses anything else with exit 1. The file must stay executable.
The callers are yolo's `daily_report.py` and `backup.py`: change the two repos together, this one
first.

## Silence discipline

Empty stdout is the *only* way to say nothing, so it must mean exactly one thing: a successful run
with nothing to report. Every failure speaks. A digest whose sources are all unreachable prints an
outage notice; one whose curation call fails prints the raw headlines and the exception. A reply cut off at the token
limit, or an empty one, counts as a failed call: reasoning models can spend the whole budget
before writing, and that once silenced 9 evenings in 12. A dead
producer and a quiet day must never look the same on the phone — the estate watchdog is delivered
down this same path, so a silent failure here takes the alarm with it.

## Tests

Pure logic only — parsing, deduping, and the decisions between speaking and staying silent. No
network, no model.

    pytest                    # from a checkout with pytest available

The gateway venv on vm-225 has no pytest, so run them on bb (or any checkout). They are plain
functions with plain asserts and no fixtures.
