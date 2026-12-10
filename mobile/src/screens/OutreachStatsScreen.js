import {
  StyleSheet, Text, View, TouchableOpacity,
  ScrollView,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useCallback, useState } from 'react';
import { useFocusEffect } from '@react-navigation/native';
import { StatusBar } from 'expo-status-bar';
import { colours, light, ui, shadows, typography, spacing, radius, riskConfig } from '../theme';
import { getDashboardToday } from '../services/api';

const TIER_ORDER = ['GREEN', 'YELLOW', 'ORANGE', 'RED'];

// ── Charts built from plain Views (no chart library in the app) ──
const TIER_COLOUR = { GREEN: ui.successDot, YELLOW: '#F59E0B', ORANGE: '#EA580C', RED: ui.refer };

/** One horizontal bar split by tier, with a legend underneath. */
function TierBar({ dist }) {
  const total = TIER_ORDER.reduce((n, t) => n + (dist?.[t] ?? 0), 0);
  if (!total) return null;
  return (
    <View style={{ marginBottom: spacing.sm }}>
      <View style={s.stackBar}>
        {TIER_ORDER.map((t) => {
          const n = dist[t] ?? 0;
          return n > 0 ? <View key={t} style={{ flex: n, backgroundColor: TIER_COLOUR[t] }} /> : null;
        })}
      </View>
      <View style={s.legendRow}>
        {TIER_ORDER.map((t) => (
          <View key={t} style={s.legendItem}>
            <View style={[s.legendDot, { backgroundColor: TIER_COLOUR[t] }]} />
            <Text style={s.legendText}>{t.charAt(0) + t.slice(1).toLowerCase()} {dist[t] ?? 0}</Text>
          </View>
        ))}
      </View>
    </View>
  );
}

/** Horizontal bar chart: [label, value] rows scaled to the largest value. */
function BarChart({ rows, colour = ui.primary }) {
  const max = Math.max(1, ...rows.map((r) => r[1]));
  return (
    <View>
      {rows.map(([label, value]) => (
        <View key={label} style={s.barRow}>
          <Text style={s.barLabel} numberOfLines={1}>{label}</Text>
          <View style={s.barTrack}>
            <View style={[s.barFill, { width: `${(value / max) * 100}%`, backgroundColor: colour }]} />
          </View>
          <Text style={s.barValue}>{value}</Text>
        </View>
      ))}
    </View>
  );
}

/**
 * OutreachStatsScreen — real outreach visit data (10 August), previously
 * a bare "Coming soon" Alert. Reads GET /api/dashboard/today's new
 * outreach_visits field (same shared services/outreach.visit_to_out
 * mapping the authenticated GET /api/outreach uses) — visual sibling of
 * WorklistScreen.js and the web dashboard's outreach panel, so all three
 * views of this data read the same way.
 *
 * route.params:
 *   site  string (optional) — scopes to one outreach site. Omitted by
 *         default (Home's Outreach Stats button passes no site) so this
 *         screen shows every scheduled visit across every mine with an
 *         aggregate rollup on top — a coordinator's cross-site view, not
 *         just wherever Home happens to be scoped to.
 */
export default function OutreachStatsScreen({ navigation, route }) {
  const { site } = route.params || {};
  const [visits, setVisits] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useFocusEffect(
    useCallback(() => {
      let cancelled = false;
      setLoading(true);
      getDashboardToday(site)
        .then((data) => {
          if (!cancelled) {
            setVisits(data.outreach_visits || []);
            setError(null);
          }
        })
        .catch((err) => {
          if (!cancelled) setError(err.message || 'Failed to load outreach stats.');
        })
        .finally(() => { if (!cancelled) setLoading(false); });
      return () => { cancelled = true; };
    }, [site])
  );

  // Cross-site rollup — same "attended = referral status attended/closed"
  // definition as each card below, just summed across every visit.
  const totals = visits.reduce(
    (acc, v) => {
      const refs = v.referral_list || [];
      acc.screened += v.screened_count || 0;
      acc.attended += refs.filter((r) => ['attended', 'closed'].includes(r.status)).length;
      acc.pending += refs.filter((r) => !['attended', 'closed'].includes(r.status)).length;
      acc.highRisk += (v.tier_distribution?.ORANGE ?? 0) + (v.tier_distribution?.RED ?? 0);
      return acc;
    },
    { screened: 0, attended: 0, pending: 0, highRisk: 0 }
  );

  // Chart data: tier mix across every reported visit, and screened per site.
  const mixAll = TIER_ORDER.reduce((acc, t) => {
    acc[t] = visits.reduce((n, v) => n + (v.tier_distribution?.[t] ?? 0), 0);
    return acc;
  }, {});
  const siteRows = visits
    .map((v) => [v.site, v.screened_count || 0])
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6);
  const referralsAll = visits.reduce((n, v) => n + (v.referral_list || []).length, 0);
  const attendedPct = referralsAll > 0 ? Math.round((totals.attended / referralsAll) * 100) : null;

  return (
    <SafeAreaView style={s.root}>
      <StatusBar style="dark" />

      {/* ── HEADER ── */}
      <View style={s.header}>
        <TouchableOpacity onPress={() => navigation.goBack()} style={s.backBtn}>
          <Text style={s.backArrow}>←</Text>
        </TouchableOpacity>
        <View style={s.headerText}>
          <Text style={s.headerTitle}>Outreach Stats</Text>
          <Text style={s.headerShona}>Zvidzidzo Zvekuenda Kunze</Text>
        </View>
        <View style={s.countBadge}>
          <Text style={s.countText}>{visits.length}</Text>
        </View>
      </View>

      <ScrollView contentContainerStyle={s.scroll} showsVerticalScrollIndicator={false}>
        {loading && <Text style={s.loadingText}>Loading…</Text>}

        {!loading && error && (
          <View style={s.emptyState}>
            <Text style={s.emptyEmoji}>⚠️</Text>
            <Text style={s.emptyText}>{error}</Text>
          </View>
        )}

        {!loading && !error && visits.length === 0 && (
          <View style={s.emptyState}>
            <Text style={s.emptyEmoji}>📊</Text>
            <Text style={s.emptyText}>No outreach visits scheduled yet.</Text>
          </View>
        )}

        {!loading && !error && visits.length > 0 && (
          <View style={s.totalsRow}>
            <View style={s.totalsStat}>
              <Text style={s.totalsValue}>{visits.length}</Text>
              <Text style={s.totalsLabel}>Mines</Text>
            </View>
            <View style={s.totalsStat}>
              <Text style={s.totalsValue}>{totals.screened}</Text>
              <Text style={s.totalsLabel}>Screened</Text>
            </View>
            <View style={s.totalsStat}>
              <Text style={[s.totalsValue, { color: colours.low }]}>{totals.attended}</Text>
              <Text style={s.totalsLabel}>Attended</Text>
            </View>
            <View style={s.totalsStat}>
              <Text style={[s.totalsValue, { color: colours.refer }]}>{totals.highRisk}</Text>
              <Text style={s.totalsLabel}>High Risk</Text>
            </View>
          </View>
        )}


        {!loading && !error && visits.length > 0 && (
          <>
            <View style={s.chartCard}>
              <Text style={s.chartTitle}>Risk mix, all reported visits</Text>
              {Object.values(mixAll).some((n) => n > 0)
                ? <TierBar dist={mixAll} />
                : <Text style={s.noReferrals}>No visit reports yet.</Text>}
            </View>
            <View style={s.chartCard}>
              <Text style={s.chartTitle}>Screened by site</Text>
              <BarChart rows={siteRows} />
            </View>
            <View style={s.chartCard}>
              <Text style={s.chartTitle}>Referrals confirmed at a clinic</Text>
              <View style={s.stackBar}>
                <View style={{ flex: attendedPct || 0, backgroundColor: ui.successDot }} />
                <View style={{ flex: 100 - (attendedPct || 0), backgroundColor: ui.track }} />
              </View>
              <Text style={s.progressText}>
                {attendedPct == null ? 'No referrals from these visits yet.' : `${totals.attended} of ${referralsAll} referrals (${attendedPct}%)`}
              </Text>
            </View>
          </>
        )}

        {!loading && !error && visits.map((visit) => {
          const pct = visit.expected_headcount > 0
            ? Math.min((visit.screened_count / visit.expected_headcount) * 100, 100)
            : 0;
          return (
            <View key={visit.id} style={s.card}>
              <View style={s.cardTop}>
                <View style={{ flex: 1 }}>
                  <Text style={s.site}>{visit.site}</Text>
                  <Text style={s.meta}>{visit.scheduled_date}</Text>
                </View>
                <View style={[s.reportBadge, visit.report_generated ? s.reportReady : s.reportPending]}>
                  <Text style={[s.reportBadgeText, { color: visit.report_generated ? colours.low : colours.watch }]}>
                    {visit.report_generated ? 'Report ready' : 'Pending'}
                  </Text>
                </View>
              </View>

              <View style={s.progressRow}>
                <View style={s.progressTrack}>
                  <View style={[s.progressFill, { width: `${pct}%` }]} />
                </View>
                <Text style={s.progressText}>{visit.screened_count} / {visit.expected_headcount} screened</Text>
              </View>

              {visit.report_generated && visit.tier_distribution && (
                <View style={s.reportSection}>
                  <View style={s.summaryRow}>
                    {[
                      ['Screened', visit.screened_count, light.textDark],
                      ['Attended', (visit.referral_list || []).filter((r) => ['attended', 'closed'].includes(r.status)).length, colours.low],
                      ['Pending', (visit.referral_list || []).filter((r) => !['attended', 'closed'].includes(r.status)).length, colours.watch],
                      ['High Risk', (visit.tier_distribution.ORANGE ?? 0) + (visit.tier_distribution.RED ?? 0), colours.refer],
                    ].map(([label, value, colour]) => (
                      <View key={label} style={s.summaryStat}>
                        <Text style={[s.summaryValue, { color: colour }]}>{value}</Text>
                        <Text style={s.summaryLabel}>{label}</Text>
                      </View>
                    ))}
                  </View>
                  <TierBar dist={visit.tier_distribution} />
                  <View style={s.tierRow}>
                    {TIER_ORDER.map((tier) => (
                      <View key={tier} style={s.tierChip}>
                        <Text style={[s.tierChipCount, { color: riskConfig[tier].colour }]}>
                          {visit.tier_distribution[tier] ?? 0}
                        </Text>
                        <Text style={s.tierChipLabel}>{tier}</Text>
                      </View>
                    ))}
                  </View>
                  {(visit.referral_list || []).map((r, i) => (
                    <View key={i} style={s.referralRow}>
                      <Text style={s.referralName}>{r.miner_name}</Text>
                      <Text style={s.referralMeta}>{r.tier} · {r.status.replace('_', ' ')}</Text>
                    </View>
                  ))}
                  {(!visit.referral_list || visit.referral_list.length === 0) && (
                    <Text style={s.noReferrals}>No referrals from this visit.</Text>
                  )}
                </View>
              )}

              {!visit.report_generated && (
                <Text style={s.pendingNote}>Report generates automatically once {visit.scheduled_date} has passed.</Text>
              )}
            </View>
          );
        })}

        <View style={{ height: spacing.xxl }} />
      </ScrollView>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: light.bg },
  header: {
    flexDirection: 'row', alignItems: 'center',
    paddingHorizontal: spacing.xl, paddingVertical: spacing.md,
    borderBottomWidth: 0.5, borderBottomColor: light.border, gap: spacing.md,
  },
  backBtn: {
    width: 36, height: 36, borderRadius: radius.sm,
    backgroundColor: light.surface, alignItems: 'center',
    justifyContent: 'center', borderWidth: 1, borderColor: light.accentStart,
  },
  backArrow: { fontSize: 18, color: light.accentStart },
  headerText: { flex: 1 },
  headerTitle: { fontSize: typography.subtitle, fontWeight: typography.bold, color: light.textDark },
  headerShona: { fontSize: typography.micro, color: light.textMuted, fontStyle: 'italic', marginTop: 1 },
  countBadge: {
    backgroundColor: 'rgba(47,127,239,0.12)', borderRadius: radius.pill,
    paddingHorizontal: spacing.md, paddingVertical: spacing.xs,
    borderWidth: 1, borderColor: light.accentStart, minWidth: 32, alignItems: 'center',
  },
  countText: { fontSize: typography.caption, color: light.accentStart, fontWeight: typography.black },

  scroll: { paddingHorizontal: spacing.xl, paddingTop: spacing.lg },
  loadingText: { color: light.textMuted, textAlign: 'center', marginTop: spacing.xxl },

  // Cross-site rollup, shown once above every visit card.
  totalsRow: {
    flexDirection: 'row', backgroundColor: light.surface, borderRadius: radius.md,
    borderWidth: 1, borderColor: light.border, padding: spacing.lg,
    marginBottom: spacing.lg, justifyContent: 'space-between',
  },
  totalsStat: { alignItems: 'center', flex: 1 },
  totalsValue: { fontSize: typography.title, fontWeight: typography.black, color: light.textDark },
  totalsLabel: { fontSize: typography.micro, color: light.textMuted, fontWeight: typography.semibold, marginTop: 2, textTransform: 'uppercase', letterSpacing: 0.3 },


  chartCard: {
    backgroundColor: ui.surface, borderRadius: 16, borderWidth: 1, borderColor: ui.border,
    padding: spacing.lg, marginBottom: spacing.md, ...shadows.card,
  },
  chartTitle: { fontSize: typography.body, fontWeight: typography.bold, color: ui.ink, marginBottom: spacing.md },
  stackBar: { flexDirection: 'row', height: 14, borderRadius: 999, overflow: 'hidden', backgroundColor: ui.track, marginBottom: spacing.sm },
  legendRow: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.md },
  legendItem: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  legendDot: { width: 8, height: 8, borderRadius: 4 },
  legendText: { fontSize: typography.micro, color: ui.muted, fontWeight: typography.semibold },
  barRow: { flexDirection: 'row', alignItems: 'center', gap: spacing.sm, marginBottom: spacing.sm },
  barLabel: { width: 92, fontSize: typography.caption, color: ui.muted },
  barTrack: { flex: 1, height: 12, backgroundColor: ui.track, borderRadius: 999, overflow: 'hidden' },
  barFill: { height: '100%', borderRadius: 999 },
  barValue: { width: 30, textAlign: 'right', fontSize: typography.caption, fontWeight: typography.bold, color: ui.ink },

  pendingNote: { fontSize: typography.caption, color: light.textMuted, fontStyle: 'italic', marginTop: spacing.md },

  emptyState: { alignItems: 'center', paddingTop: spacing.xxl * 2, gap: spacing.md },
  emptyEmoji: { fontSize: 40 },
  emptyText: { fontSize: typography.body, color: light.textMuted, textAlign: 'center', paddingHorizontal: spacing.xl },

  card: {
    backgroundColor: light.surface, borderRadius: radius.md,
    borderWidth: 1, borderColor: light.border,
    padding: spacing.lg, marginBottom: spacing.md,
  },
  cardTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start', gap: spacing.md },
  site: { fontSize: typography.body, fontWeight: typography.bold, color: light.textDark },
  meta: { fontSize: typography.caption, color: light.textMuted, marginTop: 2 },
  reportBadge: { borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 3 },
  reportReady: { backgroundColor: 'rgba(2,195,154,0.15)' },
  reportPending: { backgroundColor: 'rgba(255,184,0,0.15)' },
  reportBadgeText: { fontSize: typography.micro, fontWeight: typography.black, textTransform: 'uppercase', letterSpacing: 0.3 },

  progressRow: { marginTop: spacing.md, gap: spacing.xs },
  progressTrack: { height: 6, backgroundColor: light.border, borderRadius: 999, overflow: 'hidden' },
  progressFill: { height: '100%', backgroundColor: light.accentEnd, borderRadius: 999 },
  progressText: { fontSize: typography.tiny, color: light.textMuted },

  reportSection: { marginTop: spacing.md, paddingTop: spacing.md, borderTopWidth: 0.5, borderTopColor: light.border },
  summaryRow: { flexDirection: 'row', marginBottom: spacing.md, gap: spacing.md },
  summaryStat: { flex: 1 },
  summaryValue: { fontSize: typography.subtitle, fontWeight: typography.black },
  summaryLabel: { fontSize: typography.micro, color: light.textMuted, fontWeight: typography.semibold, marginTop: 1, textTransform: 'uppercase' },
  tierRow: { flexDirection: 'row', gap: spacing.lg, marginBottom: spacing.sm },
  tierChip: { alignItems: 'center' },
  tierChipCount: { fontSize: typography.subtitle, fontWeight: typography.black },
  tierChipLabel: { fontSize: typography.micro, color: light.textMuted, fontWeight: typography.semibold, marginTop: 2 },
  referralRow: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: spacing.xs },
  referralName: { fontSize: typography.caption, color: light.textBody },
  referralMeta: { fontSize: typography.caption, color: light.textMuted, textTransform: 'capitalize' },
  noReferrals: { fontSize: typography.caption, color: light.textMuted, fontStyle: 'italic' },
});
