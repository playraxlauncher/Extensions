// YouTube Music. What there is comes from the same place the page has it from, and the page's own player plays it.
const api = (what, body) => get(`/youtubei/v1/${what}?prettyPrint=false`, { method: "POST", headers: { "content-type": "application/json", ...signs }, body: JSON.stringify({ context: ytcfg.get("INNERTUBE_CONTEXT"), ...body }) });
let signs = {};
const signed = async () => {                                         // as the page signs what it asks for somebody
  const kept = document.cookie.match(/(?:^|; )(?:__Secure-3PAPISID|SAPISID)=([^;]+)/)?.[1];
  if (!kept || !ytcfg.get("LOGGED_IN")) { signs = {}; return; }
  const now = Math.floor(Date.now() / 1000), made = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(`${now} ${kept} ${location.origin}`));
  signs = { authorization: `SAPISIDHASH ${now}_${[...new Uint8Array(made)].map((b) => b.toString(16).padStart(2, "0")).join("")}`, "x-origin": location.origin, "x-goog-authuser": String(ytcfg.get("SESSION_INDEX") || 0) };
};
const said = (runs) => (runs?.runs || []).map((r) => r.text).join("") || runs?.simpleText || "";
const largest = (r) => {
  const some = r?.musicThumbnailRenderer?.thumbnail?.thumbnails || r?.croppedSquareThumbnailRenderer?.thumbnail?.thumbnails || [];
  return (some[some.length - 1]?.url || "").replace(/=w\d+-h\d+/, "=w544-h544");
};
const KINDS = { MUSIC_PAGE_TYPE_ALBUM: "album", MUSIC_PAGE_TYPE_AUDIOBOOK: "album", MUSIC_PAGE_TYPE_ARTIST: "artist", MUSIC_PAGE_TYPE_USER_CHANNEL: "artist", MUSIC_PAGE_TYPE_PLAYLIST: "playlist", MUSIC_PAGE_TYPE_PODCAST_SHOW_DETAIL_PAGE: "playlist" };
const goes = (e) => {                                               // where pressing something leads
  if (e?.watchEndpoint?.videoId) return { id: e.watchEndpoint.videoId, kind: "track", data: { list: e.watchEndpoint.playlistId || "" } };
  const b = e?.browseEndpoint, kind = KINDS[b?.browseEndpointContextSupportedConfigs?.browseEndpointContextMusicConfig?.pageType];
  if (b && kind) return { id: b.browseId, kind, data: {} };
  if (e?.watchPlaylistEndpoint?.playlistId) return { id: `VL${e.watchPlaylistEndpoint.playlistId}`, kind: "playlist", data: {} };
  return null;
};
const parts = (runs) => (runs?.runs || []).filter((r) => r.text.trim() && !/^\s*[•·&,]\s*$/.test(r.text));
const about = (runs) => {                                           // "Song • Somebody • Album • 3:21", some of it or all of it
  const some = parts(runs), by = some.filter((r) => ["artist"].includes(goes(r.navigationEndpoint)?.kind)).map((r) => r.text).join(", ");
  const album = some.find((r) => goes(r.navigationEndpoint)?.kind === "album")?.text || "", time = some.find((r) => /^\d+(:\d\d)+$/.test(r.text))?.text;
  const plain = some.filter((r) => !r.navigationEndpoint && !/^(Song|Video|Album|Single|EP|Artist|Playlist|Episode|Podcast|Station)$/i.test(r.text) && !/^\d+(:\d\d)+$/.test(r.text)).map((r) => r.text);
  return { by: by || plain.find((t) => !/^\d{4}$|views|plays|subscribers|audience|songs?$/i.test(t)) || "", album, seconds: seconds(time), note: plain.find((t) => /^\d{4}$|songs?$/i.test(t)) || "" };
};
const thing = (item) => {
  const two = item.musicTwoRowItemRenderer, row = item.musicResponsiveListItemRenderer;
  if (two) {
    const to = goes(two.navigationEndpoint) || goes(two.thumbnailOverlay?.musicItemThumbnailOverlayRenderer?.content?.musicPlayButtonRenderer?.playNavigationEndpoint);
    return to && { ...to, title: said(two.title), ...about(two.subtitle), cover: largest(two.thumbnailRenderer) };
  }
  if (!row) return null;
  const columns = (row.flexColumns || []).map((c) => c.musicResponsiveListItemFlexColumnRenderer?.text);
  const play = row.overlay?.musicItemThumbnailOverlayRenderer?.content?.musicPlayButtonRenderer?.playNavigationEndpoint;
  const to = goes(row.navigationEndpoint) || goes(columns[0]?.runs?.[0]?.navigationEndpoint) || goes(play) || (row.playlistItemData?.videoId && { id: row.playlistItemData.videoId, kind: "track", data: {} });
  if (!to) return null;
  const rest = { runs: columns.slice(1).flatMap((c) => c?.runs || []) }, time = said(row.fixedColumns?.[0]?.musicResponsiveListItemFixedColumnRenderer?.text), more = about(rest);
  if (to.kind === "track" && !to.data.list) to.data.list = goes(play)?.data?.list || "";
  const like = (row.menu?.menuRenderer?.topLevelButtons || []).find((b) => b.likeButtonRenderer)?.likeButtonRenderer.likeStatus;
  return { ...to, title: said(columns[0]), ...more, seconds: seconds(time) || more.seconds, cover: largest(row.thumbnail), data: { ...to.data, set: row.playlistItemData?.playlistSetVideoId || "", liked: like ? like === "LIKE" : null } };
};
const dig = (node, name, out = []) => {
  if (Array.isArray(node)) node.forEach((n) => dig(n, name, out));
  else if (node && typeof node === "object") for (const [key, value] of Object.entries(node)) key === name ? out.push(value) : dig(value, name, out);
  return out;
};
const NAMED = { Songs: "songs", Albums: "albums", Artists: "artists", "Featured playlists": "playlists", "Community playlists": "playlists", Playlists: "playlists", "Top songs": "songs" };
const shelves = (found) => {
  const out = [];
  for (const c of dig(found, "musicCarouselShelfRenderer")) out.push({ title: said(c.header?.musicCarouselShelfBasicHeaderRenderer?.title), things: (c.contents || []).map(thing).filter(Boolean) });
  for (const name of ["musicShelfRenderer", "musicPlaylistShelfRenderer"]) for (const c of dig(found, name)) out.push({ title: said(c.title), things: (c.contents || []).map(thing).filter(Boolean) });
  for (const c of dig(found, "gridRenderer")) out.push({ title: said(c.header?.gridHeaderRenderer?.title), things: (c.items || []).map(thing).filter(Boolean) });
  return out.filter((s) => s.things.length);
};
const browse = async (id, params) => { await signed(); return api("browse", { browseId: id, ...(params ? { params } : {}) }); };
const rest = async (found, most = 5) => {                            // a long list comes in parts
  const out = [];
  let token = dig(found, "continuationCommand")[0]?.token || dig(found, "nextContinuationData")[0]?.continuation;
  for (let n = 0; token && n < most; n++) {
    const more = await api("browse", { continuation: token }), items = dig(more, "continuationItems")[0] || dig(more, "contents")[0] || [];
    const things = items.map(thing).filter(Boolean);
    if (!things.length) break;
    out.push(...things);
    token = dig(items, "continuationCommand")[0]?.token;
  }
  return out;
};
Object.assign(px.ask, {
  home: async () => shelves(await browse("FEmusic_home")),
  library: async () => {
    if (!ytcfg.get("LOGGED_IN")) return [];
    const some = await Promise.all([["playlists", "FEmusic_liked_playlists"], ["albums", "FEmusic_liked_albums"], ["artists", "FEmusic_library_corpus_track_artists"], ["songs", "FEmusic_liked_videos"]]
      .map(async ([title, id]) => { const found = await browse(id).catch(() => null); return { title, things: [...shelves(found).flatMap((s) => s.things), ...(found ? await rest(found, 3).catch(() => []) : [])] }; }));
    return some.filter((s) => s.things.length);
  },
  open: async ({ thing: t }) => {
    const id = t.kind === "playlist" && !/^(VL|MP|FE)/.test(t.id) ? `VL${t.id}` : t.id, found = await browse(id), out = shelves(found);
    if (t.kind === "artist") return out.map((s) => ({ ...s, title: NAMED[s.title] || s.title }));
    const songs = out.filter((s) => s.things.some((x) => x.kind === "track")).flatMap((s) => s.things).filter((x) => x.kind === "track"), list = dig(found, "audioPlaylistId")[0] || dig(found, "watchPlaylistEndpoint")[0]?.playlistId || (id.startsWith("VL") ? id.slice(2) : "");
    songs.push(...(await rest(found).catch(() => [])));
    const by = said(dig(found, "straplineTextOne")[0]);
    return [{ title: "", things: songs.map((s) => ({ ...s, by: s.by || by, data: { ...s.data, list: list || s.data.list } })) }];
  },
  search: async ({ words: query }) => {
    await signed();
    const kinds = [["songs", "EgWKAQIIAWoKEAkQBRAKEAMQBA%3D%3D"], ["albums", "EgWKAQIYAWoKEAkQChAFEAMQBA%3D%3D"], ["artists", "EgWKAQIgAWoKEAkQChAFEAMQBA%3D%3D"], ["playlists", "EgeKAQQoADgBagwQDhAKEAMQBRAJEAQ%3D"]];
    const some = await Promise.all(kinds.map(async ([title, params]) => ({ title, things: shelves(await api("search", { query, params: decodeURIComponent(params) }).catch(() => null)).flatMap((s) => s.things) })));
    return some.filter((s) => s.things.length);
  },
});
const player = () => one("#movie_player");
const go = (endpoint) => one("ytmusic-app").dispatchEvent(new CustomEvent("yt-navigate", { bubbles: true, composed: true, detail: { endpoint } }));
let of = "", wanted = "";
Object.assign(px.tell, {
  play: async ({ things, at, of: from, shuffle }) => {
    const t = things[at] || null, list = t?.data?.list || (from?.kind === "playlist" ? from.id.replace(/^VL/, "") : "");
    of = from?.title || "";
    if (t) go({ watchEndpoint: { videoId: (wanted = t.id), playlistId: list || `RDAMVM${t.id}`, ...(t.data?.set ? { playlistSetVideoId: t.data.set } : {}) } });
    else go({ watchPlaylistEndpoint: { playlistId: list } });
    const there = () => (!t || player()?.getVideoData?.()?.video_id === wanted) && (player()?.getPlayerState?.() === 1 || player()?.classList.contains("ad-showing"));
    for (let n = 0; n < 4 && !(await until(there, 2500)); n++) if (![1, 3].includes(player()?.getPlayerState?.())) player()?.playVideo?.();
    if (shuffle) { await wait(700); one("ytmusic-player-bar .shuffle, ytmusic-player-bar [aria-label*=huffle]")?.click(); }
  },
  pause: () => player().pauseVideo(), resume: () => { const b = still(); if (b) b.click(); player().playVideo(); }, next: () => (player().classList.contains("ad-showing") ? skip()?.click() : player().nextVideo()),
  previous: () => (player().getCurrentTime() > 4 ? player().seekTo(0) : player().previousVideo()),
  seek: ({ to }) => player().seekTo(to, true), volume: ({ to }) => { player().unMute?.(); player().setVolume(Math.round(to * 100)); },
  repeat: async ({ how }) => { for (let n = 0; n < 3 && repeat() !== how; n++) { one("ytmusic-player-bar .repeat, ytmusic-player-bar [aria-label*=epeat]")?.click(); await wait(120); } },
  like: async ({ id, on }) => { await signed(); await api(on ? "like/like" : "like/removelike", { target: { videoId: id } }); },
  enqueue: async ({ id }) => {
    const queue = one("ytmusic-player-queue") || one("ytmusic-app"), more = await api("music/get_queue", { videoIds: [id] });
    (queue.queue?.store?.store || queue.store)?.dispatch?.({ type: "ADD_ITEMS", payload: { nextQueueItemId: 0, index: at() + 1, items: more.queueDatas.map((q) => q.content).filter(Boolean), shuffleEnabled: false, shouldAssignIds: true } });
  },
  jump: ({ i }) => one("ytmusic-play-button-renderer", items()[at() + 1 + i])?.click(),
  look: signed,
});
const skip = () => all(".ytp-skip-ad-button, .ytp-ad-skip-button, .ytp-ad-skip-button-modern", player() || document).find((b) => b.offsetParent);        // only there when YouTube offers it
const items = () => all("ytmusic-player-queue #contents > ytmusic-player-queue-item, ytmusic-player-queue #contents ytmusic-playlist-panel-video-wrapper-renderer > #primary-renderer > ytmusic-player-queue-item");
const at = () => items().findIndex((i) => i.hasAttribute("selected") || /^(playing|paused|loading)$/.test(i.getAttribute("play-button-state") || ""));
// "Still listening?" is for whoever listens to answer, and pressing play in Playrax is an answer.
const still = () => all("ytmusic-you-there-renderer button, ytmusic-you-there-renderer yt-button-renderer").find((b) => b.offsetParent);
const refused = () => { const e = player() && one(".ytp-error", player()); return e?.offsetParent ? e.textContent.replace(/\s+/g, " ").trim() || "?" : ""; };
const repeat = () => ({ ONE: "one", ALL: "all" })[one("ytmusic-player-bar")?.getAttribute("repeat-mode")] || "off";
px.who = () => (window.ytcfg?.get("LOGGED_IN") ? one("ytmusic-settings-button img")?.alt?.replace(/^.*?:\s*/, "") || "YouTube" : "");
px.now = () => {
  const p = player(), about = p?.getVideoData?.(), state = p?.getPlayerState?.(), no = refused();
  if (no) return { broken: no };
  if (p?.classList.contains("ad-showing")) {                          // it is listened to like on the page, and said to be one
    const v = one("video", p);
    return { track: { id: `advert ${about?.video_id}`, kind: "track", title: "YouTube Music", by: "" }, playing: !!v && !v.paused, loading: waits(v), at: v?.currentTime || 0, length: isFinite(v?.duration) ? v.duration : 0, volume: p.isMuted() ? 0 : p.getVolume() / 100,
             of, advert: true, seeks: false, next: !!skip(), previous: false, up: [] };
  }
  if (about?.video_id && !about.title) return undefined;              // between two songs
  if (!about?.video_id || state === undefined || state === -1 && !p.getCurrentTime()) return about?.video_id && state === -1 ? undefined : null;
  const bar = one("ytmusic-player-bar") || document, art = [...(navigator.mediaSession?.metadata?.artwork || [])].pop()?.src || "";
  const by = [...all(".byline a", bar)].filter((a) => /channel|UC/.test(a.href)).map((a) => a.textContent).join(", ") || about.author || "", album = all(".byline a", bar).find((a) => /MPRE|browse/.test(a.href))?.textContent || "";
  const some = items(), here = at(), like = one("#like-button-renderer", bar)?.getAttribute("like-status");
  return { track: { id: about.video_id, kind: "track", title: about.title, by, album, cover: art || `https://i.ytimg.com/vi/${about.video_id}/hqdefault.jpg`, seconds: p.getDuration() }, playing: state === 1 || state === 3, loading: state === 3, asks: !!still(), at: p.getCurrentTime(), length: p.getDuration(),
           volume: p.isMuted() ? 0 : p.getVolume() / 100, repeat: repeat(), liked: ytcfg.get("LOGGED_IN") && like ? like === "LIKE" : null, of,
           up: some.slice(here + 1, here + 41).map((i) => ({ id: words(".song-title", i) + words(".byline", i), kind: "track", title: words(".song-title", i), by: words(".byline", i), seconds: seconds(words(".duration", i)), cover: one("img", i)?.src?.startsWith("http") ? one("img", i).src : "" })) };
};
hello(() => window.ytcfg?.get("INNERTUBE_CONTEXT") && one("ytmusic-app"));
