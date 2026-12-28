# 0FFDAYS Help Menu (tap-only, no typing)

A fixed help menu. People tap a button, see an approved answer, and either go
back or tap "Still need help?". There is **no text box anywhere**, so nobody,
including a child, can type personal information into it, and nothing needs an
AI to interpret it.

The {CURLY_BRACE} items were filled in on December 22, 2026. Answers come from the
0FFDAYS help page, Privacy Policy, Program Terms and ops docs (December 2026).
To change what people see, edit this file only, then run
`python scripts/build_help_menu.py` (a test fails until you do).

---

## How it behaves (build rules)

1. **No free-text input.** Buttons only, on every screen.
2. **Every answer screen has three buttons:** "Back", "Main menu" and
   "Still need help?" (goes to **HELP**).
3. **Every menu screen has a red button at the bottom:** "I'm hurt or feel
   unsafe" (goes to **SAFE**).
4. **Show answers exactly as written.** No AI rewording, no added text.
5. **Nothing about price.** No screen mentions a price, cost, fee or amount.
6. **Log only which button was tapped** (screen IDs), with no names, accounts or
   device IDs, if you log anything at all.
7. If you do run it through an AI agent anyway, give it this single instruction:
   *"Display only the screens in this file, exactly as written, and move between
   them only when the user taps a button. Never generate any other text."*

---

## START: Who are you?

Buttons:
- I'm an athlete → **ATH**
- I'm a parent or guardian → **PAR**
- I'm a coach → **COA**
- I'm a program director → **DIR**
- I'm hurt or feel unsafe → **SAFE**

---

## ATH: Athlete menu

- I can't sign in → **L1**
- My reps aren't counting → **R1**
- Can my coach see my videos? → **P1**
- I'm hurt or feel unsafe → **SAFE**

## PAR: Parent menu

- I can't sign in / never got an invitation → **L2**
- The invitation went to the wrong person or child → **L4**
- Can anyone see my child's videos? → **P1**
- What information do you collect? → **P2**
- Who can see my child's results? → **P3**
- Who decides if my child trains? → **P4**
- Download or delete my child's data → **P5**
- Leaderboards and my child's name → **B1**
- My child's reps aren't counting → **R1**
- Film clips from YouTube, Instagram or Facebook → **P7**
- I'm hurt or feel unsafe → **SAFE**

## COA: Coach menu

- I can't sign in → **L3**
- How do I add or update a roster? → **D2**
- Parent invitations didn't send → **D3**
- An invitation went to the wrong person → **L4**
- Reps aren't counting for an athlete → **R1**
- Can I see athletes' videos? → **P1**
- Delete my account → **P6**
- I'm hurt or feel unsafe → **SAFE**

## DIR: Director menu

- I can't sign in → **L3**
- How do I set up my program? → **D1**
- How do I add or update a roster? → **D2**
- Parent invitations didn't send → **D3**
- Show or hide my program on the 0FFDAYS website → **D4**
- How do invoices work? → **V1**
- What happens if a payment is late? → **V2**
- Invoice problems or changes → **V3**
- Who can see athletes' data? → **P3**
- Delete my account → **P6**
- I'm hurt or feel unsafe → **SAFE**

---

## SAFE: I'm hurt or feel unsafe

Buttons:
- Something hurts or I feel sick → **S1**
- Someone is in danger right now → **S2**
- Someone is hurting me or making me feel unsafe → **S3**

**S1: Something hurts or I feel sick**
> Stop training now. Tell your parent and your coach. If it's serious or doesn't
> go away, see a doctor.
>
> If it's an emergency, call 911 right away.

**S2: Someone is in danger right now**
> Call 911 or get a trusted adult immediately.

**S3: Someone is hurting me or making me feel unsafe**
> I'm really sorry that's happening. It's not your fault, and you deserve to be
> safe.
>
> Please tell a trusted adult, like a parent, family member, teacher or school
> counselor, as soon as you can.
>
> You can call or text the Childhelp National Child Abuse Hotline at
> 1-800-422-4453, any time, day or night.
>
> If you're in danger right now, call 911.

---

## HELP: Still need help?

> Email mkallberg@k6-labs.com with the name of your program and what you were trying
> to do. A person will reply within two business days.
>
> Please don't send passwords, sign-in codes or sign-in links. We never need
> them.
>
> If you're an athlete, ask your parent or coach to email us for you.

---

## ANSWER SCREENS

### Signing in

**L1: I can't sign in (athlete)**
> Athletes sign in with a link from their parent or guardian.
> 1. Ask your parent to open their 0FFDAYS parent page and send you a new sign-in
>    link. A new link replaces the old one.
> 2. If the sign-in page says your program has paused sign-in, talk to your
>    coach.

**L2: I can't sign in or never got an invitation (parent)**
> 1. Invitations come by email from your program. Check your junk or spam folder.
> 2. Ask your coach or director to send the invitation again. Invitations can be
>    used once and expire after 14 days.
> 3. If you made a password, use "Forgot your password?" on the sign-in page:
>    https://app.0ffdays.com/

**L3: I can't sign in (coach or director)**
> 1. Use "Forgot your password?" on the sign-in page: https://app.0ffdays.com/
> 2. On a device you haven't used before, we email you a code to finish signing
>    in. It lasts 10 minutes. Check your junk or spam folder if it doesn't
>    arrive.

**L4: The invitation went to the wrong person or child**
> Please don't use that invitation. Ask your coach or director to check the
> parent email on the roster and send a new one.
>
> If someone has already signed in who shouldn't have, tap "Still need help?"
> and email us right away.

### Reps and camera

**R1: Reps aren't counting**
> 1. Allow the camera and microphone when the phone asks. If you said no, turn
>    them on in the phone's Settings for 0FFDAYS, then open the app again.
> 2. Prop the phone up so it stays still and can see you.
> 3. Train somewhere with good light, and avoid a bright window behind you.
> 4. A noisy room can affect counting, because the microphone listens for the
>    ball.
>
> The camera can miss reps, so treat the count as a close guide.

### Privacy and data

**P1: Can anyone see the videos?**
> No. There are no videos of athletes. The camera never records: it is used live
> on the phone to count reps, and no video or photo is made, saved or sent to us,
> a coach or anyone else. Only the counts leave the phone. Athletes can't record
> or send video of themselves.

**P2: What information do you collect?**
> - The athlete's name and birth year (not their full birthday)
> - The parent's name, email and mobile number
> - Training results: which drill, how many reps, which hand, how long and when
> - Soreness or pain an athlete reports, and how they feel on a check-in, so
>   training eases or stops when something hurts
> - A sign-in key saved on the phone, and the internet address it connects
>   from, to keep you signed in and to stop anyone guessing codes
>
> We don't ask for a child's address, school, photo, precise location or social
> media. The camera picture, microphone sound and motion readings are processed
> on the phone and not sent. There's no advertising, no selling of data, and no tracking across other
> apps or sites.
>
> Full details are in our Privacy Policy: https://app.0ffdays.com/app/privacy.html

**P3: Who can see results?**
> - An athlete sees their own results.
> - Parents see their child's results and everything sent to their child.
> - Coaches and the program director see results for athletes on their teams.
>   They never see video.
> - Other programs can't see anything about yours.
> - 0FFDAYS support staff can view a program, read-only, to keep it working, and
>   every view is recorded.

**P4: Who decides if my child trains?**
> You do. A parent or guardian signs up first and decides whether their child may
> train. Nothing starts until you say yes, and you can take back that yes at any
> time from your parent page.

**P5: Download or delete my child's data**
> You can do this yourself, any time, from your parent page:
> - Download everything we hold about your child
> - Delete your child's data
> - Delete your own account
>
> Deleted data is removed from the live service right away. It may stay in
> nightly backups for up to 14 days, then it's gone.

**P6: Delete my account (coach or director)**
> Instructions are here: https://app.0ffdays.com/app/delete-account.html

**P7: Film clips from YouTube, Instagram or Facebook**
> Clips a coach adds from YouTube, Instagram or Facebook play in that site's own
> player, so the phone connects to that site while the clip plays. We don't send
> them who your child is. Instagram and Facebook clips aren't shown to athletes
> under 13.

### Leaderboards

**B1: Leaderboards and my child's name**
> Team leaderboards only appear if the program director turns them on. Only the
> team sees them (and the team's parents, if the director chooses).
>
> A child's full name only shows if a parent agreed to it. Otherwise it shows
> their first initial and jersey number.

### Directors and coaches

**D1: How do I set up my program?**
> 1. Sign up with your program name, sport and your name. Your director code is
>    shown once, so save it.
> 2. Add your teams. You can paste many names at once, one per line.
> 3. Add a coach for each team with their name and email. They're emailed a
>    sign-in link.
> 4. Upload each team's roster. Include a Parent Email column so parents get
>    invited.
> 5. Set your season dates.
> 6. Send the parent invitations.

**D2: How do I add or update a roster?**
> Export your roster as a CSV or spreadsheet file (from TeamSnap, SportsEngine or
> any spreadsheet). Upload it on your dashboard, check the preview, then import.
> Only a player name is required. Add a Parent Email column so parents are
> invited.

**D3: Parent invitations didn't send**
> If your program hasn't turned on automatic email yet, your dashboard shows a
> "Send these from your own email" box with a ready-made email for each parent.
> Use the Copy buttons and send them from your own email account.

**D4: Show or hide my program on the 0FFDAYS website**
> In your director dashboard, under your badge, turn "Show my program on the
> 0FFDAYS website" off. It comes off the list straight away. Only your program
> name, sport and badge are ever shown, never players or rosters.

### Invoices (directors only)

**V1: How do invoices work?**
> Nothing is billed until your program sets its season dates and we send an
> invoice. You'll get one invoice per season by email, and you can pay by card or
> bank transfer. Athletes added later go on a separate catch-up invoice.

**V2: What happens if a payment is late?**
> Your athletes keep training and your coaches keep their dashboards. Until the
> invoice is paid, you just can't add new athletes, teams or staff.

**V3: Invoice problems or changes**
> For invoice questions, a different billing email, tax forms or paying by check,
> tap "Still need help?" and email us with your program name.

---

## Before launch

- Fill in every {CURLY_BRACE} item.
- Tap through every path on a phone and check each answer is still true in the
  app.
- Make sure the S3 screen is easy to reach on every menu.
- Have the lawyer reviewing the Privacy Policy look at this menu too.
