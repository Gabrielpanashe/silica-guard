import {
  StyleSheet, Text, View, TouchableOpacity,
  ScrollView,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { colours, light, typography, spacing, radius, riskConfig } from '../theme';
import { notifyReferralEmail } from '../services/api';
import PhotoHeader from '../components/PhotoHeader';

// Pretty-prints the real deadline the backend computed
// (referral_cascade.py — 48h for RED, 14 days for ORANGE), e.g.
// "2026-08-24 07:15:55" -> "Monday, 24 August 2026". Falls back to the raw
// string if it doesn't parse — real-but-ugly beats a silently blank field.
const formatDeadlineDisplay = (raw) => {
  if (!raw) return null;
  const parsed = new Date(raw.replace(' ', 'T'));
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleDateString('en-GB', {
    weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  });
};

export default function ReferralScreen({ navigation, route }) {
  const { miner, result } = route.params;
  const config = riskConfig[result.tier] || riskConfig.RED;
  const isRed  = result.tier === 'RED';

  // Real values from POST /api/screen's response (22 August — previously
  // fabricated client-side: a fake SG-####-##### id, a hardcoded "Kwekwe
  // District Hospital", and a locally-recomputed deadline that could drift
  // from what the backend actually set). null only if this screening never
  // reached the real backend (a still-offline provisional result) — the
  // referral will exist once services/offlineQueue.js syncs it, just not
  // yet, so this shows an honest "not yet synced" state instead of a fake
  // code nobody could ever look up.
  const referralCode  = result.referral_code || null;
  const facilityName  = result.facility_name || 'Not yet matched — will confirm once synced';
  const deadlineDisplay = formatDeadlineDisplay(result.deadline);

  // Fires the moment this card is generated — a real, live email send tied
  // to this exact screen mount (12 August), not just the automatic one
  // that already happened at screening time server-side (which still
  // fires too, independently — see services/referrals.
  // create_referral_and_notify). This also replaces the old unverified
  // "SilicaGuard automatically pre-alerts..." banner text with an actual
  // confirmed-or-not status, closing a real gap: this screen previously
  // made zero network calls of its own.
  // 'recorded' is the v2 case: the v2 pipeline records the referral and the
  // server queues the hospital alert itself; this phone has no call that can
  // confirm it was sent, so it says exactly that and nothing more.
  const [emailStatus, setEmailStatus] = useState(result.v2 ? 'recorded' : 'sending'); // sending | sent | failed | recorded

  useEffect(() => {
    if (result.v2) return undefined;
    let cancelled = false;
    notifyReferralEmail(miner.phone)
      .then((r) => { if (!cancelled) setEmailStatus(r.sent ? 'sent' : 'failed'); })
      .catch(() => { if (!cancelled) setEmailStatus('failed'); });
    return () => { cancelled = true; };
  }, [miner.phone]);

  return (
    <SafeAreaView style={s.root}>
      <StatusBar style="dark" />

      {/* ── HEADER — reuses Landing's outreach photo (16 August), see
          components/PhotoHeader.js ── */}
      <PhotoHeader
        title="Referral Card"
        shonaTitle="Kadhi Rekutumwa Chipatara"
        onBack={() => navigation.goBack()}
      />

      <ScrollView
        contentContainerStyle={s.scroll}
        showsVerticalScrollIndicator={false}
      >

        {/* ── PRE-ALERT CONFIRMATION ──
            Live status now (12 August) — this screen calls
            POST /api/referrals/notify-email on mount and reflects the real
            result, instead of an unverified claim with zero network call
            behind it. The SMS pre-alert + first email both already fired
            automatically at screening time regardless of this screen; this
            is a second, visible, on-demand confirmation. */}
        <View style={[s.alertBanner, { borderColor: config.colour, backgroundColor: config.background }]}>
          <Text style={s.alertIcon}>
            {emailStatus === 'sending' ? '⏳' : emailStatus === 'sent' ? '📧' : emailStatus === 'recorded' ? '📋' : '⚠️'}
          </Text>
          <View style={s.alertText}>
            <Text style={[s.alertTitle, { color: config.colour }]}>
              {emailStatus === 'sending' ? 'Notifying hospital…'
                : emailStatus === 'sent' ? 'Hospital Notified by Email'
                : emailStatus === 'recorded' ? 'Referral Recorded'
                : 'Email Notification Failed'}
            </Text>
            <Text style={s.alertSub}>
              {emailStatus === 'sending'
                ? 'Sending referral details to the hospital now…'
                : emailStatus === 'sent'
                ? `A referral alert email was just sent for ${miner.name}.`
                : emailStatus === 'recorded'
                ? 'The server queues the hospital alert and retries until it is sent. This phone cannot confirm delivery — the dashboard shows its status.'
                : 'Could not confirm the email send — the hospital was still pre-alerted by SMS at screening time.'}
            </Text>
          </View>
        </View>

        {/* ── REFERRAL CARD ── */}
        <View style={[s.referralCard, { borderColor: config.colour }]}>

          {/* Card header */}
          <View style={[s.cardHeader, { backgroundColor: config.colour }]}>
            <View style={s.cardHeaderLeft}>
              <Text style={s.cardHeaderLabel}>SILICAGUARD REFERRAL</Text>
              <Text style={s.cardHeaderId}>{referralCode || 'Syncing…'}</Text>
            </View>
            <Text style={s.cardHeaderEmoji}>{config.emoji}</Text>
          </View>

          {/* Risk level */}
          <View style={[s.riskBanner, { backgroundColor: config.background }]}>
            <Text style={[s.riskLabel, { color: config.colour }]}>{config.label}</Text>
            <Text style={[s.riskShona, { color: config.colour }]}>{config.shona}</Text>
          </View>

          {/* Miner details */}
          <View style={s.cardSection}>
            <Text style={s.cardSectionLabel}>PATIENT</Text>
            <Text style={s.cardValue}>{miner.name}</Text>
            <Text style={s.cardMeta}>{miner.phone} · {miner.mine_site}</Text>
          </View>

          <View style={s.cardDivider} />

          {/* Facility */}
          <View style={s.cardSection}>
            <Text style={s.cardSectionLabel}>REFER TO</Text>
            <Text style={s.cardValue}>{facilityName}</Text>
          </View>

          <View style={s.cardDivider} />

          {/* Deadline */}
          <View style={[s.deadlineRow, { backgroundColor: isRed ? 'rgba(255,59,59,0.1)' : 'rgba(255,140,0,0.1)' }]}>
            <Text style={s.deadlineIcon}>⏱</Text>
            <View>
              <Text style={[s.deadlineLabel, { color: config.colour }]}>
                {isRed ? 'ATTEND WITHIN 48 HOURS' : 'ATTEND WITHIN 14 DAYS'}
              </Text>
              <Text style={s.deadlineDate}>
                {deadlineDisplay ? `By ${deadlineDisplay}` : 'Deadline confirms once synced'}
              </Text>
            </View>
          </View>

          <View style={s.cardDivider} />

          {/* Clinical note */}
          <View style={s.cardSection}>
            <Text style={s.cardSectionLabel}>CLINICAL NOTE</Text>
            <Text style={s.cardNote}>{result.explanation_english}</Text>
          </View>

          <View style={s.cardDivider} />

          {/* Date issued */}
          <View style={s.cardFooter}>
            <Text style={s.cardFooterText}>
              Issued: {new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })}
            </Text>
            <Text style={s.cardFooterText}>SilicaGuard · Cimas Healthathon 3.0</Text>
          </View>
        </View>

        {/* ── INSTRUCTIONS FOR VHW ── */}
        <View style={s.instructionsCard}>
          <Text style={s.instructionsTitle}>📋  Instructions for Health Worker</Text>
          <View style={s.instructionsList}>
            {[
              'Hand this referral card to the miner — they must keep it.',
              'Explain the risk level and urgency in Shona.',
              `Tell the miner to attend ${facilityName} by ${isRed ? 'tomorrow' : 'within 14 days'}.`,
              'Record the miner\'s phone number so you can follow up if they don\'t attend.',
              'The hospital has already received a digital pre-alert.',
            ].map((step, i) => (
              <View key={i} style={s.instructionRow}>
                <View style={s.instructionNum}>
                  <Text style={s.instructionNumText}>{i + 1}</Text>
                </View>
                <Text style={s.instructionText}>{step}</Text>
              </View>
            ))}
          </View>
        </View>

        {/* ── SHONA SCRIPT FOR VHW ── */}
        <View style={s.shonaCard}>
          <Text style={s.shonaTitle}>🗣  Say this to the miner (Shona)</Text>
          <Text style={s.shonaScript}>
            "{miner.name}, maongororo ako aratidza kuti {config.shona.toLowerCase()}. {result.explanation_shona} {isRed ? 'Enda kuchipatara nhasi kana mangwana.' : 'Enda kuchipatara mumazuva gumi nemana.'} {facilityName} — vane ruzivo rwako."
          </Text>
        </View>

        {/* ── ACTIONS ── */}
        <View style={s.actionsRow}>
          <TouchableOpacity
            style={s.actionBtn}
            onPress={() => navigation.navigate('Home')}
            activeOpacity={0.75}
          >
            <Text style={s.actionBtnText}>🏠  Home</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={[s.actionBtn, s.actionBtnPrimary]}
            onPress={() => {
              // Navigate back to intake for next miner
              navigation.navigate('Intake');
            }}
            activeOpacity={0.88}
          >
            <Text style={[s.actionBtnText, s.actionBtnTextPrimary]}>
              + Screen Next Miner
            </Text>
          </TouchableOpacity>
        </View>

        <View style={{ height: spacing.xxl }} />
      </ScrollView>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: light.bg },
  // Header row/back-button/title styles moved into components/PhotoHeader.js
  // (16 August) — this screen's header is that component now.

  scroll: { paddingHorizontal: spacing.xl, paddingTop: spacing.lg },

  // Pre-alert banner — tier-tinted background/border, unchanged (still
  // reads correctly on a light page background).
  alertBanner: {
    flexDirection: 'row', alignItems: 'center', gap: spacing.md,
    borderRadius: radius.md, borderWidth: 1.5,
    padding: spacing.lg, marginBottom: spacing.lg,
  },
  alertIcon: { fontSize: 24 },
  alertText: { flex: 1 },
  alertTitle: { fontSize: typography.caption, fontWeight: typography.black },
  alertSub: { fontSize: typography.tiny, color: light.textMuted, marginTop: 2 },

  // Referral card
  referralCard: {
    backgroundColor: light.surface, borderRadius: radius.lg,
    borderWidth: 2, overflow: 'hidden', marginBottom: spacing.lg,
  },
  cardHeader: {
    flexDirection: 'row', alignItems: 'center',
    justifyContent: 'space-between',
    padding: spacing.lg,
  },
  // Header/risk-banner text sits on the tier's own saturated colour fill
  // (config.colour/config.background), not the page surface — stays
  // white-based regardless of theme, same as before.
  cardHeaderLeft: { flex: 1 },
  cardHeaderLabel: { fontSize: typography.micro, color: 'rgba(255,255,255,0.8)', fontWeight: typography.bold, letterSpacing: 1 },
  cardHeaderId: { fontSize: typography.subtitle, fontWeight: typography.black, color: colours.white, marginTop: 2 },
  cardHeaderEmoji: { fontSize: 32 },

  riskBanner: { paddingHorizontal: spacing.lg, paddingVertical: spacing.md },
  riskLabel: { fontSize: 22, fontWeight: typography.black, letterSpacing: -0.3 },
  riskShona: { fontSize: typography.caption, fontStyle: 'italic', marginTop: 2 },

  cardSection: { paddingHorizontal: spacing.lg, paddingVertical: spacing.md },
  cardSectionLabel: { fontSize: typography.micro, color: light.accentStart, fontWeight: typography.bold, letterSpacing: 2, marginBottom: spacing.xs },
  cardValue: { fontSize: typography.subtitle, fontWeight: typography.bold, color: light.textDark },
  cardMeta: { fontSize: typography.caption, color: light.textMuted, marginTop: 2 },
  cardDivider: { height: 0.5, backgroundColor: light.border, marginHorizontal: spacing.lg },

  deadlineRow: {
    flexDirection: 'row', alignItems: 'center', gap: spacing.md,
    paddingHorizontal: spacing.lg, paddingVertical: spacing.md,
  },
  deadlineIcon: { fontSize: 20 },
  deadlineLabel: { fontSize: typography.caption, fontWeight: typography.black, letterSpacing: 0.5 },
  deadlineDate: { fontSize: typography.caption, color: light.textMuted, marginTop: 2 },

  cardNote: { fontSize: typography.caption, color: light.textBody, lineHeight: 18 },

  cardFooter: {
    flexDirection: 'row', justifyContent: 'space-between',
    paddingHorizontal: spacing.lg, paddingVertical: spacing.md,
    backgroundColor: light.surfaceAlt,
  },
  cardFooterText: { fontSize: typography.micro, color: light.textMuted },

  // Instructions
  instructionsCard: {
    backgroundColor: light.surface, borderRadius: radius.md,
    borderWidth: 1, borderColor: light.border,
    padding: spacing.lg, marginBottom: spacing.lg,
  },
  instructionsTitle: { fontSize: typography.caption, fontWeight: typography.bold, color: light.textDark, marginBottom: spacing.lg },
  instructionsList: { gap: spacing.md },
  instructionRow: { flexDirection: 'row', gap: spacing.md, alignItems: 'flex-start' },
  instructionNum: {
    width: 22, height: 22, borderRadius: 11,
    backgroundColor: light.accentStart, alignItems: 'center', justifyContent: 'center',
    marginTop: 1,
  },
  instructionNumText: { fontSize: typography.tiny, fontWeight: typography.black, color: colours.white },
  instructionText: { flex: 1, fontSize: typography.caption, color: light.textBody, lineHeight: 18 },

  // Shona script
  shonaCard: {
    backgroundColor: light.surface, borderRadius: radius.md,
    borderWidth: 1, borderColor: light.accentStart, borderLeftWidth: 4,
    padding: spacing.lg, marginBottom: spacing.lg,
  },
  shonaTitle: { fontSize: typography.caption, fontWeight: typography.bold, color: light.accentStart, marginBottom: spacing.md },
  shonaScript: { fontSize: typography.caption, color: light.textBody, fontStyle: 'italic', lineHeight: 20 },

  // Actions
  actionsRow: { flexDirection: 'row', gap: spacing.md },
  actionBtn: {
    flex: 1, backgroundColor: light.surface,
    borderRadius: radius.md, borderWidth: 1.5,
    borderColor: light.border, padding: spacing.lg,
    alignItems: 'center',
  },
  actionBtnPrimary: { backgroundColor: light.accentStart, borderColor: light.accentEnd },
  actionBtnText: { fontSize: typography.caption, fontWeight: typography.bold, color: light.textBody },
  actionBtnTextPrimary: { color: colours.white },
});
