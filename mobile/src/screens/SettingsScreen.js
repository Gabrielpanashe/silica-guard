import {
  StyleSheet, Text, View, TouchableOpacity, ScrollView, TextInput,
  Linking, Alert, ActivityIndicator, Switch,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useCallback, useEffect, useState } from 'react';
import { useFocusEffect } from '@react-navigation/native';
import { StatusBar } from 'expo-status-bar';
import { Feather } from '@expo/vector-icons';
import { ui, fonts, spacing } from '../theme';
import MineSitePicker from '../components/MineSitePicker';
import { useOutreachSite } from '../context/OutreachSiteContext';
import { checkHealth, DASHBOARD_URL, DEFAULT_BASE_URL } from '../services/api';
import {
  isV2Enabled, setV2Enabled, setServerUrl, currentServerUrl, isDefaultServer,
} from '../services/connection';
import { getPendingScreenings, getQuarantinedCount } from '../services/offlineQueue';
import { getWorkerName, setWorkerName, WORKER_NAME_MAX } from '../services/settings';
import appConfig from '../../app.json';

// Staff-facing settings. Only controls that do something today live here —
// no language switch until reviewed content exists for it to switch between
// (mobile/V2_GAPS.md, row 13). No patient-facing or clinical text.

// The free hosting tier takes 30–50 s to wake, so a shorter limit would
// report a sleeping server as unreachable.
const HEALTH_TIMEOUT_MS = 70000;

function withTimeout(promise, ms) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('timeout')), ms);
    promise.then(resolve, reject).finally(() => clearTimeout(timer));
  });
}

function Section({ title, children }) {
  return (
    <View style={s.section}>
      <Text style={s.sectionTitle}>{title}</Text>
      <View style={s.card}>{children}</View>
    </View>
  );
}

function Row({ icon, label, detail, onPress, trailing, first }) {
  return (
    <TouchableOpacity
      style={[s.row, !first && s.rowDivider]}
      onPress={onPress}
      disabled={!onPress}
      activeOpacity={0.7}
      accessibilityRole={onPress ? 'button' : undefined}
    >
      <View style={s.iconTile}>
        <Feather name={icon} size={18} color={ui.primary} />
      </View>
      <View style={s.rowText}>
        <Text style={s.rowLabel}>{label}</Text>
        {!!detail && <Text style={s.rowDetail}>{detail}</Text>}
      </View>
      {trailing ?? (onPress && <Feather name="chevron-right" size={18} color={ui.tabInactive} />)}
    </TouchableOpacity>
  );
}

export default function SettingsScreen({ navigation }) {
  const { site, setSite, mine, setMine } = useOutreachSite();

  const [name, setName] = useState('');
  useEffect(() => { getWorkerName().then(setName); }, []);
  // Saved on every keystroke, so leaving with the Android back button can't
  // lose it.
  const onNameChange = (value) => {
    setName(value);
    setWorkerName(value);
  };

  const [pending, setPending] = useState(0);
  const [quarantined, setQuarantined] = useState(0);
  useFocusEffect(
    useCallback(() => {
      let cancelled = false;
      Promise.all([getPendingScreenings(), getQuarantinedCount()]).then(([q, bad]) => {
        if (cancelled) return;
        setPending(q.length);
        setQuarantined(bad);
      });
      return () => { cancelled = true; };
    }, [])
  );

  const syncDetail = [
    pending === 0 ? 'Nothing waiting' : `${pending} screening${pending === 1 ? '' : 's'} waiting`,
    quarantined > 0 ? `${quarantined} could not be unlocked` : null,
  ].filter(Boolean).join(' · ');

  // Server address and screening pipeline. Defaults: the production server
  // and the original (v1) screening, so nothing changes unless this is used.
  const [serverText, setServerText] = useState(isDefaultServer() ? '' : currentServerUrl());
  const [serverSaved, setServerSaved] = useState(null);
  const [v2, setV2] = useState(isV2Enabled());
  const saveServer = async () => {
    const url = await setServerUrl(serverText);
    setServerText(url === DEFAULT_BASE_URL ? '' : url);
    setServerSaved(`Using ${url}`);
    setServerStatus(null);
  };
  const toggleV2 = (on) => { setV2(on); setV2Enabled(on); };

  const [checking, setChecking] = useState(false);
  const [serverStatus, setServerStatus] = useState(null);

  const testConnection = async () => {
    setChecking(true);
    setServerStatus(null);
    try {
      const health = await withTimeout(checkHealth(), HEALTH_TIMEOUT_MS);
      setServerStatus(
        health.database && health.database !== 'up'
          ? 'Server reached, but its database is down.'
          : 'Server reached. Screenings can sync.'
      );
    } catch {
      setServerStatus('Could not reach the server. Screenings are still saved on this phone.');
    } finally {
      setChecking(false);
    }
  };

  const openDashboard = () => {
    Linking.openURL(DASHBOARD_URL).catch(() =>
      Alert.alert('Could not open Dashboard', 'Check your connection and try again.')
    );
  };

  // Reset rather than push: Landing's "Get Started" replaces itself with a
  // new Home, which would otherwise stack on top of the old one.
  const showWelcome = () => navigation.reset({ index: 0, routes: [{ name: 'Landing' }] });

  const { version, android } = appConfig.expo;

  return (
    <SafeAreaView style={s.root} edges={['top', 'left', 'right']}>
      <StatusBar style="dark" />
      <View style={s.topBar}>
        <TouchableOpacity onPress={() => navigation.goBack()} hitSlop={12} accessibilityLabel="Back">
          <Text style={s.back}>‹ Back</Text>
        </TouchableOpacity>
        <Text style={s.title}>Settings</Text>
        <View style={{ width: 50 }} />
      </View>

      <ScrollView contentContainerStyle={s.scroll} keyboardShouldPersistTaps="handled">
        <Section title="Health worker">
          <View style={s.field}>
            <Text style={s.rowLabel}>Your name</Text>
            <TextInput
              style={s.input}
              value={name}
              onChangeText={onNameChange}
              placeholder="e.g. T. Moyo"
              placeholderTextColor={ui.tabInactive}
              autoCapitalize="words"
              maxLength={WORKER_NAME_MAX}
              accessibilityLabel="Your name"
            />
            <Text style={s.rowDetail}>Recorded on each screening you submit from now on.</Text>
          </View>
        </Section>

        <Section title="Outreach site">
          <MineSitePicker
            value={site}
            onChange={setSite}
            onSelectMine={setMine}
            renderTrigger={(open) => (
              <Row first icon="map-pin" label={mine?.name || site} detail="Tap to change" onPress={open} />
            )}
          />
        </Section>

        <Section title="Server and pipeline">
          <View style={s.field}>
            <Text style={s.rowLabel}>Server address</Text>
            <TextInput
              style={s.input}
              value={serverText}
              onChangeText={(t) => { setServerText(t); setServerSaved(null); }}
              placeholder="Empty = production. Demo: 192.168.1.5:8000"
              placeholderTextColor={ui.tabInactive}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              accessibilityLabel="Server address"
            />
            <TouchableOpacity onPress={saveServer} accessibilityRole="button">
              <Text style={s.link}>Save address</Text>
            </TouchableOpacity>
            <Text style={s.rowDetail}>{serverSaved || `Now: ${currentServerUrl()}`}</Text>
          </View>
          <Row
            icon="git-branch"
            label="Versioned instrument (v2)"
            detail={v2
              ? 'ON — consent, questions from the server, server scoring. Needs a server with approved consent text.'
              : 'Off — the original screening flow.'}
            trailing={<Switch value={v2} onValueChange={toggleV2} trackColor={{ true: ui.primary }} />}
          />
        </Section>

        <Section title="Sync and connection">
          <Row
            first
            icon="refresh-cw"
            label="Waiting to sync"
            detail={syncDetail}
            onPress={() => navigation.navigate('SyncStatus')}
          />
          <Row
            icon="wifi"
            label="Test server connection"
            detail={checking ? 'Checking… this can take up to a minute.' : serverStatus}
            onPress={checking ? undefined : testConnection}
            trailing={checking ? <ActivityIndicator color={ui.primary} /> : undefined}
          />
        </Section>

        <Section title="More">
          <Row first icon="external-link" label="Open web dashboard" onPress={openDashboard} />
          <Row icon="info" label="Show welcome screen" onPress={showWelcome} />
        </Section>

        <Text style={s.version}>
          SilicaGuard {version} (build {android.versionCode})
        </Text>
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
  scroll: { padding: spacing.md, gap: 20, paddingBottom: 40 },
  section: { gap: 8 },
  sectionTitle: {
    fontFamily: fonts.semibold, fontSize: 11, letterSpacing: 0.88,
    color: ui.muted, textTransform: 'uppercase',
  },
  card: {
    backgroundColor: ui.surface, borderColor: ui.border, borderWidth: 1,
    borderRadius: 16, paddingHorizontal: 14,
  },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 14 },
  rowDivider: { borderTopWidth: 1, borderTopColor: ui.border },
  iconTile: {
    width: 38, height: 38, borderRadius: 12, backgroundColor: ui.primarySoft,
    alignItems: 'center', justifyContent: 'center',
  },
  rowText: { flex: 1, gap: 2 },
  rowLabel: { fontFamily: fonts.semibold, fontSize: 14, color: ui.ink },
  rowDetail: { fontFamily: fonts.medium, fontSize: 12, color: ui.muted, lineHeight: 17 },
  field: { paddingVertical: 14, gap: 8 },
  input: {
    borderWidth: 1.5, borderColor: ui.border, borderRadius: 12,
    paddingHorizontal: 14, paddingVertical: 10,
    fontFamily: fonts.medium, fontSize: 14, color: ui.ink,
  },
  link: { fontFamily: fonts.semibold, fontSize: 14, color: ui.primary },
  version: { fontFamily: fonts.medium, fontSize: 12, color: ui.tabInactive, textAlign: 'center' },
});
