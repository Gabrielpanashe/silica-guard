// Device-level settings kept on this phone. Every call is best-effort: a
// storage failure falls back to the default and never blocks a screening.
import AsyncStorage from '@react-native-async-storage/async-storage';

const WORKER_NAME_KEY = 'sg_worker_name';

// What a screening is stamped with when no name has been entered — the same
// value every screening carried before this setting existed.
const DEFAULT_SCREENER = 'VHW';

export const WORKER_NAME_MAX = 60;

/** The saved name as typed, or '' when none is set. */
export async function getWorkerName() {
  try {
    return (await AsyncStorage.getItem(WORKER_NAME_KEY)) || '';
  } catch {
    return '';
  }
}

export async function setWorkerName(name) {
  try {
    await AsyncStorage.setItem(WORKER_NAME_KEY, name);
  } catch {
    // Keeps what is on screen for now; the next edit tries again.
  }
}

/** Value for a screening's `screened_by` field. */
export async function getScreenerName() {
  return (await getWorkerName()).trim() || DEFAULT_SCREENER;
}
