# Note for Takudzwa — the instrument and content fetches can now be free

**Written for:** Takudzwa, working on `mobile/`.

**Status: the backend side is built and opt-in.** Nothing in the app breaks if
you do nothing, and nothing about the `200` responses changed. This note is a
request, not a bug report.

**Dated 31 December 2026.** Backend branch `be/etag-and-gzip` (workplan item
B2). I have not touched `mobile/`.

---

## What changed

Two routes now answer with an `ETag` and honour `If-None-Match`:

- `GET /api/v2/instrument/active`
- `GET /api/v2/content`

Both are also gzipped above 500 bytes, which needs nothing from you — any HTTP
client sends `Accept-Encoding` and decompresses on its own.

## What I would like the app to do

**Store the `ETag` beside the cached document**, and send it back on the next
fetch.

```
// first fetch, or after a cache clear
GET /api/v2/instrument/active?language=en
→ 200
   ETag: "3f9a1c4e8b2d7a60f15c8e0d4b9a2371"
   Cache-Control: no-cache
   { ...the whole instrument... }

// every fetch after that
GET /api/v2/instrument/active?language=en
   If-None-Match: "3f9a1c4e8b2d7a60f15c8e0d4b9a2371"
→ 304, no body, same ETag          ← keep what you have
   or
→ 200, new ETag, new body          ← replace what you have
```

**Treat `304` as "what you have is current".** Not as an error, and not as a
failed fetch — it is the success case, and on a gold-panning area's connection
it is the difference between a sync completing and a sync timing out.

**Send the tag as you received it, quotes included.** `"3f9a..."` with the
quotation marks is the whole value of the header. Stripping them produces a
tag that will never match.

**One tag per query, not one per route.** `channel` and `language` each produce
a different document and therefore a different tag. If the app fetches
`?language=en` and `?language=sn`, those are two cache entries with two tags.

## What you should *not* do

**Do not cache without revalidating.** `Cache-Control: no-cache` means
*revalidate every time*, not *do not store* — store it, and ask on every sync
whether it is still current. A superseded instrument version produces a wrong
risk level, so the app must never serve a cached instrument it has not checked
when it had the chance. The whole point of the `ETag` is that checking is now
nearly free.

**Do not derive your own validator** from `version` or `approved_at` and skip
the request. Approved wording lives in its own versioned store and changes
*without* the instrument version moving, so a check against `version` alone
would leave the app showing superseded clinical text with nothing to tell it
otherwise. That is exactly why the server hashes the body rather than the
version.

## Two things worth knowing

**It saves bandwidth, not server time.** The server still reads the database
and builds the response before deciding to answer `304`. So this helps the
handset and the link; it does not make the free-tier instance wake faster.

**A `304` has no body at all.** If your HTTP layer tries to parse one as JSON
it will fail — check the status before reading the body.

---

## What I need from you

1. **Tell me if storing the tag beside the cached document is awkward** in the
   queue/cache layer as it stands. If it is, say so and I will look at whether
   the server can carry something easier to hold.
2. **Nothing is urgent.** The server behaves correctly for a client that
   ignores all of this.
