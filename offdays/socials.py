"""A club's social media accounts: reading them off its own website, and keeping the addresses tidy.

Used by the master admin's club list. Two jobs, both pure enough to test without the network:

* **normalize** turns what a person typed or a sheet held (a full address, ``@handle``, ``instagram.com/club``) into one
  canonical https address per platform, or nothing. Share buttons, single posts, embeds and the platforms' own home
  pages are not a club's account and come back empty.
* **from_html** reads a page's links and keeps, per platform, the account the page links to most. Accounts of the
  website builders, league software and governing bodies that sit in the footers of thousands of club sites
  (SportsEngine, LeagueApps, US Youth Soccer...) are skipped, because they are not the club's.

**fetch_page** reads a club's home page from the server, safely: http and https only, standard ports only, every
address the name resolves to has to be a public one (no loopback, private, link-local or cloud metadata ranges), the
connection goes to the address that was checked (so a second DNS answer cannot swap it), at most four redirects, each
checked the same way, and at most 1.5 MB in eight seconds. Nothing is sent but a plain GET with a browser-like
User-Agent; no cookies, no forms, nothing stored about the site beyond the account addresses found.
"""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
from collections import Counter
from html import unescape
from typing import Callable
from urllib.parse import urljoin, urlsplit

PLATFORMS = ("facebook", "instagram", "x", "tiktok", "youtube", "linkedin")
LABELS = {"facebook": "Facebook", "instagram": "Instagram", "x": "X (Twitter)", "tiktok": "TikTok",
          "youtube": "YouTube", "linkedin": "LinkedIn"}

# Accounts that are on many club sites but belong to the site builder, the league software or a governing body.
_NOT_THE_CLUB = frozenset(h.lower() for h in (
    "sportsengine", "sportngin", "sportsengineinc", "sportsengine_", "leagueapps", "teamsnap", "teamsnapapp", "wix",
    "wixcom", "squarespace", "godaddy", "weebly", "bluesombrero", "stacksports", "stack_sports", "demosphere",
    "gotsport", "gotsoccer", "jerseywatch", "leaguelineup", "teamsideline", "siplay", "playmetrics", "byga",
    "sportsplus", "3step", "3stepsports", "ussoccer", "usyouthsoccer", "usclubsoccer", "ussoccerfoundation", "ayso",
    "usavolleyball", "usaswimming", "usagym", "usagymnastics", "usahockey", "usalacrosse", "uslacrosse", "usasoftball",
    "littleleague", "popwarner", "popwarnerfootball", "usafootball", "nflflag", "nfl", "aau", "aausports",
    "usatf", "ncaa", "maxpreps", "hudl", "gamechanger", "gc", "sportsrecruits", "ncsa", "ncsasports", "facebook",
    "instagram", "twitter", "x", "tiktok", "youtube", "linkedin", "meta", "google", "googleplay", "apple", "appstore",
    "sharer", "share", "intent", "home", "login", "signup", "help", "about", "privacy", "policies", "legal", "terms",
    "watch", "embed", "explore", "accounts", "hashtag", "search", "i", "p", "reel", "reels", "stories", "tv",
    "events", "groups", "pages", "plugins", "tr", "dialog", "photo", "photos", "videos", "video", "music", "shorts",
    "playlist", "results", "feed", "channel", "c", "user", "company", "school", "in",
))

_HANDLE = re.compile(r"^@?([A-Za-z0-9_.\-]{2,60})$")


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    for p in ("www.", "m.", "mobile.", "web.", "business.", "en-us.", "touch."):
        if host.startswith(p):
            host = host[len(p):]
    return host


def _ok(handle: str) -> bool:
    return bool(handle) and handle.lower().strip("._-") not in _NOT_THE_CLUB and not handle.lower().startswith("hashtag")


def normalize(platform: str, value: str) -> str:
    """The canonical address of a club's account on one platform, or "" when `value` is not one."""
    v = unescape((value or "").strip()).strip("'\" ")
    if not v or platform not in PLATFORMS:
        return ""
    m = _HANDLE.match(v)
    if m and (v.startswith("@") or "." not in m.group(1).strip(".")):  # a bare handle: @dawgs.lax, dawgslax
        h = m.group(1)
        if not _ok(h):
            return ""
        return {"facebook": f"https://www.facebook.com/{h}", "instagram": f"https://www.instagram.com/{h}",
                "x": f"https://x.com/{h}", "tiktok": f"https://www.tiktok.com/@{h}",
                "youtube": f"https://www.youtube.com/@{h}", "linkedin": ""}[platform]
    if v.startswith("//"):
        v = "https:" + v
    if not re.match(r"^https?://", v, re.I):
        v = "https://" + v
    host = _host(v)
    try:
        parts = urlsplit(v)
    except ValueError:
        return ""
    path = [p for p in parts.path.split("/") if p]
    if platform == "facebook" and host in ("facebook.com", "fb.com", "fb.me"):
        if path and path[0] == "profile.php":
            pid = re.search(r"(?:^|&)id=(\d{5,25})(?:&|$)", parts.query or "")
            return f"https://www.facebook.com/profile.php?id={pid.group(1)}" if pid else ""
        if len(path) >= 2 and path[0] == "pages":  # facebook.com/pages/Club-Name/123456
            return f"https://www.facebook.com/{'/'.join(path[:3])}" if _ok(path[1]) else ""
        if len(path) >= 2 and path[0] in ("groups", "people"):
            return f"https://www.facebook.com/{path[0]}/{path[1]}" if _ok(path[1]) else ""
        if path and _ok(path[0]) and re.fullmatch(r"[A-Za-z0-9.\-_]{2,80}", path[0]):
            return f"https://www.facebook.com/{path[0]}"
        return ""
    if platform == "instagram" and host in ("instagram.com", "instagr.am"):
        if path and _ok(path[0]) and re.fullmatch(r"[A-Za-z0-9._]{1,30}", path[0]):
            return f"https://www.instagram.com/{path[0]}"
        return ""
    if platform == "x" and host in ("x.com", "twitter.com"):
        if path and _ok(path[0]) and re.fullmatch(r"[A-Za-z0-9_]{1,15}", path[0]):
            return f"https://x.com/{path[0]}"
        return ""
    if platform == "tiktok" and host == "tiktok.com":
        if path and path[0].startswith("@") and _ok(path[0][1:]) and re.fullmatch(r"@[A-Za-z0-9._]{2,24}", path[0]):
            return f"https://www.tiktok.com/{path[0]}"
        return ""
    if platform == "youtube" and host in ("youtube.com",):
        if path and path[0].startswith("@") and _ok(path[0][1:]):
            return f"https://www.youtube.com/{path[0]}"
        if len(path) >= 2 and path[0] == "channel" and re.fullmatch(r"UC[A-Za-z0-9_\-]{10,40}", path[1]):
            return f"https://www.youtube.com/channel/{path[1]}"
        if len(path) >= 2 and path[0] in ("c", "user") and _ok(path[1]):
            return f"https://www.youtube.com/{path[0]}/{path[1]}"
        return ""
    if platform == "linkedin" and host == "linkedin.com":
        if len(path) >= 2 and path[0] in ("company", "school") and _ok(path[1]):
            return f"https://www.linkedin.com/{path[0]}/{path[1]}"
        return ""
    return ""


def platform_of(url: str) -> str:
    host = _host(url if re.match(r"^https?://", url or "", re.I) else "https://" + (url or ""))
    return {"facebook.com": "facebook", "fb.com": "facebook", "fb.me": "facebook", "instagram.com": "instagram",
            "instagr.am": "instagram", "x.com": "x", "twitter.com": "x", "tiktok.com": "tiktok",
            "youtube.com": "youtube", "linkedin.com": "linkedin"}.get(host, "")


def clean(raw: dict | None) -> dict[str, str]:
    """Keep only known platforms with an address that normalizes. An empty string is kept: it means "none", on purpose."""
    out: dict[str, str] = {}
    for k, v in (raw or {}).items():
        if k not in PLATFORMS or v is None:
            continue
        v = str(v).strip()
        if v == "":
            out[k] = ""
            continue
        n = normalize(k, v)
        if n:
            out[k] = n
    return out


_HREF = re.compile(r"""(?:href|data-href|content)\s*=\s*["']([^"']{8,400})["']""", re.I)
_BARE = re.compile(r"""https?://(?:www\.|m\.)?(?:facebook|instagram|twitter|x|tiktok|youtube|linkedin)\.com/[^\s"'<>\\)]{2,200}""", re.I)


def from_html(html: str, base: str = "") -> dict[str, str]:
    """Per platform, the club account the page links to most often."""
    counts: dict[str, Counter] = {p: Counter() for p in PLATFORMS}
    seen = [m.group(1) for m in _HREF.finditer(html or "")] + _BARE.findall(html or "")
    for raw in seen:
        url = unescape(raw).strip()
        if base and url.startswith("/"):
            continue  # a link inside the club's own site
        p = platform_of(url)
        if not p:
            continue
        n = normalize(p, url)
        if n:
            counts[p][n] += 1
    return {p: c.most_common(1)[0][0] for p, c in counts.items() if c}


# ------------------------------------------------------------------------------------------------ reading a page
MAX_BYTES = 1_500_000
TIMEOUT = 8.0
MAX_REDIRECTS = 4
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36 0FFDAYS-club-links")


class FetchError(Exception):
    pass


def _public_ip(host: str, port: int) -> str:
    """One public address for `host`, or FetchError when it resolves to anything that is not public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise FetchError("the name does not resolve") from exc
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
                or ip.is_unspecified or not ip.is_global):
            raise FetchError("the name points at a private address")
        ips.append(str(ip))
    if not ips:
        raise FetchError("the name does not resolve")
    return ips[0]


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, ip: str, port: int, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def fetch_page(url: str, timeout: float = TIMEOUT) -> tuple[str, str]:
    """(final_url, html) of a public web page, read safely (see the module notes). Raises FetchError."""
    deadline = time.monotonic() + timeout
    for _ in range(MAX_REDIRECTS + 1):
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            raise FetchError("not a web address") from exc
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise FetchError("not a web address")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port not in (80, 443):
            raise FetchError("not a standard port")
        ip = _public_ip(parts.hostname, port)
        left = deadline - time.monotonic()
        if left <= 0:
            raise FetchError("too slow")
        conn_cls = _PinnedHTTPS if parts.scheme == "https" else _PinnedHTTP
        conn = conn_cls(parts.hostname, ip, port, timeout=min(left, timeout))
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            conn.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5",
                                               "Accept-Language": "en-US,en;q=0.8", "Connection": "close"})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location") or ""
                if not loc:
                    raise FetchError("a redirect with nowhere to go")
                url = urljoin(url, loc)
                continue
            if resp.status >= 400:
                raise FetchError(f"the site answered {resp.status}")
            kind = (resp.getheader("Content-Type") or "").lower()
            if kind and "html" not in kind and "text" not in kind:
                raise FetchError("not a web page")
            chunks, size = [], 0
            while size < MAX_BYTES:
                if time.monotonic() > deadline:
                    break
                chunk = resp.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            m = re.search(r"charset=([A-Za-z0-9_\-]+)", kind)
            body = b"".join(chunks)
            try:
                text = body.decode(m.group(1) if m else "utf-8", errors="replace")
            except LookupError:
                text = body.decode("utf-8", errors="replace")
            return url, text
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise FetchError("the site could not be reached") from exc
        finally:
            conn.close()
    raise FetchError("too many redirects")


def find_on_site(url: str, fetch: Callable[[str], tuple[str, str]] = fetch_page) -> dict[str, str]:
    """The club accounts linked from a website's home page. {} when the page cannot be read or links to none."""
    try:
        final, html = fetch(url)
    except FetchError:
        return {}
    return from_html(html, final)
