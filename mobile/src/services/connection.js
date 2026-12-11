// Device-level connection settings: which server the app talks to, and
// whether screenings go through the v2 (versioned-instrument) pipeline.
//
// Both default to today's behaviour — the production server, v1 screening —
// so an installed app that nobody touches behaves exactly as before. Turning v2
// on is a deliberate, visible act in Settings.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { setBaseUrl, getBaseUrl, DEFAULT_BASE_URL } from './api';

const SERVER_KEY = 'sg_server_url';
const V2_KEY = 'sg_use_v2';

let v2Enabled = false;

/** Call once at startup, before any screen reads either setting. */
export async function loadConnection() {
  try {
    const [url, v2] = await Promise.all([
      AsyncStorage.getItem(SERVER_KEY),
      AsyncStorage.getItem(V2_KEY),
    ]);
    if (url) setBaseUrl(url);
    v2Enabled = v2 === 'true';
  } catch {
    // Defaults stand.
  }
}

export const isV2Enabled = () => v2Enabled;

export async function setV2Enabled(on) {
  v2Enabled = !!on;
  try { await AsyncStorage.setItem(V2_KEY, on ? 'true' : 'false'); } catch { /* kept in memory */ }
}

/** Accepts "192.168.1.5:8000", "http://…" or "" (back to the default). */
export function normaliseServerUrl(input) {
  const raw = (input || '').trim();
  if (!raw) return DEFAULT_BASE_URL;
  const withScheme = /^https?:\/\//i.test(raw) ? raw : `http://${raw}`;
  return withScheme.replace(/\/+$/, '');
}

export async function setServerUrl(input) {
  const url = normaliseServerUrl(input);
  setBaseUrl(url);
  try {
    if (url === DEFAULT_BASE_URL) await AsyncStorage.removeItem(SERVER_KEY);
    else await AsyncStorage.setItem(SERVER_KEY, url);
  } catch { /* kept in memory */ }
  return url;
}

export const currentServerUrl = () => getBaseUrl();
export const isDefaultServer = () => getBaseUrl() === DEFAULT_BASE_URL;
