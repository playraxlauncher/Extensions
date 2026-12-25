// Apple Music. Its page has a player other pages may use as well, MusicKit, and that is what is spoken to.
const kit = () => { try { return window.MusicKit?.getInstance?.(); } catch { return null; } };
const cover = (a) => (a?.url || "").replace("{w}", 600).replace("{h}", 600).replace("{f}", "jpg").replace("{c}", "bb");
const KIND = { songs: "track", albums: "album", artists: "artist", playlists: "playlist", stations: "station", "library-songs": "track", "library-albums": "album", "library-artists": "artist", "library-playlists": "playlist" };
const thing = (x) => {
  const a = x?.attributes, kind = KIND[x?.type];
  return a && kind ? { id: x.id, kind, title: a.name, by: a.artistName || a.curatorName || "", album: a.albumName || "", cover: cover(a.artwork), seconds: (a.durationInMillis || 0) / 1000, note: kind === "album" ? (a.releaseDate || "").slice(0, 4) : "", data: { mine: x.type.startsWith("library-") } } : null;
};
const ask = async (path, more) => (await kit().api.music(path, more)).data;
const front = () => kit().storefrontId || "us";
const pages = async (path, more, most = 5) => {
  const out = [];
  for (let next = path, n = 0; next && n < most; n++) { const found = await ask(next, n ? {} : more); out.push(...(found.data || [])); next = found.next; }
  return out.map(thing).filter(Boolean);
};
Object.assign(px.ask, {
  home: async () => {
    if (kit().isAuthorized) {
      const mine = await ask("/v1/me/recommendations", { limit: 10 }).catch(() => ({}));
      const out = (mine.data || []).map((r) => ({ title: r.attributes?.title?.stringForDisplay || "", things: (r.relationships?.contents?.data || []).map(thing).filter(Boolean) })).filter((s) => s.title && s.things.length);
      if (out.length) return out;
    }
    const top = (await ask(`/v1/catalog/${front()}/charts`, { types: "playlists,albums,songs", limit: 20 })).results;
    return ["playlists", "albums", "songs"].flatMap((k) => (top[k] || []).map((c) => ({ title: c.name, things: c.data.map(thing).filter(Boolean) })));
  },
  library: async () => {
    if (!kit().isAuthorized) return [];
    const some = await Promise.all(["playlists", "albums", "artists", "songs"].map(async (title) => ({ title, things: await pages(`/v1/me/library/${title}`, { limit: 100 }).catch(() => []) })));
    return some.filter((s) => s.things.length);
  },
  open: async ({ thing: t }) => {
    const base = t.data?.mine ? "/v1/me/library" : `/v1/catalog/${front()}`;
    if (t.kind === "artist") {
      const albums = { title: "albums", things: await pages(`${base}/artists/${t.id}/albums`, { limit: 50 }, 2).catch(() => []) };
      const top = t.data?.mine ? [] : ((await ask(`${base}/artists/${t.id}/view/top-songs`, { limit: 20 }).catch(() => ({}))).data || []).map(thing).filter(Boolean);
      return [{ title: "songs", things: top }, albums].filter((s) => s.things.length);
    }
    return [{ title: "", things: await pages(`${base}/${t.kind}s/${t.id}/tracks`, { limit: 100 }) }];
  },
  search: async ({ words: term }) => {
    const found = (await ask(`/v1/catalog/${front()}/search`, { term, types: "songs,albums,artists,playlists", limit: 25 })).results;
    return ["songs", "albums", "artists", "playlists"].map((title) => ({ title, things: (found[title]?.data || []).map(thing).filter(Boolean) })).filter((s) => s.things.length);
  },
});
let of = "";
Object.assign(px.tell, {
  play: async ({ things, at, index, of: from, shuffle }) => {
    const m = kit(), t = things[at];
    of = from?.title || "";
    m.shuffleMode = shuffle ? 1 : m.shuffleMode;
    if (t?.kind === "station") await m.setQueue({ station: t.id });
    else if (from && ["album", "playlist"].includes(from.kind)) await m.setQueue({ [from.kind]: from.id, startWith: shuffle ? undefined : index });
    else await m.setQueue({ songs: things.map((x) => x.id), startWith: at });
    await Promise.race([shuffle ? m.play() : m.changeToMediaAtIndex(Math.max(0, m.queue.items.findIndex((i) => i.id === t?.id))), wait(8000)]);
    if (!m.isPlaying) await m.play();
  },
  pause: () => kit().pause(), resume: () => kit().play(), next: () => kit().skipToNextItem(), previous: () => (kit().currentPlaybackTime > 4 ? kit().seekToTime(0) : kit().skipToPreviousItem()), seek: ({ to }) => kit().seekToTime(to),
  volume: ({ to }) => { kit().volume = to; }, shuffle: ({ on }) => { kit().shuffleMode = on ? 1 : 0; }, repeat: ({ how }) => { kit().repeatMode = { off: 0, one: 1, all: 2 }[how]; },
  like: ({ id, on }) => kit().api.music(`/v1/me/ratings/songs/${id}`, {}, { fetchOptions: on ? { method: "PUT", body: JSON.stringify({ type: "rating", attributes: { value: 1 } }) } : { method: "DELETE" } }),
  enqueue: ({ id }) => kit().playNext({ song: id }), jump: ({ i }) => kit().changeToMediaAtIndex(kit().nowPlayingItemIndex + 1 + i),
});
const item = (i) => ({ id: i.id, kind: "track", title: i.title, by: i.artistName || "", album: i.albumName || "", cover: (i.artworkURL || "").replace("{w}", 600).replace("{h}", 600).replace("{f}", "jpg"), seconds: (i.playbackDuration || 0) / 1000 });
px.who = () => (kit()?.isAuthorized ? "Apple Music" : "");
px.now = () => {
  const m = kit(), i = m?.nowPlayingItem;
  if (!i) return null;
  const n = m.nowPlayingItemIndex;
  return { track: item(i), playing: m.isPlaying || [1, 6, 8, 9].includes(m.playbackState), loading: [1, 6, 8, 9].includes(m.playbackState), at: m.currentPlaybackTime, length: m.currentPlaybackDuration, volume: m.volume, shuffle: m.shuffleMode === 1, repeat: ["off", "one", "all"][m.repeatMode] || "off", of, next: n + 1 < m.queue.length || m.repeatMode === 2,
           up: m.queue.items.slice(n + 1, n + 41).map(item) };
};
hello(() => kit()?.api);
