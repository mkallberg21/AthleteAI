// The 0FFDAYS phone app.
//
// One screen: the live app at app.0ffdays.com, full height, with the phone's camera, microphone and motion
// sensors available to it. Rep counting is the web app's own code, unchanged, so a count in this app is the
// same count a browser gives. What is native here is everything around it: opening sign-in links, keeping the
// screen awake during a drill, the back button, and a plain screen when there is no connection.
import Constants, { ExecutionEnvironment } from 'expo-constants';
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import * as Linking from 'expo-linking';
import { StatusBar } from 'expo-status-bar';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, BackHandler, Platform, Pressable, StyleSheet, Text, View } from 'react-native';
import { WebView as RNWebView } from 'react-native-webview';
import type { WebViewMessageEvent, WebViewNavigation, WebViewProps } from 'react-native-webview';
import type { ShouldStartLoadRequest } from 'react-native-webview/lib/WebViewTypes';

import { authFromPage, pageForPush } from './src/bridge';
import { HOME, isTraining, pageForLink, verdict } from './src/links';
import { onTapped, setSignedIn } from './src/push';

// react-native-webview's props collapse to `never` under React 19's strict types; this is the one place that says so.
type WebHandle = { reload: () => void; goBack: () => void };
const WebView = RNWebView as unknown as React.ComponentType<WebViewProps & { ref?: React.Ref<WebHandle> }>;

const INK = '#0A0A0B';
const BLUE = '#008BFD';
const AWAKE = 'drill';
// Expo Go (the try-it-out app) is not ours, so its settings do not name our site as app-bound and the page would be
// refused. There the limit is off; in the real build it is on. Saved pages and the offline queue need the real build.
const OUR_BUILD = Constants.executionEnvironment !== ExecutionEnvironment.StoreClient;

export default function App() {
  const web = useRef<WebHandle>(null);
  // `n` goes up every time a link or a notification asks for a page, so asking for the page already showing still opens it.
  const [page, setShown] = useState<{ uri: string; n: number } | null>(null);
  const setPage = useCallback((uri: string) => setShown((was) => ({ uri, n: (was?.n ?? 0) + 1 })), []);
  const [offline, setOffline] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const canGoBack = useRef(false);

  // The link that opened the app (a sign-in link a parent sent), or the home page.
  useEffect(() => {
    let alive = true;
    Linking.getInitialURL()
      .then((link) => { if (alive) setPage(pageForLink(link) ?? HOME); })
      .catch(() => { if (alive) setPage(HOME); });
    const sub = Linking.addEventListener('url', ({ url }) => {
      const target = pageForLink(url);
      if (target) { setOffline(false); setPage(target); }
    });
    // A tapped notification opens the page the alert is about.
    const untap = onTapped((link) => { setOffline(false); setPage(pageForPush(link)); });
    return () => { alive = false; sub.remove(); untap(); };
  }, [setPage]);

  // Android's back button goes back a page before it leaves the app.
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (canGoBack.current && web.current) { web.current.goBack(); return true; }
      return false;
    });
    return () => sub.remove();
  }, []);

  useEffect(() => () => { deactivateKeepAwake(AWAKE).catch(() => {}); }, []);

  const onNavigate = useCallback((nav: WebViewNavigation) => {
    canGoBack.current = nav.canGoBack;
    if (isTraining(nav.url)) activateKeepAwakeAsync(AWAKE).catch(() => {});
    else deactivateKeepAwake(AWAKE).catch(() => {});
  }, []);

  const onRequest = useCallback((req: ShouldStartLoadRequest) => {
    // Android does not say which frame asked; it only calls this for the page itself.
    const top = Platform.OS === 'ios' ? req.isTopFrame : true;
    const what = verdict(req.url, top);
    if (what === 'outside') Linking.openURL(req.url).catch(() => {});
    return what === 'load';
  }, []);

  // The page says who is signed in, so this phone can be registered for that person's alerts (src/push.ts).
  const onMessage = useCallback((e: WebViewMessageEvent) => {
    const auth = authFromPage(e.nativeEvent.data, e.nativeEvent.url);
    if (auth) setSignedIn(auth.token);
  }, []);

  const retry = useCallback(() => {
    setOffline(false);
    setLoaded(false);
    web.current?.reload();
  }, []);

  return (
    <View style={styles.fill}>
      <StatusBar style="light" />
      {page !== null && (
        <WebView
          key={page.n}
          ref={web}
          source={{ uri: page.uri }}
          onMessage={onMessage}
          style={[styles.fill, offline && styles.gone]}
          containerStyle={styles.fill}
          originWhitelist={['https://*', 'about:*', 'mailto:*', 'tel:*', 'sms:*']}
          onShouldStartLoadWithRequest={onRequest}
          onNavigationStateChange={onNavigate}
          onLoadEnd={() => setLoaded(true)}
          onError={() => setOffline(true)}
          onContentProcessDidTerminate={() => web.current?.reload()}
          onRenderProcessGone={() => web.current?.reload()}
          applicationNameForUserAgent="0FFDAYS-App/1"
          // The camera, microphone and sound a drill needs, with no second prompt from the page after the phone's own.
          mediaCapturePermissionGrantType="grant"
          allowsInlineMediaPlayback
          mediaPlaybackRequiresUserAction={false}
          // Lets the site keep its saved pages and offline queue on iPhone (Info.plist WKAppBoundDomains).
          limitsNavigationsToAppBoundDomains={OUR_BUILD}
          domStorageEnabled
          javaScriptEnabled
          setSupportMultipleWindows={false}
          // The site lays itself out under the status bar and above the home bar.
          contentInsetAdjustmentBehavior="never"
          automaticallyAdjustContentInsets={false}
          bounces={false}
          overScrollMode="never"
          allowsBackForwardNavigationGestures
          textZoom={100}
        />
      )}
      {!loaded && !offline && (
        <View style={styles.cover} pointerEvents="none">
          <ActivityIndicator color={BLUE} size="large" />
        </View>
      )}
      {offline && (
        <View style={styles.cover}>
          <Text style={styles.title}>No connection</Text>
          <Text style={styles.body}>0FFDAYS needs the internet to open. Check your connection and try again.</Text>
          <Pressable style={styles.button} onPress={retry} accessibilityRole="button" accessibilityLabel="Try again">
            <Text style={styles.buttonText}>Try again</Text>
          </Pressable>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1, backgroundColor: INK },
  gone: { opacity: 0 },
  cover: {
    ...StyleSheet.absoluteFill, backgroundColor: INK, alignItems: 'center', justifyContent: 'center', padding: 32,
  },
  title: { color: '#ffffff', fontSize: 22, fontWeight: '700', marginBottom: 10 },
  body: { color: '#b6bcc6', fontSize: 16, lineHeight: 23, textAlign: 'center', marginBottom: 24 },
  button: { backgroundColor: BLUE, paddingVertical: 13, paddingHorizontal: 28, borderRadius: 10 },
  buttonText: { color: '#ffffff', fontSize: 16, fontWeight: '700' },
});
