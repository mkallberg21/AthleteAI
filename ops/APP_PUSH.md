# Alerts on the phone

Code: `offdays/app_push.py`, `mobile-expo/src/push.ts`, `mobile-expo/src/bridge.ts`. Tests: `tests/test_app_push.py`,
`mobile-expo/src/bridge.test.ts`.

Someone who has the 0FFDAYS app and is signed in on it gets their alerts on the phone as well as in the app: a note
from a coach, a new challenge, a badge, and for a parent the copy of what their child was sent. The words on the
phone are the alert's own title and text.

## How a phone gets on the list

1. Inside the app, the page tells the app who is signed in (`api.js` `tellApp`). In a browser this does nothing.
2. The app asks the phone for permission to show notifications, gets a device token from Expo's push service and
   posts it to `POST /api/notifications/device` as that person.
3. Signing out posts `POST /api/notifications/device/forget`.

A phone belongs to whoever signed in on it last. Erasing an athlete forgets their phones.

## When something is sent

- Right after any request that made an alert (a coach's message, a session that earned something), and from the
  hourly job as the safety net.
- Only between 8am and 9pm by the program's clock. What is made at night is held and goes in the morning.
- Never an alert older than 18 hours, one from before the phone signed in, or one already read in the app.
- Once. An alert whose send failed is not tried again: it is still in the app, and a late repeat is worse than none.
- A phone the app was deleted from is retired the first time the push service says so.

## Switching it off

Set `OFFDAYS_APP_PUSH=0` on the server to stop sending right after requests. The hourly job still sends; with no
phone registered there is nothing for it to send. Nobody receives anything until a build of the app with
notifications is on a phone.
