# Universal Links & Sign in with Apple Setup

This guide covers the remaining steps to activate Universal Links and Sign in with Apple for the 0FFDAYS app (`com.offdays.app`) on the domain `app.0ffdays.com`.

---

## 1. Find Your Team ID

1. Sign in to [developer.apple.com](https://developer.apple.com).
2. Click **Account** → **Membership details**.
3. Your **Team ID** is the 10-character alphanumeric string (e.g. `AB12CD34EF`) listed under *Team ID*.

---

## 2. Replace the TEAMID Placeholder

Open the Apple App Site Association file:

```
offdays/web/static/.well-known/apple-app-site-association
```

Replace every occurrence of `TEAMID` with your actual Team ID. For example:

```json
"appIDs": ["AB12CD34EF.com.offdays.app"]
```

and

```json
"apps": ["AB12CD34EF.com.offdays.app"]
```

---

## 3. Update app.json (Expo)

In `mobile-expo/app.json`, add `associatedDomains` under the `ios` key:

```json
{
  "expo": {
    ...
    "ios": {
      ...
      "associatedDomains": [
        "applinks:app.0ffdays.com",
        "webcredentials:app.0ffdays.com"
      ]
    }
  }
}
```

The `applinks:` entry enables Universal Links; `webcredentials:` enables Sign in with Apple credential sharing.

---

## 4. Deploy the AASA File

The `.well-known/` directory is already inside `offdays/web/static/`, which is served by the FastAPI app. When you deploy the backend, the file will be reachable automatically.

**Requirements Apple enforces — verify before submitting:**

| Requirement | Detail |
|---|---|
| URL | `https://app.0ffdays.com/.well-known/apple-app-site-association` |
| Content-Type | `application/json` |
| No redirect | Must respond **200 OK** directly — no 301/302 to another URL |
| HTTPS only | Plain HTTP is not accepted |

To confirm the file is served correctly after deploy, run:

```bash
curl -sI https://app.0ffdays.com/.well-known/apple-app-site-association
# Look for: Content-Type: application/json and HTTP/2 200

curl -s https://app.0ffdays.com/.well-known/apple-app-site-association | python3 -m json.tool
# Should pretty-print the JSON without errors
```

You can also paste the URL into Apple's [AASA Validator](https://branch.io/resources/aasa-validator/) for a quick sanity check.

---

## 5. Rebuild with EAS

After updating `app.json` and confirming the AASA file is live, trigger a new production build:

```bash
cd mobile-expo
eas build --platform ios --profile production
```

Once the build is approved and distributed (TestFlight or App Store), tapping a link like `https://app.0ffdays.com/app/anything` will open the app directly instead of the browser.

---

## Summary Checklist

- [ ] Team ID retrieved from Apple Developer Membership page
- [ ] `TEAMID` replaced in `offdays/web/static/.well-known/apple-app-site-association`
- [ ] `associatedDomains` added to `ios` block in `mobile-expo/app.json`
- [ ] Backend deployed; AASA URL returns `200 OK` with `Content-Type: application/json` and no redirect
- [ ] EAS build triggered and distributed
