# Store listing and compliance notes

Working notes for the Apple App Store and Google Play submissions. Nothing here
has been submitted, and none of the store accounts exist yet. **Every policy
statement below must be re-checked against the store's current rules on the day
you submit: they change, and this was written from memory of them, not from a
live read.**

**The answers to type into App Store Connect (privacy label, age rating, Kids Category, listing text) are in
`APP_STORE_ANSWERS.md`, drafted from Apple's pages on 2026-12-07. Where that file and this one differ, that one wins.**

## What the app is

0FFDAYS: a phone counts a young athlete's reps (wall ball, shooting) using the
camera and microphone, and their coach sees that the work was done. A parent
signs up first, says yes, and sends the child a link.

**Short description (80 chars):** Count your reps. Your video never leaves your phone.

**Long description (draft):**
> Train on your own, get credit for it. Prop your phone up, pick a drill, and
> 0FFDAYS counts your reps. Your coach sees that you put the work in.
>
> Built for families and clubs. A parent or guardian signs up first, decides
> whether their athlete can train, and sends them a link. Nothing starts until
> they say yes.
>
> Your video never leaves your phone. It is analysed on the device and is not
> uploaded or stored. Only the counts are sent: reps, which hand, how long.
>
> Directors and coaches run their program from the website.

Keywords: lacrosse, wall ball, training, youth sports, shooting, reps, team.

## Who the users are, and why it matters

Athletes are children, many under 13. That puts the app under:

- **US COPPA** (children under 13): needs verifiable parental consent before
  collecting personal information. The parent-first flow is built for this, but a
  lawyer must confirm it meets "verifiable" under the FTC rule.
- **Apple:** guideline 1.3 (Kids Category) and 5.1.4 (children's privacy). If the
  app is placed in the Kids Category there are strict limits: no third-party
  analytics or advertising, and a parental gate before any link out of the app.
  Decide on purpose whether to apply for the Kids Category. It is not required, and
  the app is aimed at families and clubs as much as at children.
- **Google Play:** the Families policy applies if children are a target audience.
  It requires declaring the target age groups, and limits SDKs and data collection.

Do not pick an age range casually. Declaring "ages 8 and up" is a promise about
who the app is for, and it changes which rules apply.

## Data the stores ask you to declare

Apple "App Privacy" and Google "Data safety". Based on `offdays/web/static/privacy.html`:

| Data | Collected | Linked to the user | Used for | Shared |
|---|---|---|---|---|
| Name | Yes | Yes | App functionality | No |
| Email address | Yes (parents, coaches) | Yes | App functionality | No |
| Phone number | Yes (parents, coaches) | Yes | App functionality | No |
| Birth year (not full date) | Yes | Yes | App functionality | No |
| Fitness / exercise data (reps, drills) | Yes | Yes | App functionality | No |
| Videos | **Only** film a coach chooses to upload for a team. An athlete's video is never collected | Yes | App functionality | No |
| Audio | Not collected: processed on device | | | |
| Device ID (push token) | Yes, only if notifications are allowed | Yes | App functionality (alerts) | Sent to Expo's push service, which delivers through Apple or Google |
| Precise location | No | | | |
| Contacts, photos, browsing history | No | | | |
| Advertising or tracking data | No | | | |

Tracking: **none.** Say "No" to tracking in Apple's App Tracking Transparency.
Encryption: standard HTTPS only (`ITSAppUsesNonExemptEncryption` is already `false`).

Notifications (added with the Expo app, `mobile-expo/`): the words of an alert pass through Expo's push service
and Apple or Google on the way to the phone. That is a third party handling a child's first name, so it is in the
privacy policy and must be in the privacy answers. It also bears on the Kids Category, which limits third parties:
another reason to decide that category on purpose. Nothing is sent at night (8am to 9pm only).

## Known gaps that will block or delay review

1. ~~No in-app way for a parent to delete their own account.~~ **Built.** The
   parent portal has "Delete my account" (`POST /api/guardians/erase-account`).
   The parent chooses whether their athlete's data goes too; an athlete with
   another parent is never deleted by it, and a child whose only parent is
   gone is paused. Apple 5.1.1(v) and Google both want this reachable inside
   the app: a reviewer has to be able to find it, so mention where in the
   review notes (parent portal, bottom of the page).
2. **The privacy policy and terms are no longer marked draft** (the owner's decision, 2026-12-26). A lawyer's read is
   still recommended. The contact block is filled in (K6 Labs LLC,
   Nashville, TN, an email) but has no street address. It must be reviewed by a lawyer
   who handles children's privacy.
3. **No reviewer login.** Apple and Google reviewers need a way in. Create a demo
   program with a parent already signed up and give them the link in the review notes.
4. **Camera, microphone and motion inside the app shell are untested** (see
   `mobile/README.md`). If rep counting does not work in the shell, there is no app.
5. **Apple 4.2 (minimum functionality).** An app that is only a website gets
   rejected. This one uses the camera, microphone and motion sensors, which helps,
   but there is no guarantee. Push notifications would help further.
6. **Directors and coaches use the web.** That is fine, but the store listing and
   screenshots should show the athlete and parent experience, which is what the
   app is for. A reviewer who signs in as a director will see a dense dashboard
   built for a computer.

## Google Play listing

- **App name:** 0FFDAYS
- **Short description (80 max):** Prop your phone up, pick a drill, and it counts your reps. Your coach sees it.
- **Full description:** the Apple description in `APP_STORE_ANSWERS.md` section 4, plus this paragraph after its
  first one:

  > Drills for lacrosse, soccer, basketball, volleyball, softball, baseball, hockey, football, cheer, dance,
  > gymnastics, swimming, track and field, tennis and more. In cheer, dance and gymnastics every rep is counted and
  > nothing is scored on how it looked.

- **Category:** Sports. **Tags:** Sports, Fitness.
- **Graphics:** the 1080 x 1920 phone set and the 1024 x 500 feature graphic (`APP_STORE_ANSWERS.md` section 5).
- **Target audience:** includes under 13, so the Families Policy applies (privacy policy section "App store rules
  for children's privacy"). Ads: none.
- **Data safety:** the table above. Data is encrypted in transit; users can ask for deletion
  (`https://app.0ffdays.com/app/delete-account.html`).
- **Account type matters for timing:** an organization account (K6 Labs LLC) goes straight to production after
  review. A personal account made after November 2023 must first run a closed test with 12 testers for 14 days.

## Accounts and costs

| | Cost | Notes |
|---|---|---|
| Apple Developer Program | $99 per year | Needs an Apple ID. An organization account needs a D-U-N-S number (free, takes days to weeks). An individual account is faster but shows your personal name as the seller. |
| Google Play Console | $25 once | Created by the owner under K6 Labs LLC (organization), per the owner. An organization account skips the 12-tester, 14-day closed test. Confirm the account type on the Play Console's account page. |
| A Mac | None | Not needed: `mobile-expo/` builds for iPhone in Expo's cloud. |

## Order of work

1. Test the shell on a real Android phone: camera, microphone, motion. (Needs a JDK and Android Studio.)
2. ~~Build in-app deletion of the parent's own account.~~ Done.
3. Lawyer review of the privacy policy; confirm the contact block.
4. Real app icon (1024x1024) and screenshots in each store's sizes.
5. Create the store accounts; set up the demo reviewer program.
6. TestFlight and Google internal testing with a few real families.
7. Submit.
