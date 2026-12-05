"""Tests for the cockpit shim's pure logic.

The HTTP plumbing is glue; what is worth testing is the contract with the
cockpit (`AIS-OS/scripts/aios.py:post_query`) and the rule that a failed agent
run must never be dressed up as an answer.
"""

from __future__ import annotations

import hermes_cockpit_shim as shim

# --- authorized ------------------------------------------------------------


def test_authorized_accepts_the_exact_key():
    assert shim.authorized("s3cret", "s3cret") is True


def test_authorized_rejects_a_wrong_key():
    assert shim.authorized("nope", "s3cret") is False


def test_authorized_rejects_a_missing_header():
    assert shim.authorized(None, "s3cret") is False
    assert shim.authorized("", "s3cret") is False


def test_authorized_rejects_everything_when_no_key_is_configured():
    """An unset AGENT_API_KEY must fail closed. Comparing '' to '' would
    otherwise turn a misconfigured shim into an open agent endpoint."""
    assert shim.authorized("", "") is False
    assert shim.authorized("anything", "") is False
    assert shim.authorized(None, None) is False


# --- parse_request ---------------------------------------------------------


def test_parse_request_reads_the_message_field():
    assert shim.parse_request(b'{"message": "what is new?"}') == "what is new?"


def test_parse_request_ignores_chat_id():
    """post_query adds chat_id when the caller passes one; the shim has no use
    for it, but its presence must not be an error."""
    assert shim.parse_request(b'{"message": "hi", "chat_id": 42}') == "hi"


def test_parse_request_rejects_malformed_json():
    try:
        shim.parse_request(b"{not json")
    except shim.BadRequest as e:
        assert "json" in str(e).lower()
    else:
        raise AssertionError("expected BadRequest")


def test_parse_request_rejects_a_missing_message():
    try:
        shim.parse_request(b'{"chat_id": 1}')
    except shim.BadRequest as e:
        assert "message" in str(e).lower()
    else:
        raise AssertionError("expected BadRequest")


def test_parse_request_rejects_a_blank_message():
    for body in (b'{"message": ""}', b'{"message": "   "}'):
        try:
            shim.parse_request(body)
        except shim.BadRequest:
            pass
        else:
            raise AssertionError(f"expected BadRequest for {body!r}")


def test_parse_request_rejects_a_non_string_message():
    try:
        shim.parse_request(b'{"message": 42}')
    except shim.BadRequest:
        pass
    else:
        raise AssertionError("expected BadRequest")


# --- build_argv ------------------------------------------------------------


def test_build_argv_passes_the_prompt_as_one_argument():
    """The prompt is user text containing quotes, newlines and backticks. It
    goes through argv, never a shell string."""
    argv = shim.build_argv(
        'say `rm -rf /` "now"', hermes_bin="/bin/hermes", skills="aios-knowledge"
    )
    assert argv[0] == "/bin/hermes"
    assert 'say `rm -rf /` "now"' in argv
    assert argv[argv.index("--skills") + 1] == "aios-knowledge"


def test_build_argv_omits_skills_when_none_are_configured():
    argv = shim.build_argv("hi", hermes_bin="/bin/hermes", skills="")
    assert "--skills" not in argv


# --- shape_reply -----------------------------------------------------------


def test_shape_reply_returns_the_answer_on_success():
    body, status = shim.shape_reply(stdout="PING-OK\n", stderr="", returncode=0)
    assert status == 200
    assert body == {"response": "PING-OK"}


def test_shape_reply_reports_a_failed_run_as_an_error_not_an_answer():
    """A non-zero exit with text on stdout must not become a 200. The cockpit
    reads reply['response'] and would render the failure as the agent's
    answer, with the verified-URL marks of a real result."""
    body, status = shim.shape_reply(stdout="partial", stderr="boom", returncode=1)
    assert status == 502
    assert "error" in body
    assert "boom" in body["error"]


def test_shape_reply_treats_empty_output_as_a_failure():
    """Empty stdout with exit 0 means the agent produced nothing. Returning
    {"response": ""} would render as a blank answer in the PromptBox."""
    body, status = shim.shape_reply(stdout="   \n", stderr="", returncode=0)
    assert status == 502
    assert "error" in body


def test_shape_reply_falls_back_to_stdout_when_stderr_is_empty():
    body, status = shim.shape_reply(stdout="traceback here", stderr="", returncode=2)
    assert status == 502
    assert "traceback here" in body["error"]


def test_shape_reply_truncates_a_huge_error():
    body, _ = shim.shape_reply(stdout="", stderr="x" * 5000, returncode=1)
    assert len(body["error"]) <= shim.MAX_ERROR + 40


def test_build_argv_passes_the_toolset_allowlist():
    """The allowlist exists to EXCLUDE delegation. With it available the agent
    answers research prompts by dispatching a background subagent and replying
    "I'll report back" — 375 chars and no URLs, which the cockpit renders as
    the answer. Without it: 4708 chars and 5 URLs."""
    argv = shim.build_argv("q", hermes_bin="/bin/hermes", skills="", toolsets="web,terminal")
    assert argv[argv.index("-t") + 1] == "web,terminal"
    assert "delegation" not in argv[argv.index("-t") + 1]


def test_build_argv_omits_the_flag_when_no_toolsets_are_set():
    argv = shim.build_argv("q", hermes_bin="/bin/hermes", skills="", toolsets="")
    assert "-t" not in argv


# --- bind_host ---------------------------------------------------------------


def test_bind_host_reads_cockpit_shim_host():
    assert shim.bind_host({"COCKPIT_SHIM_HOST": "192.0.2.25"}) == "192.0.2.25"


def test_bind_host_refuses_to_guess_when_unset():
    """No address in code: the LAN prefix stays out of the public repo, and a
    fallback (0.0.0.0, 127.0.0.1) would either widen exposure or leave the
    cockpit talking to nothing while the unit reports active."""
    import pytest

    with pytest.raises(ValueError, match="COCKPIT_SHIM_HOST"):
        shim.bind_host({})


def test_bind_host_treats_blank_as_unset():
    import pytest

    with pytest.raises(ValueError, match="COCKPIT_SHIM_HOST"):
        shim.bind_host({"COCKPIT_SHIM_HOST": "  "})
