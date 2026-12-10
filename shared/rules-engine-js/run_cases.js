'use strict';
/**
 * Read {instrument, cases} as JSON on stdin, write one result per case as
 * JSON on stdout. The bridge the Python equivalence test drives.
 *
 * Deliberately dumb: it does no comparison and knows nothing about expected
 * values. The comparison lives in Python so that one test owns the verdict,
 * and a difference is reported with the Python result beside the JavaScript
 * one rather than as "the other side disagreed".
 */
const { classify, primaryTier } = require('./engine');

let raw = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => { raw += chunk; });
process.stdin.on('end', () => {
  const payload = JSON.parse(raw);
  const out = payload.cases.map((kase) => {
    try {
      const results = classify(payload.instrument, {
        answers: kase.answers,
        channel: kase.channel || 'app',
        previous_answers: kase.previous_answers,
      });
      return {
        name: kase.name,
        ok: true,
        primary_tier: primaryTier(results),
        results: results.map((r) => ({
          condition: r.condition,
          tier: r.tier,
          scored_tier: r.scored_tier,
          score: r.score,
          method: r.method,
          override_fired: r.override_fired,
          override_rule_codes: r.override_rule_codes,
          non_raising_override_codes: r.non_raising_override_codes,
          deterioration_changed: r.deterioration.changed,
          deterioration_worsened: r.deterioration.worsened_codes,
          instrument_code: r.instrument_code,
          instrument_version: r.instrument_version,
        })),
      };
    } catch (err) {
      return { name: kase.name, ok: false, error: err.name, message: String(err.message) };
    }
  });
  process.stdout.write(JSON.stringify(out));
});
