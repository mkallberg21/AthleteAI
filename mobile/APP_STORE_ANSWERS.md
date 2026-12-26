# App Store Connect: the answers, drafted

What to type into App Store Connect once the developer account exists. Drafted on 2026-12-07 from the code, the
privacy page (`offdays/web/static/privacy.html`) and Apple's own pages as they read that day:

- App privacy details: https://developer.apple.com/app-store/app-privacy-details/
- Age rating values: https://developer.apple.com/help/app-store-connect/reference/app-information/age-ratings-values-and-definitions/
- Review guidelines 1.3, 2.3.8, 4.2, 5.1.4: https://developer.apple.com/app-store/review/guidelines/
- Screenshot specifications: https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications/

**Nobody has seen the forms themselves yet** (they need the account). The questions may be worded differently
from the reference pages. Where an answer below is a judgment call it says so. The privacy answers are a legal
statement: have the lawyer who reviews the privacy policy read section 2 too.

## 1. Kids Category: recommended answer is no

Do not apply for the Kids Category. List the app under **Sports**, with **Health & Fitness** as the second category.

Why not:

- Guideline 1.3 says Kids Category apps "may not send personally identifiable information or device information
  to third parties". A phone alert sends the alert's words (which can include a child's first name) and a code for
  the phone to Expo, and through it to Apple. Film clips play in YouTube's, Instagram's and Facebook's players.
- It forbids links out of the app unless they sit behind a parental gate. Links that are not ours open in the
  phone's browser, with no gate.
- It is a one-way door: "once customers expect your app to follow the Kids Category requirements, it will need to
  continue to meet these guidelines in subsequent updates, even if you decide to deselect the category".
- The people who install it first are parents, and coaches use it too. It is a club's training tool, not a
  children's app.

What follows from saying no:

- **Guideline 2.3.8 / 5.1.4:** an app outside the Kids Category "cannot include any terms in app name, subtitle,
  icon, screenshots or description that imply the main audience for the app is children". So the listing says
  "athletes", "families" and "clubs", never "for kids" or "for children". Section 4 below is written that way.
- **Children's privacy law still applies in full.** Guideline 5.1.4 covers any app that collects personal
  information from a minor, in the category or not: a privacy policy, and compliance with COPPA. The parent-first
  flow is the answer to that; whether it is "verifiable" consent is the lawyer's call.
- A reviewer may still ask why an app used by under-13s is not in the category. The answer: a parent or guardian
  must sign up and consent before a child can use it, the account holder is the adult, and the app is run by
  the athlete's club.

## 2. App Privacy ("nutrition label")

Apple counts data as collected when it leaves the phone and is kept. What the web pages inside the app send
counts the same as what the app itself sends.

**Tracking: No.** No data is linked with other companies' data for advertising, and none goes to a data broker.

Every "Yes" below is: **linked to the user: yes; used for: App Functionality only; used for tracking: no.**

| Apple's data type | Answer | What it is here |
|---|---|---|
| Contact Info: Name | Yes | Athlete, parent, coach and director names |
| Contact Info: Email Address | Yes | Parents, coaches, directors. Never an athlete's |
| Contact Info: Phone Number | Yes | Parents, coaches, directors |
| Contact Info: Physical Address | No | |
| Contact Info: Other User Contact Info | No | |
| Health & Fitness: Health | No | |
| Health & Fitness: Fitness | Yes | Which drill, reps, which hand, how long, when |
| Financial Info (all) | No | No payment is taken in the app |
| Location (precise, coarse) | No | |
| Sensitive Info | No | |
| Contacts | No | |
| User Content: Emails or Text Messages | No | The app does not read the phone's messages |
| User Content: Photos or Videos | Yes | Only film a coach chooses to upload for a team. An athlete's video is never collected |
| User Content: Audio Data | No | Sound is analysed on the phone and never sent |
| User Content: Gameplay Content | No | |
| User Content: Customer Support | No | |
| User Content: Other User Content | Yes | A coach's or director's message to a player or team; work an athlete types in |
| Browsing History | No | |
| Search History | No | |
| Identifiers: User ID | Yes | The account |
| Identifiers: Device ID | Yes | The code that stands for the phone, for alerts (goes to Expo and Apple); a hash of a random device name for staff sign-in |
| Purchases | No | |
| Usage Data: Product Interaction | Yes | Whether a film clip was watched and how far, so a coach sees who has seen it |
| Usage Data: Advertising Data | No | |
| Usage Data: Other Usage Data | No | |
| Diagnostics (crash, performance, other) | No | The app has no crash or analytics service |
| Surroundings: Environment Scanning | No | |
| Body: Hands, Head | No | The camera picture is analysed on the phone; only counts are sent |
| Other Data: Other Data Types | Yes | Birth year (not a full birthday) |

Judgment calls, for the lawyer:

- **Camera and body position.** Nothing from the camera leaves the phone, so "Body" and "Photos or Videos" are
  answered for uploads only. If a future version sends pose data, this changes.
- **Other User Content** is answered yes to be safe. Coaches write messages on the website far more than in the
  app, but they can sign in to the app.
- **YouTube, Instagram and Facebook players.** Those companies collect what their own players collect when a clip
  is opened. Apple asks about data collected by "you and your third-party partners"; an embedded player is the
  closest thing here to a third-party partner. The privacy policy names all three. Ask whether the label needs
  more than what is above.

Privacy policy URL: `https://app.0ffdays.com/app/privacy.html` (still marked as a draft for legal review: that
banner must go before submission).

Gaps in the privacy page found while drafting this, to fix in the same legal pass:

- It does not mention the record of who opened a player's record (`offdays/access_log.py`), which a parent can read.
- It does not mention that a coach's or director's sign-in remembers a device (a hash of a random name).
- It says nothing about work an athlete types in ("Did something the camera can't see?").

## 3. Age rating questionnaire

| Question area | Answer | Why |
|---|---|---|
| Parental controls | Yes | A parent decides whether the child may train, and can download or delete the child's data |
| Age assurance | No (judgment call) | Birth year comes from the roster or the parent and is used for training amounts and to hide Instagram and Facebook clips from under-13s. Nobody's age is checked |
| Unrestricted web access | No | Only `app.0ffdays.com` loads in the app |
| User-generated content | No | Nothing a user makes is distributed broadly. A coach's film goes to that coach's program only |
| Social media | No | |
| Messaging and chat | Yes (judgment call) | Coaches and directors send messages to players. It is one way: nobody can reply in the app, and parents get a copy |
| Shared location | No | |
| Advertising | No | |
| Contests, gambling, loot boxes | No | Challenges have no chance element and no prize from the app |
| Profanity, horror, alcohol, violence, sexual content | None | |
| Medical or treatment information | None | |
| Health or wellness topics | **Yes** (so the app is rated 9+) | Drills with daily amounts are exercise recommendations; see below |

**Decided 2026-12-07 by the owner: answer yes, accept 9+.** The reasoning:

**The one that changes the rating.** Apple's definition of "Health or Wellness Topics" is "content that provides
self-care or lifestyle recommendations. May include: calorie tracking, dieting advice, or exercise
recommendations." Drills with daily amounts are arguably exercise recommendations. Answering yes makes the app
**9+**; answering no keeps it **4+**. Recommended: **answer yes and accept 9+.** It is the honest reading, and a
wrong answer found later is a reason for removal. The cost: a phone whose parental controls allow only 4+ apps
will not install it, and the club has players under 9 only if a younger age group joins. If under-9 teams matter,
raise this with the lawyer before submitting.

## 4. Listing text

No "kids", "children" or "youth" anywhere in it (guideline 2.3.8, see section 1).

- **Name:** 0FFDAYS
- **Subtitle:** Count your reps. Get credit.
- **Category:** Sports. Secondary: Health & Fitness.
- **Keywords:** lacrosse,soccer,basketball,volleyball,softball,baseball,hockey,football,cheer,dance,reps,drills
  (95 of Apple's 100 characters. Every sport in the app has drills; the listing should not read as lacrosse only.)
- **Promotional text:** Prop your phone up, pick a drill, and it counts your reps. Your coach sees the work. Your
  video never leaves your phone.
- **Description:**

> Train on your own and get credit for it. Prop your phone up, pick a drill, and 0FFDAYS counts your reps with the
> camera. Your coach sees that you put the work in.
>
> Your video never leaves your phone. It is analysed on the device and is not uploaded or stored. Only the counts
> are sent: which drill, how many reps, which hand, how long.
>
> Built for clubs and families. A parent or guardian signs up first, decides whether their athlete can train, and
> sends them a sign-in link. Nothing starts until they say yes. Parents see their own athlete's progress and
> everything a coach sends them.
>
> Weekly challenges, streaks and badges reward showing up, not raw volume. Training amounts are set for the
> athlete's age.
>
> 0FFDAYS is used through a club. Directors and coaches run their program on the website.

- **Support URL:** `https://app.0ffdays.com/app/support.html` (the Help page; the sign-in page and the parent page link to it).
  The email on it must be one somebody reads.
- **Marketing URL:** optional.
- **Copyright:** 2026 K6 Labs LLC (or your own name, if the account is an individual one).
- **Sign-in required:** yes. Reviewer sign-ins come from the demo copy (`REVIEWER_NOTES.md`).
- **Export compliance:** standard HTTPS only; `usesNonExemptEncryption` is already `false` in `app.json`.
- **Content rights:** the app shows third-party video only inside that company's own player (YouTube, Instagram,
  Facebook). Nothing is downloaded or copied.

Character limits were not checked against the form; it will say if something is too long.

## 5. Screenshots

Made from generated demo programs, one per sport, with no real family, club or club logo in them. Only the 0FFDAYS
logo appears in anything for the store (the owner's rule, 2026-12-07); `store-raw.mjs` stops if a real club's logo
or name is on a page.

```
# one made-up program per sport (any sport the app offers; lacrosse and soccer take --club for a made-up name)
python scripts/seed_demo.py --db <dir>/basketball.db --sport basketball
python scripts/seed_demo.py --db <dir>/lacrosse.db --sport lacrosse --club "Riverside Lacrosse"
# serve each one in turn (OFFDAYS_DB_PATH=<db> uvicorn offdays.api:app --port 8751), then the raw phone shots:
node scripts/ui/store-raw.mjs http://127.0.0.1:8751 <tokens.json> <raw>/<sport> <width> <height>
# captioned store images (and the Play feature graphic with FEATURE=1):
node scripts/ui/store-compose.mjs <raw> <out> <W> <H>
```

The tokens file is `{"athlete": ..., "parent": ...}` from the seeder's printout (first athlete, who has the parent).

Eight images, each a sport: lacrosse, soccer, basketball, volleyball, softball, hockey, cheer, and the parent page
(football). The Play feature graphic lists fourteen sports by name and "and more".

| Set | Raw viewport | Composed size | Store |
|---|---|---|---|
| Google Play phone | 360 x 640 | 1080 x 1920 (9:16) | Play. Apple's sizes are too tall for Play, which refuses anything over 2:1. |
| Apple medium | 402 x 874 | 1206 x 2622 | "iPhone with Dynamic Island (medium display)", the required set |
| Apple large | 430 x 932 | 1290 x 2796 | "iPhone with Dynamic Island (large display)" |
| Play feature graphic | | 1024 x 500 | Play, required |

PNG with no transparency. iPad screenshots are not needed (`supportsTablet` is false). The finished files live
outside the repository (`Documents/0FFDAYS store images`), because they are build output.

- [ ] Compare them with the real app on a phone once a build exists.

## 6. Still needed before pressing Submit

- [ ] Developer account, and the choice between an individual and K6 Labs LLC (the seller name shown on the store).
- [ ] The app tested on a real iPhone (`mobile-expo/README.md`, "Try it on an iPhone today").
- [ ] Reviewer demo copy and its two sign-ins.
- [ ] Lawyer's read of the privacy policy and of sections 1 to 3 here.
