// ─────────────────────────────────────────────────────────────
//  v2 client — the versioned-instrument pipeline.
//
//  Contract: docs/API_CONTRACT.md (v2 section) and
//  docs/NOTE_FOR_TAKUDZWA_APP_V2.md. Three rules this file keeps:
//
//   1. The app does not hold questions, scores or wording. It renders what
//      GET /api/v2/instrument/active returns and sends back code→value
//      answers; the server scores. The device never sends a score.
//   2. A word with no approved text is never replaced by its code or by a
//      translation. `labelFor()` returns null and the screen says so.
//   3. A completed screening is never discarded. Retryable failures (no
//      network, 5xx, 503) keep the entry; terminal ones (400/403/422) mark it
//      blocked and keep it too, so a worker can see what needs attention.
// ─────────────────────────────────────────────────────────────
import AsyncStorage from '@react-native-async-storage/async-storage';
import { getBaseUrl } from './api';

const INSTRUMENT_CACHE = 'sg_v2_instrument_';
const CONSENT_CACHE = 'sg_v2_consent_';
const FETCH_TIMEOUT_MS = 15000;

// ── transport ────────────────────────────────────────────────
export class V2Error extends Error {
  constructor(message, { status = 0, detail = null } = {}) {
    super(message);
    this.name = 'V2Error';
    this.status = status;   // 0 = no response at all (network)
    this.detail = detail;   // parsed `detail` from the body, when there was one
  }
  /** True when trying again later, unchanged, is the right response. */
  get retryable() {
    return this.status === 0 || this.status >= 500 || this.status === 408;
  }
}

async function call(path, { method = 'GET', body, timeout = FETCH_TIMEOUT_MS } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  let res;
  try {
    res = await fetch(`${getBaseUrl()}${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
  } catch (e) {
    throw new V2Error(e?.name === 'AbortError' ? 'Timed out' : 'Network request failed');
  } finally {
    clearTimeout(timer);
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty or non-JSON body */ }
  if (!res.ok) {
    const detail = data?.detail ?? data;
    const text = typeof detail === 'string' ? detail : detail?.message || `HTTP ${res.status}`;
    throw new V2Error(text, { status: res.status, detail });
  }
  return data;
}

// ── instrument + wording ─────────────────────────────────────
async function readCache(key) {
  try {
    const raw = await AsyncStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}
async function writeCache(key, value) {
  try { await AsyncStorage.setItem(key, JSON.stringify(value)); } catch { /* best effort */ }
}

/**
 * The active instrument with wording inlined. Network first, cache second —
 * the cache is what lets a first screening of the day start with no signal.
 * Resolves `{ data, fromCache }`; rejects only when there is neither.
 */
export async function getInstrument(language = 'en') {
  const key = `${INSTRUMENT_CACHE}${language}`;
  try {
    const data = await call(`/api/v2/instrument/active?channel=app&language=${language}`);
    await writeCache(key, data);
    return { data, fromCache: false };
  } catch (e) {
    const cached = await readCache(key);
    if (cached) return { data: cached, fromCache: true };
    throw e;
  }
}

/** Questions in the order the channel asks them, each joined to its wording. */
export function renderableQuestions(active) {
  const inst = active.instrument || {};
  const byCode = new Map((inst.questions || []).map((q) => [q.code, q]));
  const wording = active.wording || {};
  const order = active.channel_questions?.length
    ? active.channel_questions
    : (inst.questions || []).map((q) => q.code);

  return order.filter((c) => byCode.has(c)).map((code) => {
    const q = byCode.get(code);
    const options = (q.options || (q.bands || []).map((b) => ({ ...b }))).map((o) => ({
      value: o.value,
      // null when no approved wording exists — never the code, never a guess.
      label: labelFor(wording, o.label_message_code),
      isUnknown: !!o.is_unknown,
    }));
    return {
      code,
      block: q.block,
      text: labelFor(wording, q.label_message_code),
      // The Clinical Lead's own descriptor. It is for the health worker, who
      // can read it aloud; it is not patient wording and is shown as such.
      clinicalLabel: q.clinical_label || null,
      options,
    };
  });
}

export function labelFor(wording, messageCode) {
  const t = messageCode && wording ? wording[messageCode] : null;
  return typeof t === 'string' && t.trim() ? t : null;
}

/** Last-resort display for an answer whose wording is not approved yet. */
export function humaniseValue(value) {
  return String(value).replace(/_/g, ' ');
}

// ── consent ──────────────────────────────────────────────────
/**
 * Everything the consent screen needs: the permission definitions, the
 * approved text version and its wording. `text` is null when no consent text
 * has been approved — and then nobody can be asked to agree to anything.
 */
export async function getConsentBundle(language = 'en') {
  const key = `${CONSENT_CACHE}${language}`;
  try {
    const permissions = await call('/api/v2/consents/permissions');
    let textMeta = null;
    try {
      textMeta = await call('/api/v2/consents/texts/CORE');
    } catch (e) {
      if (e.status !== 404) throw e;
    }
    let wording = null;
    if (textMeta) {
      const content = await call(`/api/v2/content?language=${language}`);
      const row = (content.messages || []).find((m) => m.code === textMeta.message_code);
      wording = row ? { text: row.text, language: row.language } : null;
    }
    const bundle = { permissions, textMeta, wording };
    // Cache only a usable bundle, so an unapproved state never masks a later
    // approved one.
    if (textMeta && wording) await writeCache(key, bundle);
    return { bundle, fromCache: false };
  } catch (e) {
    const cached = await readCache(key);
    if (cached) return { bundle: cached, fromCache: true };
    throw e;
  }
}

// ── the pipeline: resolve → consent → screen ─────────────────
/**
 * Runs whatever of the three steps `entry` has not completed yet and returns
 * the entry with its progress recorded, so a retry resumes rather than
 * repeating. Throws V2Error from the first step that fails; `entry` as
 * mutated up to that point is attached to the error as `.entry`.
 *
 * entry: { client_session_uuid, person: {...resolve body}, consent: {
 *   consent_text_id, decisions, recorded_by }, answers, screened_by,
 *   site_text, started_at, offline, person_id?, participant_code?,
 *   consent_done? }
 */
export async function runPipeline(entry) {
  const e = { ...entry };
  try {
    if (!e.person_id) {
      const r = await call('/api/v2/persons/resolve', { method: 'POST', body: e.person });
      e.person_id = r.person_id;
      e.participant_code = r.participant_code;
      e.person_outcome = r.outcome;
    }
    if (!e.consent_done) {
      await call('/api/v2/consents', {
        method: 'POST',
        body: {
          person_id: e.person_id,
          consent_text_id: e.consent.consent_text_id,
          channel: 'APP',
          recorded_by: e.consent.recorded_by,
          decisions: e.consent.decisions,
        },
      });
      e.consent_done = true;
    }
    const response = await call('/api/v2/screenings', {
      method: 'POST',
      // Screening is the clinical write; give it longer than a lookup.
      timeout: 30000,
      body: {
        person_id: e.person_id,
        client_session_uuid: e.client_session_uuid,
        answers: e.answers,
        channel: 'APP',
        screened_by: e.screened_by,
        site_text: e.site_text,
        instrument_code: e.instrument_code,
        started_at: e.started_at,
        offline: !!e.offline,
      },
    });
    return { entry: e, response };
  } catch (err) {
    err.entry = e;
    throw err;
  }
}

/** One line for a staff member, for an error that is not retryable. */
export function explainBlocked(err) {
  if (err.status === 403) return 'Consent for screening was not recorded. Ask the worker again.';
  if (err.status === 400 && err.detail?.answers_saved) {
    const missing = (err.detail.missing || []).join(', ');
    return `Answers were saved but the screening is incomplete${missing ? ` (missing: ${missing})` : ''}.`;
  }
  if (err.status === 422) return 'The server rejected the request format. Report this to the team.';
  return err.message || 'The server refused this screening.';
}
