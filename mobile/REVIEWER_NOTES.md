# Notes for the app store reviewers

Paste the "Notes for review" section into App Store Connect and Google Play
Console. **The sign-ins are not in this file on purpose**: they are made on the
server (below) and pasted straight into the store's review form.

## Before you submit: make the review account

The review program lives on the live site, because the app opens it. Everything
in it is made up: a program called "0FFDAYS App Review" (no logo), one team, four
athletes with three weeks of training, and a parent who has said yes.

```
ssh k6-server
podman exec offdays_app_1 python scripts/review_account.py --show
```

It prints two sign-ins, each an email and a password:
- **the parent**: the main path, and where "Delete my account" lives
- **an athlete**: the training screen

In Google Play Console: App content, App access, "All or some functionality is
restricted", add the instructions with the parent's email and password, and the
athlete's in "Any other information". In App Store Connect: App Review
Information, Sign-in required, the parent's email and password, and the athlete's
in the notes.

Running it again changes nothing and prints the same sign-ins. The passwords are
kept in `review_account.json` beside the database. The program is left out of the
operator's customer pages, the website banner and every board across programs.
The January 1 pilot wipe removes it, and the server makes it again fifteen
minutes later with the same sign-ins.

## Notes for review (paste into the store form)

> 0FFDAYS helps young athletes train on their own and counts their reps with
> the phone's camera and microphone. **Video and audio are processed on the
> device and are never uploaded or recorded.** Only counts are sent.
>
> A parent or guardian signs up first and must say yes before a child can
> train. We provide a demo parent and a demo athlete (sign-ins below). Everything
> in the demo is generated; no real child's data is involved.
>
> **To review:**
> 1. Open the app. Tap **Parent**. Under "Sign in with email and password",
>    enter the parent's email and password. Skip the first-visit walkthrough
>    or follow it.
> 2. You will see the child's results and the permission toggles (the parent
>    controls what the child can do).
> 3. **Account deletion:** scroll to the bottom of the parent page. **Delete my
>    account** deletes the parent's account; a checkbox chooses whether the
>    child's data is deleted too. "Delete their data" on the child's card
>    removes the child's training data.
> 4. To see the athlete side, sign out, tap **Athlete**, enter the athlete's
>    email and password, and choose a drill. The camera asks for permission; point it at any
>    moving object to see counting. A real wall-ball session is not needed.
> 5. Privacy policy: the link at the bottom of the first screen and parent page.
>
> **Camera and microphone** are used only to count reps while a drill is
> running. **Motion** is used to check the phone is propped up steady.
> **Notifications** (when enabled) remind a family about training; they can be
> refused with no loss of function.
>
> Directors and coaches run their programs on our website, not in this app.
>
> Parent: [PASTE EMAIL] / [PASTE PASSWORD]
> Athlete: [PASTE EMAIL] / [PASTE PASSWORD]

## Things a reviewer is likely to ask, and the honest answer

| Question | Answer |
|---|---|
| Is this just a website in a wrapper? | It is a shell around our web app, with native camera, microphone and motion access, alerts on the phone, sign-in links that open the app, and an offline screen. The product logic is shared with the website on purpose, so a fix reaches every phone without a store review. |
| Who is it for? | Families and clubs. Athletes are children; a parent must consent first. |
| Does it collect data from children? | Name, birth year, and training counts, only after a parent says yes. No location, photos, contacts or advertising IDs. |
| Why a camera? | To count reps on the device. Nothing is uploaded. |
| Can a parent delete everything? | Yes, from inside the app, as described above. |
| Third-party SDKs or ads? | No ads and no analytics. Alerts are delivered through Expo's push service and Apple. Film clips a coach adds play in YouTube's, Instagram's or Facebook's own player. |

## Before the reviewer arrives

- [ ] A privacy policy that a lawyer has read. Company name, city and email are filled in; add a street address if the lawyer asks.
- [x] Support URL: `https://app.0ffdays.com/app/support.html`.
- [ ] Someone reads the support email on that page.
- [ ] Rep counting verified inside the app on a real phone. A reviewer who opens
      the camera and sees nothing happen will reject it.
- [x] Review program and its two sign-ins (`scripts/review_account.py --show`).
- [ ] The two sign-ins pasted into the review form.
