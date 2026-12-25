/*CORE*/
// Spotify's web player. Its page has the same parts as Spotify's program, and is told the same things.
const hash = {};                                                       // what the page asks the catalogue with, by name
let platform = null, Question = null, S = null, seen = null, me = "", kind_ = "";
const find = () => {                                                   // the page hands its parts down to what is drawn on it
  const root = one("#main"), key = root && Object.keys(root).find((k) => k.startsWith("__reactContainer")), left = key ? [root[key].stateNode?.current || root[key]] : [], known = new Set();
  while (left.length) {
    const at = left.pop();
    if (!at || known.has(at)) continue;
    known.add(at);
    if (at.memoizedProps?.platform?.getRegistry) return at.memoizedProps.platform;
    left.push(at.child, at.sibling);
  }
  return null;
};
let need = null;
const read = () => {                                                   // every question has a name and a number, and they are in the page's own code
  window.rspackChunk?.push([[Symbol("playrax")], {}, (r) => { need = r; }]);
  for (const [id, made] of Object.entries(need?.m || {})) {
    const words = made.toString();
    let any = false;
    for (const m of words.matchAll(/"(\w+)","(query|mutation)","([0-9a-f]{64})"/g)) { hash[m[1]] = [m[2], m[3]]; any = true; }
    if (any && !Question) try { Question = Object.values(need(id)).find((v) => v?.sha256Hash)?.constructor || null; } catch { /* that one is not ready */ }
  }
};
const catalogue = async (name, vars) => {
  for (let n = 0; n < 12 && !(hash[name] && Question); n++) { read(); if (!(hash[name] && Question)) await wait(400); }
  if (!hash[name] || !Question) throw new Error("Spotify has no " + name + " any more");
  const said = await platform.getGraphQLLoader()(new Question(name, ...hash[name], null), vars);
  if (!said?.data) throw new Error(said?.errors?.[0]?.message || name + " was not answered");
  return said.data;
};
const parts = {};
const progress = () => { const s = parts.PlayerAPI.getState(); return s?.positionAsOfTimestamp === undefined ? 0 : s.positionAsOfTimestamp + (s.isPaused || s.isBuffering ? 0 : Date.now() - s.timestamp); };
const account = async () => {
  if (platform.getSession?.()?.isAnonymous !== false) { me = kind_ = ""; return; }
  const user = await parts.UserAPI.getUser().catch(() => null);
  me = user?.displayName || user?.username || "Spotify";
  if ((await S.plan()) !== kind_) say({ plan: (kind_ = await S.plan()) });
};
const here = async () => {                                             // or it would play on whatever it was last heard on: a telephone, a television
  try {
    const all = parts.ConnectAPI.getState?.(), mine = (all?.devices || []).find((d) => d.isLocal);
    if (mine && all.activeDevice && !all.activeDevice.isLocal) { await parts.ConnectAPI.transferPlayback(mine.id); await wait(500); }
  } catch { /* then it plays where it plays */ }
};
const only = () => { if (!me) throw new Error("only for who is signed in"); };
px.who = () => me;
px.now = () => (seen && seen.track ? seen : seen ? null : undefined);
const start = async () => {
  platform = await until(find, 38000);
  for (const key of platform.getRegistry()._map.keys()) Object.defineProperty(parts, key.description || String(key), { get: () => platform.getRegistry().resolve(key) });
  S = spotify(parts, catalogue, progress, "INTEGRATION_WEB_PLAYER");
  Object.assign(px.ask, S.asked, { library: async () => { only(); return S.asked.library(); } });
  Object.assign(px.tell, S.done, { play: async (what) => { only(); await here(); await S.done.play(what); }, look: account });
  const tell = async () => { try { if (me) seen = await S.state(); } catch (e) { say({ trouble: String(e) }); } };
  S.events(tell, () => { clearTimeout(tell.stock); tell.stock = setTimeout(() => say({ stocked: true }), 800); });
  setInterval(tell, 500);
  setInterval(() => me && S.again().catch(() => {}), 5000);
  await account();
  say({ hello: 1 });
};
start().catch((e) => say({ trouble: String(e?.stack || e) }));
