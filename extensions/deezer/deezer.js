// Deezer. Its open catalogue says what there is, its page plays it.
const catalogue = (what) => new Promise((done, failed) => {            // it answers other pages only this way
  const name = `__dz${Math.random().toString(36).slice(2)}`, script = document.createElement("script");
  const over = (run, value) => { delete window[name]; script.remove(); run(value); };
  window[name] = (said) => (said?.error && said.error.type !== "DataException" ? over(failed, new Error(said.error.message)) : over(done, said));
  script.onerror = () => over(failed, new Error("the catalogue does not answer"));
  script.src = `https://api.deezer.com/${what}${what.includes("?") ? "&" : "?"}output=jsonp&callback=${name}`;
  document.head.append(script);
});
let me = { id: 0, name: "", token: "" };
const inside = async (method, body = {}) => (await get(`/ajax/gw-light.php?method=${method}&input=3&api_version=1.0&api_token=${me.token}`, { method: "POST", credentials: "include", body: JSON.stringify(body) })).results;
const account = async () => { const said = await inside("deezer.getUserData"); me = { id: said.USER.USER_ID, name: said.USER.BLOG_NAME || said.USER.FIRSTNAME || "Deezer", token: said.checkForm }; };
const track = (t) => ({ id: String(t.id), kind: "track", title: t.title, by: t.artist?.name || "", album: t.album?.title || "", cover: t.album?.cover_big || t.album?.cover_medium || "", seconds: t.duration || 0 });
const album = (a) => ({ id: String(a.id), kind: "album", title: a.title, by: a.artist?.name || "", cover: a.cover_big || a.cover_medium || "", note: (a.release_date || "").slice(0, 4) });
const artist = (a) => ({ id: String(a.id), kind: "artist", title: a.name, cover: a.picture_big || a.picture_medium || "" });
const list = (p) => ({ id: String(p.id), kind: "playlist", title: p.title, by: p.user?.name || p.creator?.name || "", cover: p.picture_big || p.picture_medium || "" });
const MADE = { songs: track, albums: album, artists: artist, playlists: list };
const some = async (title, what) => ({ title, things: ((await catalogue(what).catch(() => ({}))).data || []).map(MADE[title]) });
Object.assign(px.ask, {
  home: async () => { const c = await catalogue("chart/0"); return [["playlists", c.playlists], ["albums", c.albums], ["songs", c.tracks], ["artists", c.artists]].map(([t, x]) => ({ title: `Top ${t}`, things: (x?.data || []).map(MADE[t]) })); },
  library: async () => {
    if (!me.id) return [];
    const mine = await Promise.all([some("playlists", `user/${me.id}/playlists?limit=200`), some("albums", `user/${me.id}/albums?limit=300`), some("artists", `user/${me.id}/artists?limit=300`), some("songs", `user/${me.id}/tracks?limit=500`)]);
    return mine.filter((s) => s.things.length);
  },
  open: async ({ thing: t }) => {
    if (t.kind === "artist") return Promise.all([some("songs", `artist/${t.id}/top?limit=30`), some("albums", `artist/${t.id}/albums?limit=100`)]);
    const found = await catalogue(`${t.kind}/${t.id}`), songs = found.tracks?.data || [];
    for (let next = found.tracks?.next || (found.nb_tracks > songs.length ? `${t.kind}/${t.id}/tracks?index=${songs.length}&limit=400` : ""), n = 0; next && n < 5; n++) {
      const more = await catalogue(next.replace("https://api.deezer.com/", ""));
      songs.push(...(more.data || []));
      next = more.next;
    }
    return [{ title: "", things: songs.map((s) => ({ ...track(s), album: s.album?.title || found.title, cover: s.album?.cover_big || found.cover_big || "" })) }];
  },
  search: async ({ words: q }) => { const w = encodeURIComponent(q); return (await Promise.all([some("songs", `search?q=${w}&limit=30`), some("albums", `search/album?q=${w}&limit=20`), some("artists", `search/artist?q=${w}&limit=12`), some("playlists", `search/playlist?q=${w}&limit=20`)])).filter((s) => s.things.length); },
});
const control = () => window.dzPlayer?.control;
let of = "";
const load = async (type, id, index) => {
  dzPlayer.play({ type, id, index, context: { ID: String(id), TYPE: `${type}_page`, CONTEXT_ID: String(id) }, autoplay: true });
  await until(() => dzPlayer.isPlaying(), 6000);
};
Object.assign(px.tell, {
  play: async ({ things, at, index, of: from, shuffle }) => {
    of = from?.title || "";
    const t = things[at];
    if (shuffle !== dzPlayer.isShuffle()) control().setShuffle(!!shuffle);
    if (from && ["album", "playlist"].includes(from.kind) && t) {
      await load(from.kind, from.id, index);
      const there = (dzPlayer.getTrackList() || []).findIndex((s) => String(s.SNG_ID) === t.id);
      if (!shuffle && there >= 0 && String(dzPlayer.getCurrentSong()?.SNG_ID) !== t.id) dzPlayer.playTrackAtIndex(there);
    } else if (t) await load("track", t.id, 0);
    else if (from) await load(from.kind, from.id, 0);
    if (!dzPlayer.isPlaying()) control().play();
  },
  pause: () => control().pause(), resume: () => control().play(), next: () => control().nextSong(), previous: () => (dzPlayer.getPosition() > 4 ? control().seek(0) : control().prevSong()),
  seek: ({ to }) => control().seek(to / (Number(dzPlayer.getDuration()) || 1)), volume: ({ to }) => control().setVolume(to), shuffle: ({ on }) => control().setShuffle(on),
  repeat: ({ how }) => control().setRepeat({ off: 0, all: 1, one: 2 }[how]), like: async ({ id, on }) => { await account(); await inside(on ? "favorite_song.add" : "favorite_song.remove", { SNG_ID: id }); },
  enqueue: async ({ id }) => { const [song] = [await inside("deezer.pageTrack", { SNG_ID: id })]; dzPlayer.addNextTracks([song.DATA]); }, jump: ({ i }) => dzPlayer.playTrackAtIndex(dzPlayer.getTrackListIndex() + 1 + i),
  look: account,
});
const picture = (id) => (id ? `https://cdn-images.dzcdn.net/images/cover/${id}/500x500-000000-80-0-0.jpg` : "");
const song = (s) => ({ id: String(s.SNG_ID), kind: "track", title: s.SNG_TITLE + (s.VERSION ? ` ${s.VERSION}` : ""), by: (s.ARTISTS || []).map((a) => a.ART_NAME).join(", ") || s.ART_NAME, album: s.ALB_TITLE || "", cover: picture(s.ALB_PICTURE), seconds: Number(s.DURATION) || 0 });
px.who = () => (me.id ? me.name : "");
px.now = () => {
  const p = window.dzPlayer, s = p?.getCurrentSong?.();
  if (!s?.SNG_ID) return null;
  const i = p.getTrackListIndex(), advert = p.getMediaType?.() === "advertising" || !!p.audioAds?.playing;
  return { track: song(s), playing: p.isPlaying(), loading: p.isPlaying() && (!!p.isLoading?.() || !Number(p.getPosition())), at: Number(p.getPosition()) || 0, length: Number(p.getDuration()) || 0, volume: p.isMuted() ? 0 : p.getVolume(), shuffle: p.isShuffle(), repeat: ["off", "all", "one"][p.getRepeat()] || "off",
           of, advert, next: !!p.getNextSong?.(), up: (p.getTrackList() || []).slice(i + 1, i + 41).map(song) };
};
hello(() => window.dzPlayer?.control).then(account).catch((e) => say({ trouble: String(e) }));
