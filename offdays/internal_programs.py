"""Programs we make for ourselves, not customers: the UI health check's throwaway programs and the app store review
program (scripts/review_account.py).

They are left out of the operator's customer and money pages, the website banner, and every list that ranks or
compares athletes across programs, so a made-up athlete never sits on a real child's board and a real child never
sits on a reviewer's.
"""
from __future__ import annotations

#: Program names that start with one of these are ours.
PREFIXES = ("UI health", "0FFDAYS App Review")

#: The app store review program's name.
REVIEW_PROGRAM = "0FFDAYS App Review"


def is_internal(name: str | None) -> bool:
    return any((name or "").startswith(p) for p in PREFIXES)


#: SQL for the ids of these programs, for `org_id NOT IN (...)`. Built from fixed text, never from input.
INTERNAL_ORG_IDS = (
    "SELECT id FROM organizations WHERE "
    + " OR ".join("name LIKE '" + p.replace("'", "''") + "%'" for p in PREFIXES)
)
