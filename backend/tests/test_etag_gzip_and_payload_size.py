"""Conditional GET, gzip, and the 5 KB ceiling on a screening payload.

Workplan item B2. All three exist for one reason: **offline is the normal
case** (§13.3). A village health worker screens in a gold-panning area with no
coverage, and the two routes a handset must fetch before it can screen at all
-- the instrument document and the content catalogue -- are the largest the
API serves. On a bad line that fetch is the thing most likely to fail, and
without `If-None-Match` the retry re-sends every byte of a document that has
not changed.

THE TEST THAT MATTERS MOST HERE IS THE DULLEST-LOOKING ONE.
`test_two_fetches_of_unchanged_content_agree` guards against the failure where
the feature looks built and does nothing: `GET /api/v2/content` stamps
`generated_at` with `datetime.now()` on every request, and hashing that one
field would give every response a different `ETag`. No conditional request
would ever match, no `304` would ever be served, and **nothing would report a
problem** -- the response would be correct, merely never cheap. A `304` that
never fires is invisible, which makes it worse than one that fires wrongly.

The other property worth stating: the digest is taken over the **body**, not
over a version number. Approved wording lives in its own versioned store
(§8.4) and changes without the instrument version moving, so an `ETag` derived
from the instrument version would let a handset hold stale clinical text
indefinitely with nothing to say so. Hashing the body cannot be wrong.
"""

import gzip
import io
import json
import pathlib
import sys
import uuid

import pytest
import yaml

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import database                                                      # noqa: E402
from services import content_store, http_cache, instrument_store      # noqa: E402

CLINICAL = pathlib.Path(__file__).resolve().parents[2] / "clinical" / "instruments"

#: §10.3 and CLAUDE.md: "Screening payloads stay under 5 KB."
SCREENING_PAYLOAD_CEILING = 5 * 1024


def _session(client):
    return next(client.app.dependency_overrides[database.get_db]())


def _store_message(client, code, text, *, version=1, channel="app"):
    """Through the real loader, not raw ORM rows.

    `content_store.load` enforces what makes a message servable at all -- all
    three languages, a recorded approver, and a frozen version that may never
    be edited -- so a test that bypassed it could assert on a row the route
    would never serve. A *change* is a new `version`, never an edit, which is
    why these tests pass one.
    """
    db = _session(client)
    try:
        content_store.load(db, {
            "area": "etag_test",
            "messages": [{
                "code": code,
                "channel": channel,
                "version": version,
                "status": "approved",
                "purpose": "ETag test wording. Not patient facing.",
                "approved_by": "Clinical Lead",
                "approved_at": "2026-11-01",
                "text": {"en": text, "sn": text, "nd": text},
            }],
        })
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def instrument(client):
    """Both approved versions loaded, which is production's state after
    migration `0013`. Without one the route answers `404` and there is no
    entity to put a validator on."""
    db = _session(client)
    try:
        for name in ("SILICA-ASM-v1.yaml", "SILICA-ASM-v1.1.yaml"):
            path = CLINICAL / name
            assert path.exists(), f"{path} is missing"
            instrument_store.load(db, yaml.safe_load(path.read_text(encoding="utf-8")))
        db.commit()
    finally:
        db.close()
    return "SILICA-ASM"


# ────────────────────────────────────────────── the validator itself

def test_a_first_fetch_carries_a_strong_quoted_etag(client):
    response = client.get("/api/v2/content?language=en")

    assert response.status_code == 200
    etag = response.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"'), etag
    assert not etag.startswith("W/"), "a body-derived tag is strong, not weak"
    assert response.headers["cache-control"] == "no-cache"


def test_the_same_etag_comes_back_as_a_304_with_no_body(client):
    first = client.get("/api/v2/content?language=en")

    second = client.get(
        "/api/v2/content?language=en",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert second.status_code == 304
    assert second.content == b""
    # The tag must be on the 304 as well. Omitting it makes the NEXT request
    # unconditional, so one slow line would cost two full downloads rather
    # than none -- the opposite of the point.
    assert second.headers["etag"] == first.headers["etag"]


def test_two_fetches_of_unchanged_content_agree(client, monkeypatch):
    """**The test this file exists for.**

    `generated_at` moves on every request. If it were hashed, every `ETag`
    would differ, no conditional request would ever match, and the feature
    would be inert while appearing to work. The clock is moved between the two
    fetches so this cannot pass by being fast.
    """
    from routers import content as content_router

    first = client.get("/api/v2/content?language=en")

    class _Clock:
        @staticmethod
        def now(tz=None):
            import datetime as _dt
            return _dt.datetime(2027, 6, 1, 12, 0, 0, tzinfo=tz)

    monkeypatch.setattr(content_router, "datetime", _Clock)
    second = client.get("/api/v2/content?language=en")

    assert second.status_code == 200
    assert second.json()["generated_at"] != first.json()["generated_at"], (
        "the clock did not move, so this test proves nothing"
    )
    assert second.headers["etag"] == first.headers["etag"]


def test_a_changed_catalogue_changes_the_etag(client):
    """The other half: the tag must track content, not merely be stable."""
    first = client.get("/api/v2/content?language=en")

    _store_message(client, "etag.probe.one", "A probe message, not patient facing.")

    second = client.get("/api/v2/content?language=en")

    assert second.status_code == 200
    assert second.json()["count"] > first.json()["count"]
    assert second.headers["etag"] != first.headers["etag"]


def test_a_different_language_is_a_different_entity(client):
    english = client.get("/api/v2/content?language=en")
    shona = client.get("/api/v2/content?language=sn")

    assert english.headers["etag"] != shona.headers["etag"], (
        "two languages sharing a tag would serve a handset the wrong text"
    )


def test_a_stale_etag_gets_the_whole_body(client):
    response = client.get(
        "/api/v2/content?language=en",
        headers={"If-None-Match": '"0123456789abcdef0123456789abcdef"'},
    )

    assert response.status_code == 200
    assert response.json()["language"] == "en"


def test_a_wildcard_matches_and_a_weak_prefix_is_tolerated(client):
    """RFC 9110 §13.1.2 for `*`, and §8.8.3.2 for the weak comparison a `GET`
    is supposed to use: a client may weaken a tag we issued strong."""
    first = client.get("/api/v2/content?language=en")
    bare = first.headers["etag"]

    assert client.get(
        "/api/v2/content?language=en", headers={"If-None-Match": "*"}
    ).status_code == 304
    assert client.get(
        "/api/v2/content?language=en", headers={"If-None-Match": f"W/{bare}"}
    ).status_code == 304
    assert client.get(
        "/api/v2/content?language=en",
        headers={"If-None-Match": f'"not-it", {bare}'},
    ).status_code == 304


# ──────────────────────────────────────── the instrument, which is the big one

def test_the_instrument_route_validates_too(client, instrument):
    first = client.get("/api/v2/instrument/active?language=en")
    assert first.status_code == 200, first.text

    second = client.get(
        "/api/v2/instrument/active?language=en",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert second.status_code == 304
    assert second.content == b""


def test_a_different_channel_is_a_different_entity(client, instrument):
    """`channel_questions` differs between app and USSD, so the documents are
    genuinely different and must not share a validator."""
    app = client.get("/api/v2/instrument/active?channel=app")
    ussd = client.get("/api/v2/instrument/active?channel=ussd")

    assert app.status_code == 200 and ussd.status_code == 200
    assert app.headers["etag"] != ussd.headers["etag"]


def test_wording_changing_moves_the_etag_though_the_version_does_not(
    client, instrument
):
    """**Why the digest is over the body and not over the version.**

    Approved wording lives in its own store and changes without the instrument
    version moving. A tag derived from `version` would be stable across this
    change, and a handset would hold superseded clinical text with nothing to
    tell it otherwise.
    """
    first = client.get("/api/v2/instrument/active?language=en")
    assert first.status_code == 200
    version_before = first.json()["version"]

    document = first.json()["instrument"]
    codes = [
        q.get("label_message_code") for q in document.get("questions", [])
    ]
    codes = [c for c in codes if c]
    assert codes, (
        "the instrument references no message codes at all, which would mean "
        "`language=` could never inline anything"
    )
    code = codes[0]

    _store_message(client, code, "First approved wording.", version=1)
    first = client.get("/api/v2/instrument/active?language=en")

    _store_message(client, code, "Superseded wording, same instrument.", version=2)
    second = client.get("/api/v2/instrument/active?language=en")

    assert second.status_code == 200
    assert second.json()["version"] == version_before, (
        "the instrument version must NOT have moved, or this proves nothing"
    )
    assert second.headers["etag"] != first.headers["etag"]


# ─────────────────────────────────────────────────────────────────── gzip

def test_a_large_response_is_compressed_and_still_decodes(client, instrument):
    """The instrument document with wording inlined is almost entirely
    repeated JSON keys, which is the best case gzip has."""
    response = client.get(
        "/api/v2/instrument/active?language=en",
        headers={"Accept-Encoding": "gzip"},
    )

    assert response.status_code == 200
    assert response.headers.get("content-encoding") == "gzip", (
        f"{len(response.content)} bytes went out uncompressed"
    )
    # httpx decompresses transparently, so this asserts the body survived the
    # round trip rather than asserting gzip did nothing.
    assert response.json()["code"] == "SILICA-ASM"


def test_a_client_that_cannot_decompress_gets_plain_json(client, instrument):
    response = client.get(
        "/api/v2/instrument/active?language=en",
        headers={"Accept-Encoding": "identity"},
    )

    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert response.json()["code"] == "SILICA-ASM"


def test_a_small_response_is_left_alone(client):
    """Below `minimum_size` the gzip header and trailer cost more than they
    save, and `/api/health` is also what wakes a sleeping instance."""
    response = client.get("/api/health", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert "content-encoding" not in response.headers


def test_a_304_carries_no_compressed_body(client, instrument):
    first = client.get("/api/v2/instrument/active?language=en")

    second = client.get(
        "/api/v2/instrument/active?language=en",
        headers={
            "If-None-Match": first.headers["etag"],
            "Accept-Encoding": "gzip",
        },
    )

    assert second.status_code == 304
    assert second.content == b""
    assert "content-encoding" not in second.headers


# ──────────────────────────────────── the 5 KB ceiling on a screening payload

def test_a_screening_payload_stays_under_5_kb(client, instrument):
    """CLAUDE.md states the ceiling; this is what holds it.

    Built as the **largest** submission the current instrument allows: every
    question answered with its longest option, every optional field filled, and
    free text at a plausible maximum -- not a typical payload, because a
    typical one proves nothing about a ceiling.
    """
    document = instrument_store.read_active(_session(client), "SILICA-ASM")
    questions = document.get("questions", [])
    assert questions, "no questions to answer"

    answers = {}
    for question in questions:
        options = question.get("options") or []
        values = [str(o.get("value", o)) if isinstance(o, dict) else str(o)
                  for o in options]
        answers[question["code"]] = max(values, key=len) if values else "unknown"

    payload = {
        "person_id": 1,
        "client_session_uuid": str(uuid.uuid4()),
        "channel": "APP",
        "answers": answers,
        "screened_by": "V" * 64,
        "site_id": 999999,
        "site_text": "S" * 120,
        "programme_id": 999999,
        "outreach_visit_id": 999999,
        "instrument_code": "SILICA-ASM",
        "started_at": "2027-01-01T08:30:00+02:00",
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    assert len(encoded) < SCREENING_PAYLOAD_CEILING, (
        f"a maximal screening payload is {len(encoded)} bytes, over the "
        f"{SCREENING_PAYLOAD_CEILING}-byte ceiling. A handset on a "
        "gold-panning area's connection has to push this over a link that "
        "drops, and the queue replays it until it lands."
    )


def test_the_instrument_a_handset_downloads_is_reported(client, instrument):
    """Not a ceiling -- a measurement with a guard rail an order of magnitude
    out.

    There is no agreed limit for this response and inventing one would be a
    figure stated as fact. What is worth catching is a change that makes it
    enormous: the whole clinical definition with wording inlined is the one
    fetch a handset cannot screen without.
    """
    plain = client.get(
        "/api/v2/instrument/active?language=en",
        headers={"Accept-Encoding": "identity"},
    )
    assert plain.status_code == 200

    raw = len(plain.content)
    compressed = len(gzip.compress(plain.content, 6))

    assert raw < 512 * 1024, f"{raw} bytes is not a document, it is a problem"
    assert compressed < raw, "gzip made it bigger, which means it is not JSON"


# ───────────────────────────────────────────────── the helper's own edges

def test_dictionary_order_does_not_change_the_digest():
    """Without `sort_keys` two workers could hash one document differently,
    and a handset would re-download an unchanged instrument whenever it
    happened to reach the other one."""
    assert http_cache.etag_for({"a": 1, "b": 2}) == http_cache.etag_for({"b": 2, "a": 1})


def test_ignored_fields_are_left_out_of_the_digest():
    assert http_cache.etag_for(
        {"x": 1, "generated_at": "then"}, ignore=("generated_at",)
    ) == http_cache.etag_for(
        {"x": 1, "generated_at": "now"}, ignore=("generated_at",)
    )
    # and only the named ones
    assert http_cache.etag_for(
        {"x": 1, "generated_at": "then"}, ignore=("generated_at",)
    ) != http_cache.etag_for(
        {"x": 2, "generated_at": "then"}, ignore=("generated_at",)
    )


def test_a_missing_if_none_match_is_not_a_match():
    assert http_cache._matches(None, '"abc"') is False
    assert http_cache._matches("", '"abc"') is False
