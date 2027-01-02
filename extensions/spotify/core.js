// What is in Spotify and how it is told to play. It is the same inside Spotify's program and on its web player: `P` has its own parts, `ask` its
// catalogue, and `progress` says how far a song is, in milliseconds.
const spotify = (P, ask, progress, HOME) => {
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
  const TURNS = 6, PAUSE = 1500;                               // how often an empty library is asked for again, and how long in between

  // ── what can be asked ──
  const asked = {
    // Spotify has its library in several places, and which of them answers has changed from one version to the next. They are all asked, and what
    // is in more than one is there once. Right after Spotify has started none of them knows anything yet: then it is asked again for a while.
    async library() {
      const liked = await P.LibraryAPI.getTracks({ limit: 1, offset: 0 }).catch(() => null), all = new Map(), from = {};
      const take = (where, i) => {
        if (!i || kind(i.uri) === "collection") return;
        const e = entity(i);
        if (!e) return;
        from[where] = (from[where] || 0) + 1;
        if (!all.has(e.id)) all.set(e.id, e);
      };
      const contents = async (where, args, depth) => {
        for (let offset = 0; offset < 1000; offset += 50) {
          const page = await P.LibraryAPI.getContents({ ...args, limit: 50, offset }), items = page?.items || [];
          for (const i of items) {
            if (i?.type === "folder") { if (depth < 3) await contents(where, { ...args, folderUri: i.uri }, depth + 1); } else take(where, i);
          }
          if (items.length < 50) break;
        }
      };
      const tree = (node, depth) => { for (const i of node?.items || []) { if (i?.items) { if (depth < 4) tree(i, depth + 1); } else take("rootlist", i); } };
      const has = (what) => [...all.values()].some((e) => e.kind === what);
      const ways = [
        ["contents", () => contents("contents", {}, 0)],
        ["rootlist", async () => tree(await P.RootlistAPI.getContents(), 0)],
        ["filters", async () => {
          for (const what of ["playlist", "album", "artist", "show"]) {
            const id = has(what) ? null : P.LibraryAPI.getContentsPrimaryFilterId?.(what);
            if (id) await contents("filters", { filters: [id] }, 0);
          }
        }],
        ["graph", async () => {
          if (all.size) return;
          const data = await ask("libraryV3", { filters: [], order: null, textFilter: "", features: ["LIKED_SONGS", "YOUR_EPISODES"], limit: 200, offset: 0, flatten: true, expandedFolders: [], folderUri: null, includeFoldersWhenFlattening: false });
          for (const i of data.me?.libraryV3?.items || []) take("graph", { uri: i.item?._uri, ...i.item?.data });
        }],
      ];
      const wrong = {};
      for (let turn = 0; turn < TURNS; turn++) {
        for (const [name, way] of ways) { try { await way(); } catch (e) { wrong[name] = String(e?.message || e).slice(0, 120); } }
        if (all.size) break;
        await new Promise((r) => setTimeout(r, PAUSE));
      }
      return { liked: liked ? liked.unfilteredTotalLength ?? liked.totalLength ?? 0 : 0, things: [...all.values()], from, wrong };
    },
    async home() {
      const data = await ask("home", { timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone, sp_t: "", facet: null, sectionItemsLimit: 14, homeEndUserIntegration: HOME, includeEpisodeContentRatingsV2: false });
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
    previous: () => (progress() > 4000 ? P.PlayerAPI.seekTo(0) : P.PlayerAPI.skipToPrevious()),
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
  let loud = null, hearts = {}, product = "";
  const state = async () => {
    const s = P.PlayerAPI.getState(), t = s?.item;
    if (loud === null) loud = await P.PlaybackAPI.getVolume();
    const out = { playing: !!s && !s.isPaused && !!t, loading: !!s?.isBuffering && !s.isPaused, at: progress() / 1000, volume: loud, product, track: null };
    if (!t) return out;
    const can = s.restrictions || {}, advert = kind(t.uri) === "ad" || t.type === "ad" || t.metadata?.is_advertisement === "true";
    if (!(t.uri in hearts) && !advert) { hearts = { ...Object.fromEntries(Object.entries(hearts).slice(-200)), [t.uri]: (await P.LibraryAPI.contains(t.uri).catch(() => [null]))[0] }; }
    return Object.assign(out, {
      track: track(t), length: (t.duration?.milliseconds ?? s.duration ?? 0) / 1000, shuffle: !!s.shuffle, repeat: ["off", "all", "one"][s.repeat] || "off", liked: advert ? null : hearts[t.uri] ?? null,
      of: s.context?.metadata?.context_description || "", advert, next: can.canSkipNext !== false, previous: can.canSkipPrevious !== false, seeks: can.canSeek !== false,
      up: (s.nextItems || []).filter((n) => ["track", "episode"].includes(kind(n.uri))).slice(0, 50).map((n) => track(n)),
    });
  };

  const events = (tell, stocked) => {
    P.PlayerAPI.getEvents().addListener("update", () => tell());
    P.PlayerAPI.getEvents().addListener("queue_update", () => tell());
    try { P.PlaybackAPI.getEvents().addListener("volume", (e) => { loud = e?.data?.volume ?? null; tell(); }); } catch (e) { /* another Spotify */ }
    try { P.LibraryAPI.getEvents().addListener("update", () => { hearts = {}; tell(); stocked(); }); } catch (e) { /* another Spotify */ }
    try { P.RootlistAPI.getEvents().addListener("update", () => stocked()); } catch (e) { /* the playlists are not among what the library tells */ }
  };
  const again = async () => {                                // what Spotify does not say by itself: a heart that was pressed over there
    loud = await P.PlaybackAPI.getVolume();
    const uri = P.PlayerAPI.getState()?.item?.uri;
    if (uri in hearts) hearts[uri] = (await P.LibraryAPI.contains(uri).catch(() => [hearts[uri]]))[0];
  };
  const plan = async () => { try { return (product = (await P.ProductStateAPI.getValues()).product || ""); } catch (e) { return ""; } };       // it is only written under the name
  return { asked, done, state, events, again, plan };
};
