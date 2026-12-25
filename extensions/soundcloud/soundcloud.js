// SoundCloud. What there is comes from where the page has it from, and the page's own buttons are pressed.
const key = () => (window.__sc_hydration || []).find((x) => x.hydratable === "apiClient")?.data?.id;
const api = (what) => { const u = new URL(what, "https://api-v2.soundcloud.com"); u.searchParams.set("client_id", key()); return get(u, { headers: me.token ? { authorization: `OAuth ${me.token}` } : {} }); };
let me = { id: 0, name: "", token: "" };
const account = async () => {
  me.token = decodeURIComponent(document.cookie.match(/(?:^|; )oauth_token=([^;]+)/)?.[1] || "");
  me = me.token ? await api("/me").then((u) => ({ id: u.id, name: u.username, token: me.token })).catch(() => ({ id: 0, name: "", token: "" })) : { id: 0, name: "", token: "" };
};
const large = (u) => (u || "").replace("-large.", "-t500x500.");
const thing = (x) => {
  if (!x?.permalink_url && !x?.permalink) return null;
  const path = x.permalink_url ? new URL(x.permalink_url).pathname : x.permalink;
  if (x.kind === "track") return x.policy === "BLOCK" ? null : { id: path, kind: "track", title: x.title, by: x.publisher_metadata?.artist || x.user?.username || "", cover: large(x.artwork_url || x.user?.avatar_url), seconds: (x.full_duration || x.duration || 0) / 1000, data: { n: x.id } };
  if (x.kind === "user") return { id: path, kind: "artist", title: x.username, cover: large(x.avatar_url), data: { n: x.id } };
  if (/playlist/.test(x.kind)) return { id: path, kind: x.is_album ? "album" : "playlist", title: x.title || x.short_title, by: x.user?.username || "", cover: large(x.artwork_url || x.calculated_artwork_url || x.tracks?.find((t) => t.artwork_url)?.artwork_url), note: x.is_album ? (x.release_date || "").slice(0, 4) : "", data: { n: x.id } };
  return null;
};
const things = (some) => (some || []).map(thing).filter(Boolean);
const full = async (tracks) => {                                     // a list says of most of its songs only their number
  const missing = tracks.filter((t) => !t.title).map((t) => t.id), known = new Map(tracks.filter((t) => t.title).map((t) => [t.id, t]));
  for (let i = 0; i < missing.length && i < 400; i += 50) for (const t of await api(`/tracks?ids=${missing.slice(i, i + 50).join(",")}`)) known.set(t.id, t);
  return tracks.map((t) => known.get(t.id)).filter(Boolean);
};
Object.assign(px.ask, {
  home: async () => (await api("/mixed-selections?limit=10")).collection.map((s) => ({ title: s.title, things: things(s.items?.collection) })).filter((s) => s.things.length),
  library: async () => {
    if (!me.id) return [];
    const some = async (title, what, pick) => ({ title, things: things(((await api(what).catch(() => ({}))).collection || []).map(pick)) });
    return (await Promise.all([some("playlists", `/users/${me.id}/playlists?limit=100`, (x) => x), some("playlists", `/users/${me.id}/playlist_likes?limit=100`, (x) => x.playlist), some("songs", `/users/${me.id}/track_likes?limit=200`, (x) => x.track),
      some("artists", `/users/${me.id}/followings?limit=200`, (x) => x)])).filter((s) => s.things.length);
  },
  open: async ({ thing: t }) => {
    if (t.kind === "artist") {
      const n = t.data?.n || (await api(`/resolve?url=${encodeURIComponent(location.origin + t.id)}`)).id;
      const [top, albums, lists] = await Promise.all([api(`/users/${n}/toptracks?limit=20`), api(`/users/${n}/albums?limit=50`), api(`/users/${n}/playlists_without_albums?limit=50`)].map((p) => p.catch(() => ({}))));
      return [{ title: "songs", things: things(top.collection) }, { title: "albums", things: things(albums.collection) }, { title: "playlists", things: things(lists.collection) }].filter((s) => s.things.length);
    }
    return [{ title: "", things: things(await full((await api(`/resolve?url=${encodeURIComponent(location.origin + t.id)}`)).tracks || [])) }];
  },
  search: async ({ words: q }) => {
    const w = encodeURIComponent(q), some = async (title, what) => ({ title, things: things((await api(`/search/${what}?q=${w}&limit=20`).catch(() => ({}))).collection) });
    return (await Promise.all([some("songs", "tracks"), some("albums", "albums"), some("artists", "users"), some("playlists", "playlists_without_albums")])).filter((s) => s.things.length);
  },
});
const go = async (path) => {                                         // as when somebody presses a link: nothing is loaded anew
  if (location.pathname === path) return;
  const link = document.createElement("a");
  link.href = path;
  link.style.display = "none";
  (one("#content") || document.body).append(link);
  link.click();
  link.remove();
  await until(() => location.pathname === path, 5000);
};
const button = () => one(".playControls__play");
const plays = () => button()?.classList.contains("playing");
const title = () => one(".playbackSoundBadge__titleLink");
let of = "", list = [];
Object.assign(px.tell, {
  play: async ({ things: some, at, of: from, shuffle }) => {
    const t = some[at];
    of = from?.title || "";
    list = some;
    const inside = from && ["album", "playlist"].includes(from.kind) ? from.id : "";
    await go(inside || t.id);
    let start = null;
    if (inside && t) start = await until(() => all(".trackList__item").find((i) => one(`a[href^="${t.id}"]`, i)) || (window.scrollTo(0, document.body.scrollHeight), null), 9000, 250);
    const press = (start && (one(".sc-button-play", start) || one(".trackItem__numberWrapper, .trackItem__content", start))) || (await until(() => one(".fullHero__playButton .sc-button-play, .fullHero__foreground .sc-button-play, .listenDetails .sc-button-play, .fullHero .sc-button-play, .l-listen-hero .sc-button-play") || all("a.sc-button-play, button.sc-button-play").find((b) => b.offsetParent && !b.closest(".playControls")), 7000));
    if (!press) throw new Error("there is no button to play it");
    if (press.classList.contains("sc-button-disabled")) throw new Error("it is not available here");
    if (!plays() || !title()?.href.endsWith(t?.id || "-")) press.click();
    if (shuffle) { await wait(800); const b = one(".shuffleControl"); if (b && !b.classList.contains("m-shuffling")) b.click(); }
  },
  pause: () => { if (plays()) button().click(); }, resume: () => { if (!plays()) button().click(); }, next: () => one(".playControls__next").click(), previous: () => one(".playControls__prev").click(),
  shuffle: ({ on }) => { const b = one(".shuffleControl"); if (b && b.classList.contains("m-shuffling") !== on) b.click(); },
  repeat: async ({ how }) => { for (let n = 0; n < 3 && repeat() !== how; n++) { one(".repeatControl")?.click(); await wait(100); } },
  volume: ({ to }) => { const m = media(); if (m) m.volume = to; },
  like: () => one(".playbackSoundBadge__like")?.click(), look: account, enqueue: () => { throw new Error("SoundCloud has no such button"); },
  jump: async ({ i }) => { const here = list.findIndex((t) => title()?.href.endsWith(t.id)); for (let n = 0; n <= i && here >= 0; n++) { one(".playControls__next").click(); await wait(250); } },
});
const repeat = () => { const c = one(".repeatControl")?.className || ""; return /m-one/.test(c) ? "one" : /m-all/.test(c) ? "all" : "off"; };
px.who = () => me.name;
px.now = () => {
  const t = title();
  if (!t) return null;
  const id = new URL(t.href).pathname, m = media(), known = list.findIndex((x) => x.id === id), art = one(".playbackSoundBadge__avatar span[style*=url]")?.style.backgroundImage.match(/url\("?([^")]+)/)?.[1] || "";
  const length = seconds(one(".playbackTimeline__duration span:last-child")?.textContent), like = one(".playbackSoundBadge__like");
  return { track: { id, kind: "track", title: t.title || t.textContent.trim(), by: one(".playbackSoundBadge__lightLink")?.title || "", cover: art.replace(/-t\d+x\d+\./, "-t500x500."), seconds: length }, playing: plays(), loading: plays() && waits(m), at: seconds(one(".playbackTimeline__timePassed span:last-child")?.textContent), length,
           volume: m ? m.volume : null, shuffle: one(".shuffleControl")?.classList.contains("m-shuffling") ?? null, repeat: repeat(), liked: me.id && like ? like.classList.contains("sc-button-selected") : null, of,
           next: !one(".playControls__next")?.classList.contains("disabled"), up: known >= 0 ? list.slice(known + 1, known + 41).map((x) => ({ ...x, by: "" })) : [] };
};
hello(() => key() && one("#content")).then(account);
