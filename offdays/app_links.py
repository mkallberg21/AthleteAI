"""Links in an email or a text opening the phone app instead of the browser.

An iPhone asks a website "which app may open your links?" by fetching `/.well-known/apple-app-site-association`.
Until this answers, a sign-in link a parent texts to a child opens Safari even when the app is installed.

The answer names the app as `<Apple Team ID>.<bundle id>`. The Team ID exists only once the Apple Developer account
does, so it is read from `OFFDAYS_APPLE_TEAM_ID`; with none set the address answers 404, which an iPhone reads as
"no app". Only the two pages a family is sent links to are claimed: the sign-in page and the parent page. A coach
tapping a link to the dashboard stays in the browser, where the dashboard belongs.
"""
from __future__ import annotations

import os
import re
from typing import Any

BUNDLE_ID = "com.offdays.app"
#: The only pages whose links open the app.
PAGES = ("/app/index.html", "/app/parent.html")


def team_id() -> str:
    """The Apple Team ID if one is set and looks like one (ten letters and digits), else empty."""
    value = os.environ.get("OFFDAYS_APPLE_TEAM_ID", "").strip()
    return value if re.fullmatch(r"[A-Z0-9]{10}", value) else ""


def association() -> dict[str, Any] | None:
    team = team_id()
    if not team:
        return None
    return {
        "applinks": {
            "details": [{
                "appIDs": [f"{team}.{BUNDLE_ID}"],
                "components": [{"/": page, "comment": "links a family is sent"} for page in PAGES],
            }],
        },
    }
