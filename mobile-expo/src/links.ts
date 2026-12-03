// Where a link goes. Kept free of React Native imports so it can be tested with plain Node.
//
// The app shows one site, app.0ffdays.com. Everything a family is sent (a parent invite, an athlete's sign-in
// link) is a link to that site, so a link opened on a phone with the app installed has to land inside the app
// on the same page, with the code still on it.

export const APP_HOST = 'app.0ffdays.com';
export const HOME = `https://${APP_HOST}/app/index.html`;
export const SCHEME = 'offdays';

function parse(url: string): URL | null {
  try {
    return new URL(url);
  } catch {
    return null;
  }
}

/** Is this a page of ours, served over https? */
export function isOurs(url: string): boolean {
  const u = parse(url);
  return u !== null && u.protocol === 'https:' && u.hostname === APP_HOST;
}

/**
 * The page to show for a link that opened the app, or null if the link is not one of ours.
 *
 *   https://app.0ffdays.com/app/index.html?code=ABC   the link in an email or a text, unchanged
 *   offdays://open?code=ABC                           the same sign-in, by the app's own scheme
 *   offdays://app/parent.html                         a named page
 */
export function pageForLink(link: string | null | undefined): string | null {
  if (!link) return null;
  const u = parse(link);
  if (u === null) return null;
  if (u.protocol === 'https:') {
    return u.hostname === APP_HOST ? u.toString() : null;
  }
  if (u.protocol !== `${SCHEME}:`) return null;
  // offdays://open?code=ABC parses with "open" as the host. offdays://app/parent.html has host "app".
  if (u.hostname === 'app' && /^\/[A-Za-z0-9_-]+\.html$/.test(u.pathname)) {
    return `https://${APP_HOST}/app${u.pathname}${u.search}`;
  }
  if (u.hostname === 'open') {
    return `${HOME}${u.search}`;
  }
  return null;
}

export type Verdict = 'load' | 'outside' | 'refuse';

/**
 * What to do when the page asks to go somewhere.
 *
 * Only our own site loads as the page. A film clip plays in its maker's own player inside a frame, so frames
 * are left alone. Any other link (a privacy contact, a clip's "watch on" link) opens outside the app, in the
 * phone's browser or mail, so the app can never be steered into showing someone else's site as if it were ours.
 */
export function verdict(url: string, isTopFrame: boolean): Verdict {
  if (!isTopFrame) return 'load';
  if (url === 'about:blank' || url.startsWith('about:srcdoc')) return 'load';
  const u = parse(url);
  if (u === null) return 'refuse';
  if (u.protocol === 'https:') return u.hostname === APP_HOST ? 'load' : 'outside';
  if (u.protocol === 'mailto:' || u.protocol === 'tel:' || u.protocol === 'sms:') return 'outside';
  // http (not secure), javascript:, file:, data:, intent: and anything else.
  return 'refuse';
}

/** Is a drill on screen? The phone is propped up and nobody touches it, so the screen must not sleep. */
export function isTraining(url: string): boolean {
  const u = parse(url);
  return u !== null && u.hostname === APP_HOST && u.pathname === '/app/capture.html';
}
