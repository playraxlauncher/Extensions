"""Humble's website, asked the way its own pages ask it.

There is no public interface for a library. The pages are made with Next.js:
what they show is in them as text, in pieces, and what a button does is a
"server action" with a number that changes whenever the site is put out anew.
The number is looked up in the site's own scripts.
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from playrax.api import read_json, write_json
from playrax.api.run import StepError

SITE = "https://www.humblebundle.com"
LIBRARY = f"{SITE}/home/library"
WHOAMI = "https://auth.humblebundle.com/sessions/whoami"
SIGN_OUT = "https://auth.humblebundle.com/self-service/logout/browser"
LIST_ACTION, SIGN_ACTION = "filterUserLibrary", "getSignedUrlsForEntitlements"
#: How long the numbers of the actions are used before they are looked up again.
ACTIONS_AGE = 12 * 3600
AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36")


class SignedOut(StepError):
    pass


class Changed(StepError):
    """The site is not what it was."""


# ── reading its pages ────────────────────────────────────────────────────────
def scripts_in(html: str) -> list[str]:
    return [SITE + path for path in dict.fromkeys(re.findall(r"/_next/static/chunks/[A-Za-z0-9._/~-]+\.js", html))]


def action_in(script: str, name: str) -> str:
    found = re.search(rf'createServerReference\)?\("([0-9a-f]+)"[^)]*?"{re.escape(name)}"', script)
    return found.group(1) if found else ""


def flight(html: str) -> str:
    """The text a page is made of, put together from the pieces it comes in."""
    out = []
    for piece in re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html):
        try:
            out.append(json.loads(f'"{piece}"'))
        except ValueError:
            continue
    return "".join(out)


def json_after(text: str, key: str):
    """The JSON object that follows ``key`` in a text that is not JSON itself."""
    at = text.find(key)
    start = text.find("{", at + len(key)) if at >= 0 else -1
    if start < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, start)[0]
    except ValueError:
        return None


def answer_of(text: str):
    """What an action answered: the line of its reply that has the number 1."""
    for line in text.splitlines():
        if line.startswith("1:"):
            try:
                return json.loads(line[2:])
            except ValueError:
                return None
    return None


# ── asking it ────────────────────────────────────────────────────────────────
class Site:
    """The site, as one signed-in person sees it. The session is kept in a file only its owner can read."""

    def __init__(self, folder: Path, log):
        self.folder, self.log = Path(folder), log
        self._lock = threading.Lock()
        self._session: requests.Session | None = None

    @property
    def _file(self) -> Path:
        return self.folder / "session.json"

    def keep_cookie(self, name: str, value: str, domain: str, path: str) -> None:
        if not domain.lstrip(".").endswith("humblebundle.com"):
            return
        with self._lock:
            kept = read_json(self._file, {}) or {}
            kept[f"{domain}{path}{name}"] = {"name": name, "value": value, "domain": domain, "path": path}
            write_json(self._file, kept)
            self._file.chmod(0o600)
            self._session = None

    def cookies(self) -> list[dict]:
        with self._lock:
            return list((read_json(self._file, {}) or {}).values())

    def is_newer(self, name: str, value: str, domain: str, path: str) -> bool:
        """Whether this is one of the session's cookies, with something else in it than what is kept."""
        kept = next((c for c in self.cookies() if (c["name"], c["domain"], c["path"]) == (name, domain, path)), None)
        return kept is not None and kept["value"] != value

    def forget(self) -> None:
        with self._lock:
            self._file.unlink(missing_ok=True)
            self._session = None

    @property
    def session(self) -> requests.Session:
        with self._lock:
            if self._session is None:
                self._session = made = requests.Session()
                made.headers["User-Agent"] = AGENT
                for cookie in (read_json(self._file, {}) or {}).values():
                    made.cookies.set(cookie["name"], cookie["value"], domain=cookie["domain"], path=cookie["path"])
            return self._session

    def _text(self, address: str, **post) -> str:
        try:
            answer = self.session.request("POST" if post else "GET", address, timeout=60, **post)
        except requests.RequestException as exc:
            raise StepError(f"Humble could not be reached: {type(exc).__name__}") from None
        if answer.status_code in (401, 403):
            raise SignedOut("signed out")
        if not answer.ok:
            raise Changed(f"{answer.status_code} for {address.split('?')[0]}")
        answer.encoding = "utf-8"
        return answer.text

    def who(self) -> str:
        """The address of whoever is signed in, or ``""``."""
        try:
            answer = self.session.get(WHOAMI, headers={"Accept": "application/json"}, timeout=30)
            found = answer.json() if answer.ok else {}
        except (requests.RequestException, ValueError):
            return ""
        if found.get("active") is False:
            return ""
        return str(((found.get("identity") or {}).get("traits") or {}).get("email") or "")

    def sign_out(self) -> None:
        try:
            answer = self.session.get(SIGN_OUT, headers={"Accept": "application/json"}, timeout=20)
            address = answer.json().get("logout_url") if answer.ok else ""
            if address and address.startswith("https://auth.humblebundle.com/"):
                self.session.get(address, timeout=20, allow_redirects=False)
        except (requests.RequestException, ValueError) as exc:
            self.log.info("signing out: %s", type(exc).__name__)
        self.forget()

    # ── the actions ──────────────────────────────────────────────────────
    def _action(self, name: str, page: str, *, again: bool = False) -> str:
        file = self.folder / "actions.json"
        known = (read_json(file, {}) or {}).get(name) or {}
        if known.get("id") and not again and time.time() - float(known.get("at") or 0) < ACTIONS_AGE:
            return known["id"]
        scripts = scripts_in(self._text(page))

        def look(address: str) -> str:
            try:
                return action_in(self._text(address), name)
            except StepError:
                return ""
        with ThreadPoolExecutor(6) as pool:
            found = next(filter(None, pool.map(look, scripts)), "")
        if not found:
            raise Changed(f"no {name} in {len(scripts)} scripts")
        write_json(file, {**(read_json(file, {}) or {}), name: {"id": found, "at": time.time()}})
        return found

    def _act(self, name: str, page: str, **post) -> dict:
        """Do what a button of the site does. A number that is no longer good is looked up once more."""
        problem: StepError | None = None
        for again in (False, True):
            action = self._action(name, page, again=again)
            headers = {"Next-Action": action, "Accept": "text/x-component", "Origin": SITE, "Referer": page, **post.get("headers", {})}
            try:
                found = answer_of(self._text(page, **{**post, "headers": headers}))
            except Changed as exc:
                problem = exc
                continue
            if isinstance(found, dict):
                return found
            problem = Changed(f"{name} answered with something else")
        raise problem

    def library(self) -> list[dict]:
        """Everything in the library that can be downloaded."""
        out, page = [], 1
        while page < 40:
            fields = {"_1_requestId": "1", "_1_query": "", "_1_sort": "mostRecent", "_1_cursor": "0", "_1_page": str(page), "_1_limit": "500",
                      "_1_hideRevealed": "false", "_1_hideExpired": "false", "_1_dateExpires": "",
                      "0": json.dumps([{"results": [], "pagination": {"page": 1, "totalPages": 1, "totalDocs": 0}, "success": True}, "$K1"])}
            found = self._act(LIST_ACTION, LIBRARY, files={name: (None, value) for name, value in fields.items()})
            if not isinstance(found.get("results"), list):
                raise Changed("no results in the library")
            out += found["results"]
            if page >= int((found.get("pagination") or {}).get("totalPages") or 1):
                break
            page += 1
        return [item for item in out if item.get("id") and item.get("title")
                and (item.get("type") == "download_drm_free" or "download" in (item.get("deliveryMethods") or []))]

    def downloads(self, item: str) -> list[dict]:
        """What can be downloaded of one thing in it: ``[{key, platform, downloadStruct: [{name, fileSize, md5, url}]}]``."""
        found = json_after(flight(self._text(f"{LIBRARY}/content/{item}")), '"userLibraryItem":')
        if not isinstance(found, dict):
            raise Changed("nothing about the item in its page")
        return [d for part in (found.get("entitlements") or {}).get("downloads") or [] for d in part.get("downloads") or []]

    def address(self, item: str, key: str, file: str) -> str:
        """Where a file can be fetched for the next while."""
        page = f"{LIBRARY}/content/{item}"
        found = self._act(SIGN_ACTION, page, data=json.dumps([[item]]), headers={"Content-Type": "text/plain;charset=UTF-8"})
        if not found.get("ok"):
            if found.get("code") == "not_authenticated":
                raise SignedOut("signed out")
            raise Changed(f"no addresses: {found.get('code')}")
        for product in ((found.get("data") or {}).get("signedUrls") or {}).values():
            address = ((product or {}).get(key) or {}).get(file)
            if address:
                return address
        raise Changed("the file is not among the addresses")
