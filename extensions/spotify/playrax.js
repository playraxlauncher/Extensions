// Lets Playrax see and control what plays in Spotify, from this computer only.
// Put here by Playrax's Spotify extension, which writes the ports and the two keys in. Spicetify loads it.
(async function playrax() {
  const PORTS = [/*PORTS*/], MINE = "/*MINE*/", THEIRS = "/*THEIRS*/", VERSION = "/*VERSION*/";
  while (!(window.Spicetify && Spicetify.Player && Spicetify.Platform && Spicetify.Platform.PlayerAPI && Spicetify.Platform.LibraryAPI)) await new Promise((r) => setTimeout(r, 300));
  const P = Spicetify.Platform;

  // ── what things look like to Playrax ──
  const image = (some) => {
    const list = (some || []).filter((i) => i && i.url);
    if (!list.length) return "";
    const large = list.find((i) => i.label === "large") || list.slice().sort((a, b) => (b.width || 0) - (a.width || 0)).find((i) => (i.width || 0) <= 700) || list[0];
    return large.url.startsWith("spotify:image:") ? "https://i.scdn.co/image/" + large.url.slice(14) : large.url.startsWith("http") ? large.url : "";
  };
  const names = (some) => (some || []).map((a) => a.name || a.profile?.name || "").filter(Boolean).join(", ");
  const kind = (uri) => (uri || "").split(":")[1] || "";
  const plain = (words) => new DOMParser().parseFromString(words || "", "text/html").body.textContent.trim();
  const track = (t, extra) => ({
    id: t.uri, kind: kind(t.uri) === "episode" ? "episode" : "track", title: t.name || t.metadata?.title || "", by: names(t.artists?.items || t.artists) || t.show?.name || t.metadata?.artist_name || "",
    album: t.album?.name || t.albumOfTrack?.name || t.metadata?.album_title || "", cover: image(t.album?.images || t.images || t.albumOfTrack?.coverArt?.sources || t.coverArt?.sources),
    seconds: (t.duration?.milliseconds ?? t.duration?.totalMilliseconds ?? 0) / 1000, data: { uid: t.uid || "", ...extra },
  });
  const entity = (d) => {
    if (!d || !d.uri || d.__typename === "Audiobook") return null;       // those are bought, and not listened to by the way
    const what = kind(d.uri), title = d.name || d.profile?.name || "";
    if (!title) return null;
    if (what === "track" || what === "episode") return track(d);
    if (what === "album") return { id: d.uri, kind: "album", title, by: names(d.artists?.items || d.artists), cover: image(d.coverArt?.sources || d.images), note: d.date?.year ? String(d.date.year) : "" };
    if (what === "artist") return { id: d.uri, kind: "artist", title, cover: image(d.visuals?.avatarImage?.sources || d.images) };
    if (what === "playlist") return { id: d.uri, kind: "playlist", title, by: d.ownerV2?.data?.name || d.owner?.displayName || d.owner?.name || "", cover: image(d.images?.items?.[0]?.sources || d.images), note: plain(d.description) };
    if (what === "show") return { id: d.uri, kind: "show", title, by: typeof d.publisher === "string" ? d.publisher : d.publisher?.name || "", cover: image(d.coverArt?.sources || d.images) };
    return null;
  };
  const LIKED = "spotify:collection:tracks";
  const ask = async (name, vars) => {
    let G;                                                // it is there a moment after everything else
    for (let i = 0; i < 60 && !((G = Spicetify.GraphQL) && typeof G.Request === "function" && G.Definitions?.[name]); i++) await new Promise((r) => setTimeout(r, 250));
    if (!G?.Definitions?.[name] || typeof G.Request !== "function") throw new Error("Spotify has no " + name + " any more");
    const said = await G.Request(G.Definitions[name], vars);
    if (!said?.data) throw new Error(said?.errors?.[0]?.message || name + " was not answered");
    return said.data;
  };

  // ── what can be asked ──
  const asked = {
    async library() {
      const [mine, liked] = await Promise.all([P.LibraryAPI.getContents({ limit: 200, offset: 0 }), P.LibraryAPI.getTracks({ limit: 1, offset: 0 }).catch(() => null)]);
      const all = [], open = async (items, depth) => {
        for (const i of items) {
          if (i.type === "folder" && depth < 3) {
            const inner = await P.LibraryAPI.getContents({ limit: 200, offset: 0, folderUri: i.uri }).catch(() => null);
            if (inner) await open(inner.items, depth + 1);
          } else if (kind(i.uri) !== "collection") { const e = entity(i); if (e) all.push(e); }
        }
      };
      await open(mine.items, 0);
      return { liked: liked ? liked.unfilteredTotalLength ?? liked.totalLength ?? 0 : 0, things: all };
    },
    async home() {
      const data = await ask("home", { timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone, sp_t: "", facet: null, sectionItemsLimit: 14, homeEndUserIntegration: "INTEGRATION_DESKTOP", includeEpisodeContentRatingsV2: false });
      return (data.home?.sectionContainer?.sections?.items || []).map((s) => ({
        title: s.data?.title?.transformedLabel || s.data?.title?.text || "", things: (s.sectionItems?.items || []).map((i) => entity(i.content?.data)).filter(Boolean),
      })).filter((s) => s.title && s.things.length > 1);
    },
    async open({ uri }) {
      const what = kind(uri);
      if (uri === LIKED) {
        const out = [];
        for (let offset = 0; offset < 2000; offset += 200) {
          const page = await P.LibraryAPI.getTracks({ limit: 200, offset });
          out.push(...page.items.map((t) => track(t)));
          if (page.items.length < 200) break;
        }
        return [{ title: "", things: out }];
      }
      if (what === "playlist") {
        const page = await P.PlaylistAPI.getContents(uri, { limit: 1000, offset: 0 });
        return [{ title: "", things: page.items.filter((t) => ["track", "episode"].includes(kind(t.uri)) && t.isPlayable !== false).map((t) => track(t)) }];
      }
      if (what === "album") {
        const a = (await ask("getAlbum", { uri, locale: "", offset: 0, limit: 300 })).albumUnion;
        const cover = image(a.coverArt?.sources);
        return [{ title: "", things: (a.tracksV2?.items || []).filter((i) => i.track?.playability?.playable !== false).map((i) => ({ ...track({ ...i.track, uid: i.uid }), album: a.name, cover })) }];
      }
      if (what === "artist") {
        const d = (await ask("queryArtistOverview", { uri, locale: "", includePrerelease: false })).artistUnion.discography;
        const one = (group) => (group?.items || []).map((i) => entity(i.releases?.items?.[0] || i)).filter(Boolean);
        return [{ title: "top", things: (d.topTracks?.items || []).map((i) => track({ ...i.track, uid: i.uid })) }, { title: "albums", things: one(d.albums).length ? one(d.albums) : one(d.popularReleasesAlbums) }, { title: "singles", things: one(d.singles) }].filter((s) => s.things.length);
      }
      if (what === "show") {
        const page = await P.ShowAPI.getContents(uri, { limit: 60, offset: 0 });
        return [{ title: "", things: (page.items || []).map((t) => track(t)) }];
      }
      return [];
    },
    async search({ words }) {
      const data = await ask("searchModalResults", { searchTerm: words, offset: 0, limit: 50, numberOfTopResults: 50, includeAudiobooks: false, includeAuthors: false, includePreReleases: false });
      const all = (data.searchV2?.topResultsV2?.itemsV2 || []).map((i) => entity(i.item?.data)).filter(Boolean);
      return ["track", "album", "artist", "playlist", "show"].map((k) => ({ title: k, things: all.filter((t) => t.kind === k) })).filter((s) => s.things.length);
    },
    async liked({ uris }) { return await P.LibraryAPI.contains(...uris); },
  };

  // ── what can be done ──
  const done = {
    async play({ uri, of, uid, shuffle, uris }) {
      if (typeof shuffle === "boolean") await Promise.resolve(P.PlayerAPI.setShuffle(shuffle)).catch(() => {});
      if (of) {
        await P.PlayerAPI.play({ uri: of }, {}, uri && !shuffle ? { skipTo: uid && kind(of) !== "artist" ? { uri, uid } : { uri } } : {});
      } else {
        await P.PlayerAPI.play({ uri: uri }, {}, {});
        if (uris?.length) await P.PlayerAPI.addToQueue(uris.map((u) => ({ uri: u })));
      }
    },
    pause: () => P.PlayerAPI.pause(), resume: () => P.PlayerAPI.resume(), next: () => P.PlayerAPI.skipToNext(),
    previous: () => (Spicetify.Player.getProgress() > 4000 ? P.PlayerAPI.seekTo(0) : P.PlayerAPI.skipToPrevious()),
    seek: ({ to }) => P.PlayerAPI.seekTo(Math.round(to * 1000)), volume: ({ to }) => P.PlaybackAPI.setVolume(to),
    shuffle: ({ on }) => P.PlayerAPI.setShuffle(on), repeat: ({ how }) => P.PlayerAPI.setRepeat({ off: 0, all: 1, one: 2 }[how] ?? 0),
    async like({ uri, on }) { hearts[uri] = on; await (on ? P.LibraryAPI.add({ uris: [uri] }) : P.LibraryAPI.remove({ uris: [uri] })); },
    enqueue: ({ uri }) => P.PlayerAPI.addToQueue([{ uri }]),
    async jump({ i }) {
      const up = P.PlayerAPI.getState()?.nextItems?.[i];
      if (up) await P.PlayerAPI.skipTo({ uri: up.uri, uid: up.uid });
    },
  };

  // ── what is playing ──
  let socket = null, last = "", loud = null, hearts = {}, product = "";
  const state = async () => {
    const s = P.PlayerAPI.getState(), t = s?.item;
    if (loud === null) loud = await P.PlaybackAPI.getVolume();
    const out = { playing: !!s && !s.isPaused && !!t, at: Spicetify.Player.getProgress() / 1000, volume: loud, product, track: null };
    if (!t) return out;
    const can = s.restrictions || {}, advert = kind(t.uri) === "ad" || t.type === "ad" || t.metadata?.is_advertisement === "true";
    if (!(t.uri in hearts) && !advert) { hearts = { ...Object.fromEntries(Object.entries(hearts).slice(-200)), [t.uri]: (await P.LibraryAPI.contains(t.uri).catch(() => [null]))[0] }; }
    return Object.assign(out, {
      track: track(t), length: (t.duration?.milliseconds ?? s.duration ?? 0) / 1000, shuffle: !!s.shuffle, repeat: ["off", "all", "one"][s.repeat] || "off", liked: advert ? null : hearts[t.uri] ?? null,
      of: s.context?.metadata?.context_description || "", advert, next: can.canSkipNext !== false, previous: can.canSkipPrevious !== false, seeks: can.canSeek !== false,
      up: (s.nextItems || []).filter((n) => ["track", "episode"].includes(kind(n.uri))).slice(0, 50).map((n) => track(n)),
    });
  };
  const send = (what) => { if (socket && socket.known && socket.readyState === 1) socket.send(JSON.stringify(what)); };
  let telling = false, again = false;
  const tell = async (force) => {
    if (telling) { again = true; return; }
    telling = true;
    try {
      const now = await state(), { at, ...rest } = now, words = JSON.stringify(rest);
      if (force === true || words !== last || Math.abs(at - tell.at - (tell.on ? (Date.now() - tell.when) / 1000 : 0)) > 1.5) {
        last = words;
        send({ now });
      }
      Object.assign(tell, { at, when: Date.now(), on: now.playing });
    } catch (e) { console.warn("[playrax]", e); }
    telling = false;
    if (again) { again = false; tell(); }
  };
  Object.assign(tell, { at: 0, when: 0, on: false });
  P.PlayerAPI.getEvents().addListener("update", () => tell());
  P.PlayerAPI.getEvents().addListener("queue_update", () => tell());
  try { P.PlaybackAPI.getEvents().addListener("volume", (e) => { loud = e?.data?.volume ?? null; tell(); }); } catch (e) { /* an older Spotify */ }
  try { P.LibraryAPI.getEvents().addListener("update", () => { hearts = {}; tell(); clearTimeout(tell.stock); tell.stock = setTimeout(() => send({ stocked: true }), 800); }); } catch (e) { /* an older Spotify */ }
  setInterval(async () => {                                  // what Spotify does not say by itself: a heart that was pressed over there
    if (!socket?.known) return;
    loud = await P.PlaybackAPI.getVolume();
    const uri = P.PlayerAPI.getState()?.item?.uri;
    if (uri in hearts) hearts[uri] = (await P.LibraryAPI.contains(uri).catch(() => [hearts[uri]]))[0];
    tell();
  }, 3000);
  try { product = (await P.ProductStateAPI.getValues()).product || ""; } catch (e) { /* it is only written under the name */ }

  // ── the way to Playrax ──
  let turn = 0, before = Promise.resolve();
  const open = () => {
    let ws;
    const later = () => { if (socket === ws) socket = null; setTimeout(open, turn++ % PORTS.length ? 150 : 2500); };
    try { ws = new WebSocket(`ws://127.0.0.1:${PORTS[turn % PORTS.length]}/${MINE}`); } catch (e) { return later(); }
    ws.onclose = later;
    ws.onmessage = async (e) => {
      let said;
      try { said = JSON.parse(e.data); } catch (x) { return; }
      if (!ws.known) {                                      // somebody else on that port does not know this key, and hears nothing
        if (said.key !== THEIRS) return ws.close();
        ws.known = true; socket = ws;
        send({ hello: VERSION, spotify: P.PlatformData?.client_version_triple || "" });
        return tell(true);
      }
      const { id, ask: what, tell: order, with: args } = said;
      try {
        const run = what ? Object.hasOwn(asked, what) && asked[what] : Object.hasOwn(done, order) && done[order];
        if (!run) throw new Error("Playrax wants something this does not know: " + (what || order));
        let found;
        if (order) {                                        // one after the other: Spotify forgets the first of two at once
          const mine = before.then(() => run(args || {}));
          before = mine.catch(() => {});
          await Promise.race([mine, new Promise((r) => setTimeout(r, 4000))]);
        } else found = await run(args || {});
        if (id) send({ id, found: found ?? null });
        if (order) setTimeout(() => tell(true), 60);
      } catch (x) {
        console.warn("[playrax]", what || order, x);
        send({ id: id || 0, failed: String(x?.message || x?.status || JSON.stringify(x)).slice(0, 300), of: what || order });
      }
    };
  };
  open();
})();
