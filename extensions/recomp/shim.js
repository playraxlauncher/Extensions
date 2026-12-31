// Stands where Tauri stands in RecompLauncher's own window, so that their screens run in Playrax's.
// Every call goes to the real launcher, which is running with its window out of sight, and what it
// answers and announces comes back the same way. See server.py and control.py.
(() => {
  'use strict';
  const base = location.pathname.slice(0, location.pathname.lastIndexOf('/') + 1) + '_px/';
  let since = Number(document.currentScript.dataset.since) || 0;
  window.__RL_OS__ = 'linux';

  const post = async (path, body) => {
    const r = await fetch(base + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    const said = await r.json();
    if (!r.ok) throw said.error || 'Playrax could not do that';
    return said.v;
  };

  const waiting = new Map();
  const ears = new Map();
  const mark = Math.random().toString(36).slice(2, 10);
  let calls = 0;

  const invoke = (cmd, args) => new Promise((resolve, reject) => {
    const id = mark + '-' + (++calls);
    waiting.set(id, [resolve, reject]);
    post('invoke', { id, cmd, args: args || {} }).catch((e) => { waiting.delete(id); reject(String((e && e.message) || e)); });
  });

  const listen = (name, fn) => {
    let all = ears.get(name);
    if (!all) ears.set(name, all = new Set());
    all.add(fn);
    return Promise.resolve(() => all.delete(fn));
  };
  const once = (name, fn) => listen(name, function first(ev) { ears.get(name).delete(first); fn(ev); });
  const hear = (name, payload) => {
    for (const fn of [...(ears.get(name) || [])]) {
      try { fn({ event: name, payload }); } catch (e) { console.error(e); }
    }
  };

  const poll = async () => {
    for (;;) {
      try {
        const r = await (await fetch(base + 'events?since=' + since)).json();
        since = r.last;
        for (const m of r.m) {
          if (m.r === undefined) { hear(m.e, m.p); continue; }
          const w = waiting.get(m.r);
          if (w) { waiting.delete(m.r); (m.ok ? w[0] : w[1])(m.v); }
        }
      } catch (e) {
        await new Promise((done) => setTimeout(done, 1000));
      }
    }
  };

  // The window their screens think they have. What makes no sense in a page of Playrax's does nothing,
  // and so does anything a newer version of theirs asks of it that is not named here.
  const nothing = () => Promise.resolve();
  const known = {
    listen,
    once,
    isFocused: () => Promise.resolve(document.hasFocus()),
    isVisible: () => Promise.resolve(true),
    isMaximized: () => Promise.resolve(false),
    isMinimized: () => Promise.resolve(false),
    isFullscreen: () => post('window', { do: 'is-fullscreen' }),
    setFullscreen: (on) => post('window', { do: 'fullscreen', on: !!on }),
  };
  const win = new Proxy(known, { get: (t, k) => (k in t ? t[k] : k === 'then' ? undefined : nothing) });

  window.__TAURI__ = {
    core: {
      invoke,
      // Their picture cache is for their window; a page here asks the address itself.
      convertFileSrc: (path, protocol) => (protocol && protocol !== 'asset' ? path : base + 'file?p=' + encodeURIComponent(path)),
    },
    event: { listen, once, emit: (name, payload) => post('emit', { name, payload }).catch(() => {}) },
    window: { getCurrentWindow: () => win },
    dialog: { open: (options) => post('dialog', options || {}) },
    app: { onBackButtonPress: () => Promise.resolve({ unregister: nothing }) },
  };
  poll();
})();
