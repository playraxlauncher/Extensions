// Reads what is on Discord's page, and presses what somebody has pressed in Playrax. It lives in a world of its own there: the page's code
// does not see it, and it does not see the page's code, nor what Discord stores or sends.
// Where things are on the page was learned from DiscordBridge, see NOTICE.md. Things are found by their ids, roles and the unchanging part of
// their classes, never by their words, for those are in whatever language Discord is in.
(() => {
  const one = (q, at = document) => at.querySelector(q), all = (q, at = document) => [...at.querySelectorAll(q)];
  const words = e => (e ? e.textContent : '').replace(/\s+/g, ' ').trim();
  const cls = (e, name) => !!e && (e.matches(`[class*="${name}"]`) || !!one(`[class*="${name}"]`, e));
  const shown = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const picture = e => {
    if (!e) return '';
    const img = e.matches('img') ? e : one('img[src*="/avatars/"], img[src*="/icons/"], img[src*="/embed/avatars/"], img[src*="/users/"], img[class*="avatar"]:not([class*="ecoration"]), img', e);
    if (img && img.src.startsWith('https:')) return img.src;
    const back = [e, ...all('[style*="background-image"]', e)].map(x => /url\("?(https:[^")]+)/.exec(x.style ? x.style.backgroundImage : '')).find(Boolean);
    return back ? back[1] : '';
  };
  const number = e => { const n = parseInt(words(e), 10); return n > 0 ? n : 0; };
  const nav = () => one('nav[class*="guilds"]');
  const panels = () => one('section[class*="panels"]');
  const box = () => one('main div[role="textbox"][data-slate-editor], main [class*="slateTextArea"], [class*="channelTextArea"] [data-slate-editor]');

  // what somebody wrote, with the names of its emoji in the places of their pictures
  const said = e => {
    if (!e) return '';
    let out = '';
    const go = n => {
      if (n.nodeType === 3) out += n.data;
      else if (n.nodeType === 1) {
        if (/hiddenVisually|edited|timestampInline/.test(n.className)) return;
        if (n.tagName === 'IMG') { out += n.alt || ''; return; }
        if (n.tagName === 'BR') { out += '\n'; return; }
        const own = /^(DIV|P|LI|BLOCKQUOTE|PRE|H1|H2|H3)$/.test(n.tagName);
        if (own && out && !out.endsWith('\n')) out += '\n';
        n.childNodes.forEach(go);
        if (own && !out.endsWith('\n')) out += '\n';
      }
    };
    e.childNodes.forEach(go);
    return out.trim().slice(0, 1900);
  };

  const guilds = () => all('[data-list-item-id^="guildsnav___"]', nav() || document.createElement('i')).map(e => {
    const id = e.dataset.listItemId.slice(12);
    if (!/^\d+$/.test(id)) return null;
    const around = e.closest('[class*="listItem"]') || e.parentElement, hidden = words(one('[class*="hiddenVisually"]', e));
    const tip = one('[class*="guildTool"]', around);
    return { id, name: tip ? words(tip) : hidden.replace(/^\d+[^,]*,\s*/, '').trim(), folder: e.hasAttribute('aria-expanded') && !e.closest('a'), open: e.getAttribute('aria-expanded') === 'true',
      picture: picture(e), mentions: number(one('[class*="numberBadge"]', around)), unread: !!one('[class*="unread"], [class*="pill"] [class*="item"]', around), on: cls(e, 'selected') || e.getAttribute('aria-selected') === 'true' };
  }).filter(Boolean);

  const dms = () => all('a[href^="/channels/@me/"][data-list-item-id^="private-channels"]').map(e => {
    const name = one('[class*="name_"], [class*="overflow"]', e), row = e.closest('li') || e;
    const state = (/status-(online|idle|dnd|streaming|offline)/.exec((one('[mask*="status-"]', e) || document.createElement('i')).getAttribute('mask') || '') || [])[1] || '';
    return { id: e.pathname.split('/')[3], key: e.dataset.listItemId, name: words(name) || (e.getAttribute('aria-label') || '').split(',')[0], picture: picture(e), state, many: !one('[mask*="avatar-status"]', e) && !state,
      note: words(one('[class*="subText"], [class*="activity"]', e)), unread: cls(row, 'unread') || cls(row, 'numberBadge') ? Math.max(1, number(one('[class*="numberBadge"]', row))) : 0, on: cls(row, 'selected') };
  });

  const person = e => ({ name: words(one('[class*="username_"], [class*="usernameFont"]', e)) || (one('[aria-label]', e) || e).getAttribute('aria-label') || '', picture: picture(one('[class*="userAvatar"], [class*="avatar_"]', e)),
    speaking: cls(e, 'peaking'), live: cls(e, 'live') || cls(e, 'textBadge'), quiet: all('[class*="icons"] svg', e).length > 0 });
  const isPerson = e => !e.hasAttribute('aria-expanded') && !!one('[class*="username_"], [class*="usernameFont"]', e);      // and no button for asking somebody in

  const channels = () => all('[data-list-item-id^="channels___"]').map(e => {
    const id = e.dataset.listItemId.slice(11), li = e.closest('li') || e.parentElement;
    const link = e.matches('a'), voice = link && !e.hasAttribute('href');           // one that is written in is a link, and one that is spoken in a button
    const people = all('[class*="voiceUser_"]', li).filter(isPerson).map(person);
    return { id, name: words(one('[class*="name_"], [class*="overflow"]', e)) || (li.dataset.dndName || ''), head: !link, open: e.getAttribute('aria-expanded') !== 'false',
      voice, people, mentions: number(one('[class*="numberBadge"], [class*="mentionsBadge"]', li)), unread: cls(li, 'modeUnread') || cls(li, 'unread_'), on: cls(li, 'modeSelected') || cls(li, 'selected') };
  }).filter(c => c.name);

  const messages = () => {
    const out = [];
    let last = null;
    all('li[id^="chat-messages-"]').slice(-60).forEach(li => {
      const id = li.id.split('-').pop(), who = one('[id^="message-username-"] [class*="username"]', li) || one('[id^="message-username-"]', li), time = one('time[datetime]', li);
      const more = one('[id^="message-accessories-"]', li), content = one(`#message-content-${id}`, li) || all('[id^="message-content-"]', li).pop();
      const pic = more ? one('[class*="imageWrapper"] img, a[class*="originalLink"] img, [class*="mosaicItem"] img, [class*="embedMedia"] img, img[class*="sticker"]', more) : null;
      const files = more ? all('a[class*="metadataDownload"], [class*="fileName"], [class*="embedTitle"]', more).map(words).filter(Boolean) : [];
      const one_ = { id, who: who ? words(who) : last ? last.who : '', picture: who ? picture(one('img[class*="avatar_"]', li)) : last ? last.picture : '', joined: !who, time: time ? time.getAttribute('datetime') : '',
        words: said(content) || (files.length ? '' : ''), files: files.slice(0, 4), image: pic && pic.src.startsWith('https:') ? pic.src : '', answers: words(one('[class*="repliedTextPreview"], [class*="repliedTextContent"]', li)).slice(0, 120),
        answered: words(one('[class*="repliedMessage"] [class*="username"]', li)), liked: all('[class*="reaction_"]', li).slice(0, 8).map(r => [(one('img', r) || { alt: '' }).alt, number(one('[class*="reactionCount"]', r)) || 1]), mention: cls(li, 'mentioned'), failed: cls(li, 'isFailed') };
      if (one_.words || one_.image || one_.files.length) { out.push(one_); if (who) last = one_; }
    });
    return out;
  };

  const voice = () => {
    const p = panels();
    if (!p) return { in: false };
    const there = one('[class*="rtcConnection"]', p), link = there ? one('a[href^="/channels/"]', p) : null, both = all('[role="switch"]', p);
    return { in: !!there, where: words(link), at: link ? link.pathname : '', fine: !there || !!one('[class*="rtcConnectionStatusConnected"]', p), mute: !!both[0] && both[0].getAttribute('aria-checked') === 'true',
      deaf: !!both[1] && both[1].getAttribute('aria-checked') === 'true', me: words(one('[class*="nameTag"] [class*="anelTitle"], [class*="accountPopoutButton"] [class*="itle"], [class*="accountPopoutButton"] [class*="nameTag"] > *', p)), picture: picture(one('[class*="accountPopoutButton"]', p)) };
  };

  // who is in the call that can be seen, and the largest film in it
  const call = () => {
    const at = one('[class*="callContainer"]');
    if (!at) return null;
    const film = all('video', at).filter(shown).map(v => v.getBoundingClientRect()).sort((a, b) => b.width * b.height - a.width * a.height)[0];
    return { people: all('[class*="focusTarget"][aria-label]', at).slice(0, 40).map(e => { const t = e.closest('[class*="tile"]') || e.parentElement; return { name: words(one('[class*="overlayTitle"]', t)) || e.getAttribute('aria-label'), speaking: cls(t, 'peaking'), live: cls(t, 'liveIndicator') || cls(t, 'streamPreview') }; }),
      film: film && film.width > 200 ? [film.x, film.y, film.width, film.height] : null };
  };

  const read = () => {
    const there = !!nav(), b = box();
    return { there, login: !there && !!one('form input[name="password"], [class*="qrCode"], form input[type="password"]'), path: location.pathname, guilds: guilds(), dms: dms(), channels: channels(), messages: messages(), voice: voice(), call: call(),
      title: words(one('section[class*="title"] h1')), writes: !!b, ask: b ? (b.getAttribute('aria-label') || '') : '', ringing: all('[class*="incomingCall"], [class*="callContainer"] [class*="ringing"]').length > 0 && !voice().in,
      typing: words(one('[class*="typing_"] [class*="text"]')) };
  };

  // ── what can be pressed ──
  const press = e => { if (!e) return false; e.scrollIntoView({ block: 'nearest' }); e.click(); return true; };
  const does = {
    go: (_, key) => press(one(`[data-list-item-id="${CSS.escape(key)}"]`)),
    home: () => press(one('[data-list-item-id="guildsnav___home"]')),
    mute: () => press(all('[role="switch"]', panels() || document.createElement('i'))[0]),
    deaf: () => press(all('[role="switch"]', panels() || document.createElement('i'))[1]),
    leave: () => { const p = panels(), some = p ? all('[class*="voiceButtonsContainer"] button', p) : []; return press(some[some.length - 1]); },
    call: () => press(one('[class*="rtcConnection"] a[href^="/channels/"]', panels() || document.createElement('i'))),
    watch: (_, name) => { const at = one('[class*="callContainer"]'); if (!at) return false; const some = all('[class*="tile_"], [class*="tileWrapper"]', at).filter(t => cls(t, 'liveIndicator') || cls(t, 'streamPreview')), t = some.find(x => words(x).includes(name)) || some[0]; return !!t && press(one('button', one('[class*="streamPreview"]', t) || document.createElement('i')) || one('[class*="focusTarget"]', t) || t); },
    write: () => { const b = box(); if (!b) return false; b.focus(); return document.activeElement === b || b.contains(document.activeElement); },
    written: () => { const b = box(); return b ? words(b).replace(/\uFEFF/g, '').length > 0 && !one('[data-slate-placeholder], [class*="placeholder"]', b.closest('form') || b.parentElement) : false; },
    earlier: () => { const s = one('ol[data-list-id="chat-messages"]'), r = s && s.closest('[class*="scroller"]'); if (!r) return false; r.scrollTop = 0; return true; },
    more: (_, what) => { const e = what === 'dms' ? all('a[href^="/channels/@me/"]').pop() : all('[data-list-item-id^="channels___"]').pop(); if (!e) return false; e.scrollIntoView({ block: 'start' }); return true; },
    back: (_, what) => { const e = what === 'dms' ? one('a[href^="/channels/@me/"]') : one('[data-list-item-id^="channels___"]'); if (!e) return false; e.scrollIntoView({ block: 'end' }); return true; },
  };

  let soon = 0, before = '';
  const say = () => { soon = 0; let now; try { now = JSON.stringify(read()); } catch (e) { now = JSON.stringify({ wrong: String(e) }); } if (now !== before) { before = now; if (typeof playraxHeard === 'function') playraxHeard(now); } };
  const later = () => { if (!soon) soon = setTimeout(say, 160); };
  new MutationObserver(later).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'aria-checked', 'aria-label', 'aria-expanded', 'src', 'href'] });
  globalThis.playrax = { read, do: (what, ...with_) => !!does[what] && does[what](null, ...with_), again: () => { before = ''; say(); } };
  say();
})();
