'use strict';
/**
 * The clinical rules engine, in JavaScript. A port of
 * backend/services/rules_engine.py.
 *
 * Why it exists: §10.1 — **offline is the normal case.** A village health
 * worker at a working has no connectivity, and the handset must produce the
 * same level the server would. "Channels are equivalent" is the architectural
 * principle, and the only way to guarantee it rather than assert it is for
 * both interpreters to run the same instrument through the same order of
 * operations.
 *
 * Why it lives in shared/ rather than mobile/: because then the equivalence
 * test can run it from the backend's own test suite against every v1.1
 * regression case, and a divergence fails CI instead of being discovered in
 * the field. It is a package the app imports, not app code.
 *
 * THE ORDER IS THE WHOLE POINT (§10.3):
 *
 *   1. completeness — a partial session produces NO level, not a provisional
 *      one, unless the instrument says otherwise
 *   2. score per condition
 *   3. the first matching tier rule, by descending priority
 *   4. deterioration against the previous screening — may raise ONE level
 *   5. safety rules LAST — may only raise, never lower
 *
 * Steps 4 and 5 are in that order deliberately: no earlier step and no
 * trajectory can be the final word on a red flag.
 */

const { evaluate, PredicateError } = require('./predicates');

const TIER_ORDER = ['GREEN', 'YELLOW', 'ORANGE', 'RED'];
const TIER_RANK = { GREEN: 0, YELLOW: 1, ORANGE: 2, RED: 3 };
const CHANNELS = ['app', 'ussd'];
const METHOD = 'deterministic_rules';

class InstrumentError extends Error {
  constructor(message) { super(message); this.name = 'InstrumentError'; }
}
class IncompleteScreeningError extends Error {
  constructor(missing) {
    super(`incomplete screening: ${missing.join(', ')}`);
    this.name = 'IncompleteScreeningError';
    this.missing = missing;
  }
}
class UnknownChannelError extends Error {
  constructor(channel) {
    super(`unknown channel ${JSON.stringify(channel)}; expected one of ${CHANNELS.join(', ')}`);
    this.name = 'UnknownChannelError';
    this.channel = channel;
  }
}

function questionsByCode(instrument) {
  const out = new Map();
  for (const q of instrument.questions || []) {
    if (q && q.code) out.set(q.code, q);
  }
  return out;
}

function unknownValues(question) {
  const out = new Set();
  for (const option of question.options || []) {
    if (option.is_unknown) out.add(option.value);
  }
  return out;
}

function appliesToChannel(question, channel) {
  const channels = question.channels;
  if (!channels || channels.length === 0) return true;
  return channels.indexOf(channel) !== -1;
}

/** Sum of the per-condition scores of the answers given. */
function scoreCondition(instrument, answers, condition) {
  let total = 0;
  for (const question of instrument.questions || []) {
    const value = answers[question.code];
    if (value === undefined || value === null) continue;
    for (const entry of question.scores || []) {
      if (entry.condition === condition && entry.value === value) {
        total += parseInt(entry.score, 10) || 0;
      }
    }
  }
  return total;
}

function buildContext(instrument, answers, conditions) {
  const unknown = new Set();
  for (const [code, question] of questionsByCode(instrument)) {
    const value = answers[code];
    if (value === undefined || value === null || unknownValues(question).has(value)) {
      unknown.add(code);
    }
  }
  const scores = {};
  for (const condition of conditions) {
    scores[condition] = scoreCondition(instrument, answers, condition);
  }
  return { answers: Object.assign({}, answers), scores, unknown };
}

/** Questions this screening was required to answer: channel, then branching. */
function applicableQuestions(instrument, screening) {
  if (CHANNELS.indexOf(screening.channel) === -1) {
    throw new UnknownChannelError(screening.channel);
  }
  const conditions = instrument.conditions || [];
  const ctx = buildContext(instrument, screening.answers || {}, conditions);
  const out = [];
  for (const [code, question] of questionsByCode(instrument)) {
    if (!appliesToChannel(question, screening.channel)) continue;
    const branching = question.branching;
    if (branching !== undefined && branching !== null
        && !evaluate(branching, ctx, `question ${code} branching`)) {
      continue;
    }
    out.push(code);
  }
  return out;
}

function checkComplete(instrument, screening) {
  const handling = instrument.unknown_handling || {};
  if (handling.partial_session_may_produce_tier) return;
  const answers = screening.answers || {};
  const missing = applicableQuestions(instrument, screening)
    .filter((code) => !Object.prototype.hasOwnProperty.call(answers, code));
  if (missing.length > 0) throw new IncompleteScreeningError(missing.slice().sort());
}

/**
 * Trajectory against the previous screening.
 *
 * Worsening is a move to a HIGHER-SCORING answer on a question flagged
 * `tracked_for_trajectory`, scored against the first condition that scores
 * that question. A question with no scores cannot be compared at all, which
 * is why SILICA-ASM v1.1 gives the six tracked questions ordinal ranks: v1
 * had none and the whole module was inert.
 */
function deterioration(instrument, screening) {
  const previous = screening.previous_answers;
  if (!previous || Object.keys(previous).length === 0) {
    return { compared: false, changed: false, worsened_codes: [],
             summary: 'No previous screening to compare against.' };
  }
  const answers = screening.answers || {};
  const worsened = [];
  for (const question of instrument.questions || []) {
    if (!question.tracked_for_trajectory) continue;
    const code = question.code;
    const now = answers[code];
    const before = previous[code];
    if (now === undefined || before === undefined || now === before) continue;
    const scores = question.scores || [];
    if (scores.length === 0) continue;
    const firstCondition = scores[0].condition;
    const byValue = {};
    for (const entry of scores) {
      if (entry.condition === firstCondition) {
        byValue[entry.value] = parseInt(entry.score, 10) || 0;
      }
    }
    if ((byValue[now] || 0) > (byValue[before] || 0)) worsened.push(code);
  }
  if (worsened.length === 0) {
    return { compared: true, changed: false, worsened_codes: [],
             summary: 'No worsening against the previous screening.' };
  }
  worsened.sort();
  return {
    compared: true, changed: true, worsened_codes: worsened,
    summary: `Worsened since the previous screening on: ${worsened.join(', ')}.`,
  };
}

function escalate(tier) {
  return TIER_ORDER[Math.min(TIER_RANK[tier] + 1, TIER_ORDER.length - 1)];
}

function higher(a, b) {
  return TIER_RANK[a] >= TIER_RANK[b] ? a : b;
}

/**
 * One result per condition the instrument assesses.
 *
 * @param {object} instrument
 * @param {{answers: object, channel: string, previous_answers?: object}} screening
 */
function classify(instrument, screening) {
  const conditions = instrument.conditions || [];
  if (conditions.length === 0) throw new InstrumentError('instrument declares no conditions');
  if (CHANNELS.indexOf(screening.channel) === -1) {
    throw new UnknownChannelError(screening.channel);
  }
  checkComplete(instrument, screening);

  const ctx = buildContext(instrument, screening.answers || {}, conditions);
  const trajectory = deterioration(instrument, screening);
  const code = instrument.code || '';
  const version = parseInt(instrument.version, 10) || 0;

  const results = [];
  for (const condition of conditions) {
    const score = ctx.scores[condition];

    const rules = (instrument.tier_rules || [])
      .filter((r) => r.condition === condition)
      .slice()
      .sort((a, b) => (parseInt(b.priority, 10) || 0) - (parseInt(a.priority, 10) || 0));

    let scoredTier = null;
    let ruleLabel = null;
    for (const rule of rules) {
      if (evaluate(rule.predicate, ctx, `tier_rule ${condition}/${rule.tier}`)) {
        scoredTier = rule.tier;
        ruleLabel = rule.label === undefined ? null : rule.label;
        break;
      }
    }
    if (scoredTier === null) {
      throw new InstrumentError(
        `no tier rule matched for condition ${JSON.stringify(condition)} ` +
        `(score ${score}). Every condition needs a reachable baseline rule.`);
    }
    if (!(scoredTier in TIER_RANK)) {
      throw new InstrumentError(
        `tier rule for ${JSON.stringify(condition)} names unknown tier ${JSON.stringify(scoredTier)}`);
    }

    let tier = scoredTier;
    if (trajectory.changed) tier = escalate(tier);

    const fired = [];
    const nonRaising = [];
    for (const rule of instrument.safety_rules || []) {
      if (rule.condition !== undefined && rule.condition !== null
          && rule.condition !== condition) continue;
      const ruleCode = rule.code || '(unnamed)';
      if (!evaluate(rule.predicate, ctx, `safety_rule ${ruleCode}`)) continue;
      const forces = rule.forces_tier;
      if (!(forces in TIER_RANK)) {
        throw new InstrumentError(
          `safety rule ${JSON.stringify(ruleCode)} names unknown tier ${JSON.stringify(forces)}`);
      }
      const raised = higher(tier, forces);
      if (TIER_RANK[raised] > TIER_RANK[tier]) {
        tier = raised;
        fired.push(ruleCode);
      } else {
        // Matched but changed nothing. Recorded rather than dropped: "the
        // rule fired and the tier was already higher" is a different audit
        // story from "the rule never matched".
        nonRaising.push(ruleCode);
      }
    }

    results.push({
      condition,
      tier,
      score,
      method: METHOD,
      instrument_code: code,
      instrument_version: version,
      scored_tier: scoredTier,
      tier_rule_label: ruleLabel,
      deterioration: trajectory,
      override_fired: fired.length > 0,
      override_rule_codes: fired,
      non_raising_override_codes: nonRaising,
    });
  }
  return results;
}

/** The highest level across conditions — what the worker is told. */
function primaryTier(results) {
  let best = 'GREEN';
  for (const r of results) best = higher(best, r.tier);
  return best;
}

module.exports = {
  classify, primaryTier, applicableQuestions, scoreCondition, deterioration,
  TIER_ORDER, TIER_RANK, CHANNELS, METHOD,
  InstrumentError, IncompleteScreeningError, UnknownChannelError, PredicateError,
};
