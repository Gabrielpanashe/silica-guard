'use strict';
/**
 * The predicate interpreter, in JavaScript. A port of
 * backend/services/predicates.py, not a reimplementation.
 *
 * The grammar is closed and documented in clinical/README.md:
 *
 *     {all: [...]}  {any: [...]}  {not: p}
 *     {answer: CODE, in: [VALUE, ...]}
 *     {score: CONDITION, gte: N}   {score: CONDITION, lte: N}
 *     {count: {codes: [...], in: [...]}, gte: N}
 *     {unknown: CODE}
 *
 * Three properties are carried over deliberately, because each one is a
 * decision about what a worker is told rather than a style choice:
 *
 *   1. Nothing is evaluated dynamically. No eval, no Function, no expression
 *      language. The grammar is a fixed set of object shapes.
 *
 *   2. An unrecognised node THROWS, it is never false. A mistyped rule --
 *      `answers` for `answer` -- must not quietly evaluate false and stop a
 *      red flag from firing. On the server the validator catches it before
 *      merge; on a handset there is no validator, so throwing is the only
 *      protection left.
 *
 *   3. `all` and `any` do not short-circuit. The Python version says why:
 *      stopping at the first false would skip the remaining nodes, and a
 *      malformed node later in the list would then never raise. Evaluating
 *      every child means a broken rule is loud on the first screening rather
 *      than on the first screening that happens to reach it.
 *
 *   4. Unknown is a value, not an absence. An unanswered red-flag question
 *      must never default to a negative: {answer: ...} is false for an
 *      unknown answer, and {unknown: CODE} is the only node that sees it.
 */

class PredicateError extends Error {
  constructor(message) {
    super(message);
    this.name = 'PredicateError';
  }
}

function require_(condition, message) {
  if (!condition) throw new PredicateError(message);
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function keysOf(node) {
  return Object.keys(node).sort();
}

/**
 * @param {object} node      a predicate
 * @param {{answers: Object<string,string>, scores: Object<string,number>, unknown: Set<string>}} ctx
 * @param {string} path      for error messages
 * @returns {boolean}
 */
function evaluate(node, ctx, path = 'predicate') {
  require_(isPlainObject(node),
    `${path}: a predicate must be an object, got ${Array.isArray(node) ? 'array' : typeof node}`);
  require_(Object.keys(node).length >= 1, `${path}: empty predicate`);

  const unknown = ctx.unknown instanceof Set ? ctx.unknown : new Set(ctx.unknown || []);
  const answers = ctx.answers || {};
  const scores = ctx.scores || {};

  if ('all' in node) {
    require_(Object.keys(node).length === 1,
      `${path}: 'all' takes no sibling keys, got ${keysOf(node)}`);
    const children = node.all;
    require_(Array.isArray(children) && children.length > 0,
      `${path}.all: expected a non-empty list`);
    // Not short-circuited. See the header.
    const outcomes = children.map((child, i) => evaluate(child, ctx, `${path}.all[${i}]`));
    return outcomes.every(Boolean);
  }

  if ('any' in node) {
    require_(Object.keys(node).length === 1,
      `${path}: 'any' takes no sibling keys, got ${keysOf(node)}`);
    const children = node.any;
    require_(Array.isArray(children) && children.length > 0,
      `${path}.any: expected a non-empty list`);
    const outcomes = children.map((child, i) => evaluate(child, ctx, `${path}.any[${i}]`));
    return outcomes.some(Boolean);
  }

  if ('not' in node) {
    require_(Object.keys(node).length === 1,
      `${path}: 'not' takes no sibling keys, got ${keysOf(node)}`);
    return !evaluate(node.not, ctx, `${path}.not`);
  }

  if ('answer' in node) {
    const keys = keysOf(node);
    require_(keys.length === 2 && keys[0] === 'answer' && keys[1] === 'in',
      `${path}: 'answer' requires exactly 'in', got ${keys}`);
    const code = node.answer;
    const values = node.in;
    require_(typeof code === 'string', `${path}.answer: expected a question code`);
    require_(Array.isArray(values) && values.length > 0,
      `${path}.in: expected a non-empty list`);
    // An unknown answer is not a value.
    if (unknown.has(code)) return false;
    return values.indexOf(answers[code]) !== -1;
  }

  if ('score' in node) {
    const keys = keysOf(node);
    const allowed = keys.every((k) => k === 'score' || k === 'gte' || k === 'lte');
    require_(allowed && ('gte' in node || 'lte' in node),
      `${path}: 'score' requires 'gte' and/or 'lte', got ${keys}`);
    require_(typeof node.score === 'string', `${path}.score: expected a condition code`);
    // A condition with no scored answers scores zero; a real score, not a
    // missing one.
    const value = Object.prototype.hasOwnProperty.call(scores, node.score)
      ? scores[node.score] : 0;
    if ('gte' in node) {
      require_(Number.isInteger(node.gte), `${path}.gte: expected an integer`);
      if (value < node.gte) return false;
    }
    if ('lte' in node) {
      require_(Number.isInteger(node.lte), `${path}.lte: expected an integer`);
      if (value > node.lte) return false;
    }
    return true;
  }

  if ('count' in node) {
    const keys = keysOf(node);
    require_(keys.length === 2 && keys.indexOf('count') !== -1 && keys.indexOf('gte') !== -1,
      `${path}: 'count' requires exactly 'gte', got ${keys}`);
    const spec = node.count;
    require_(isPlainObject(spec) && keysOf(spec).join(',') === 'codes,in',
      `${path}.count: expected {codes, in}`);
    require_(Array.isArray(spec.codes) && spec.codes.length > 0,
      `${path}.count.codes: expected a non-empty list`);
    require_(Array.isArray(spec.in) && spec.in.length > 0,
      `${path}.count.in: expected a non-empty list`);
    require_(Number.isInteger(node.gte), `${path}.gte: expected an integer`);
    let hits = 0;
    for (const code of spec.codes) {
      if (!unknown.has(code) && spec.in.indexOf(answers[code]) !== -1) hits += 1;
    }
    return hits >= node.gte;
  }

  if ('unknown' in node) {
    require_(Object.keys(node).length === 1,
      `${path}: 'unknown' takes no sibling keys, got ${keysOf(node)}`);
    require_(typeof node.unknown === 'string',
      `${path}.unknown: expected a question code`);
    return unknown.has(node.unknown);
  }

  // Reached only by a node the grammar does not define. Throwing is the
  // point: a mistyped rule must stop the engine, not evaluate false and let
  // a red flag through unnoticed.
  throw new PredicateError(
    `${path}: unrecognised predicate ${keysOf(node)}. The grammar is ` +
    'all, any, not, answer, score, count, unknown (see clinical/README.md).'
  );
}

/** Every question code a predicate depends on. */
function referencedQuestions(node, out = new Set()) {
  if (!isPlainObject(node)) return out;
  for (const key of ['all', 'any']) {
    if (Array.isArray(node[key])) {
      for (const child of node[key]) referencedQuestions(child, out);
    }
  }
  if ('not' in node) referencedQuestions(node.not, out);
  if (typeof node.answer === 'string') out.add(node.answer);
  if (typeof node.unknown === 'string') out.add(node.unknown);
  if (isPlainObject(node.count) && Array.isArray(node.count.codes)) {
    for (const code of node.count.codes) out.add(code);
  }
  return out;
}

module.exports = { evaluate, referencedQuestions, PredicateError };
