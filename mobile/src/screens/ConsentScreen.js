import {
  StyleSheet, Text, View, TouchableOpacity, ScrollView, Switch, ActivityIndicator,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useCallback, useEffect, useState } from 'react';
import { StatusBar } from 'expo-status-bar';
import { colours, light, typography, spacing, radius } from '../theme';
import { getConsentBundle, getInstrument } from '../services/v2';

// Consent, rendered from the server's definition — the permissions, the
// approved text version and its wording all come from the API, because a
// consent screen that drifts from what is recorded asks a worker to agree to
// something else (docs/API_CONTRACT.md, Consent).
//
// If no consent text is approved the screen stops. Nobody is asked to agree to
// unreviewed wording, and there is deliberately no way past it.

const REQUIRED = 'screening_and_referral';

const titleCase = (code) =>
  code.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

export default function ConsentScreen({ navigation, route }) {
  const { miner } = route.params;
  const [state, setState] = useState({ loading: true });
  const [decisions, setDecisions] = useState({});

  const load = useCallback(async () => {
    setState({ loading: true });
    try {
      const [{ bundle, fromCache }] = await Promise.all([
        getConsentBundle('en'),
        // Warm the instrument cache while the worker reads consent, so the
        // questions can open even if the signal drops after this screen.
        getInstrument('en').catch(() => null),
      ]);
      const grantable = bundle.permissions.filter((p) => !p.future_phase);
      // Absence is not consent: every permission starts as an explicit "no".
      setDecisions(Object.fromEntries(grantable.map((p) => [p.code, false])));
      setState({ loading: false, bundle, fromCache });
    } catch (e) {
      setState({ loading: false, error: e.message || 'Could not reach the server.' });
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const { bundle } = state;
  const approved = !!(bundle?.textMeta && bundle?.wording);
  const canContinue = approved && decisions[REQUIRED] === true;

  const next = () => {
    navigation.navigate('QuestionV2', {
      miner,
      consent: {
        consent_text_id: bundle.textMeta.consent_text_id,
        consent_text_version: bundle.textMeta.version,
        decisions,
      },
    });
  };

  return (
    <SafeAreaView style={s.root}>
      <StatusBar style="dark" />
      <View style={s.header}>
        <TouchableOpacity onPress={() => navigation.goBack()} style={s.backBtn}>
          <Text style={s.backArrow}>←</Text>
        </TouchableOpacity>
        <View style={{ flex: 1 }}>
          <Text style={s.title}>Consent</Text>
          <Text style={s.sub}>{miner.name}</Text>
        </View>
        <View style={s.stepBadge}><Text style={s.stepText}>Step 2 of 3</Text></View>
      </View>

      {state.loading && (
        <View style={s.center}><ActivityIndicator size="large" color={light.accentStart} /></View>
      )}

      {!state.loading && state.error && (
        <View style={s.center}>
          <Text style={s.blockTitle}>Could not load consent</Text>
          <Text style={s.blockText}>{state.error}</Text>
          <Text style={s.blockText}>
            Consent needs the server the first time. Connect, then try again.
          </Text>
          <TouchableOpacity style={s.secondary} onPress={load}>
            <Text style={s.secondaryText}>Try again</Text>
          </TouchableOpacity>
        </View>
      )}

      {!state.loading && !state.error && !approved && (
        <View style={s.center}>
          <Text style={s.blockTitle}>Consent wording is not approved yet</Text>
          <Text style={s.blockText}>
            This server has no approved consent text, so no one can be asked to agree.
            Screening cannot start until the Clinical Lead approves it.
          </Text>
          <TouchableOpacity style={s.secondary} onPress={load}>
            <Text style={s.secondaryText}>Check again</Text>
          </TouchableOpacity>
        </View>
      )}

      {!state.loading && !state.error && approved && (
        <ScrollView contentContainerStyle={s.scroll} showsVerticalScrollIndicator={false}>
          <Text style={s.eyebrow}>READ ALOUD TO THE WORKER</Text>
          <View style={s.textCard}>
            <Text style={s.consentText}>{bundle.wording.text}</Text>
            <Text style={s.version}>
              Consent text {bundle.textMeta.code} v{bundle.textMeta.version}
              {bundle.wording.language !== 'en' ? ` · served in ${bundle.wording.language}` : ''}
            </Text>
          </View>

          <Text style={s.eyebrow}>WHAT THE WORKER AGREES TO</Text>
          {bundle.permissions.filter((p) => !p.future_phase).map((p) => (
            <View key={p.code} style={s.permRow}>
              <View style={{ flex: 1 }}>
                <Text style={s.permName}>
                  {titleCase(p.code)}{p.required_to_screen ? '  · required' : ''}
                </Text>
                <Text style={s.permScope}>{p.scope}</Text>
              </View>
              <Switch
                value={decisions[p.code] === true}
                onValueChange={(v) => setDecisions((d) => ({ ...d, [p.code]: v }))}
                trackColor={{ true: light.accentStart }}
              />
            </View>
          ))}
          <Text style={s.hint}>
            Anything left off is recorded as "asked and declined". Only the first is needed to screen.
          </Text>

          {!canContinue && (
            <Text style={s.needed}>Screening needs the worker to agree to "Screening and referral".</Text>
          )}
          <TouchableOpacity
            style={[s.cta, !canContinue && s.ctaOff]}
            disabled={!canContinue}
            onPress={next}
            activeOpacity={0.88}
          >
            <Text style={s.ctaText}>RECORD CONSENT AND START QUESTIONS</Text>
          </TouchableOpacity>
          <View style={{ height: spacing.xxl }} />
        </ScrollView>
      )}
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: light.bg },
  header: {
    flexDirection: 'row', alignItems: 'center', gap: spacing.md,
    paddingHorizontal: spacing.xl, paddingVertical: spacing.md,
    borderBottomWidth: 0.5, borderBottomColor: light.border,
  },
  backBtn: {
    width: 36, height: 36, borderRadius: radius.sm, backgroundColor: light.surface,
    alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: light.accentStart,
  },
  backArrow: { fontSize: 18, color: light.accentStart },
  title: { fontSize: typography.subtitle, fontWeight: typography.bold, color: light.textDark },
  sub: { fontSize: typography.micro, color: light.textMuted, marginTop: 1 },
  stepBadge: {
    backgroundColor: 'rgba(47,127,239,0.12)', borderRadius: radius.pill,
    paddingHorizontal: spacing.md, paddingVertical: spacing.xs,
    borderWidth: 1, borderColor: light.accentStart,
  },
  stepText: { fontSize: typography.tiny, color: light.accentStart, fontWeight: typography.bold },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: spacing.xl, gap: spacing.md },
  blockTitle: { fontSize: typography.subtitle, fontWeight: typography.bold, color: light.textDark, textAlign: 'center' },
  blockText: { fontSize: typography.body, color: light.textMuted, textAlign: 'center', lineHeight: 21 },
  secondary: {
    marginTop: spacing.md, paddingHorizontal: spacing.xl, paddingVertical: spacing.md,
    borderRadius: radius.md, borderWidth: 1.5, borderColor: light.accentStart,
  },
  secondaryText: { color: light.accentStart, fontWeight: typography.bold },
  scroll: { padding: spacing.xl },
  eyebrow: {
    fontSize: typography.micro, fontWeight: typography.bold, color: light.accentStart,
    letterSpacing: 2, marginBottom: spacing.sm, marginTop: spacing.md,
  },
  textCard: {
    backgroundColor: light.surface, borderRadius: radius.md, borderWidth: 1,
    borderColor: light.border, padding: spacing.lg,
  },
  consentText: { fontSize: typography.body, color: light.textDark, lineHeight: 24 },
  version: { fontSize: typography.tiny, color: light.textMuted, marginTop: spacing.md },
  permRow: {
    flexDirection: 'row', alignItems: 'center', gap: spacing.md,
    backgroundColor: light.surface, borderRadius: radius.md, borderWidth: 1,
    borderColor: light.border, padding: spacing.lg, marginBottom: spacing.sm,
  },
  permName: { fontSize: typography.body, fontWeight: typography.semibold, color: light.textDark },
  permScope: { fontSize: typography.tiny, color: light.textMuted, marginTop: 2, lineHeight: 16 },
  hint: { fontSize: typography.tiny, color: light.textMuted, marginTop: spacing.sm },
  needed: { fontSize: typography.caption, color: colours.refer, marginTop: spacing.lg, fontWeight: typography.semibold },
  cta: {
    marginTop: spacing.lg, backgroundColor: light.accentStart, borderRadius: radius.lg,
    padding: spacing.xl, alignItems: 'center', borderWidth: 2, borderColor: light.accentEnd,
  },
  ctaOff: { opacity: 0.4 },
  ctaText: { color: colours.white, fontWeight: typography.black, letterSpacing: 0.5, fontSize: typography.body },
});
