// Amazon Music. It has nothing other programs could ask, so what is on its pages is read, and its buttons are pressed.
const CARDS = "music-horizontal-item, music-vertical-item, music-image-row, music-text-row";
const kind = (path) => (/\/albums?\//.test(path) ? (/trackAsin=/.test(path) ? "track" : "album") : /\/artists\//.test(path) ? "artist" : /playlists\//.test(path) ? "playlist" : /\/tracks\//.test(path) ? "track" : /\/stations\//.test(path) ? "station" : "");
const thing = (e) => {
  const path = e.getAttribute("primary-href") || one("a", e)?.getAttribute("href") || "", what = kind(path);
  if (!what) return null;
  const by = e.getAttribute("secondary-text") || e.getAttribute("secondary-text-1") || "";
  return { id: path, kind: what, title: (e.getAttribute("primary-text") || "").replace(what === "track" ? /^\d+\.\s+/ : /^$/, ""), by: by || "", album: what === "track" ? e.getAttribute("secondary-text-2") || "" : "", cover: (e.getAttribute("image-src") || "").replace(/\._[^/]*_\./, "._SX600_SY600_."), seconds: seconds(words(".col4, music-link[title*=':']", e)) };
};
const inside = () => all(`music-shoveler :is(${CARDS}), music-container :is(${CARDS})`).filter((e) => e.getClientRects().length);
const sign = () => inside().slice(0, 6).map((e) => e.getAttribute("primary-text")).join("|") + words("music-detail-header");
const quiet = async () => { let was = ""; await until(() => { const now = sign() + inside().length, same = inside().length > 0 && now === was; was = now; return same; }, 9000, 500); };
const plainly = (path) => decodeURIComponent(path.replace(/\+/g, " ")).replace(/\/$/, "");
const go = async (path) => {
  const before = sign();
  if (plainly(location.pathname + location.search) !== plainly(path)) {
    history.pushState({}, "", path);
    dispatchEvent(new PopStateEvent("popstate"));
    await until(() => sign() && sign() !== before, 9000, 250);
  }
  await quiet();
};
const shelves = () => {
  const out = all("music-shoveler").filter((s) => s.getClientRects().length).map((s) => ({ title: s.getAttribute("primary-text") || "", things: all(CARDS, s).map(thing).filter(Boolean) }));
  const loose = inside().filter((e) => !e.closest("music-shoveler")).map(thing).filter(Boolean);
  return [...out, ...(loose.length ? [{ title: "", things: loose }] : [])].filter((s) => s.things.length);
};
const NAMED = { Songs: "songs", Albums: "albums", Artists: "artists", Playlists: "playlists", Stations: "stations" };
let turn = Promise.resolve();
const one_by_one = (run) => (turn = turn.then(run, run));                // there is one page, and it can only be in one place
Object.assign(px.ask, {
  home: () => one_by_one(async () => { await go("/"); return shelves().slice(0, 10); }),
  library: () => one_by_one(async () => { if (!px.who()) return []; const out = []; for (const [title, path] of [["playlists", "/my/playlists"], ["albums", "/my/albums"], ["artists", "/my/artists"], ["songs", "/my/songs"]]) { await go(path); out.push({ title, things: shelves().flatMap((s) => s.things) }); } return out; }),
  open: ({ thing: t }) => one_by_one(async () => { await go(t.id); return shelves().map((s) => ({ ...s, title: t.kind === "artist" ? NAMED[s.title] || s.title : "" })).slice(0, t.kind === "artist" ? 8 : 1); }),
  search: ({ words: q }) => one_by_one(async () => { await go(`/search/${encodeURIComponent(q)}`); return shelves().filter((s) => NAMED[s.title]).map((s) => ({ ...s, title: NAMED[s.title] })); }),
});
let of = "";
const foot = (name) => one(`#transport music-button[icon-name="${name}"], music-button[icon-name="${name}"][slot]`) || all(`music-button[icon-name="${name}"]`).pop();
Object.assign(px.tell, {
  play: ({ things, at, of: from, shuffle }) => one_by_one(async () => {
    const t = things[at];
    of = from?.title || "";
    await go(from && ["album", "playlist"].includes(from.kind) ? from.id : t.id);
    const row = !shuffle && t && all(CARDS).find((e) => (e.getAttribute("primary-href") || "") === t.id || e.getAttribute("primary-text") === t.title);
    const press = (row && (one('music-button[icon-name="play"], [icon-name="play"]', row) || row)) || one(`music-detail-header music-button[icon-name="${shuffle ? "shuffle" : "play"}"], music-button[icon-name="play"]`);
    if (!press) throw new Error("there is no button to play it");
    press.click();
  }),
});
px.who = () => (window.amznMusic?.appConfig?.customerId ? "Amazon" : "");
px.now = () => { const now = session(); return now && { ...now, of }; };
hello(() => window.amznMusic?.appConfig && inside().length);
