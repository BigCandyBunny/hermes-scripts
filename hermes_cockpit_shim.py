#!/usr/bin/env python3
"""Synchronous HTTP front door to the Hermes agent, for the AIS-OS cockpit.

Hermes has no inbound request/response surface of its own — checked on
2026-08-11 and written up in AIS-OS/decisions/hermes-inbound-surface.md.
`hermes webhook` returns 202 and delivers the answer out-of-band to a messaging
platform; `mcp_serve.py` is stdio and exposes messaging tools, not the agent;
`hermes proxy` reaches the model but not the agent, so it has no skills and no
Knowledge Hub; the dashboard's Chat tab is a PTY-over-WebSocket bridge on
loopback. The cockpit's PromptBox needs one request in, one answer out.

So this speaks the contract the cockpit ALREADY speaks — AIS-OS/scripts/aios.py
`post_query`: POST /api/agent/query, `{"message": ...}`, `X-API-Key` header,
reply read as `reply["response"]`. Pointing the cockpit here is then a change of
host in one variable, with no client code touched.

The two-pass Knowledge-Hub-then-web chain stays in the cockpit
(AIS-OS/scripts/aios_chain.py:217). This endpoint is called twice, exactly as
AIOS is today, and knows nothing about the chain.

Backed by `hermes -z`, one process per request. That is the whole agent —
skills, tools, fallback chain — via the CLI contract rather than an internal
API upstream can change under us. It costs ~7s of startup per call; if that
proves too slow, the replacement is an in-process long-lived agent, and the
tests here still describe the contract.

    hermes_cockpit_shim.py [--host H] [--port P]

NOT YET WIRED UP — grounding fixed, latency still unresolved.
============================================================
First test, 2026-08-11: the transport worked (200 in 122s) but the answer was
fabricated. Hermes ignored pass 1's "do NOT do a live web search yet" and
returned three web findings — arXiv 2605.00839, IPTC 2026 "NeoSpatial", an
AIChE 2025 paper — labelled as knowledge hub results. AIOS, asked for those
three documents directly, answered NOT FOUND for all three. Pass 2 takes pass
1 as authoritative KH context, so that provenance would have been laundered
into the final answer while reading as a BETTER result than AIOS's honest
"the hub has nothing on this topic".

Re-tested the same day, after AIS-OS commit d7fae9a made pass 1 name
`search_articles`/`get_article_summary` and forbid reporting recalled or
web-sourced material as a KH finding. Fixed, and verified from the database
side rather than by reading the prose: ix_articles_search_tsv +1 and
articles_pkey +6, so the corpus really was queried; both cited articles (10001,
9140) exist, and their source and word_count match what Hermes reported. It
also said in the open that it was holding the backend's web results for the
next step.

Cut over and rolled back the same day. Pass 1 was excellent — 8 of 8 cited
article IDs real — but pass 2 returned 570 characters of "I'll report back once
the subagents finish" and zero URLs, losing the verified-URL marks entirely.
Two independent causes, both now fixed in config.yaml on .25:

  web.use_gateway: true    routed web search at the Nous Tool Gateway, which is
                           unauthenticated here. web_search printed
                           "_exec: web_search" and the run ended, exit 0, no
                           answer. Now false.
  web.search_backend: ''   no search provider key is configured anywhere, so
                           there was NO search tool at all. Now `ddgs` —
                           keyless DuckDuckGo, the same source AIOS uses
                           (aios/src/aios/agents/tools/web_search.py:50).

With search working the agent STILL delegated and narrated, hence the TOOLSETS
allowlist above. Excluding `delegation`: 4708 chars and 5 real URLs.

Remaining obstacle is time, and it is now bigger, not smaller: a working pass 2
takes ~244s, over both this timeout (170s) and the cockpit's per-call 180s.
Cutting over means raising both and accepting a PromptBox that can take five
minutes, against AIOS's 99s for the whole chain.

Author: Leif Naess
"""
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERMES_HOME = Path(os.environ.get("HERMES_HOME", "/home/leif/projects/hermes"))
HERMES_BIN = os.environ.get("HERMES_BIN", str(Path.home() / ".local/bin/hermes"))
SKILLS = os.environ.get("COCKPIT_SHIM_SKILLS", "aios-knowledge")
# An ALLOWLIST whose whole point is what it leaves out: `delegation`. Given the
# chance, the agent answers a research prompt by dispatching a background
# subagent and replying "I'll report back once it completes" — 375 characters,
# no URLs, and the cockpit renders that as the answer. Measured 2026-08-11:
# with delegation available 375 chars / 0 URLs; without it 4708 chars / 5 URLs.
# `web` needs `web.search_backend: ddgs` and `web.use_gateway: false` in
# config.yaml, or it stalls against the unauthenticated Nous Tool Gateway.
TOOLSETS = os.environ.get("COCKPIT_SHIM_TOOLSETS", "web,terminal,skills,file")
# Below the cockpit's own 180s (aios_chain.kh_then_web default) so that a stuck
# run returns a diagnosable 504 here rather than a timeout there. 170, not 150:
# a real pass-1 Knowledge Hub query measured 122s on 2026-08-11, so 150 left
# almost no headroom and would have turned an ordinary slow day into an error.
RUN_TIMEOUT = int(os.environ.get("COCKPIT_SHIM_TIMEOUT", "170"))
MAX_BODY = 64 * 1024
MAX_ERROR = 500
PATH = "/api/agent/query"

logger = logging.getLogger("cockpit-shim")


class BadRequest(Exception):
    pass


# --- pure logic ------------------------------------------------------------

def authorized(provided: str | None, expected: str | None) -> bool:
    """Fail closed on an unset key: comparing '' to '' would otherwise turn a
    misconfigured shim into an unauthenticated agent endpoint."""
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided, expected)


def parse_request(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BadRequest(f"body is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise BadRequest("body must be a JSON object")
    message = payload.get("message")      # chat_id, if sent, is ignored
    if message is None:
        raise BadRequest("'message' is required")
    if not isinstance(message, str) or not message.strip():
        raise BadRequest("'message' must be a non-empty string")
    return message.strip()


def build_argv(prompt: str, hermes_bin: str, skills: str, toolsets: str = "") -> list[str]:
    """The prompt travels as one argv element and never through a shell — it is
    user text and will contain quotes, newlines and backticks."""
    argv = [hermes_bin, "-z", prompt]
    if skills:
        argv += ["--skills", skills]
    if toolsets:
        argv += ["-t", toolsets]
    return argv


def shape_reply(stdout: str, stderr: str, returncode: int) -> tuple[dict, int]:
    """A failed run must never be shaped like an answer.

    The cockpit reads reply["response"] and composes it into the PromptBox with
    the verified-URL marks of a real result, so returning a traceback (or an
    empty string) under that key renders the failure as the agent's considered
    reply. Errors go under "error" with a non-2xx status instead."""
    answer = (stdout or "").strip()
    if returncode != 0 or not answer:
        detail = (stderr or "").strip() or answer or "no output"
        if len(detail) > MAX_ERROR:
            detail = detail[:MAX_ERROR] + "… (truncated)"
        return {"error": f"hermes exited {returncode}: {detail}"}, 502
    return {"response": answer}, 200


# --- io --------------------------------------------------------------------

def api_key() -> str:
    """Read AGENT_API_KEY from HERMES_HOME/.env. Not shell-sourced: a line in
    that file has a space before '=' and `.` dies on it."""
    if os.environ.get("AGENT_API_KEY"):
        return os.environ["AGENT_API_KEY"]
    try:
        for line in (HERMES_HOME / ".env").read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "AGENT_API_KEY":
                return v.strip().strip("'\"")
    except OSError:
        pass
    return ""


def run_agent(prompt: str) -> tuple[dict, int]:
    argv = build_argv(prompt, HERMES_BIN, SKILLS, TOOLSETS)
    env = dict(os.environ, HERMES_HOME=str(HERMES_HOME))
    try:
        p = subprocess.run(argv, capture_output=True, text=True,
                           timeout=RUN_TIMEOUT, env=env, cwd=str(Path.home()))
    except subprocess.TimeoutExpired:
        return {"error": f"agent run exceeded {RUN_TIMEOUT}s"}, 504
    except OSError as exc:
        return {"error": f"cannot execute {HERMES_BIN}: {exc}"}, 500
    return shape_reply(p.stdout, p.stderr, p.returncode)


class Handler(BaseHTTPRequestHandler):
    server_version = "hermes-cockpit-shim/1"

    def _json(self, body: dict, status: int) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._json({"status": "ok", "service": "hermes-cockpit-shim"}, 200)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if self.path != PATH:
            self._json({"error": "not found"}, 404)
            return
        if not authorized(self.headers.get("X-API-Key"), api_key()):
            # Same body for a bad key and an unset one: which of the two it is
            # is information the caller has no business learning.
            self._json({"error": "unauthorized"}, 401)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._json({"error": "bad Content-Length"}, 400)
            return
        if length > MAX_BODY:
            self._json({"error": "payload too large"}, 413)
            return
        try:
            prompt = parse_request(self.rfile.read(length))
        except BadRequest as exc:
            self._json({"error": str(exc)}, 400)
            return

        logger.info("query prompt_len=%d", len(prompt))
        body, status = run_agent(prompt)
        if status != 200:
            logger.warning("query failed status=%d %s", status, body.get("error"))
        self._json(body, status)

    def log_message(self, format: str, *args) -> None:
        logger.info("%s - %s", self.address_string(), format % args)


def bind_host(environ) -> str:
    """The address to listen on: COCKPIT_SHIM_HOST, which the systemd unit sets.

    There is deliberately no default. The address is a fact about the host, not
    the code, and a guessed one either widens exposure (0.0.0.0) or leaves the
    cockpit talking to nothing while the unit reports active (127.0.0.1).
    """
    host = (environ.get("COCKPIT_SHIM_HOST") or "").strip()
    if not host:
        raise ValueError("COCKPIT_SHIM_HOST is not set: set it in the systemd unit, or pass --host")
    return host


def main() -> int:
    ap = argparse.ArgumentParser(description="Synchronous HTTP front door to the Hermes agent")
    ap.add_argument("--host", default=None, help="default: $COCKPIT_SHIM_HOST (required if --host is absent)")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("COCKPIT_SHIM_PORT", "8790")))
    args = ap.parse_args()
    if args.host is None:
        try:
            args.host = bind_host(os.environ)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if not api_key():
        # Refuse to start rather than serve 401s that look like a client bug.
        print(f"AGENT_API_KEY not found in {HERMES_HOME}/.env", file=sys.stderr)
        return 1

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    logger.info("listening on http://%s:%d%s (skills=%r, timeout=%ds)",
                args.host, args.port, PATH, SKILLS, RUN_TIMEOUT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("shutting down")
    return 0


if __name__ == "__main__":
    sys.exit(main())
