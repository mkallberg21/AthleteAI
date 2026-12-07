# 0FFDAYS phone app (Expo)

The iPhone and Android app, built with Expo so the iPhone build happens in Expo's cloud and no Mac is needed.

It is one screen: the live app at `https://app.0ffdays.com`, full height, with the phone's camera, microphone and
motion sensors available to it. Rep counting is the web app's own code, unchanged, so a count in this app is the same
count a browser gives. Fix something in the web app and every phone has it on the next launch, with no store review.

What is native:

| Thing | Where |
|---|---|
| A sign-in link or parent invite opens the app on the same page, code intact | `src/links.ts` `pageForLink`, `App.tsx` |
| Only `app.0ffdays.com` loads as the page; any other link opens in the phone's browser | `src/links.ts` `verdict` |
| The screen stays awake on the drill screen | `src/links.ts` `isTraining`, `expo-keep-awake` |
| Android's back button goes back a page | `App.tsx` |
| "No connection, try again" when the site cannot be reached | `App.tsx` |
| Alerts on the phone: the page says who is signed in, the app registers the phone, a tap opens the alert's page | `src/bridge.ts`, `src/push.ts`, server `offdays/app_push.py` |
| Camera, microphone and motion wording, app id `com.offdays.app`, icon, splash | `app.json` |

`../mobile` is the earlier Capacitor shell that does the same job. It needs a Mac and Xcode to build for iPhone. This
one does not. Ship one of them, not both: they share the app id `com.offdays.app`.

## Status: what is and is not proven

Proven on Windows:

- [x] `npm run typecheck` is clean and `npm test` passes (15 tests on where links go and what the page may tell the app).
- [x] `npx expo-doctor`: 20 of 20 checks pass.
- [x] `npx expo export --platform ios --platform android` bundles for both.
- [x] The generated iPhone settings carry the camera, microphone and motion wording, the app-bound domain, the
      `offdays://` scheme and portrait only. Android asks for camera and microphone and nothing else it does not need.

NOT proven:

- [ ] **It has never run on a phone or an emulator.** No iPhone build exists yet ("Try it on an iPhone today" below is the way to start). Everything below is untested until one does.
- [ ] Camera and microphone inside the iPhone web view, and rep counting there.
- [ ] The site's saved pages and offline queue inside the iPhone web view (`WKAppBoundDomains`).
- [ ] Film clips (YouTube, Instagram, Facebook players) inside the web view.
- [ ] Motion sensors.
- [ ] A link in an email opening the app. This needs the Apple Team ID first (see below).
- [ ] Alerts on the phone. Built on both sides and tested on the server with a stand-in for the push service; never
      seen arriving on a phone. iPhone needs the Apple account (Expo makes the push key during the first iPhone build).
      Android would also need a Firebase project, which does not exist.

## Try it on an iPhone today (no Apple Developer account needed)

Expo Go is Expo's own app from the App Store. It runs this project straight from this PC, so the camera, the
microphone, rep counting and film clips can be tried on a real iPhone before any build exists.

1. On the iPhone, install **Expo Go** from the App Store and sign in as `mkallberg` (the phone and this PC must be
   signed in to the same Expo account).
2. Put the iPhone on the same Wi-Fi as this PC.
3. On this PC, in this folder: `npx expo start --go`. A QR code appears.
4. Point the iPhone's camera at the QR code and open the link. The first load takes a minute or so.

What this does not test, because Expo Go is not our app: alerts on the phone, sign-in links from email opening the
app, the site's saved pages and offline queue (the app-bound setting is switched off in Expo Go, `OUR_BUILD` in
`App.tsx`), and the icon and splash screen. The permission prompts name Expo Go, not 0FFDAYS.

Checked on Windows: the project starts in Expo Go mode, the iPhone bundle builds, and the server answers on this
PC's Wi-Fi address. Not checked: anything on the phone itself.

## First build (needs accounts only the owner can make)

1. Make a free Expo account at https://expo.dev/signup.
2. In this folder: `npm install`, then `npx eas-cli@latest login`.
3. `npx eas-cli@latest init` links this folder to an Expo project (it writes a project id into `app.json`; commit it).
4. Android, no other account needed: `npx eas-cli@latest build --platform android --profile preview`.
   It prints a link to an APK that installs on any Android phone.
5. iPhone, once the Apple Developer account is approved:
   `npx eas-cli@latest build --platform ios --profile production`, sign in with the Apple ID when asked and let Expo
   make the certificates, then `npx eas-cli@latest submit --platform ios` to put it in TestFlight.

## Links from email opening the app

Until this is done, a sign-in link tapped in an email opens Safari, not the app. It needs the Apple Team ID (ten
characters, on the developer account's Membership page):

1. Set `OFFDAYS_APPLE_TEAM_ID=<TEAM_ID>` on the server and restart it. The server then answers
   `https://app.0ffdays.com/.well-known/apple-app-site-association` for the sign-in page and the parent page
   (`offdays/app_links.py`). Until it is set that address answers 404.
2. Add `"associatedDomains": ["applinks:app.0ffdays.com"]` under `ios` in `app.json` and rebuild.

Android is the same idea with `/.well-known/assetlinks.json` and the signing certificate's fingerprint, which Expo
shows after the first build.

## Before a store submission

`../mobile/STORE_LISTING.md` and `../mobile/REVIEWER_NOTES.md` still apply word for word: the privacy answers, the
rules for apps used by children, the demo accounts for the reviewer and where account deletion is.
