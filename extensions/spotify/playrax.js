// Lets Playrax see and control what plays in Spotify, from this computer only.
// Put here by Playrax's Spotify extension, which writes the ports and the two keys in. Spicetify loads it.
(async function playrax() {
/*CORE*/
  const PORTS = [/*PORTS*/], MINE = "/*MINE*/", THEIRS = "/*THEIRS*/", VERSION = "/*VERSION*/";
  while (!(window.Spicetify && Spicetify.Player && Spicetify.Platform && Spicetify.Platform.PlayerAPI && Spicetify.Platform.LibraryAPI)) await new Promise((r) => setTimeout(r, 300));
  const P = Spicetify.Platform;

  const ask = async (name, vars) => {
    let G;                                                // it is there a moment after everything else
    for (let i = 0; i < 60 && !((G = Spicetify.GraphQL) && typeof G.Request === "function" && G.Definitions?.[name]); i++) await new Promise((r) => setTimeout(r, 250));
    if (!G?.Definitions?.[name] || typeof G.Request !== "function") throw new Error("Spotify has no " + name + " any more");
    const said = await G.Request(G.Definitions[name], vars);
    if (!said?.data) throw new Error(said?.errors?.[0]?.message || name + " was not answered");
    return said.data;
  };

  const S = spotify(P, ask, () => Spicetify.Player.getProgress(), "INTEGRATION_DESKTOP");

  let socket = null, last = "";
  const send = (what) => { if (socket && socket.known && socket.readyState === 1) socket.send(JSON.stringify(what)); };
  let telling = false, again = false;
  const tell = async (force) => {
    if (telling) { again = true; return; }
    telling = true;
    try {
      const now = await S.state(), { at, ...rest } = now, words = JSON.stringify(rest);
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
  S.events(tell, () => { clearTimeout(tell.stock); tell.stock = setTimeout(() => send({ stocked: true }), 800); });
  setInterval(async () => { if (socket?.known) { await S.again(); tell(); } }, 3000);
  await S.plan();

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
        const run = what ? Object.hasOwn(S.asked, what) && S.asked[what] : Object.hasOwn(S.done, order) && S.done[order];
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
