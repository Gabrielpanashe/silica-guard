// ─────────────────────────────────────────────────────────────
//  OFFLINE SCORING — provisional tier shown on the handset when the backend
//  cannot be reached. The server re-scores every synced screening and is the
//  authority; this is a display only (hence `provisional: true`).
//
//  Pure on purpose (no React Native imports) so it runs under plain Node.
//
//  RED_FLAG_VALUES mirrors backend/services/safety_overrides.py exactly. If
//  one changes, change the other in the same PR. These are clinical
//  constants: they need Gabriel's recorded approval on the pull request.
//  Overrides only ever RAISE a tier — never lower one.
// ─────────────────────────────────────────────────────────────

export const RED_FLAG_VALUES = {
  BREATHLESSNESS: ['severe'], // getting dressed / resting
  CHEST_PAIN: ['severe'],
  TB_HISTORY: ['current'],
  PRIOR_LUNG_DIAGNOSIS: ['yes'],
};

export const triggeredRedFlags = (answers) =>
  answers
    .filter((a) => (RED_FLAG_VALUES[a.question_code] || []).includes(a.answer_value))
    .map((a) => a.question_code);

export const offlineScore = (answers) => {
  const total = answers.reduce((sum, a) => sum + a.answer_score, 0);

  let tier;
  if (total <= 8) tier = 'GREEN';
  else if (total <= 16) tier = 'YELLOW';
  else if (total <= 24) tier = 'ORANGE';
  else tier = 'RED';

  // Hard safety override, run last: any red flag means RED.
  const flags = triggeredRedFlags(answers);
  if (flags.length > 0) tier = 'RED';

  return { tier, total, provisional: true, red_flags: flags };
};
