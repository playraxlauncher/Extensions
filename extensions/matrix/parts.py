"""What Matrix is made of here: the Matrix foundation's own library with its encryption, and Element Call, as their makers publish them.

None of it is in this extension. It is fetched once from npm's registry, where
each version stays what it was, and every file is checked against the sum
below before anything of it is used. A new version of this extension may ask
for newer ones, and the old ones are then thrown away.
"""

from __future__ import annotations

import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path

REGISTRY = "https://registry.npmjs.org"


@dataclass(frozen=True)
class Part:
    name: str
    version: str
    size: int
    sha256: str

    @property
    def address(self) -> str:
        return f"{REGISTRY}/{self.name}/-/{self.name.split('/')[-1]}-{self.version}.tgz"

    @property
    def folder(self) -> str:
        return f"{self.name.replace('/', '+')}-{self.version}"


CALL = "@element-hq/element-call-embedded"
CRYPTO = "@matrix-org/matrix-sdk-crypto-wasm"
PARTS = (
    Part("matrix-js-sdk", "45.4.0", 2650367, "feff3cbcbce9057014e79087bd7b37b9b8564842063d63fe0ef22c6448870b28"),
    Part(CRYPTO, "19.3.1", 2014822, "74db977b0f32b56248a55c453220354666a9cebeab0fadf7714f63631e13f42e"),
    Part(CALL, "0.30.2", 10456960, "3e2ee6a597ac0cfc3e8c2e1459ba00dfd3543e59d12fc5dc54c361b49a169baa"),
    Part("matrix-widget-api", "1.20.0", 366682, "f46a20c0b39b7c60df7d15fa5e2af84edb28f6abfd590bb0796a279f3628587b"),
    Part("matrix-events-sdk", "0.0.1", 108708, "429d7e634c545c4e77d75ab1ee4378eaae41d230b59289fd3519d6f6acbc801c"),
    Part("@babel/runtime", "8.1.8", 34761, "9d70ecd3d3320cc1232018888de64ab2be5a4b87112b43a4c00315bd0b52a45b"),
    Part("re2js", "2.13.0", 251991, "273530df79ca8c0d16ca2ce21375ee528dad1219af1518656a4b0788bc715a0c"),
    Part("unhomoglyph", "1.0.6", 32084, "54ce464871ddbd2a8edc652f9f8f682ccc2296a8d99410f7ff9a4235cb5c19a4"),
    Part("loglevel", "1.9.2", 22983, "9d9aadc0cb581318551ba42f04fe336e3876b42a294cae2d80500e49bdf728ee"),
    Part("events", "3.3.0", 16574, "2c30dd630b58299bdfaac8688f763c6f312d29779c500b1e3701a1d4fb3b534b"),
    Part("sdp-transform", "3.0.0", 14091, "8e5d60b343e677beba9552f6dbc18680972230bad19c3561da1c54ac1060162c"),
    Part("p-retry", "9.0.0", 10507, "17af4851ede9181c438d39720887750132e6699ff8e5100ba3477221bfb3224e"),
    Part("content-type", "3.1.1", 8310, "555f4dc09d0b81838d5ed1027136cf81341c10ac9258f14fa76bd453da67aa5d"),
    Part("another-json", "0.2.0", 6080, "34c7d7e578ccce71e254aad3fcc0beec2f80e4e8aa0579f8cb5673edc5dbb5c4"),
    Part("base-x", "5.0.1", 4435, "f048e22e388099a0fc4dc4c3b20454f01dba234b8219c2cbdba6661324fc4fb1"),
    Part("bs58", "6.0.0", 2725, "01e00b90255c6d71698983441a4a04a10bd3cace0aa9d2398745ec9c4efcdbb4"),
    Part("is-network-error", "1.3.2", 2480, "2ff61ad2b1a78b09c66284f71fc4a9ad2010c34276e7e18fdf0320da56815f9c"),
)
#: What a page asks for by name, and the file that is. These are as a browser takes them.
MODULES = {
    "matrix-js-sdk": "matrix-js-sdk/lib/index.js", "matrix-js-sdk/": "matrix-js-sdk/", CRYPTO: f"{CRYPTO}/index.mjs", "re2js": "re2js/build/index.js", "bs58": "bs58/src/esm/index.js", "base-x": "base-x/src/esm/index.js",
    "content-type": "content-type/dist/index.js", "p-retry": "p-retry/index.js", "is-network-error": "is-network-error/index.js", "@babel/runtime/helpers/": "@babel/runtime/helpers/esm/",
}
#: These are written for node, and :file:`web/node.js` reads them. The names are what the others take from them.
FOR_NODE = {
    "events": ("events/events.js", ("EventEmitter",)), "loglevel": ("loglevel/lib/loglevel.js", ()), "another-json": ("another-json/another-json.js", ()), "unhomoglyph": ("unhomoglyph/index.js", ()),
    "sdp-transform": ("sdp-transform/lib/index.js", ("parse", "write")), "matrix-events-sdk": ("matrix-events-sdk/lib/index.js", ("ExtensibleEvents", "M_POLL_START", "NamespacedValue", "UnstableValue")),
    "matrix-widget-api": ("matrix-widget-api/lib/index.js", ("ClientWidgetApi", "MatrixCapabilities", "OpenIDRequestState", "UnstableApiVersion", "Widget", "WidgetApiFromWidgetAction", "WidgetApiResponseError",
                                                             "WidgetApiToWidgetAction", "WidgetDriver")),
}


class Parts:
    """``folder`` is where they are kept."""

    def __init__(self, folder: Path):
        self.folder = folder

    def of(self, part: Part) -> Path:
        return self.folder / part.folder

    @property
    def missing(self) -> list[Part]:
        return [p for p in PARTS if not (self.of(p) / "package.json").is_file()]

    @property
    def there(self) -> bool:
        return not self.missing

    def fetch(self, download, progress=None) -> None:
        """Have all of them. On a worker. ``download`` is Playrax's, and checks the sum."""
        self.folder.mkdir(parents=True, exist_ok=True)
        for part in self.missing:
            archive = self.folder / f"{part.folder}.tgz"
            download(part.address, archive, progress, sha256=part.sha256)
            self.unpack(archive, part)
            archive.unlink(missing_ok=True)
        wanted = {p.folder for p in PARTS}
        for old in self.folder.iterdir():
            if old.is_dir() and old.name not in wanted:
                shutil.rmtree(old, ignore_errors=True)

    def unpack(self, archive: Path, part: Part) -> None:
        """Its files, without the descriptions for people who write programs with it. Whole or not at all."""
        half = self.folder / f".{part.folder}"
        shutil.rmtree(half, ignore_errors=True)
        with tarfile.open(archive) as tar:
            tar.extractall(half, [m for m in tar.getmembers() if m.isfile() and not m.name.endswith((".map", ".d.ts", ".d.cts", ".ts"))], filter="data")
        root = next(half.iterdir())
        shutil.rmtree(self.of(part), ignore_errors=True)
        root.rename(self.of(part))
        shutil.rmtree(half, ignore_errors=True)

    def file(self, path: str) -> Path | None:
        """The file behind ``name/of/a/part/and/then/some.js``."""
        for part in PARTS:
            if path.startswith(part.name + "/"):
                root = self.of(part)
                for name in (path, f"{path}.js"):              # some are asked for without their ending
                    found = (root / name[len(part.name) + 1:]).resolve()
                    if found.is_relative_to(root.resolve()) and found.is_file():
                        return found
                return None
        return None


__all__ = ["CALL", "FOR_NODE", "MODULES", "PARTS", "Part", "Parts"]
