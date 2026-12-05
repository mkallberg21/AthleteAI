// Notifications on this phone for whoever is signed in.
//
// The server sends an alert to a phone only if the app told it "this person is signed in on this phone"
// (POST /api/notifications/device). This does the telling, and the un-telling on sign-out. Nothing here may
// ever stop the app from working: every failure is swallowed, and the alert is still in the app.
import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import { APP_HOST } from './links';

const API = `https://${APP_HOST}`;

// While the app is open an alert still shows as a banner, so a coach's note is seen during a session.
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true, shouldShowList: true, shouldPlaySound: false, shouldSetBadge: false,
  }),
});

let current: { signIn: string; device: string } | null = null;
let busy: Promise<void> = Promise.resolve();

async function call(path: string, signIn: string, device: string): Promise<void> {
  await fetch(`${API}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${signIn}` },
    body: JSON.stringify({ token: device, platform: Platform.OS }),
  });
}

async function register(signIn: string): Promise<void> {
  if (current?.signIn === signIn) return;
  if (current) await forget();
  let perm = await Notifications.getPermissionsAsync();
  if (!perm.granted && perm.canAskAgain) perm = await Notifications.requestPermissionsAsync();
  if (!perm.granted) return;
  const projectId = Constants.expoConfig?.extra?.eas?.projectId ?? Constants.easConfig?.projectId;
  if (!projectId) return;
  const device = (await Notifications.getExpoPushTokenAsync({ projectId })).data;
  await call('/api/notifications/device', signIn, device);
  current = { signIn, device };
}

async function forget(): Promise<void> {
  if (!current) return;
  const was = current;
  current = null;
  await call('/api/notifications/device/forget', was.signIn, was.device);
}

/** The page says who is signed in (a sign-in), or that nobody is (null). One at a time, in the order said. */
export function setSignedIn(signIn: string | null): void {
  busy = busy.then(() => (signIn ? register(signIn) : forget())).catch(() => {});
}

/** Call back with the alert's link when a notification is tapped, including the tap that opened the app. */
export function onTapped(open: (link: unknown) => void): () => void {
  try {
    const first = Notifications.getLastNotificationResponse();
    if (first) {
      open(first.notification.request.content.data?.link);
      Notifications.clearLastNotificationResponse();
    }
  } catch {
    // Not available here (a simulator without notifications): nothing was tapped.
  }
  const sub = Notifications.addNotificationResponseReceivedListener((r) => {
    open(r.notification.request.content.data?.link);
  });
  return () => sub.remove();
}
