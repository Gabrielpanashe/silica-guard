"""Conditional GET for the two routes a phone re-fetches most.

Master Reference v1.0 §13.3 (offline is the normal case) and workplan item
B2. `GET /api/v2/instrument/active` and `GET /api/v2/content` are what a
handset pulls before it can screen at all, and they are the largest responses
the API serves -- an instrument document with inlined wording is the whole
clinical definition. On a bad line that fetch is the thing most likely to
fail, and the second attempt re-sends every byte of a document that has not
changed since the first.

**What this buys, stated precisely, because it is easy to oversell.** It saves
*bandwidth*, not server work. The handler runs, the database is read and the
response is built; only then is the body hashed and compared. A `304` costs
the same inside the server as a `200` and costs a phone almost nothing.

That is the right trade here and it is a trade. The alternative -- deriving an
`ETag` from a version number and answering before touching the database --
would save the work too, and would be **wrong**: the instrument version does
not move when approved *wording* changes, and §8.4 keeps patient-facing text
in its own versioned store. A phone holding an `ETag` that captured only the
instrument version would keep stale text indefinitely and nothing would say
so. **Hashing the body cannot be wrong**, so the body is hashed.

A STRONG ETAG, OVER A CANONICAL ENCODING
----------------------------------------
Dictionary ordering must not change the digest, or the same document would
produce a different `ETag` on each process -- so keys are sorted and the
separators are fixed before hashing. The digest is truncated to 32 hex
characters: a 128-bit collision space for a cache validator, where the
consequence of a collision is one stale read, not a security failure.

It is **strong** (no `W/` prefix) because the comparison is byte-for-byte over
the exact body that would have been sent -- minus the fields named in
`ignore`, for which see below.

FIELDS THAT MUST NOT BE HASHED
------------------------------
`GET /api/v2/content` stamps `generated_at` with `datetime.now()` on every
request. Hashed, that one field would give every response a different `ETag`,
**no conditional request would ever match, and the feature would look built
while doing nothing at all** -- the worst of the three possible outcomes,
because a `304` that never fires is invisible.

So `conditional()` takes `ignore`. An `ETag` must identify the *content*, not
the instant it was serialised. A `304` then means "the content you hold is
current", and the client's `generated_at` stays at whenever it last took a
full copy, which is the honest answer to a question it was never really
asking. A test asserts that two requests a second apart agree.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import Request, Response

#: Hex characters kept from the SHA-256 digest. 128 bits is ample for a cache
#: validator and keeps the header short on a link where every byte is paid for.
_DIGEST_CHARS = 32


def _without(payload: Any, ignore: tuple[str, ...]) -> Any:
    """`payload` minus the named top-level keys. Not recursive, deliberately:
    a nested field that changes per request would be a bug in the model rather
    than something to paper over here."""
    if not ignore or not isinstance(payload, dict):
        return payload
    return {k: v for k, v in payload.items() if k not in ignore}


def _canonical(payload: Any) -> bytes:
    """JSON with sorted keys and no incidental whitespace.

    `sort_keys` is the load-bearing argument: without it two processes that
    built the same document from the same rows could hash it differently, and
    a phone would re-download an unchanged instrument every time it happened
    to reach the other worker.
    """
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str,
    ).encode("utf-8")


def etag_for(payload: Any, *, ignore: tuple[str, ...] = ()) -> str:
    """A quoted, strong `ETag` for an already-serialisable payload.

    Quoted because RFC 9110 §8.8.3 defines an entity-tag as a quoted string,
    and a bare value is a header some caches silently refuse to match.
    """
    canonical = _canonical(_without(payload, ignore))
    digest = hashlib.sha256(canonical).hexdigest()[:_DIGEST_CHARS]
    return f'"{digest}"'


def _matches(header: str | None, etag: str) -> bool:
    """Whether `If-None-Match` names this entity.

    `*` matches anything that exists, per RFC 9110 §13.1.2. A list is compared
    member by member, and a `W/` prefix on an incoming tag is stripped before
    comparing: a client may weaken a tag we issued strong, and for a `GET`
    the weak comparison function is the one the specification requires.
    """
    if not header:
        return False
    if header.strip() == "*":
        return True
    for candidate in header.split(","):
        candidate = candidate.strip()
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if candidate == etag:
            return True
    return False


def conditional(
    request: Request,
    response: Response,
    payload: Any,
    *,
    ignore: tuple[str, ...] = (),
):
    """Either `payload` with an `ETag` set, or a bare `304`.

    Returning a `Response` from a route bypasses its `response_model`, which
    is what makes a `304` expressible at all from a route that declares one.

    **The `ETag` is set on both answers.** A `304` that omitted it would make
    the next request unconditional, so one slow line would cost two full
    downloads rather than none.

    `ignore` names top-level fields left out of the digest, for a field that
    changes per request and says nothing about the content. See the module
    docstring: without it `GET /api/v2/content` would never match.

    `Cache-Control: no-cache` is deliberate and is not a contradiction: it
    means *revalidate every time*, not *do not store*. A clinical instrument
    must never be served from a cache without asking, because a superseded
    version is a wrong tier; but asking should be cheap, and that is exactly
    what a conditional request makes it.
    """
    body = payload
    if hasattr(payload, "model_dump"):
        body = payload.model_dump(mode="json")

    etag = etag_for(body, ignore=ignore)
    headers = {"ETag": etag, "Cache-Control": "no-cache"}

    if _matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)

    response.headers.update(headers)
    return payload
