import 'react-native-gesture-handler';
import { View } from 'react-native';
import { NavigationContainer } from '@react-navigation/native';
import { createStackNavigator } from '@react-navigation/stack';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { useEffect, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import LandingScreen from './src/screens/LandingScreen';
import HomeScreen from './src/screens/HomeScreen';
// Import other screens here as you build them:
import IntakeScreen from './src/screens/IntakeScreen';
import QuestionScreen from './src/screens/QuestionScreen';
import ResultScreen from './src/screens/ResultScreen';
import ReferralScreen from './src/screens/ReferralScreen';
import WorklistScreen from './src/screens/WorklistScreen';
import OutreachStatsScreen from './src/screens/OutreachStatsScreen';
import SyncStatusScreen from './src/screens/SyncStatusScreen';
import ConsentScreen from './src/screens/ConsentScreen';
import QuestionV2Screen from './src/screens/QuestionV2Screen';
import ResultV2Screen from './src/screens/ResultV2Screen';
import { loadConnection } from './src/services/connection';
import SettingsScreen from './src/screens/SettingsScreen';
import { useFonts } from 'expo-font';
import {
  Inter_400Regular, Inter_500Medium, Inter_600SemiBold, Inter_700Bold, Inter_800ExtraBold,
} from '@expo-google-fonts/inter';
import { Provider as AntProvider } from '@ant-design/react-native';
import enUS from '@ant-design/react-native/lib/locale-provider/en_US';
import { OutreachSiteProvider } from './src/context/OutreachSiteContext';
import { light, ui } from './src/theme';

// Ant Design RN (2 October 2026, design revamp) — used for toasts, badges,
// the date picker and bottom-sheet popups. Its components default to
// Chinese copy, hence the explicit en_US locale; the theme override points
// its primary colour at the redesign's blue.
const ANT_THEME = {
  brand_primary: ui.primary,
  brand_primary_tap: ui.tabActive,
  primary_button_fill: ui.primary,
  primary_button_fill_tap: ui.tabActive,
};

const Stack = createStackNavigator();

// Set by LandingScreen.js once "Get Started" is tapped — read here so
// Landing only ever shows on a device's genuine first run, not every app
// open. A VHW opens this app many times a day in the field; a splash
// screen every single time would get old fast. See LandingScreen.js for
// where the flag actually gets written.
const SEEN_LANDING_KEY = 'sg_has_seen_landing';

// SafeAreaProvider (12 August) — was missing entirely. Every screen's
// SafeAreaView now imports from react-native-safe-area-context instead of
// core react-native (whose SafeAreaView is iOS-only — a documented no-op
// on Android, rendering as a plain View with zero inset padding). That's
// why header content — the brand, the LIVE pill, the date — sat right up
// against the status bar / notch on a real Android phone even though it
// looked fine on web (no OS status bar there to collide with). This
// provider is required for the context package's SafeAreaView/
// useSafeAreaInsets to resolve real insets at all.
export default function App() {
  // null while the AsyncStorage read is in flight — NavigationContainer
  // needs a resolved initialRouteName at mount (it can't be changed
  // afterwards without an explicit reset), so the navigator itself isn't
  // rendered until this settles. Defaults to "Landing" (i.e. show it) on
  // any read failure — the safer default for a first-run gate is to show
  // the screen, not silently skip it.
  const [initialRoute, setInitialRoute] = useState(null);

  // Inter for the redesign (theme `fonts`), plus Ant Design's own icon
  // fonts — its Toast/DatePicker icons render from these. On a load error
  // the app still starts; text just falls back to the system font.
  const [fontsLoaded, fontError] = useFonts({
    Inter_400Regular, Inter_500Medium, Inter_600SemiBold, Inter_700Bold, Inter_800ExtraBold,
    antoutline: require('@ant-design/icons-react-native/fonts/antoutline.ttf'),
    antfill: require('@ant-design/icons-react-native/fonts/antfill.ttf'),
  });

  useEffect(() => {
    // Server address and the v2 switch must be in place before any screen
    // reads them, so they load first.
    loadConnection()
      .then(() => AsyncStorage.getItem(SEEN_LANDING_KEY))
      .then((seen) => setInitialRoute(seen === 'true' ? 'Home' : 'Landing'))
      .catch(() => setInitialRoute('Landing'));
  }, []);

  if (!initialRoute || (!fontsLoaded && !fontError)) {
    // Themed to match Landing's own background so there's no flash of an
    // unstyled screen during the (typically near-instant) storage read.
    return <View style={{ flex: 1, backgroundColor: light.bg }} />;
  }

  return (
    <SafeAreaProvider>
      <AntProvider locale={enUS} theme={ANT_THEME}>
      <OutreachSiteProvider>
        <NavigationContainer>
          <Stack.Navigator screenOptions={{ headerShown: false }} initialRouteName={initialRoute}>
            <Stack.Screen name="Landing"  component={LandingScreen} />
            <Stack.Screen name="Home"     component={HomeScreen} />
            <Stack.Screen name="Intake"   component={IntakeScreen} />
            <Stack.Screen name="Question" component={QuestionScreen} />
            <Stack.Screen name="Result"   component={ResultScreen} />
            <Stack.Screen name="Consent"    component={ConsentScreen} />
            <Stack.Screen name="QuestionV2" component={QuestionV2Screen} />
            <Stack.Screen name="ResultV2"   component={ResultV2Screen} />
            <Stack.Screen name="Referral" component={ReferralScreen} />
            <Stack.Screen name="Worklist" component={WorklistScreen} />
            <Stack.Screen name="OutreachStats" component={OutreachStatsScreen} />
            <Stack.Screen name="SyncStatus" component={SyncStatusScreen} />
            <Stack.Screen name="Settings" component={SettingsScreen} />
          </Stack.Navigator>
        </NavigationContainer>
      </OutreachSiteProvider>
      </AntProvider>
    </SafeAreaProvider>
  );
}
