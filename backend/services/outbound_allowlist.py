"""An allowlist for outbound SMS and email, for a demonstration on production.

Set `OUTBOUND_ALLOWLIST` to a comma-separated list of telephone numbers and
email addresses. While it is set, those are the only recipients anything can
reach; every other send is refused before the request leaves the process, and
the refusal is logged and recorded.

    OUTBOUND_ALLOWLIST=+263771234567,+263779876543,silicaguardzw@gmail.com

**Unset means unrestricted**, which is today's behaviour and the reason this
can be added without changing anything by surprise. Turning it on is one
environment variable; turning it off again is deleting it.

WHY
---
On 11 December 2026 the Ministry demonstration ran against production with
demonstration people in the `miners` and `persons` tables carrying real
telephone numbers -- one of them the team lead's own, which had already
received a referral SMS the day before. Seeding more demonstration records
through the real pipeline means the real gateway is called with whatever
number is on the row. An allowlist is the difference between a demonstration
that sends three messages to three known handsets and one that sends a
clinical referral to a stranger.

`notification_outbox.guarded_sender` already does this for the v2 referral
email, and does it well: it refuses any address but the demonstration one.
This module is the same idea for the two paths it does not cover -- every SMS
(`services/notifications._send_sms`) and the v1 referral alert email
(`services/email_notifications.send_referral_alert_email`).

WHAT IT DOES NOT DO
-------------------
It never logs a telephone number or an email address, because `CLAUDE.md`
says no personal data in a log line and a blocked-recipient log is exactly
where someone would be tempted to put one. A refusal logs the reference it
was given -- `worker=<id> template=<name>` -- and the fact that the recipient
was not on the list.

A number is compared on its last nine digits, so `0771234567`,
`+263771234567` and `263771234567` are one recipient. That is a deliberate
convenience for an allowlist and must never be used for identity: `CLAUDE.md`
is explicit that a telephone number is never an identity key.
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger("silicaguard.outbound_allowlist")

ENV_VAR = "OUTBOUND_ALLOWLIST"

#: How many trailing digits make two telephone numbers the same recipient.
#: Nine covers a Zimbabwean subscriber number without the country code or
#: the trunk zero.
_TAIL = 9


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _normalise(value: str) -> str:
    """One comparable form for a number or an address."""
    value = (value or "").strip()
    if "@" in value:
        return value.lower()
    digits = _digits(value)
    return digits[-_TAIL:] if len(digits) >= _TAIL else digits


def entries() -> tuple[str, ...]:
    """The configured allowlist, normalised. Empty when unrestricted."""
    raw = os.getenv(ENV_VAR, "") or ""
    return tuple(
        _normalise(part) for part in raw.split(",") if _normalise(part)
    )


def is_restricted() -> bool:
    return bool(entries())


def is_allowed(recipient: str) -> bool:
    """True when `recipient` may be contacted.

    Unrestricted mode allows everything. A restricted mode with an
    unparseable recipient allows nothing -- failing closed, because the
    purpose of the list is to stop a send nobody intended.
    """
    allowed = entries()
    if not allowed:
        return True
    return _normalise(recipient) in allowed


def refuse(recipient: str, reference: str, channel: str = "sms") -> None:
    """Log a refusal. Never logs the recipient."""
    logger.warning(
        "%s BLOCKED by %s: recipient is not on the allowlist (%s). "
        "%d recipient(s) are permitted.",
        channel.upper(), ENV_VAR, reference, len(entries()),
    )


def describe() -> str:
    """For a startup line and `/api/health`. Counts, never values."""
    allowed = entries()
    if not allowed:
        return "unrestricted"
    phones = sum(1 for e in allowed if "@" not in e)
    emails = len(allowed) - phones
    return f"restricted to {phones} number(s) and {emails} address(es)"
