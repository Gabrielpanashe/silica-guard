# `X-Forwarded-For` probe

A throwaway service that answers one question: **how does Render populate
`X-Forwarded-For`, and how many entries does Render itself add?**

Render does not document it. Four documentation pages and `llms.txt` say
nothing about append-versus-replace, the hop count, or any non-spoofable
alternative header.

## Why this is needed, and why it is not urgent

`backend/services/client_address.py` takes the entry `TRUSTED_PROXY_HOPS` from
the **right** of the chain. That is correct under either behaviour:

- if Render **appends**, the chain is `forged…, real_client` → `chain[-1]` is the real client;
- if Render **replaces**, the chain is `[real_client]` → `chain[-1]` is still the real client.

So the limiter is **safe** without this answer. What it cannot know without
this answer is whether the hop count is **one** — an extra CDN or WAF in front
of Render would make the real client two from the right, and one hop would
then key the limiter on the CDN's address, putting every caller in one bucket.

## What it holds

Nothing. Standard library only, no `requirements.txt`, no database, no
secrets, no import from `backend/`, and it reads no environment variable
except `PORT`. It echoes request metadata and never reads a request body.

That is deliberate: a throwaway service that holds nothing cannot leak
anything when somebody forgets to delete it, and somebody always forgets.

## Deploying it (by hand, as a separate service)

**Do not deploy this to the existing `silicaguard-backend` service.** It is a
separate, disposable web service.

1. In the Render dashboard: **New → Web Service**, from this same repository.
2. **Root Directory**: `tools/xff_probe`
3. **Runtime**: Python 3
4. **Build Command**: leave empty (there is nothing to install).
5. **Start Command**: `python app.py`
6. **Instance Type**: Free.
7. Add **no** environment variables. It needs none, and the point is that it
   has access to nothing.
8. Deploy, and note the URL, e.g. `https://xff-probe-xxxx.onrender.com`.

## Calling it

Two calls. The first is the honest one, the second carries a forged header.

```bash
# 1. no forged header — what Render adds on its own
curl -s https://xff-probe-xxxx.onrender.com/plain

# 2. a forged leftmost value — what a caller can inject
curl -s -H 'X-Forwarded-For: 1.2.3.4' https://xff-probe-xxxx.onrender.com/forged

# 3. two headers — can a caller shift the hop positions?
curl -s -H 'X-Forwarded-For: 1.2.3.4' -H 'X-Forwarded-For: 5.6.7.8' \
     https://xff-probe-xxxx.onrender.com/two
```

Paste all three responses back to me.

## How to read the result

Let **your own public address** be `YOUR_IP` (from `curl -s ifconfig.me`).

### Call 2 is the one that decides it

| `chain_in_order` from call 2 | What it means | Action |
|---|---|---|
| `["1.2.3.4", "YOUR_IP"]` | Render **appends** on the right, one hop. | **`TRUSTED_PROXY_HOPS=1` is correct.** `rightmost` is the real caller and the forgery is harmlessly to its left. |
| `["YOUR_IP"]` | Render **replaces** the header. | **`TRUSTED_PROXY_HOPS=1` is correct**, and forgery is impossible to begin with. |
| `["1.2.3.4", "YOUR_IP", "<something else>"]` | **An extra layer in front of Render.** | **Set `TRUSTED_PROXY_HOPS=2`** — and tell me, because it also means something is proxying us that we did not put there. |
| `["1.2.3.4"]` only — no `YOUR_IP` at all | Render passes the caller's header through **untouched**. | **Stop. Do not rely on the header at all.** Set `TRUSTED_PROXY_HOPS=0`, which makes the helper use the socket peer, and we need another approach for per-caller limiting. |

### Call 3 checks the two-header case

If `x_forwarded_for_headers` comes back with **two** entries and
`chain_in_order` is `["1.2.3.4", "5.6.7.8", "YOUR_IP"]`, that confirms a caller
can add headers and that reading only the first one would have been wrong.
`client_address.py` already uses `getlist()` for this reason, and
`backend/tests/test_client_address.py` asserts it.

### `other_client_headers`

If call 1 returns anything under `other_client_headers` — `CF-Connecting-IP`,
`True-Client-IP`, `X-Real-IP` — then there **is** another layer, and that
header may be a better source than the chain. Paste it and I will say whether
to use it.

## Afterwards

**Delete the service in the Render dashboard.** It is a web service on the free
tier, so leaving it running costs nothing in money and is still one more
public endpoint than this project needs.

Then tell me the result and I will either confirm `TRUSTED_PROXY_HOPS=1` in
`docs/SECURITY.md` as verified rather than assumed, or change it.
