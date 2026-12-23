"""Microsoft accounts: signing in, keeping the tokens fresh, and what a launch is handed.

Minecraft: Java Edition is signed in to the way Mojang's own launcher does it,
in four hops:

1. **Microsoft** – the person signs in on Microsoft's own page (or types a
   code on another device), and Microsoft hands back an OAuth token for the
   Minecraft Launcher's own client, ``00000000402b5328``, scoped to Xbox Live.
   A third-party Azure app cannot be used here without Mojang reviewing it;
   their own launcher's client needs no review because it is theirs.
2. **Xbox Live** – that token is traded for an Xbox Live user token.
3. **XSTS** – which is traded for a token Minecraft's services trust. This is
   the hop that says "this account has no Xbox profile yet" or "a child
   account needs a parent's permission".
4. **Minecraft services** – which give the game's own access token, and say
   which Java profile (name and UUID) the account owns.

The game's token lasts a day; :func:`for_launch` renews it from the Microsoft
refresh token whenever it is close to running out, so a sign-in lasts until
the person signs out (or does not play for about three months).

Everything here runs off the GUI thread. Tokens live in ``accounts.json`` in
the extension's data folder, which Playrax writes readable by its owner only,
and none of them is ever logged or put on a command line other than the
game's own.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid as uuidlib
from pathlib import Path
from urllib.parse import urlencode

import requests

from playrax.api import read_json, write_json

from . import net

log = logging.getLogger("playrax.ext.minecraft_java")

CLIENT_ID = "00000000402b5328"
SCOPE = "service::user.auth.xboxlive.com::MBI_SSL"
AUTHORIZE_URL = "https://login.live.com/oauth20_authorize.srf"
TOKEN_URL = "https://login.live.com/oauth20_token.srf"
DEVICE_URL = "https://login.live.com/oauth20_connect.srf"
REDIRECT_URL = "https://login.live.com/oauth20_desktop.srf"
XBL_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"
MC_ENTITLEMENTS_URL = "https://api.minecraftservices.com/entitlements/mcstore"

#: Renew the game's token when less than this is left of it.
RENEW_BEFORE = 15 * 60
OFFLINE = "offline"

#: Set by the controller to the extension's data folder.
STORE: Path | None = None
_lock = threading.RLock()

# What the XSTS hop's error numbers mean, in the words a person can act on.
XSTS_ERRORS = {
    2148916227: "This Microsoft account is banned from Xbox Live.",
    2148916233: "This Microsoft account has no Xbox profile yet. Sign in once at minecraft.net or xbox.com "
                "to create one, then try again.",
    2148916235: "Xbox Live is not available in this account's country.",
    2148916236: "This account needs adult verification (South Korea) on xbox.com first.",
    2148916237: "This account needs adult verification (South Korea) on xbox.com first.",
    2148916238: "This is a child account. An adult has to add it to a Microsoft family and allow it to play "
                "Minecraft first.",
}


class AuthError(Exception):
    """A sign-in that cannot go on. The message is meant for the person."""


class NeedsSignIn(AuthError):
    """The stored sign-in is no longer accepted – the person has to sign in again."""


class Unavailable(AuthError):
    """A service that is down or overloaded. It says nothing about the account."""


def _check_up(service: str, status: int) -> None:
    if status == 429 or status >= 500:
        raise Unavailable(f"{service} is not available just now ({status}). Try again in a minute.")


# ── storage ──────────────────────────────────────────────────────────────────
def _path() -> Path:
    if STORE is None:
        raise AuthError("The Minecraft extension is not running")
    return STORE


def accounts() -> list[dict]:
    """Every signed-in account: ``{id, name, …tokens}``, in the order they were added."""
    with _lock:
        data = read_json(_path(), {}) or {}
    return [a for a in data.get("accounts", []) if isinstance(a, dict) and a.get("id")]


def get(account_id: str) -> dict | None:
    return next((a for a in accounts() if a["id"] == account_id), None)


def _put(account: dict) -> None:
    with _lock:
        items = accounts()
        at = next((i for i, a in enumerate(items) if a["id"] == account["id"]), None)
        if at is None:
            items.append(account)
        else:
            items[at] = account
        write_json(_path(), {"accounts": items})


def remove(account_id: str) -> None:
    with _lock:
        write_json(_path(), {"accounts": [a for a in accounts() if a["id"] != account_id]})


def public(account: dict) -> dict:
    """What the interface may hold: no tokens."""
    return {"id": account["id"], "name": account.get("name", "")}


# ── HTTP ─────────────────────────────────────────────────────────────────────
def _post(url: str, *, json_body=None, form=None, headers=None, timeout: float = 30) -> tuple[int, dict]:
    try:
        r = net.session().post(url, json=json_body, data=form, timeout=timeout,
                               headers={"Accept": "application/json", **(headers or {})})
    except requests.RequestException as exc:
        raise net.DownloadError(f"{url.split('/')[2]} could not be reached ({type(exc).__name__})") from exc
    try:
        body = r.json() if r.content else {}
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


def _get(url: str, token: str, timeout: float = 30) -> tuple[int, dict]:
    try:
        r = net.session().get(url, timeout=timeout, headers={"Authorization": f"Bearer {token}",
                                                            "Accept": "application/json"})
    except requests.RequestException as exc:
        raise net.DownloadError(f"{url.split('/')[2]} could not be reached ({type(exc).__name__})") from exc
    try:
        body = r.json() if r.content else {}
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


# ── 1. Microsoft ─────────────────────────────────────────────────────────────
def sign_in_url() -> str:
    """Microsoft's sign-in page. It comes back to :data:`REDIRECT_URL` with ``?code=…``."""
    return AUTHORIZE_URL + "?" + urlencode({"client_id": CLIENT_ID, "response_type": "code", "scope": SCOPE,
                                            "redirect_uri": REDIRECT_URL, "prompt": "select_account"})


def _microsoft_token(form: dict) -> dict:
    status, body = _post(TOKEN_URL, form={"client_id": CLIENT_ID, "scope": SCOPE, **form})
    if status == 200 and body.get("access_token"):
        return body
    _check_up("Microsoft's sign-in", status)
    error = str(body.get("error") or "")
    if error in ("invalid_grant", "interaction_required", "consent_required"):
        raise NeedsSignIn("Microsoft no longer accepts this sign-in. Sign in again.")
    raise AuthError(f"Microsoft refused the sign-in: {body.get('error_description') or error or status}")


def redeem_code(code: str) -> dict:
    """Finish a sign-in that came back from the page with ``code``. Returns the stored account."""
    tokens = _microsoft_token({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URL})
    return _finish(tokens)


def device_code() -> dict:
    """``{user_code, device_code, verification_uri, interval, expires_in}`` for signing in on another device."""
    status, body = _post(DEVICE_URL, form={"client_id": CLIENT_ID, "scope": SCOPE, "response_type": "device_code"})
    if status != 200 or not body.get("device_code"):
        raise AuthError(f"Microsoft did not hand out a code: {body.get('error_description') or status}")
    return body


def wait_for_device(progress: net.Progress, device: dict) -> dict:
    """Wait until the code has been typed in (or the window is closed). Returns the stored account."""
    interval = max(1, int(device.get("interval") or 5))
    deadline = time.time() + int(device.get("expires_in") or 900)
    while time.time() < deadline:
        for _ in range(interval * 4):
            progress.check()
            time.sleep(0.25)
        status, body = _post(TOKEN_URL, form={"client_id": CLIENT_ID, "device_code": device["device_code"],
                                              "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        if status == 200 and body.get("access_token"):
            return _finish(body)
        error = body.get("error")
        if error == "slow_down":
            interval += 5
        elif error != "authorization_pending":
            raise AuthError(f"Microsoft refused the sign-in: {body.get('error_description') or error or status}")
    raise AuthError("The code ran out before it was used. Ask for a new one.")


# ── 2–4. Xbox Live, XSTS, Minecraft ──────────────────────────────────────────
def _xbox(ms_access: str) -> tuple[str, str, str]:
    """``(xsts token, user hash, xuid)`` for a Microsoft access token."""
    status, body = _post(XBL_URL, json_body={
        "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": ms_access},
        "RelyingParty": "http://auth.xboxlive.com", "TokenType": "JWT"})
    _check_up("Xbox Live", status)
    if status != 200 or not body.get("Token"):
        raise AuthError(f"Xbox Live refused the sign-in ({status})")
    status, xsts = _post(XSTS_URL, json_body={
        "Properties": {"SandboxId": "RETAIL", "UserTokens": [body["Token"]]},
        "RelyingParty": "rp://api.minecraftservices.com/", "TokenType": "JWT"})
    _check_up("Xbox Live", status)
    if status == 401:
        raise AuthError(XSTS_ERRORS.get(int(xsts.get("XErr") or 0),
                                        f"Xbox Live refused this account (error {xsts.get('XErr')})."))
    if status != 200 or not xsts.get("Token"):
        raise AuthError(f"Xbox Live refused the sign-in ({status})")
    claims = ((xsts.get("DisplayClaims") or {}).get("xui") or [{}])[0]
    return xsts["Token"], str(claims.get("uhs") or ""), str(claims.get("xid") or "")


def _minecraft(xsts: str, uhs: str) -> tuple[str, int]:
    status, body = _post(MC_LOGIN_URL, json_body={"identityToken": f"XBL3.0 x={uhs};{xsts}",
                                                  "ensureLegacyEnabled": True})
    _check_up("Minecraft's sign-in service", status)
    if status != 200 or not body.get("access_token"):
        raise AuthError(f"Minecraft's services refused the sign-in ({status})")
    return body["access_token"], int(body.get("expires_in") or 86400)


def _profile(mc_token: str) -> dict:
    status, body = _get(MC_PROFILE_URL, mc_token)
    _check_up("Minecraft's services", status)
    if status == 404:
        _status, ent = _get(MC_ENTITLEMENTS_URL, mc_token)
        owns = any(str(i.get("name", "")).endswith(("minecraft", "game_minecraft"))
                   for i in (ent.get("items") or []))
        if owns:
            raise AuthError("This account owns Minecraft but has no Java Edition profile yet. Pick a name "
                            "at minecraft.net/profile, then sign in again.")
        raise AuthError("This Microsoft account does not own Minecraft: Java Edition. You can still play "
                        "in offline mode.")
    if status != 200 or not body.get("id"):
        raise AuthError(f"Minecraft's services did not return a profile ({status})")
    return body


def _finish(ms: dict, account_id: str | None = None) -> dict:
    """Run hops 2–4 for fresh Microsoft tokens, store the result and return it."""
    xsts, uhs, xuid = _xbox(ms["access_token"])
    mc_token, lifetime = _minecraft(xsts, uhs)
    profile = _profile(mc_token)
    raw = str(profile["id"]).replace("-", "")
    account = {
        "id": raw, "name": str(profile.get("name") or ""), "uuid": str(uuidlib.UUID(raw)),
        "xuid": xuid, "refresh": ms.get("refresh_token") or (get(raw) or {}).get("refresh", ""),
        "token": mc_token, "expires": time.time() + lifetime,
    }
    if account_id and account_id != raw:
        log.info("a Microsoft sign-in came back as a different Minecraft profile")
    _put(account)
    return account


def refresh(account_id: str) -> dict:
    """Renew every token of a stored account. Raises :class:`NeedsSignIn` if Microsoft says no."""
    account = get(account_id)
    if account is None:
        raise NeedsSignIn("This account is no longer signed in.")
    if not account.get("refresh"):
        raise NeedsSignIn("This account has to be signed in again.")
    ms = _microsoft_token({"grant_type": "refresh_token", "refresh_token": account["refresh"]})
    return _finish(ms, account_id)


# ── launching ────────────────────────────────────────────────────────────────
def choice(inst_config: dict, gsettings: dict) -> str:
    """The account id an instance plays as, or :data:`OFFLINE`."""
    chosen = str(inst_config.get("account") or "")
    if not chosen:
        chosen = str(gsettings.get("account") or OFFLINE)
    if chosen != OFFLINE and get(chosen) is None:
        return OFFLINE
    return chosen


def for_launch(account_id: str, progress: net.Progress | None = None) -> dict:
    """The account with a game token good for this session.

    When Microsoft cannot be reached the token on hand is used even if it is
    stale: the game still starts as this player, with this player's UUID and
    worlds, and only the online parts wait for the network. A sign-in that
    Microsoft has actually withdrawn is an error, because playing on as
    somebody the services no longer accept would only fail later and more
    confusingly.
    """
    account = get(account_id)
    if account is None:
        raise NeedsSignIn("This account is no longer signed in.")
    if float(account.get("expires") or 0) - time.time() > RENEW_BEFORE:
        return account
    if progress is not None:
        progress.stage(f"Signing in as {account.get('name') or 'your account'}")
    try:
        return refresh(account_id)
    except (net.DownloadError, Unavailable) as exc:
        log.warning("could not renew the Minecraft sign-in, starting with the old token: %s", exc)
        return account
