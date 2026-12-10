# @silicaguard/rules-engine

The clinical rules engine in JavaScript. **A port of
`backend/services/rules_engine.py` and `predicates.py`, not a
reimplementation.**

Why it exists: §10.1 — **offline is the normal case.** A village health worker
at a working has no connectivity, so the handset must produce the same level
the server would. "Channels are equivalent" is an architectural principle, and
the only way to guarantee it rather than assert it is for both interpreters to
run the same instrument through the same order of operations.

Why it is **here and not in `mobile/`**: so that
`backend/tests/test_engine_equivalence.py` can run it from the backend's own
suite against every SILICA-ASM v1.1 regression profile. A divergence fails CI
instead of being discovered in the field. It is a package the app imports, not
app code.

## Importing it

No build step, no dependencies, CommonJS.

**From the Expo app** — add it as a local file dependency:

```json
// mobile/package.json
"dependencies": {
  "@silicaguard/rules-engine": "file:../shared/rules-engine-js"
}
```

then `npm install`, and:

```js
import { classify, primaryTier } from '@silicaguard/rules-engine';
```

If Metro objects to a path outside the project root, add `watchFolders` in
`metro.config.js`:

```js
const path = require('path');
module.exports = {
  watchFolders: [path.resolve(__dirname, '../shared/rules-engine-js')],
};
```

**From anything else**, including a node script:

```js
const { classify, primaryTier } = require('../shared/rules-engine-js/engine');
```

## Using it

```js
const instrument = await fetchActiveInstrument();   // GET /api/v2/instrument/active
const results = classify(instrument, {
  answers: { EXPOSURE_DURATION: '1_to_5y', COUGH: '3w_or_more', /* ...all ten */ },
  channel: 'app',
  previous_answers: lastVisitAnswers,               // optional
});

primaryTier(results);        // 'ORANGE'
results[0].scored_tier;      // the level before trajectory and overrides
results[0].deterioration;    // { compared, changed, worsened_codes, summary }
results[0].override_fired;   // whether a red flag raised it
```

Pass the **whole instrument** from `GET /api/v2/instrument/active`, including
questions the channel does not ask. `channel_questions` tells you which to
render; the rules are evaluated over the whole document. Dropping the others
would silently disarm any safety rule of the form `{unknown: 'Q'}` — the
protection that stops an unanswered red flag reading as a negative.

## Errors it throws, and what to do

| Error | Means | Do |
|---|---|---|
| `IncompleteScreeningError` | A question the channel asks has no answer, and the instrument forbids a level from a partial session | Keep the answers, do not show a level. `.missing` names the codes. |
| `UnknownChannelError` | `channel` is not `app` or `ussd` | A client bug. Fix the constant. |
| `InstrumentError` | The instrument is unusable — no conditions, no reachable baseline rule, an unknown tier name | Do not screen. Refetch the instrument. |
| `PredicateError` | A rule is malformed | Do not screen. **Never catch this and continue**: it means a rule did not evaluate, and a rule that did not evaluate may be a red flag that did not fire. |

**Nothing is caught and degraded into a level.** A wrong level is worse than
no level — that is the engine's whole posture, and it has to survive the port.

## The order, which is the point (§10.3)

1. completeness — a partial session produces **no** level
2. score per condition
3. the first matching tier rule, by descending priority
4. deterioration against the previous screening — may raise **one** level
5. safety rules **last** — may only raise, never lower

Steps 4 and 5 are in that order deliberately: no earlier step and no
trajectory can be the final word on a red flag.

## Four properties carried over deliberately

**Nothing is evaluated dynamically.** No `eval`, no `Function`, no expression
language. The grammar is a fixed set of object shapes.

**An unrecognised node throws, never false.** A mistyped rule — `answers` for
`answer` — must not quietly evaluate false and stop a red flag firing. The
server has a validator before merge; a handset has nothing, so throwing is the
only protection left.

**`all` and `any` do not short-circuit.** Stopping at the first false would
skip the remaining nodes, so a malformed node later in a list would never
raise. Evaluating every child makes a broken rule loud on the first screening
rather than on the first screening that happens to reach it.

**Unknown is a value, not an absence.** `{answer: ...}` is false for an
unknown answer; `{unknown: CODE}` is the only node that sees it.

## Keeping it honest

```
cd backend && python -m pytest tests/test_engine_equivalence.py -q
```

Runs all 27 v1.1 regression profiles plus four edge cases — a USSD channel, an
unknown on a red-flag question, a partial session, and a bad channel — through
both engines and compares the level, the pre-override level, the score, the
overrides fired, and the trajectory, field by field. **A difference fails.**

It is verified to be able to fail: disabling the deterioration escalation in
`engine.js` makes it report a `PRIMARY TIER` difference on the demo miners.

If `node` is absent the test **skips and says the handset engine is
unverified** — a skip there is not a pass.
