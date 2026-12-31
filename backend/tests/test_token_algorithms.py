"""The token library is PyJWT, and the algorithm is pinned on every decode.

`python-jose[cryptography]` signed and verified every token until 31 December
2026. It was replaced for one concrete reason rather than for hygiene:

  **PYSEC-2026-4298 / GHSA-3qf3-8w2g-rqmx, rated critical, with no fixed
  version.** python-jose through 3.5.0 accepts DER-encoded public keys as HMAC
  secrets, so a holder of the service public key can forge HS256 tokens that
  pass verification **when the caller does not restrict algorithms**.

`.github/workflows/ci.yml` suppressed that advisory, and the stated reason was
correct: `get_current_user` passes `algorithms=["HS256"]`, which is exactly the
condition the flaw needs to be absent. **A security argument that rests on one
keyword argument is a standing invitation to a future edit**, and these tests
exist because removing the library does not by itself stop somebody
reintroducing the shape of the problem.

So they assert the property, not the package: a token may only be accepted
under the algorithm this service chose, whatever library is underneath. The
most important one is `test_a_token_asking_to_be_trusted_unsigned_is_refused`
-- `alg: none` is a token that asks to be taken on its word, and a verifier
that honours it has no authentication at all.
"""

import base64
import json
import pathlib
import sys
from datetime import datetime, timedelta, timezone

import jwt
import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from routers import auth as auth_router                                # noqa: E402

HOSPITAL = "hospital@silicaguard.health"
HOSPITAL_PASSWORD = "hospital123"

#: Several tests here sign deliberately-bad tokens with deliberately-short
#: keys -- `"wrong-key"` is nine bytes and is *supposed* to be wrong. PyJWT
#: warns `InsecureKeyLengthWarning` below the 32 bytes RFC 7518 3.2 asks for,
#: which is correct and is not news here. Suppressed in **this file only**:
#: `conftest.py` sets a long signing key for the suite precisely so that the
#: warning still fires if real configuration drops below it.
pytestmark = pytest.mark.filterwarnings(
    "ignore::jwt.warnings.InsecureKeyLengthWarning"
)


def _token(client):
    response = client.post(
        "/api/auth/login", json={"email": HOSPITAL, "password": HOSPITAL_PASSWORD}
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def _me(client, token):
    return client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})


def _b64(raw: bytes) -> str:
    """Base64url with the padding stripped, as a JWT segment is encoded."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _claims(**overrides) -> dict:
    claims = {
        "sub": HOSPITAL,
        "role": "hospital",
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    claims.update(overrides)
    return claims


# ───────────────────────────────────────── the algorithm cannot be chosen
# ─────────────────────────────────────────── by whoever presents the token

def test_a_token_asking_to_be_trusted_unsigned_is_refused(client):
    """`alg: none` is a token that asks to be taken on its word.

    Hand-built rather than produced by a library, because no library will
    make one without being argued with -- which is the point: an attacker
    does not use a library. The header says there is no signature, the
    signature segment is empty, and a verifier that honours the header has no
    authentication at all.
    """
    header = _b64(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    payload = _b64(json.dumps({
        "sub": HOSPITAL,
        "role": "national",                      # a role it was never granted
        "exp": int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()),
    }).encode())
    forged = f"{header}.{payload}."

    response = _me(client, forged)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired token"


def test_a_token_signed_with_another_algorithm_is_refused(client, monkeypatch):
    """Signed correctly, with the real key, under HS512 instead of HS256.

    The signature verifies; the algorithm is not the one this service chose.
    Accepting it would mean the token's own header decides how it is checked,
    which is the family the python-jose advisory belongs to.
    """
    forged = jwt.encode(_claims(), auth_router._signing_key(), algorithm="HS512")

    response = _me(client, forged)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired token"


def test_the_algorithm_list_is_pinned_to_exactly_one(client):
    """And that one is symmetric.

    Read off the module rather than off a string in a test, so widening
    `ALGORITHM` to a list, or adding `none` to it, fails here.
    """
    assert auth_router.ALGORITHM == "HS256"
    assert isinstance(auth_router.ALGORITHM, str)


def test_the_decode_call_restricts_algorithms(client):
    """A source-level assertion, which is unusual and deliberate.

    The advisory's precondition was a caller that does **not** pass
    `algorithms`. PyJWT happens to require it today, so a behavioural test
    cannot distinguish "we pinned it" from "the library insisted". This one
    distinguishes them, and it is the assertion that would have caught the
    original problem had the dependency stayed.
    """
    source = (BACKEND / "routers" / "auth.py").read_text(encoding="utf-8")

    assert "algorithms=[ALGORITHM]" in source
    assert "algorithms=None" not in source
    assert '"none"' not in source.replace('"none"]', "")


# ──────────────────────────────────────────── the ordinary refusals still hold

def test_a_valid_token_still_works(client):
    """The swap is not supposed to be visible from outside."""
    response = _me(client, _token(client))

    assert response.status_code == 200
    assert response.json()["email"] == HOSPITAL


def test_an_expired_token_is_refused(client):
    expired = jwt.encode(
        _claims(exp=datetime.now(timezone.utc) - timedelta(seconds=1)),
        auth_router._signing_key(),
        algorithm=auth_router.ALGORITHM,
    )

    response = _me(client, expired)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired token"


def test_a_token_signed_with_the_wrong_key_is_refused(client):
    forged = jwt.encode(_claims(), "not-the-signing-key", algorithm=auth_router.ALGORITHM)

    response = _me(client, forged)

    assert response.status_code == 401


def test_a_tampered_payload_is_refused(client):
    """The signature covers the payload, so editing a role invalidates it."""
    token = _token(client)
    header, _, signature = token.split(".")
    escalated = _b64(json.dumps(
        {"sub": HOSPITAL, "role": "national",
         "exp": int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())}
    ).encode())

    response = _me(client, f"{header}.{escalated}.{signature}")

    assert response.status_code == 401


def test_every_kind_of_bad_token_gets_one_identical_answer(client):
    """Which failure it was is information about the key and the clock.

    A caller can do nothing different with it, and telling them apart tells an
    attacker which half of a forgery attempt was wrong.
    """
    bad = [
        "not-a-token-at-all",
        "a.b.c",
        "",
        jwt.encode(_claims(), "wrong-key", algorithm="HS256"),
        jwt.encode(_claims(), auth_router._signing_key(), algorithm="HS512"),
        jwt.encode(
            _claims(exp=datetime.now(timezone.utc) - timedelta(days=1)),
            auth_router._signing_key(), algorithm="HS256",
        ),
    ]

    answers = set()
    for token in bad:
        response = _me(client, token)
        answers.add((response.status_code, response.json().get("detail")))

    # The empty string is rejected by HTTPBearer before our code runs, with
    # its own message. Every token that actually reaches `jwt.decode` gets the
    # same one.
    reaching_decode = {a for a in answers if a[1] != "Not authenticated"}
    assert reaching_decode == {(401, "Invalid or expired token")}, answers


def test_no_library_message_reaches_the_caller(client):
    """PyJWT names the reason: "Signature verification failed", "Signature has
    expired", "The specified alg value is not allowed". None of them may be
    echoed.

    **Asserted as an exact match against the one constant, not by scanning the
    detail for suspicious words.** The first version of this test scanned for
    a list that included "expired" and failed against the service's own
    message, which *is* "Invalid or expired token" -- a message that names both
    possibilities on purpose and therefore distinguishes neither. Scanning for
    words cannot tell a deliberately ambiguous message from a leaked one; a
    constant can.
    """
    expected = "Invalid or expired token"

    for token in (
        jwt.encode(_claims(), "wrong-key", algorithm="HS256"),
        jwt.encode(_claims(), auth_router._signing_key(), algorithm="HS512"),
        jwt.encode(
            _claims(exp=datetime.now(timezone.utc) - timedelta(days=1)),
            auth_router._signing_key(), algorithm="HS256",
        ),
        "a.b.c",
    ):
        body = _me(client, token).json()
        assert body == {"detail": expected}, body
        # and nothing from PyJWT's own vocabulary has crept into the constant
        for phrase in ("verification failed", "not allowed", "has expired",
                       "Not enough segments", "Signature"):
            assert phrase not in body["detail"]


# ─────────────────────────────────────────────────── the dependency is gone

def test_the_retired_library_is_not_declared_or_imported():
    """`python-jose` has no release since 3.5.0 (28 May 2025) and carries a
    critical advisory with **no fixed version**. It is not enough that nothing
    imports it: while it is declared, it is installed on the Render instance
    and shows up in the dependency scan."""
    requirements = (BACKEND / "requirements.txt").read_text(encoding="utf-8")
    declared = {
        line.split("#")[0].strip().split("[")[0].split(">")[0].split("<")[0]
        .split("=")[0].strip().lower()
        for line in requirements.splitlines()
        if line.split("#")[0].strip() and not line.strip().startswith("-r")
    }
    declared.discard("")

    assert "python-jose" not in declared
    assert "pyjwt" in declared
    # Both were pulled in by python-jose alone, and `ecdsa` carried the second
    # suppressed advisory. Neither may come back as a direct dependency.
    assert "ecdsa" not in declared
    assert "rsa" not in declared

    for path in (BACKEND / "routers").rglob("*.py"):
        assert "from jose" not in path.read_text(encoding="utf-8"), path
    for path in (BACKEND / "services").rglob("*.py"):
        assert "from jose" not in path.read_text(encoding="utf-8"), path


def test_the_dependency_audit_suppresses_nothing():
    """The measurable outcome of the swap.

    Two advisories were suppressed in `ci.yml` with `--ignore-vuln`, both
    without a fix version, both belonging to python-jose and the `ecdsa` it
    pulled in. Unsuppressed, the audit reported *three findings in two
    packages*; it now reports none. A suppression justified by "the caller
    passes the right argument" is exactly what this change removed, so a new
    one should not appear quietly.
    """
    workflow = (BACKEND.parent / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )

    assert "--ignore-vuln" not in workflow
    assert "pip_audit --strict" in workflow
