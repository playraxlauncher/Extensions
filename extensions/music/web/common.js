// What the scripts of all the services have in common: talking to Playrax, the media the page plays, and saying what is playing.
const say = (what) => console.debug("/*KEY*/" + JSON.stringify(what));
const px = (window.__playrax = { ask: {}, tell: {}, now: () => null, who: () => "" });
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const until = async (what, ms = 12000, every = 120) => {
  for (const end = Date.now() + ms; Date.now() < end; await wait(every)) {
    let found;
    try { found = what(); } catch { found = null; }
    if (found) return found;
  }
  return null;
};
const one = (css, of = document) => of.querySelector(css);
const all = (css, of = document) => [...of.querySelectorAll(css)];
const words = (css, of = document) => (one(css, of)?.textContent || "").replace(/\s+/g, " ").trim();
const seconds = (clock) => String(clock || "").replace(/^-/, "").split(":").reduce((sum, part) => sum * 60 + (parseFloat(part) || 0), 0);
const get = async (address, more) => {
  const answer = await fetch(address, more);
  if (!answer.ok) throw new Error(`${answer.status} for ${String(address).split("?")[0]}`);
  return answer.json();
};

// Everything the page plays, also what was never put into it.
const heard = new Set();
const play_ = HTMLMediaElement.prototype.play;
HTMLMediaElement.prototype.play = function (...given) { heard.add(this); return play_.apply(this, given); };
const media = () => [...new Set([...heard, ...all("audio, video")])].filter((m) => m.src || m.srcObject || m.currentSrc).sort((a, b) => a.paused - b.paused || b.currentTime - a.currentTime)[0];

// The buttons a page gives to the keys of a keyboard: the same for every one of them.
const acts = {};
if (navigator.mediaSession) {
  const set = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);
  navigator.mediaSession.setActionHandler = (name, run) => { acts[name] = run; try { set(name, run); } catch { /* one it does not know */ } };
}
const act = (name, more) => { if (!acts[name]) return false; acts[name]({ action: name, ...more }); return true; };
const session = () => {
  const said = navigator.mediaSession?.metadata, m = media();
  if (!said?.title) return null;
  const cover = [...(said.artwork || [])].pop()?.src || "";
  return { track: { id: `${said.title} ${said.artist}`, kind: "track", title: said.title, by: said.artist, album: said.album || "", cover, seconds: isFinite(m?.duration) ? m.duration : 0 },
           playing: !!m && !m.paused, loading: waits(m), at: m?.currentTime || 0, length: isFinite(m?.duration) ? m.duration : 0, volume: m ? m.volume : null, next: !!acts.nexttrack, previous: !!acts.previoustrack };
};
Object.assign(px.tell, {
  pause: () => act("pause") || media()?.pause(), resume: () => act("play") || media()?.play(), next: () => act("nexttrack"), previous: () => act("previoustrack"),
  seek: ({ to }) => { act("seekto", { seekTime: to }) || (media() && (media().currentTime = to)); }, volume: ({ to }) => { if (media()) media().volume = to; }, look: () => {},
});

// Whether something that is to play cannot be heard for the moment: more of it is still on its way.
const waits = (m = media()) => !!m && !m.paused && !m.ended && m.readyState < 3;

let last = "", then = 0, whom = null, beat = 0, wrong = "";
const look = () => {
  let now;
  try { now = px.now(); } catch (e) { if (String(e) !== wrong) say({ trouble: (wrong = String(e)) }); }          // not to know is not the same as nothing
  try { const who = px.who() || ""; if (who !== whom) say({ who: (whom = who) }); } catch { /* not there yet */ }
  if (now === undefined) return;
  const { at, ...rest } = now || {};
  const sign = JSON.stringify(rest), about = now?.playing ? at - Date.now() / 1000 : at || 0;
  if (now?.playing && Date.now() - beat > 900) say({ beat: at, when: (beat = Date.now()) });
  if (sign === last && Math.abs(about - then) < 1.2) return;          // nothing new, and the time went on as it does
  [last, then] = [sign, about];
  say({ now });
};
setInterval(look, 400);

px.hear = async ({ id, ask, tell, n, with: given }) => {
  try {
    if (tell) { await px.tell[tell]?.(given || {}); say({ did: n }); setTimeout(look, 150); return; }
    const found = await px.ask[ask](given || {});
    say({ id, found: found || [] });
  } catch (e) { if (n) say({ did: n }); say(id ? { id, failed: String(e?.stack || e) } : { trouble: `${tell}: ${e}`, tell }); }
};
const hello = (when) => until(when, 38000).then((there) => there && say({ hello: 1 }));
