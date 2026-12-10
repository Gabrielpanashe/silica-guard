import {
  StyleSheet, Text, View, TouchableOpacity, ScrollView,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useCallback, useState } from 'react';
import { useFocusEffect } from '@react-navigation/native';
import { StatusBar } from 'expo-status-bar';
import { ui, fonts, spacing } from '../theme';
import {
  getPendingScreenings, syncPendingScreenings, getQuarantinedCount,
} from '../services/offlineQueue';

// Staff-facing status of the offline queue (screenings scored on this phone
// and not yet accepted by the server). Shows what is waiting, how long, and
// why the last attempt failed, so a stuck screening is visible instead of a
// bare count. No clinical content and no patient-facing text lives here.

function formatQueued(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('en-GB', {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
  });
}

export default function SyncStatusScreen({ navigation }) {
  const [entries, setEntries] = useState([]);
  const [quarantined, setQuarantined] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const [message, setMessage] = useState('');

  const load = useCallback(async () => {
    const [q, bad] = await Promise.all([getPendingScreenings(), getQuarantinedCount()]);
    setEntries(q);
    setQuarantined(bad);
  }, []);

  useFocusEffect(useCallback(() => { load(); }, [load]));

  const retry = async () => {
    setSyncing(true);
    setMessage('');
    try {
      const { synced, remaining } = await syncPendingScreenings();
      if (remaining === 0 && synced > 0) setMessage(`${synced} synced. Nothing is waiting.`);
      else if (remaining === 0) setMessage('Nothing is waiting.');
      else setMessage(`${synced} synced, ${remaining} still waiting.`);
    } catch {
      setMessage('Could not reach the server. Your screenings are safe on this phone.');
    } finally {
      await load();
      setSyncing(false);
    }
  };

  return (
    <SafeAreaView style={s.root} edges={['top', 'left', 'right']}>
      <StatusBar style="dark" />
      <View style={s.topBar}>
        <TouchableOpacity onPress={() => navigation.goBack()} hitSlop={12} accessibilityLabel="Back">
          <Text style={s.back}>‹ Back</Text>
        </TouchableOpacity>
        <Text style={s.title}>Waiting to sync</Text>
        <View style={{ width: 50 }} />
      </View>

      <ScrollView contentContainerStyle={s.scroll}>
        <Text style={s.lead}>
          {entries.length === 0
            ? 'Nothing is waiting. Every screening on this phone has reached the server.'
            : `${entries.length} screening${entries.length === 1 ? '' : 's'} saved on this phone, not yet accepted by the server. They stay here until they sync.`}
        </Text>

        {quarantined > 0 && (
          <View style={s.warn}>
            <Text style={s.warnTitle}>
              {quarantined} saved record{quarantined === 1 ? '' : 's'} could not be unlocked
            </Text>
            <Text style={s.warnBody}>
              It has been set aside, not deleted. Do not clear this app’s data or uninstall the app.
              Tell your supervisor so it can be recovered.
            </Text>
          </View>
        )}

        <TouchableOpacity
          style={[s.retryBtn, (syncing || entries.length === 0) && { opacity: 0.5 }]}
          onPress={retry}
          disabled={syncing || entries.length === 0}
          activeOpacity={0.8}
        >
          <Text style={s.retryText}>{syncing ? 'Syncing…' : 'Retry now'}</Text>
        </TouchableOpacity>
        {!!message && <Text style={s.message}>{message}</Text>}

        {entries.map((e) => (
          <View key={e.id} style={s.card}>
            <Text style={s.name}>{e.miner?.name || 'Unnamed'}</Text>
            <Text style={s.meta}>
              {[e.miner?.mine_site, `Screened ${formatQueued(e.queuedAt)}`].filter(Boolean).join(' · ')}
            </Text>
            <Text style={s.meta}>
              {e.attempts > 0 ? `${e.attempts} failed attempt${e.attempts === 1 ? '' : 's'}` : 'Not tried yet'}
              {e.client_session_uuid ? ` · ref ${e.client_session_uuid.slice(0, 8)}` : ''}
            </Text>
            {!!e.lastError && <Text style={s.error}>Last error: {e.lastError}</Text>}
          </View>
        ))}
      </ScrollView>
    </SafeAreaView>
  );
}

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: ui.bg },
  topBar: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
    paddingHorizontal: spacing.md, paddingVertical: 12,
  },
  back: { fontFamily: fonts.semibold, fontSize: 15, color: ui.primary, width: 50 },
  title: { fontFamily: fonts.bold, fontSize: 17, color: ui.ink },
  scroll: { padding: spacing.md, gap: 12, paddingBottom: 40 },
  lead: { fontFamily: fonts.medium, fontSize: 14, color: ui.muted, lineHeight: 20 },
  warn: {
    backgroundColor: ui.referSoft, borderColor: ui.referBorder, borderWidth: 1,
    borderRadius: 16, padding: 14, gap: 4,
  },
  warnTitle: { fontFamily: fonts.bold, fontSize: 13, color: ui.refer },
  warnBody: { fontFamily: fonts.medium, fontSize: 12, color: ui.ink, lineHeight: 18 },
  retryBtn: {
    backgroundColor: ui.primary, borderRadius: 999, paddingVertical: 12, alignItems: 'center',
  },
  retryText: { fontFamily: fonts.bold, fontSize: 14, color: ui.surface },
  message: { fontFamily: fonts.medium, fontSize: 13, color: ui.ink },
  card: {
    backgroundColor: ui.surface, borderColor: ui.border, borderWidth: 1,
    borderRadius: 16, padding: 14, gap: 3,
  },
  name: { fontFamily: fonts.bold, fontSize: 15, color: ui.ink },
  meta: { fontFamily: fonts.medium, fontSize: 12, color: ui.muted },
  error: { fontFamily: fonts.medium, fontSize: 12, color: ui.watch, marginTop: 2 },
});
