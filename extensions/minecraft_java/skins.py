"""Skins: a library of them, putting one on a Microsoft account, and offline skins.

**Microsoft accounts** wear what Minecraft's own services say they wear, so a
skin is uploaded there (``/minecraft/profile/skins``) and a cape chosen from
the ones the account owns – the same calls minecraft.net makes. Every server,
Realms and every version then shows it.

**Offline players** have nobody to ask: the game looks the player up on
Mojang's servers and finds nothing for a made-up name. So when an offline name
has a skin, Playrax answers for those servers itself, on 127.0.0.1 only:

* Minecraft 1.7.6 and later find their skin through authlib. It is pointed
  here with authlib-injector (the Java agent HMCL, PCL and others use for the
  same thing), and this answers as a Yggdrasil server: the player's profile,
  with its textures property signed by a key made for this, and the skin
  image. authlib-injector also stands in for the newer "services" calls
  (chat keys, privileges), so the game does not wait on them.
* Older versions fetch ``<name>.png`` from a fixed address – three different
  ones between Classic and 1.7.5. The extension's own agent
  (``assets/legacy``) rewrites those addresses to this server, which hands the
  skin back in the 64×32 shape those versions expect.

Nothing here runs unless an offline name has a skin, and it only changes what
that game sees – singleplayer, LAN and offline-mode servers, as offline play
always is.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import re
import shutil
import threading
import time
import uuid as uuidlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from playrax.api import read_json, write_json

from . import accounts as A, net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

#: Set by the controller to the extension's data folder.
DATA: Path | None = None
_lock = threading.RLock()

VARIANTS = ("classic", "slim")
MC_SKINS_URL = "https://api.minecraftservices.com/minecraft/profile/skins"
MC_ACTIVE_SKIN_URL = MC_SKINS_URL + "/active"
MC_ACTIVE_CAPE_URL = "https://api.minecraftservices.com/minecraft/profile/capes/active"
MOJANG_NAME_URL = "https://api.mojang.com/users/profiles/minecraft/{name}"
MOJANG_PROFILE_URL = "https://sessionserver.mojang.com/session/minecraft/profile/{id}"

# authlib-injector, pinned: the build authlib-injector.yushi.moe lists as 1.2.8
# (SHA-256 9c7f4343…7b10), kept under its own name in the libraries folder.
INJECTOR_VERSION = "1.2.8"
INJECTOR_URL = ("https://github.com/yushijinhun/authlib-injector/releases/download/"
                f"v{INJECTOR_VERSION}/authlib-injector-{INJECTOR_VERSION}.jar")
INJECTOR_SHA256 = "9c7f4343e6c82034958ffb48c14a2cb0c85928be7283103ce17da00c6d5a7b10"
INJECTOR_SIZE = 349681


class SkinError(Exception):
    """Something about a skin a person can act on."""


# ── the library ──────────────────────────────────────────────────────────────
def _dir() -> Path:
    if DATA is None:
        raise SkinError("The Minecraft extension is not running")
    return DATA / "skins"


def _index_path() -> Path:
    return _dir() / "skins.json"


def _index() -> dict:
    data = read_json(_index_path(), {}) or {}
    data.setdefault("skins", [])
    data.setdefault("offline", {})
    return data


def _save(data: dict) -> None:
    _dir().mkdir(parents=True, exist_ok=True)
    write_json(_index_path(), data)


def library() -> list[dict]:
    """Saved skins: ``{id, name, variant, added}``, oldest first."""
    with _lock:
        return [s for s in _index()["skins"] if (_dir() / f"{s['id']}.png").is_file()]


def get(skin_id: str) -> dict | None:
    return next((s for s in library() if s["id"] == skin_id), None)


def png_path(skin_id: str, *, legacy: bool = False) -> Path:
    return _dir() / (f"{skin_id}-legacy.png" if legacy else f"{skin_id}.png")


def add(png: bytes, name: str, variant: str, legacy_png: bytes) -> dict:
    """Keep a skin. ``legacy_png`` is the same skin cut to 64×32 (the interface makes it with Qt).

    The id is the image's own hash, so adding the same picture twice keeps one
    copy – under the newer name and arms.
    """
    if not png.startswith(b"\x89PNG"):
        raise SkinError("A skin has to be a PNG image")
    skin_id = hashlib.sha1(png).hexdigest()[:20]
    variant = variant if variant in VARIANTS else "classic"
    with _lock:
        _dir().mkdir(parents=True, exist_ok=True)
        png_path(skin_id).write_bytes(png)
        png_path(skin_id, legacy=True).write_bytes(legacy_png)
        data = _index()
        entry = {"id": skin_id, "name": name.strip() or "Skin", "variant": variant, "added": time.time()}
        data["skins"] = [s for s in data["skins"] if s["id"] != skin_id] + [entry]
        _save(data)
    return entry


def update(skin_id: str, *, name: str | None = None, variant: str | None = None) -> None:
    with _lock:
        data = _index()
        for s in data["skins"]:
            if s["id"] == skin_id:
                if name is not None:
                    s["name"] = name.strip() or s["name"]
                if variant in VARIANTS:
                    s["variant"] = variant
        _save(data)


def remove(skin_id: str) -> None:
    """Forget a skin – and stop offline names wearing it."""
    with _lock:
        data = _index()
        data["skins"] = [s for s in data["skins"] if s["id"] != skin_id]
        data["offline"] = {k: v for k, v in data["offline"].items() if v != skin_id}
        _save(data)
        for legacy in (False, True):
            png_path(skin_id, legacy=legacy).unlink(missing_ok=True)


# ── offline names ────────────────────────────────────────────────────────────
def offline_skin(name: str) -> dict | None:
    """The skin an offline player of this exact name wears, if any."""
    if DATA is None:
        return None
    with _lock:
        skin_id = _index()["offline"].get(name)
    return get(skin_id) if skin_id else None


def set_offline_skin(name: str, skin_id: str | None) -> None:
    with _lock:
        data = _index()
        if skin_id:
            data["offline"][name] = skin_id
        else:
            data["offline"].pop(name, None)
        _save(data)


def offline_uuid(name: str) -> str:
    """The UUID a vanilla server gives an offline player, without dashes."""
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return uuidlib.UUID(bytes=bytes(digest)).hex


# ── Microsoft accounts ───────────────────────────────────────────────────────
def _ms_request(method: str, url: str, account_id: str, **kw) -> dict:
    account = A.for_launch(account_id)
    headers = {"Authorization": f"Bearer {account['token']}", "Accept": "application/json"}
    try:
        r = net.session().request(method, url, headers=headers, timeout=60, **kw)
    except requests.RequestException as exc:
        raise net.DownloadError(f"Minecraft's services could not be reached ({type(exc).__name__})") from exc
    if r.status_code == 401:
        raise A.NeedsSignIn("Minecraft's services no longer accept this sign-in. Sign in again.")
    if r.status_code == 429:
        raise SkinError("Minecraft's services are asking to slow down. Try again in a minute.")
    if r.status_code == 400:
        try:
            detail = r.json().get("errorMessage") or r.json().get("error") or ""
        except ValueError:
            detail = ""
        raise SkinError(f"Minecraft's services refused it{': ' + detail if detail else ''}.")
    if r.status_code >= 300:
        raise SkinError(f"Minecraft's services answered {r.status_code}.")
    try:
        return r.json() if r.content else {}
    except ValueError:
        return {}


def ms_profile(account_id: str) -> dict:
    """``{skin: {url, variant} | None, capes: [{id, name, url, active}]}`` for a Microsoft account."""
    profile = _ms_request("GET", A.MC_PROFILE_URL, account_id)
    return _describe_profile(profile)


def _describe_profile(profile: dict) -> dict:
    skin = next((s for s in profile.get("skins") or [] if s.get("state") == "ACTIVE"), None)
    capes = [{"id": c.get("id", ""), "name": c.get("alias") or "Cape", "url": c.get("url", ""),
              "active": c.get("state") == "ACTIVE"} for c in profile.get("capes") or []]
    return {"skin": {"url": skin.get("url", ""), "variant": str(skin.get("variant") or "classic").lower()}
            if skin else None, "capes": capes}


def ms_upload(account_id: str, png: bytes, variant: str) -> dict:
    """Make ``png`` the account's skin. Returns the new :func:`ms_profile`."""
    profile = _ms_request("POST", MC_SKINS_URL, account_id,
                          data={"variant": variant if variant in VARIANTS else "classic"},
                          files={"file": ("skin.png", png, "image/png")})
    return _describe_profile(profile) if profile else ms_profile(account_id)


def ms_reset(account_id: str) -> dict:
    """Go back to the default skin."""
    profile = _ms_request("DELETE", MC_ACTIVE_SKIN_URL, account_id)
    return _describe_profile(profile) if profile else ms_profile(account_id)


def ms_set_cape(account_id: str, cape_id: str | None) -> dict:
    """Wear one of the account's capes, or none."""
    if cape_id:
        profile = _ms_request("PUT", MC_ACTIVE_CAPE_URL, account_id, json={"capeId": cape_id})
    else:
        profile = _ms_request("DELETE", MC_ACTIVE_CAPE_URL, account_id)
    return _describe_profile(profile) if profile else ms_profile(account_id)


def download(url: str) -> bytes:
    """A skin or cape image from Mojang's texture server."""
    url = url.replace("http://textures.minecraft.net", "https://textures.minecraft.net")
    try:
        r = net.session().get(url, timeout=30)
        r.raise_for_status()
    except requests.RequestException as exc:
        raise net.DownloadError(f"The image could not be downloaded ({type(exc).__name__})") from exc
    return r.content


def by_player_name(name: str) -> tuple[bytes, str, str]:
    """``(png, variant, exact name)`` of the skin a real player wears – for "copy from a player"."""
    name = name.strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", name):
        raise SkinError("That is not a Minecraft player name.")
    try:
        r = net.session().get(MOJANG_NAME_URL.format(name=name), timeout=20)
    except requests.RequestException as exc:
        raise net.DownloadError(f"Mojang could not be reached ({type(exc).__name__})") from exc
    if r.status_code in (204, 404) or not r.content:
        raise SkinError(f"There is no player called {name}.")
    info = r.json()
    profile = net.get_json(MOJANG_PROFILE_URL.format(id=info["id"]))
    textures = {}
    for prop in profile.get("properties") or []:
        if prop.get("name") == "textures":
            textures = json.loads(base64.b64decode(prop["value"])).get("textures") or {}
    skin = textures.get("SKIN")
    if not skin:
        raise SkinError(f"{info.get('name', name)} wears a default skin.")
    variant = "slim" if (skin.get("metadata") or {}).get("model") == "slim" else "classic"
    return download(skin["url"]), variant, str(info.get("name") or name)


# ── signing (RSA PKCS#1 v1.5 with SHA-1, as Yggdrasil signs) ─────────────────
_SHA1_INFO = bytes.fromhex("3021300906052b0e03021a05000414")


def _is_probable_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    rng = random.SystemRandom()
    for _ in range(rounds):
        x = pow(rng.randrange(2, n - 1), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int) -> int:
    rng = random.SystemRandom()
    while True:
        candidate = rng.getrandbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _is_probable_prime(candidate):
            return candidate


def _key() -> dict:
    """This installation's signing key, made the first time it is needed (a second or two)."""
    path = _dir() / "yggdrasil-key.json"
    with _lock:
        stored = read_json(path, None)
        if isinstance(stored, dict) and stored.get("n"):
            return {k: int(v, 16) for k, v in stored.items()}
        e = 65537
        while True:
            p, q = _prime(1024), _prime(1024)
            phi = (p - 1) * (q - 1)
            if p != q and phi % e:
                break
        key = {"n": p * q, "e": e, "d": pow(e, -1, phi)}
        _dir().mkdir(parents=True, exist_ok=True)
        write_json(path, {k: format(v, "x") for k, v in key.items()})
        return key


def sign(data: bytes) -> str:
    key = _key()
    k = (key["n"].bit_length() + 7) // 8
    digest = _SHA1_INFO + hashlib.sha1(data).digest()
    block = b"\x00\x01" + b"\xff" * (k - len(digest) - 3) + b"\x00" + digest
    signature = pow(int.from_bytes(block, "big"), key["d"], key["n"])
    return base64.b64encode(signature.to_bytes(k, "big")).decode("ascii")


def _der(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 0x80:
        length = bytes([n])
    else:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        length = bytes([0x80 | len(raw)]) + raw
    return bytes([tag]) + length + body


def _der_int(value: int) -> bytes:
    raw = value.to_bytes(value.bit_length() // 8 + 1, "big")
    return _der(0x02, raw)


def public_key_pem() -> str:
    key = _key()
    rsa = _der(0x30, _der_int(key["n"]) + _der_int(key["e"]))
    algorithm = _der(0x30, bytes.fromhex("06092a864886f70d010101") + b"\x05\x00")
    spki = _der(0x30, algorithm + _der(0x03, b"\x00" + rsa))
    body = base64.b64encode(spki).decode("ascii")
    lines = "\n".join(body[i:i + 64] for i in range(0, len(body), 64))
    return f"-----BEGIN PUBLIC KEY-----\n{lines}\n-----END PUBLIC KEY-----\n"


# ── the local server ─────────────────────────────────────────────────────────
class _Server:
    httpd: ThreadingHTTPServer | None = None
    thread: threading.Thread | None = None


def _profile_for(name: str, root: str) -> dict | None:
    skin = offline_skin(name)
    if skin is None:
        return None
    pid = offline_uuid(name)
    digest = hashlib.sha256(png_path(skin["id"]).read_bytes()).hexdigest()
    texture = {"url": f"{root}textures/{digest}"}
    if skin["variant"] == "slim":
        texture["metadata"] = {"model": "slim"}
    payload = {"timestamp": int(time.time() * 1000), "profileId": pid, "profileName": name,
               "textures": {"SKIN": texture}}
    value = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    return {"id": pid, "name": name,
            "properties": [{"name": "textures", "value": value, "signature": sign(value.encode("ascii"))}]}


def _names() -> list[str]:
    with _lock:
        return list(_index()["offline"])


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Playrax"

    def log_message(self, fmt, *args):            # the game's requests are not Playrax's news
        log.debug("skin server: " + fmt, *args)

    def _send(self, code: int, body: bytes = b"", kind: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        if body or code != 204:
            self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, data) -> None:
        self._send(200, json.dumps(data).encode("utf-8"))

    @property
    def _root(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/"

    def do_GET(self):                                # noqa: N802 – the http.server name
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/", ""):
                self._json({"meta": {"serverName": "Playrax", "implementationName": "Playrax",
                                     "implementationVersion": "1",
                                     "feature.non_email_login": True},
                            "skinDomains": ["127.0.0.1", "localhost"],
                            "signaturePublickey": public_key_pem()})
                return
            m = re.fullmatch(r"/sessionserver/session/minecraft/profile/([0-9a-fA-F-]{32,36})", path)
            if m:
                wanted = m.group(1).replace("-", "").lower()
                for name in _names():
                    if offline_uuid(name) == wanted:
                        profile = _profile_for(name, self._root)
                        if profile:
                            self._json(profile)
                            return
                self._send(204)
                return
            if path == "/sessionserver/session/minecraft/hasJoined":
                from urllib.parse import parse_qs, urlsplit
                name = (parse_qs(urlsplit(self.path).query).get("username") or [""])[0]
                profile = _profile_for(name, self._root) if name else None
                self._json(profile) if profile else self._send(204)
                return
            m = re.fullmatch(r"/textures/([0-9a-f]{64})", path)
            if m:
                for skin in library():
                    data = png_path(skin["id"]).read_bytes()
                    if hashlib.sha256(data).hexdigest() == m.group(1):
                        self._send(200, data, "image/png")
                        return
                self._send(404)
                return
            m = re.fullmatch(r"/legacy/skins/([^/]+?)(?:\.png)?", path)
            if m:
                from urllib.parse import unquote
                skin = offline_skin(unquote(m.group(1)))
                legacy = png_path(skin["id"], legacy=True) if skin else None
                if legacy is not None and legacy.is_file():
                    self._send(200, legacy.read_bytes(), "image/png")
                    return
            self._send(404, b"{}")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:                            # noqa: BLE001 – one bad request must not stop the server
            log.exception("skin server: %s failed", path)
            try:
                self._send(500, b"{}")
            except OSError:
                pass

    def do_POST(self):                               # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/api/profiles/minecraft", "/api/minecraft/profile/lookup/bulk/byname",
                        "/minecraftservices/minecraft/profile/lookup/bulk/byname"):
                wanted = json.loads(body or b"[]")
                known = {n.lower(): n for n in _names() if offline_skin(n)}
                self._json([{"id": offline_uuid(known[w.lower()]), "name": known[w.lower()]}
                            for w in wanted if isinstance(w, str) and w.lower() in known])
                return
            if path == "/sessionserver/session/minecraft/join":
                self._send(204)
                return
            self._send(404, b"{}")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:                            # noqa: BLE001
            log.exception("skin server: %s failed", path)
            try:
                self._send(500, b"{}")
            except OSError:
                pass


def server_root() -> str:
    """``http://127.0.0.1:<port>/`` of the skin server, started on first use."""
    with _lock:
        if _Server.httpd is None:
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            httpd.daemon_threads = True
            thread = threading.Thread(target=httpd.serve_forever, name="mc-skin-server", daemon=True)
            thread.start()
            _Server.httpd, _Server.thread = httpd, thread
            _key()                                   # made now, not while the game waits for it
        return f"http://127.0.0.1:{_Server.httpd.server_address[1]}/"


def stop_server() -> None:
    with _lock:
        httpd, _Server.httpd = _Server.httpd, None
    if httpd is not None:
        httpd.shutdown()
        httpd.server_close()


def ensure_injector(progress: net.Progress | None = None) -> Path:
    """authlib-injector's jar, downloaded once and checked against its published SHA-256."""
    path = V.LIBRARIES_DIR / "moe/yushi/authlib-injector" / INJECTOR_VERSION / \
        f"authlib-injector-{INJECTOR_VERSION}.jar"
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == INJECTOR_SHA256:
        return path
    job = net.Job(INJECTOR_URL, path, "", INJECTOR_SIZE)
    if progress is not None:
        net.fetch(job, progress, "Downloading authlib-injector")
    else:
        net.download(job)
    if hashlib.sha256(path.read_bytes()).hexdigest() != INJECTOR_SHA256:
        path.unlink(missing_ok=True)
        raise net.DownloadError("authlib-injector did not match its published checksum – not using it")
    return path


def launch_arguments(name: str, progress: net.Progress | None = None) -> list[str]:
    """JVM arguments that give offline player ``name`` their skin, or ``[]`` when they have none.

    Ours first: the legacy agent has to rewrite the old skin addresses before
    authlib-injector looks at the same classes.
    """
    if offline_skin(name) is None:
        return []
    root = server_root()
    from . import extra_loaders as XL
    injector = ensure_injector(progress)
    return [f"-javaagent:{XL.LEGACY_JAR}=skins={root}legacy/",
            f"-javaagent:{injector}={root}",
            "-Dauthlibinjector.noLogFile"]


def clear_cache() -> None:
    """Drop every saved skin (tests and a fresh start)."""
    with _lock:
        shutil.rmtree(_dir(), ignore_errors=True)
