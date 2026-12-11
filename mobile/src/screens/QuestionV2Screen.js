import {
  StyleSheet, Text, View, TouchableOpacity, ScrollView, ActivityIndicator,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useEffect, useMemo, useRef, useState } from 'react';
import * as Crypto from 'expo-crypto';
import { StatusBar } from 'expo-status-bar';
import { colours, light, typography, spacing, radius } from '../theme';
import { getInstrument, renderableQuestions, humaniseValue } from '../services/v2';

// The questions, from the active instrument — not from the app. Nothing here
// knows a question code, an option or a score. When the server has no approved
// wording for a question, the screen shows the Clinical Lead's descriptor with
// a plain caption, and never the code (docs/NOTE_FOR_TAKUDZWA_APP_V2.md §1).

export default function QuestionV2Screen({ navigation, route }) {
  const { miner, consent } = route.params;
  const [load, setLoad] = useState({ loading: true });
  const [current, setCurrent] = useState(0);
  const [answers, setAnswers] = useState({});
  const [selected, setSelected] = useState(null);

  // Generated now, when the screening starts — not when it is submitted — so
  // every retry of this screening carries the same id (idempotent replay).
  const sessionUuid = useRef(Crypto.randomUUID());
  const startedAt = useRef(new Date().toISOString());

  const fetchInstrument = async () => {
    setLoad({ loading: true });
    try {
      const { data, fromCache } = await getInstrument('en');
      setLoad({ loading: false, active: data, fromCache });
    } catch (e) {
      setLoad({ loading: false, error: e.message || 'Could not load the questions.' });
    }
  };
  useEffect(() => { fetchInstrument(); }, []);

  const questions = useMemo(
    () => (load.active ? renderableQuestions(load.active) : []),
    [load.active]
  );

  if (load.loading) {
    return (
      <SafeAreaView style={[s.root, s.center]}>
        <ActivityIndicator size="large" color={light.accentStart} />
      </SafeAreaView>
    );
  }
  if (load.error || questions.length === 0) {
    return (
      <SafeAreaView style={[s.root, s.center]}>
        <Text style={s.blockTitle}>Questions are not available</Text>
        <Text style={s.blockText}>
          {load.error || 'The server returned no questions.'} The questions load from the server the first
          time; connect once, then try again.
        </Text>
        <TouchableOpacity style={s.secondary} onPress={fetchInstrument}>
          <Text style={s.secondaryText}>Try again</Text>
        </TouchableOpacity>
      </SafeAreaView>
    );
  }

  const q = questions[current];
  const last = current === questions.length - 1;
  const wordingPending = !q.text || q.options.some((o) => !o.label);

  const next = () => {
    if (selected === null) return;
    const merged = { ...answers, [q.code]: selected };
    if (!last) {
      setAnswers(merged);
      setCurrent((c) => c + 1);
      setSelected(merged[questions[current + 1].code] ?? null);
      return;
    }
    navigation.navigate('ResultV2', {
      miner,
      consent,
      answers: merged,
      client_session_uuid: sessionUuid.current,
      started_at: startedAt.current,
      instrument_code: load.active.code,
    });
  };

  const back = () => {
    if (current === 0) return navigation.goBack();
    const prev = questions[current - 1].code;
    setCurrent((c) => c - 1);
    setSelected(answers[prev] ?? null);
  };

  return (
    <SafeAreaView style={s.root}>
      <StatusBar style="dark" />
      <View style={s.header}>
        <TouchableOpacity onPress={back} style={s.backBtn}><Text style={s.backArrow}>←</Text></TouchableOpacity>
        <View style={{ flex: 1 }}>
          <Text style={s.name}>{miner.name}</Text>
          <Text style={s.sub}>{miner.mine_site}</Text>
        </View>
        <View style={s.stepBadge}><Text style={s.stepText}>{current + 1} / {questions.length}</Text></View>
      </View>
      <View style={s.track}><View style={[s.fill, { width: `${((current + 1) / questions.length) * 100}%` }]} /></View>

      <ScrollView contentContainerStyle={s.scroll} showsVerticalScrollIndicator={false}>
        <Text style={s.qNumber}>QUESTION {current + 1} OF {questions.length}</Text>
        {q.text ? (
          <Text style={s.qText}>{q.text}</Text>
        ) : (
          <>
            <Text style={s.qText}>{q.clinicalLabel || 'Question wording not available'}</Text>
          </>
        )}
        {wordingPending && (
          <View style={s.pending}>
            <Text style={s.pendingText}>
              Patient wording is pending approval. This is the clinical descriptor, for the health worker to put in their own words.
            </Text>
          </View>
        )}

        <View style={s.answers}>
          {q.options.map((o) => {
            const on = selected === o.value;
            return (
              <TouchableOpacity
                key={o.value}
                style={[s.card, on && s.cardOn]}
                onPress={() => setSelected(o.value)}
                activeOpacity={0.75}
              >
                <View style={[s.radio, on && s.radioOn]}>{on && <View style={s.radioDot} />}</View>
                <Text style={[s.label, on && s.labelOn]}>{o.label || humaniseValue(o.value)}</Text>
                {on && <View style={s.tick}><Text style={s.tickText}>✓</Text></View>}
              </TouchableOpacity>
            );
          })}
        </View>

        <TouchableOpacity
          style={[s.cta, selected === null && s.ctaOff]}
          disabled={selected === null}
          onPress={next}
          activeOpacity={0.88}
        >
          <Text style={s.ctaText}>{last ? 'SUBMIT SCREENING' : 'NEXT QUESTION'}</Text>
        </TouchableOpacity>
        <View style={{ height: spacing.xxl }} />
      </ScrollView>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: light.bg },
  center: { alignItems: 'center', justifyContent: 'center', padding: spacing.xl, gap: spacing.md },
  blockTitle: { fontSize: typography.subtitle, fontWeight: typography.bold, color: light.textDark, textAlign: 'center' },
  blockText: { fontSize: typography.body, color: light.textMuted, textAlign: 'center', lineHeight: 21 },
  secondary: {
    marginTop: spacing.md, paddingHorizontal: spacing.xl, paddingVertical: spacing.md,
    borderRadius: radius.md, borderWidth: 1.5, borderColor: light.accentStart,
  },
  secondaryText: { color: light.accentStart, fontWeight: typography.bold },
  header: { flexDirection: 'row', alignItems: 'center', gap: spacing.md, paddingHorizontal: spacing.xl, paddingVertical: spacing.md },
  backBtn: {
    width: 36, height: 36, borderRadius: radius.sm, backgroundColor: light.surface,
    alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: light.accentStart,
  },
  backArrow: { fontSize: 18, color: light.accentStart },
  name: { fontSize: typography.caption, fontWeight: typography.bold, color: light.textDark },
  sub: { fontSize: typography.micro, color: light.textMuted, marginTop: 1 },
  stepBadge: {
    backgroundColor: 'rgba(47,127,239,0.12)', borderRadius: radius.pill,
    paddingHorizontal: spacing.md, paddingVertical: spacing.xs, borderWidth: 1, borderColor: light.accentStart,
  },
  stepText: { fontSize: typography.tiny, color: light.accentStart, fontWeight: typography.bold },
  track: { height: 4, backgroundColor: light.border, marginHorizontal: spacing.xl, borderRadius: radius.pill, marginBottom: spacing.lg },
  fill: { height: 4, backgroundColor: light.accentStart, borderRadius: radius.pill },
  scroll: { paddingHorizontal: spacing.xl, paddingTop: spacing.sm },
  qNumber: { fontSize: typography.micro, fontWeight: typography.bold, color: light.accentStart, letterSpacing: 2, marginBottom: spacing.md },
  qText: { fontSize: 22, fontWeight: typography.black, color: light.textDark, lineHeight: 30, letterSpacing: -0.3, marginBottom: spacing.md },
  pending: {
    backgroundColor: 'rgba(255,184,0,0.15)', borderRadius: radius.md, borderWidth: 1,
    borderColor: colours.watch, padding: spacing.md, marginBottom: spacing.md,
  },
  pendingText: { fontSize: typography.tiny, color: '#8A6100', lineHeight: 16 },
  answers: { gap: spacing.md, marginTop: spacing.sm, marginBottom: spacing.xl },
  card: {
    flexDirection: 'row', alignItems: 'center', backgroundColor: light.surface,
    borderRadius: radius.md, borderWidth: 1.5, borderColor: light.border, padding: spacing.lg, gap: spacing.md,
  },
  cardOn: { borderColor: light.accentStart, backgroundColor: 'rgba(47,127,239,0.08)' },
  radio: { width: 22, height: 22, borderRadius: 11, borderWidth: 2, borderColor: light.textMuted, alignItems: 'center', justifyContent: 'center' },
  radioOn: { borderColor: light.accentStart },
  radioDot: { width: 11, height: 11, borderRadius: 6, backgroundColor: light.accentStart },
  label: { flex: 1, fontSize: typography.body, fontWeight: typography.semibold, color: light.textBody, textTransform: 'none' },
  labelOn: { color: light.textDark },
  tick: { width: 26, height: 26, borderRadius: 13, backgroundColor: light.accentStart, alignItems: 'center', justifyContent: 'center' },
  tickText: { fontSize: 13, color: colours.white, fontWeight: typography.bold },
  cta: {
    backgroundColor: light.accentStart, borderRadius: radius.lg, padding: spacing.xl,
    alignItems: 'center', borderWidth: 2, borderColor: light.accentEnd,
  },
  ctaOff: { opacity: 0.4 },
  ctaText: { color: colours.white, fontWeight: typography.black, letterSpacing: 0.5, fontSize: typography.body },
});
