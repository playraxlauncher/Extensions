// Tidal. Its page asks its own catalogue, and what it asks with is used for the same here. Its own buttons are pressed.
let signs = {}, country = "US";
const fetch_ = window.fetch;
window.fetch = function (what, more) {
  try {
    const address = String(what?.url || what), sent = new Headers(more?.headers || what?.headers || {});
    if (/tidal\.com\/v[12]\//.test(address)) {
      for (const name of ["authorization", "x-tidal-token"]) if (sent.get(name)) signs[name] = sent.get(name);
      country = new URL(address, location.href).searchParams.get("countryCode")?.replace("WW", country) || country;
    }
  } catch { /* it is theirs, and goes on in any case */ }
  return fetch_.apply(this, arguments);
};
const api = (what, more = {}) => get(`https://tidal.com/v1/${what}?${new URLSearchParams({ countryCode: country, locale: "en_US", deviceType: "BROWSER", ...more })}`, { headers: signs });
const picture = (id, size = 640) => (id ? `https://resources.tidal.com/images/${id.replace(/-/g, "/")}/${size}x${size}.jpg` : "");
const track = (t) => ({ id: String(t.id), kind: "track", title: t.title + (t.version ? ` (${t.version})` : ""), by: (t.artists || [t.artist]).filter(Boolean).map((a) => a.name).join(", "), album: t.album?.title || "", cover: picture(t.album?.cover), seconds: t.duration || 0, data: { album: t.album?.id || 0 } });
const album = (a) => ({ id: String(a.id), kind: "album", title: a.title, by: (a.artists || [a.artist]).filter(Boolean).map((x) => x.name).join(", "), cover: picture(a.cover), note: (a.releaseDate || "").slice(0, 4) });
const artist = (a) => ({ id: String(a.id), kind: "artist", title: a.name, cover: picture(a.picture, 750) });
const list = (p) => ({ id: p.uuid, kind: "playlist", title: p.title, by: p.creator?.name || "", cover: picture(p.squareImage || p.image, 640) });
const MADE = { TRACK_LIST: track, ALBUM_LIST: album, ARTIST_LIST: artist, PLAYLIST_LIST: list, MIX_LIST: null };
const page = async (what, more) => ((await api(`pages/${what}`, more)).rows || []).flatMap((r) => r.modules || []).filter((m) => MADE[m.type]).map((m) => ({ title: m.title, things: (m.pagedList?.items || []).map(MADE[m.type]) })).filter((s) => s.things.length);
const PARTS = [["songs", "tracks", track], ["albums", "albums", album], ["artists", "artists", artist], ["playlists", "playlists", list]];
let me = { id: 0, name: "" };
const account = async () => { const said = signs.authorization ? await api("sessions").catch(() => null) : null; me = said?.userId ? { id: said.userId, name: (await api(`users/${said.userId}`).catch(() => ({}))).username || "Tidal" } : { id: 0, name: "" }; country = said?.countryCode || country; };
Object.assign(px.ask, {
  home: async () => { await account(); return page("home").catch(() => page("explore")); },
  library: async () => {
    await account();
    if (!me.id) return [];
    const some = await Promise.all(PARTS.map(async ([title, what, made]) => ({ title, things: ((await api(`users/${me.id}/favorites/${what}`, { limit: 200, order: "DATE", orderDirection: "DESC" }).catch(() => ({}))).items || []).map((x) => made(x.item)) })));
    const mine = { title: "playlists", things: ((await api(`users/${me.id}/playlists`, { limit: 50 }).catch(() => ({}))).items || []).map(list) };
    return [mine, ...some].filter((s) => s.things.length);
  },
  open: async ({ thing: t }) => {
    if (t.kind === "artist") {
      const [top, albums] = await Promise.all([api(`artists/${t.id}/toptracks`, { limit: 20 }), api(`artists/${t.id}/albums`, { limit: 50 })].map((p) => p.catch(() => ({}))));
      return [{ title: "songs", things: (top.items || []).map(track) }, { title: "albums", things: (albums.items || []).map(album) }].filter((s) => s.things.length);
    }
    const out = [];
    for (let at = 0; at < 1000; at += 100) {
      const found = await api(`${t.kind}s/${t.id}/items`, { limit: 100, offset: at });
      out.push(...found.items.filter((i) => i.type === "track").map((i) => track(i.item)));
      if (at + 100 >= found.totalNumberOfItems) break;
    }
    return [{ title: "", things: out }];
  },
  search: async ({ words: query }) => { if (!me.id) throw new Error("only for who is signed in"); const found = await api("search", { query, limit: 25, types: "TRACKS,ALBUMS,ARTISTS,PLAYLISTS" }); return PARTS.map(([title, what, made]) => ({ title, things: (found[what]?.items || []).map(made) })).filter((s) => s.things.length); },
});
const here = (name) => one(`[data-test="${name}"]`), foot = (name) => one(`[data-test="footer-player"] [data-test="${name}"], [data-test="play-controls"] [data-test="${name}"]`) || here(name);
const go = async (path) => {
  if (location.pathname.includes(path)) return;
  history.pushState({}, "", path);
  dispatchEvent(new PopStateEvent("popstate", { state: {} }));
  if (!(await until(() => location.pathname.includes(path.split("/").pop()) && here("play-all"), 6000))) location.assign(path);
};
let of = "", list_ = [];
Object.assign(px.tell, {
  play: async ({ things, at, index, of: from, shuffle }) => {
    const t = things[at], inside = from && ["album", "playlist"].includes(from.kind) ? `/${from.kind}/${from.id}` : t.data?.album ? `/album/${t.data.album}` : `/track/${t.id}`;
    of = from?.title || "";
    list_ = things;
    await go(inside);
    await until(() => here("play-all"), 9000);
    if (shuffle) { here("shuffle-all")?.click(); return; }
    const rows = () => all('[data-test="tracklist-row"]'), row = await until(() => rows().find((r) => r.dataset.trackId === t.id || one(`a[href*="/track/${t.id}"]`, r)) || (from && rows()[index]) || rows().find((r) => words('[data-test="table-row-title"]', r).startsWith(t.title.split(" (")[0])), 7000);
    const press = row && one('[data-test="play-button"]', row);
    press ? press.click() : here("play-all").click();
  },
  pause: () => foot("pause")?.click(), resume: () => foot("play")?.click(), next: () => foot("next")?.click() || act("nexttrack"), previous: () => foot("previous")?.click() || act("previoustrack"),
  shuffle: ({ on }) => { const b = foot("shuffle"); if (b && (b.getAttribute("aria-checked") === "true") !== on) b.click(); }, repeat: async ({ how }) => { for (let n = 0; n < 3 && repeat() !== how; n++) { foot("repeat")?.click(); await wait(120); } },
  like: () => here("footer-favorite-button")?.click(), look: account, enqueue: () => { throw new Error("not from here"); },
  jump: async ({ i }) => { for (let n = 0; n <= i; n++) { px.tell.next(); await wait(300); } },
});
const repeat = () => ({ button__repeatAll: "all", button__repeatSingle: "one" })[foot("repeat")?.dataset.type] || "off";
px.who = () => me.name;
px.now = () => {
  const now = session();
  if (!now) return null;
  const known = list_.findIndex((t) => t.title === now.track.title), like = here("footer-favorite-button");
  return { ...now, track: { ...now.track, id: known >= 0 ? list_[known].id : now.track.id }, playing: !!foot("pause") || now.playing, loading: (!!foot("pause") || now.playing) && (now.loading || !!one('[data-test="progress-indicator"][class*=uffering], [class*=loadingSpinner]')), of, repeat: repeat(), shuffle: foot("shuffle") ? foot("shuffle").getAttribute("aria-checked") === "true" : null,
           liked: me.id && like ? like.getAttribute("aria-checked") === "true" : null, next: true, previous: true, up: known >= 0 ? list_.slice(known + 1, known + 41).map((t) => ({ ...t, by: "" })) : [] };
};
hello(() => (signs.authorization || signs["x-tidal-token"]) && here("main")).then(account);
