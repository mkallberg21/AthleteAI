// What the page tells the app, and where a tapped notification goes. No React Native imports, so plain Node tests it.
import { APP_HOST, HOME, isOurs } from './links.ts';

/**
 * The page saying who is signed in ("offdays-auth"), so the app can register this phone for that person's alerts.
 *
 * Taken only from our own site, and only if the sign-in looks like one: the app sends it back to our server as a
 * sign-in, so a string from anywhere else must never get that far. `token: null` means signed out.
 */
export function authFromPage(data: unknown, pageUrl: string): { token: string | null } | null {
  if (typeof data !== 'string' || data.length > 600 || !isOurs(pageUrl)) return null;
  let msg: unknown;
  try {
    msg = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof msg !== 'object' || msg === null) return null;
  const { type, token } = msg as { type?: unknown; token?: unknown };
  if (type !== 'offdays-auth') return null;
  if (token === null || token === undefined || token === '') return { token: null };
  if (typeof token !== 'string' || !/^[A-Za-z0-9_-]{4,128}$/.test(token)) return null;
  return { token };
}

/** The page a tapped notification opens: the alert's own link if it is one of our pages, else the home page. */
export function pageForPush(link: unknown): string {
  if (typeof link === 'string' && /^\/app\/[A-Za-z0-9_-]+\.html(\?[A-Za-z0-9_=&%.-]*)?$/.test(link)) {
    return `https://${APP_HOST}${link}`;
  }
  return HOME;
}
