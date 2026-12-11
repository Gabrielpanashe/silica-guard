import {
  StyleSheet, Text, View, TouchableOpacity, ScrollView, ActivityIndicator,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useEffect, useState } from 'react';
import { StatusBar } from 'expo-status-bar';
import { colours, light, typography, spacing, radius, riskConfig } from '../theme';
import { runPipeline, getInstrument, explainBlocked } from '../services/v2';
import { queueV2Screening } from '../services/offlineQueue';
import { getScreenerName } from '../services/settings';

// Plain CommonJS, vendored verbatim from shared/rules-engine-js — see
// vendor/rules-engine/SOURCE.md. It is the same interpreter the server runs.
const engine = require('../vendor/rules-engine/engine');

// v2 result. What it shows is what the server returned — the level, the rule
// that gave it, whether a trajectory or a red flag raised it, the referral —
// and nothing it composed. The words a worker is *told* come from the content
// store by message code; none are approved for results yet, so this screen
// shows the level and the facts and says so, rather than inventing advice
// (docs/NOTE_FOR_TAKUDZWA_APP_V2.md §2, "What the response does not carry").

export default function ResultV2Screen({ navigation, route }) {
  const { miner, consent, answers, client_session_uuid, started_at, instrument_code } = route.params;

  const [phase, setPhase] = useState('loading'); // loading | done | offline | blocked
  const [server, setServer] = useState(null);    // the API response
  const [local, setLocal] = useState(null);      // provisional, offline only
  const [info, setInfo] = useState({});          // person_id / participant_code / message

  useEffect(() => { run(); }, []);

  const run = async () => {
    setPhase('loading');
    const screenedBy = await getScreenerName();
    const entry = {
      client_session_uuid,
      person: {
        name: miner.name,
        phone: miner.phone,
        participant_code: miner.participant_code || undefined,
        site_text: miner.mine_site,
        language: 'en',
        channel: 'APP',
      },
      consent: {
        consent_text_id: consent.consent_text_id,
        decisions: consent.decisions,
        recorded_by: screenedBy,
      },
      answers,
      screened_by: screenedBy,
      site_text: miner.mine_site,
      instrument_code,
      started_at,
      offline: false,
    };

    try {
      const { entry: done, response } = await runPipeline(entry);
      setServer(response);
      setInfo({ participant_code: done.participant_code || response.participant_code });
      setPhase('done');
    } catch (err) {
      if (err.retryable) {
        // No signal, or the server is down. The screening is not lost: it is
        // scored on the handset with the same rules and queued whole.
        let provisional = null;
        try {
          const { data } = await getInstrument('en');
          const results = engine.classify(data.instrument, { answers, channel: 'app' });
          provisional = {
            tier: engine.primaryTier(results),
            result: results[0],
            version: data.instrument.version,
          };
        } catch (e) {
          // A rule that cannot be evaluated must not become a guess. No level
          // is shown; the answers are still queued below.
          provisional = null;
        }
        let queued = false;
        try {
          await queueV2Screening(err.entry || entry, miner);
          queued = true;
        } catch { /* reported below */ }
        setLocal(provisional);
        setInfo({ queued, message: err.message });
        setPhase('offline');
      } else {
        // The server answered and refused. Keep the screening in the queue,
        // blocked, so it is never silently dropped.
        const message = explainBlocked(err);
        try {
          await queueV2Screening(err.entry || entry, miner, { blocked: true, lastError: message });
        } catch { /* nothing more to do */ }
        setInfo({ message });
        setPhase('blocked');
      }
    }
  };

  if (phase === 'loading') {
    return (
      <SafeAreaView style={[s.root, s.center]}>
        <StatusBar style="dark" />
        <ActivityIndicator size="large" color={light.accentStart} />
        <Text style={s.loadTitle}>Scoring {miner.name}'s answers</Text>
        <Text style={s.loadSub}>The server applies the approved rules.</Text>
      </SafeAreaView>
    );
  }

  if (phase === 'blocked') {
    return (
      <SafeAreaView style={[s.root, s.center]}>
        <StatusBar style="dark" />
        <Text style={s.blockTitle}>This screening was not accepted</Text>
        <Text style={s.blockText}>{info.message}</Text>
        <Text style={s.blockText}>The answers are kept on this phone, not discarded.</Text>
        <TouchableOpacity style={s.secondary} onPress={() => navigation.navigate('Home')}>
          <Text style={s.secondaryText}>Back to Home</Text>
        </TouchableOpacity>
      </SafeAreaView>
    );
  }

  const offline = phase === 'offline';
  const res = offline ? local?.result : server?.results?.[0];
  const tier = offline ? local?.tier : server?.primary_tier;
  const config = tier && riskConfig[tier] ? riskConfig[tier] : null;
  const referral = server?.referrals?.[0] || null;
  const escalated = !!(res && (res.deterioration_changed || res.deterioration?.changed));
  const det = offline ? res?.deterioration : null;
  const detSummary = offline ? det?.summary : res?.deterioration_summary;

  return (
    <SafeAreaView style={s.root}>
      <StatusBar style="dark" />
      <ScrollView contentContainerStyle={s.scroll} showsVerticalScrollIndicator={false}>
        {offline && (
          <View style={s.banner}>
            <Text style={s.bannerText}>
              📵 No connection. {config ? 'Scored on this phone with the same rules.' : 'No level could be calculated on this phone.'}{' '}
              {info.queued
                ? 'The whole screening is saved and will be sent when you are back online. The server may return a higher level (it also compares with the last visit).'
                : 'Could not save it for sending — screen this miner again once you have a connection.'}
            </Text>
          </View>
        )}

        {config ? (
          <View style={[s.riskCard, { borderColor: config.colour, backgroundColor: config.background }]}>
            <Text style={s.riskEmoji}>{config.emoji}</Text>
            <Text style={[s.riskLabel, { color: config.colour }]}>{config.label}</Text>
            {config.urgency && (
              <View style={[s.pill, { borderColor: config.colour }]}>
                <Text style={[s.pillText, { color: config.colour }]}>⏱ Refer within {config.urgency}</Text>
              </View>
            )}
            <Text style={s.provisional}>
              {offline ? 'Provisional · offline' : `Confirmed by the server${server?.replayed ? ' · already recorded' : ''}`}
            </Text>
          </View>
        ) : (
          <View style={[s.riskCard, { borderColor: light.border }]}>
            <Text style={s.riskLabel}>No level yet</Text>
            <Text style={s.provisional}>The answers are saved. The level appears once you sync.</Text>
          </View>
        )}

        <View style={s.card}>
          <Text style={s.eyebrow}>MINER</Text>
          <Text style={s.name}>{miner.name}</Text>
          <Text style={s.sub}>{miner.mine_site} · {miner.phone}</Text>
          {!!info.participant_code && (
            <View style={s.codeBox}>
              <Text style={s.codeLabel}>CARD CODE — give this to the worker</Text>
              <Text style={s.code}>{info.participant_code}</Text>
            </View>
          )}
        </View>

        {escalated && (
          <View style={[s.card, s.warnCard]}>
            <Text style={s.eyebrow}>SINCE LAST SCREENING</Text>
            <Text style={s.warnText}>
              ⚠ Level raised from {res.scored_tier} to {res.tier}{' '}
              because the worker is worse than at the last screening.
            </Text>
            {!!detSummary && <Text style={s.detail}>{detSummary}</Text>}
          </View>
        )}
        {!escalated && res && !offline && res.deterioration_compared && (
          <View style={s.card}>
            <Text style={s.eyebrow}>SINCE LAST SCREENING</Text>
            <Text style={s.detail}>✓ No worsening compared with the previous screening.</Text>
          </View>
        )}
        {server && server.longitudinal_linked === false && (
          <View style={s.card}>
            <Text style={s.detail}>
              The worker declined a longitudinal record, so this screening was not compared with earlier ones.
            </Text>
          </View>
        )}

        {res && (
          <View style={s.card}>
            <Text style={s.eyebrow}>HOW THIS WAS DECIDED</Text>
            <Text style={s.detail}>
              Instrument {res.instrument_code || instrument_code} v{res.instrument_version || local?.version}
              {' · '}deterministic rules{' · '}no AI in this step
            </Text>
            {!!res.tier_rule_label && <Text style={s.detail}>Rule: {res.tier_rule_label}</Text>}
            {res.override_fired && (
              <Text style={s.detail}>
                A safety rule raised the level ({(res.override_rule_codes || []).join(', ')}).
              </Text>
            )}
          </View>
        )}

        <View style={s.card}>
          <Text style={s.detail}>
            Advice wording for this result is pending clinical approval, so none is shown here.
            The level, the rule and the referral above are the result.
          </Text>
        </View>

        {referral && (
          <TouchableOpacity
            style={[s.refer, { backgroundColor: config?.colour || colours.refer }]}
            onPress={() => navigation.navigate('Referral', {
              miner,
              result: {
                v2: true,
                tier: referral.tier || tier,
                referral_code: referral.referral_code,
                facility_name: referral.facility,
                deadline: referral.deadline,
              },
            })}
            activeOpacity={0.88}
          >
            <Text style={s.referText}>VIEW REFERRAL · {referral.referral_code}</Text>
            <Text style={s.referSub}>{referral.facility}</Text>
          </TouchableOpacity>
        )}

        <TouchableOpacity style={s.done} onPress={() => navigation.navigate('Home')} activeOpacity={0.75}>
          <Text style={s.doneText}>← Screen Next Miner</Text>
        </TouchableOpacity>
        <View style={{ height: spacing.xxl }} />
      </ScrollView>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: light.bg },
  center: { alignItems: 'center', justifyContent: 'center', padding: spacing.xl, gap: spacing.md },
  loadTitle: { fontSize: typography.title, fontWeight: typography.black, color: light.textDark, marginTop: spacing.lg },
  loadSub: { fontSize: typography.caption, color: light.textMuted },
  blockTitle: { fontSize: typography.subtitle, fontWeight: typography.bold, color: light.textDark, textAlign: 'center' },
  blockText: { fontSize: typography.body, color: light.textMuted, textAlign: 'center', lineHeight: 21 },
  secondary: {
    marginTop: spacing.md, paddingHorizontal: spacing.xl, paddingVertical: spacing.md,
    borderRadius: radius.md, borderWidth: 1.5, borderColor: light.accentStart,
  },
  secondaryText: { color: light.accentStart, fontWeight: typography.bold },
  scroll: { paddingHorizontal: spacing.xl, paddingTop: spacing.lg },
  banner: {
    backgroundColor: 'rgba(255,184,0,0.15)', borderRadius: radius.md, borderWidth: 1,
    borderColor: colours.watch, padding: spacing.md, marginBottom: spacing.lg,
  },
  bannerText: { fontSize: typography.caption, color: '#8A6100', lineHeight: 18 },
  riskCard: { borderRadius: radius.xl, borderWidth: 2, padding: spacing.xxl, alignItems: 'center', marginBottom: spacing.lg },
  riskEmoji: { fontSize: 52, marginBottom: spacing.md },
  riskLabel: { fontSize: 30, fontWeight: typography.black, letterSpacing: -0.5, textAlign: 'center', color: light.textDark },
  pill: { marginTop: spacing.lg, borderRadius: radius.pill, borderWidth: 1.5, paddingHorizontal: spacing.lg, paddingVertical: spacing.sm },
  pillText: { fontSize: typography.caption, fontWeight: typography.bold },
  provisional: { fontSize: typography.tiny, color: light.textMuted, marginTop: spacing.md, textAlign: 'center' },
  card: { backgroundColor: light.surface, borderRadius: radius.md, borderWidth: 1, borderColor: light.border, padding: spacing.lg, marginBottom: spacing.lg },
  warnCard: { borderColor: colours.watch, borderLeftWidth: 4 },
  eyebrow: { fontSize: typography.micro, color: light.accentStart, fontWeight: typography.bold, letterSpacing: 2, marginBottom: spacing.xs },
  name: { fontSize: typography.subtitle, fontWeight: typography.black, color: light.textDark },
  sub: { fontSize: typography.caption, color: light.textMuted, marginTop: spacing.xs },
  codeBox: { marginTop: spacing.md, backgroundColor: 'rgba(47,127,239,0.08)', borderRadius: radius.md, padding: spacing.md, alignItems: 'center' },
  codeLabel: { fontSize: typography.micro, color: light.accentStart, fontWeight: typography.bold, letterSpacing: 1 },
  code: { fontSize: 28, fontWeight: typography.black, color: light.textDark, letterSpacing: 4, marginTop: spacing.xs },
  warnText: { fontSize: typography.body, fontWeight: typography.semibold, color: '#8A6100', lineHeight: 21 },
  detail: { fontSize: typography.caption, color: light.textBody, lineHeight: 19, marginTop: spacing.xs },
  refer: { borderRadius: radius.lg, padding: spacing.xl, alignItems: 'center', marginBottom: spacing.lg },
  referText: { fontSize: typography.body, fontWeight: typography.black, color: colours.white, letterSpacing: 0.5 },
  referSub: { fontSize: typography.caption, color: 'rgba(255,255,255,0.85)', marginTop: spacing.xs },
  done: { backgroundColor: light.surface, borderRadius: radius.lg, padding: spacing.xl, alignItems: 'center', borderWidth: 1.5, borderColor: light.border },
  doneText: { fontSize: typography.body, fontWeight: typography.bold, color: light.textBody },
});
