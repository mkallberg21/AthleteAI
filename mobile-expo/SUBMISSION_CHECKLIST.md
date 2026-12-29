# 0FFDAYS · App Store submission checklist

Working notes for the iOS submission. Update the status column as each item is done.

---

## Done (no further action needed from Matt)

| Item | Detail |
|---|---|
| App icon (1024×1024, RGB, no transparency) | `assets/icon.png` — real 0FFDAYS mark, correct size and colour mode |
| Splash screen (branded) | `assets/splash-icon.png` — same mark; `expo-splash-screen` plugin wires it at the correct size |
| `expo-system-ui` added | Clears the prebuild warning about `ios.backgroundColor`; dark system chrome now enforced |
| SDK patch versions current | `expo 58.1.4`, `react-native 0.88.2`, `expo-status-bar 58.0.6` — `npx expo install --fix` applied |
| Expo Doctor (19/20) | Only failing check is local CocoaPods — not needed for EAS cloud builds |
| TypeScript typecheck | `npm run typecheck` clean |
| App-link tests (9/9) | `npm test` all pass |
| iOS JS bundle | `npx expo export --platform ios` succeeds |
| Camera/mic/motion permission strings | In `app.json → infoPlist`; wording explains on-device processing, plain language |
| `ITSAppUsesNonExemptEncryption: false` | In `app.json`; no export-compliance form needed |
| Portrait-only orientation | `"orientation": "portrait"` in `app.json` |
| Android back-button handling | `App.tsx` |
| Offline screen | "No connection, try again" with retry button |
| App bundle ID | `com.offdays.app` on both iOS and Android |
| Account deletion (Apple 5.1.1(v)) | Parent portal → "Delete my account" at bottom of page |
| No third-party analytics or ads | Confirmed by code review |
| App Tracking Transparency | No tracking; `NSUserTrackingUsageDescription` not needed |
| `WKAppBoundDomains` set | `app.0ffdays.com` only; local storage and offline queue preserved |

---

## Needs Matt — ordered by what unblocks the most

### 1. Expo account (free) → link the project
```
# in mobile-expo/
npx eas-cli@latest login          # sign in with Expo account
npx eas-cli@latest init           # links this folder; writes projectId into app.json
git add app.json && git commit -m "mobile-expo: link to Expo project"
```
Once done, every subsequent step uses `npx eas-cli@latest ...`.

### 2. Real iPhone test — camera, mic, motion, rep counting
Build a development app and run a drill on a real iPhone. This is the highest-risk unknown.
```
npx eas-cli@latest build --platform ios --profile development
# Expo emails a link to install on your phone via the Expo Go app or direct install
```
What to verify: open a drill, point the phone at a moving object, confirm reps count. Try a wall-ball drill (confirms microphone). Check that the screen stays awake mid-drill.

### 3. Apple Developer Program ($99/yr)
- Sign up at https://developer.apple.com/enroll
- An individual account is faster but shows your legal name as the seller. An organization account needs a D-U-N-S number (free, 2–5 business days).
- Once enrolled, Apple issues your Team ID (10 characters). You need it for:
  - Signing the production build
  - Universal links (`apple-app-site-association`) so email sign-in links open the app

### 4. Privacy policy lawyer review
The policy is at `offdays/web/static/privacy.html`. It describes what the product actually does and is accurate. Two things a lawyer needs to confirm:

| Gap | Detail |
|---|---|
| **COPPA "verifiable parental consent"** | The parent-first flow is built for this, but the FTC rule requires specific consent mechanisms. A children's-privacy lawyer needs to confirm it qualifies. |
| **Street address** | The contact block has K6 Labs LLC, Nashville, Tennessee and an email. Add a street address if the lawyer asks. |
| **Age-category decision** | Do not submit to the Kids Category without a lawyer. It imposes strict limits (no third-party players, parental gate before external links). The app can go in a general category with appropriate age rating. |

### 5. App Store Connect setup
- Create the listing at https://appstoreconnect.apple.com
- Short description (80 chars max): *Count your reps. Your video never leaves your phone.*
- Long description: draft in `mobile/STORE_LISTING.md`
- **App Privacy (Apple's questionnaire)**: answers are in `mobile/STORE_LISTING.md → Data the stores ask you to declare`
- **Age rating**: answer the questionnaire (infrequent/mild cartoon or fantasy violence = none; the app has none of these; expect 4+ or 9+)
- Screenshots required: 6.9″ (iPhone 18 Pro Max), 6.3″ (iPhone 18 Pro), 5.5″ (iPhone SE) — at minimum. Record or screenshot the athlete drill screen and the parent consent screen.

### 6. Reviewer credentials (paste into the review notes form)
Run this to generate fresh codes:
```
cd /path/to/AthleteAI
~/.hermes/tools/python-3.14.9+20261021-darwin-arm64/bin/python3 scripts/seed_demo.py --db review.db
OFFDAYS_DB_PATH=review.db uvicorn offdays.api:app
```
From the last run (rotate before submitting):

| Person | Role | Code |
|---|---|---|
| Travis Anderson | **Parent** (show account deletion here) | `Y49236` |
| Ryder Kallberg | Athlete | `A11863` |
| Coach Tommy | Coach | `G87658` |

**Review notes to paste into App Store Connect:**
> 0FFDAYS counts a young athlete's reps using the phone's camera and microphone. Everything is processed on-device; only counts are sent. A parent must consent before a child can train.
>
> **To test:** tap Parent, enter code `[PASTE PARENT CODE]`. See training data and permission controls. Account deletion is at the bottom of the parent page.
> To see the athlete side: sign out, tap Athlete, enter code `[PASTE ATHLETE CODE]`, choose any drill, and point the phone at a moving object.
>
> Directors and coaches use the website (app.0ffdays.com), not this app. A reviewer who signs in as a director or coach will see a web dashboard.
>
> Parent code: [paste]  Athlete code: [paste]

### 7. EAS production iOS build + submit
```
npx eas-cli@latest build --platform ios --profile production
npx eas-cli@latest submit --platform ios
```
Expo handles signing, provisioning profiles, and uploading to App Store Connect.

### 8. Universal links (email → app) — optional for first submission
Until the Apple Team ID is known:
1. Serve `https://app.0ffdays.com/.well-known/apple-app-site-association` with `<TEAM_ID>.com.offdays.app` for `/app/*`
2. Add `"associatedDomains": ["applinks:app.0ffdays.com"]` under `ios` in `app.json` and rebuild

---

## Known gaps the repo documents (Apple will likely ask)

| Gap | Status | Action |
|---|---|---|
| Rep counting on real device | **Untested** | Step 2 above |
| Splash screen: Expo default is gone, 0FFDAYS one is set | Done | — |
| Privacy policy lawyer review | Needed | Step 4 |
| Reviewer login | Ready to generate | Step 6 |
| Support URL and monitored support email | Missing | Add to App Store Connect listing |
| Apple guideline 4.2 (not just a website) | App uses camera, mic, motion | Reviewer notes explain this |
| Kids Category decision | Not decided | Lawyer advice in step 4 |

---

## Files changed by this session

| File | What changed |
|---|---|
| `mobile-expo/app.json` | Added `expo-system-ui` and `expo-status-bar` plugins |
| `mobile-expo/package.json` | Added `expo-system-ui`; bumped `expo`, `react-native`, `expo-status-bar` to current SDK 58 patch versions |
| `mobile-expo/package-lock.json` | Updated by `npm install` |
| `mobile-expo/SUBMISSION_CHECKLIST.md` | This file |
