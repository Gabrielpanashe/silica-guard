"""While OUTBOUND_ALLOWLIST is set, nobody off the list can be contacted.

The 11 December 2026 Ministry demonstration ran against production, where the
`miners` table holds demonstration people carrying real telephone numbers --
one of them the team lead's own, which had already received a referral SMS.
Seeding more demonstration records through the real pipeline calls the real
gateway with whatever number is on the row.

So the property tested here is the blunt one: **with the list set, a send to
anyone else returns False and never reaches the transport.** Both chokepoints
are covered, and so is the thing that would quietly undo it -- an allowlist
that fails open when it cannot parse a recipient.
"""

import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from services import email_notifications, outbound_allowlist        # noqa: E402

#: Captured at import, which happens before conftest's autouse
#: `_mock_notifications` fixture replaces the module attribute. Calling the
#: real function is the entire point of the email test below -- against the
#: mock it would pass no matter what the allowlist did.
_REAL_SEND_REFERRAL_EMAIL = email_notifications.send_referral_alert_email


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    monkeypatch.delenv(outbound_allowlist.ENV_VAR, raising=False)


def _set(monkeypatch, value):
    monkeypatch.setenv(outbound_allowlist.ENV_VAR, value)


# ──────────────────────────────────────────────────────────── unset = no change

def test_unset_allows_everything():
    assert not outbound_allowlist.is_restricted()
    assert outbound_allowlist.is_allowed("+263771111111")
    assert outbound_allowlist.is_allowed("someone@example.com")
    assert outbound_allowlist.describe() == "unrestricted"


def test_blank_and_comma_only_count_as_unset(monkeypatch):
    for value in ("", "   ", ",", " , , "):
        _set(monkeypatch, value)
        assert not outbound_allowlist.is_restricted(), value
        assert outbound_allowlist.is_allowed("+263771111111"), value


# ──────────────────────────────────────────────────────────────── the allowlist

def test_listed_number_allowed_and_unlisted_blocked(monkeypatch):
    _set(monkeypatch, "+263771234567,silicaguardzw@gmail.com")
    assert outbound_allowlist.is_allowed("+263771234567")
    assert outbound_allowlist.is_allowed("silicaguardzw@gmail.com")
    assert not outbound_allowlist.is_allowed("+263779999999")
    assert not outbound_allowlist.is_allowed("stranger@example.com")


@pytest.mark.parametrize("written", [
    "+263771234567", "263771234567", "0771234567", "0 77 123 4567", "077-123-4567",
])
def test_one_number_written_five_ways_is_one_recipient(monkeypatch, written):
    _set(monkeypatch, "+263771234567")
    assert outbound_allowlist.is_allowed(written), written


def test_email_is_case_insensitive(monkeypatch):
    _set(monkeypatch, "SilicaGuardZW@Gmail.com")
    assert outbound_allowlist.is_allowed("silicaguardzw@gmail.com")


def test_describe_counts_without_revealing(monkeypatch):
    _set(monkeypatch, "+263771234567,+263779876543,silicaguardzw@gmail.com")
    described = outbound_allowlist.describe()
    assert described == "restricted to 2 number(s) and 1 address(es)"
    assert "263" not in described and "gmail" not in described


# ───────────────────────────────────────────────────────────── fails closed

@pytest.mark.parametrize("recipient", ["", "   ", None, "not-a-number", "+"])
def test_unparseable_recipient_is_blocked_when_restricted(monkeypatch, recipient):
    """An allowlist that lets through what it cannot read is not an allowlist."""
    _set(monkeypatch, "+263771234567")
    assert not outbound_allowlist.is_allowed(recipient)


def test_a_short_number_does_not_match_by_accident(monkeypatch):
    """Comparison is on nine trailing digits; a four-digit shortcode must not
    collide with a subscriber number that happens to end the same way."""
    _set(monkeypatch, "+263771234567")
    assert not outbound_allowlist.is_allowed("4567")


# ─────────────────────────────────────────────────── the two chokepoints

def test_sms_is_refused_before_the_gateway_is_called(monkeypatch):
    """`_send_sms` must return False without making an HTTP request."""
    from services import notifications

    _set(monkeypatch, "+263771234567")

    def explode(*a, **k):
        raise AssertionError("httpx.post was called for a blocked recipient")

    monkeypatch.setattr(notifications.httpx, "post", explode)
    assert notifications._send_sms("+263779999999", "hello", "worker=1 template=t") is False


def test_sms_still_reaches_the_gateway_for_a_listed_number(monkeypatch):
    """The allowlist must not break the path it is protecting."""
    from services import notifications

    _set(monkeypatch, "+263771234567")
    called = {}

    class _Resp:
        status_code = 201
        def raise_for_status(self): pass

    def ok(*a, **k):
        called["yes"] = True
        return _Resp()

    monkeypatch.setattr(notifications.httpx, "post", ok)
    assert notifications._send_sms("0771234567", "hello", "worker=1 template=t") is True
    assert called.get("yes")


def test_referral_email_is_refused_and_recorded_as_skipped(monkeypatch):
    _set(monkeypatch, "silicaguardzw@gmail.com")
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    monkeypatch.setenv("EMAIL_TO", "stranger@example.com")

    logged = {}
    monkeypatch.setattr(
        email_notifications, "_log_notification",
        lambda *a, **k: logged.update({"args": a, "kwargs": k}),
    )

    def explode(*a, **k):
        raise AssertionError("Resend was called for a blocked recipient")

    monkeypatch.setattr(email_notifications.httpx, "post", explode)

    assert _REAL_SEND_REFERRAL_EMAIL(
        worker_id=1, miner_name="X", phone_number="+263779999999",
        mine_site="S", tier="RED", facility_name="F", deadline="tomorrow",
    ) is False
    assert logged["args"][3] == "skipped"


def test_no_recipient_appears_in_a_refusal_log(monkeypatch, caplog):
    """`CLAUDE.md`: no personal data in a log line -- and a blocked-recipient
    log is the most tempting place to put one."""
    import logging

    _set(monkeypatch, "+263771234567")
    with caplog.at_level(logging.WARNING):
        outbound_allowlist.refuse("+263779876543", "worker=7 template=miner_result")

    text = caplog.text
    assert "worker=7" in text
    assert "779876543" not in text
    assert "+263779876543" not in text
