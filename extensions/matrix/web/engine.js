// Matrix, out of sight: signing in, staying in touch with the server, and doing what Playrax asks for.
import { AutoDiscovery, ClientEvent, createClient, HttpApiEvent, IndexedDBStore, MatrixEventEvent, OAuth2, PendingEventOrdering, RoomEvent, SyncState } from "matrix-js-sdk";
import { logger } from "matrix-js-sdk/lib/logger.js";
import { here, say, Trouble, wrong } from "./talk.js";
import * as call from "./call.js";
import * as media from "./media.js";
import * as people from "./people.js";
import * as room from "./room.js";
import * as rooms from "./rooms.js";
import * as trust from "./trust.js";
import { written } from "./words.js";

logger.setLevel?.("warn");
const FRESH = 5 * 60000;                // what is older than this when it arrives is no news
let way = null;                         // a sign-in that is under way on a page of the server's

// ── signing in ──
async function look({ server }) {
    const typed = server.trim().replace(/\/+$/, ""), name = typed.startsWith("@") ? typed.slice(typed.indexOf(":") + 1) : typed;
    let at = /^https?:\/\//.test(name) ? name : "";
    if (!at) {
        const found = (await AutoDiscovery.findClientConfig(name))["m.homeserver"];
        at = found?.state === "SUCCESS" ? found.base_url : "";
        if (!at) at = await fetch(`https://${name}/_matrix/client/versions`).then((a) => a.ok && `https://${name}`, () => "");
    }
    if (!at) throw new Trouble("noserver");
    const client = createClient({ baseUrl: at });
    let flows = [];
    try {
        ({ flows } = await client.loginFlows());
    } catch (e) {
        if (!e?.httpStatus) throw new Trouble("noserver");
    }
    const oauth = await client.getAuthMetadata().catch(() => null);
    const sso = flows.find((f) => f.type === "m.login.sso" || f.type === "m.login.cas");
    return { at: at.replace(/\/+$/, ""), name: /^https?:/.test(name) ? new URL(name).host : name, password: !oauth && flows.some((f) => f.type === "m.login.password"), web: Boolean(oauth || sso), makes: Boolean(oauth?.prompt_values_supported?.includes("create")) };
}

async function enter({ at, user, password, device }) {
    const client = createClient({ baseUrl: at });
    const got = await client.loginRequest({ type: "m.login.password", identifier: { type: "m.id.user", user }, password, initial_device_display_name: device });
    return start({ at: got.well_known?.["m.homeserver"]?.base_url?.replace(/\/+$/, "") || at, user: got.user_id, device: got.device_id, access: got.access_token }, true);
}

async function web({ at, back, site, name, make }) {           // the address of the server's own page to sign in on
    const client = createClient({ baseUrl: at }), meta = await client.getAuthMetadata().catch(() => null);
    if (!meta) {
        way = { at };
        return client.getSsoLoginUrl(back);
    }
    const id = await OAuth2.registerClient(meta, { client_name: name, client_uri: site, redirect_uris: [back], application_type: "native" });
    const oauth = new OAuth2(meta, { clientId: id }), state = crypto.randomUUID();
    way = { at, oauth, id, state, back };
    return oauth.generateAuthorizationCodeGrantUrl(state, back, "query", make ? "create" : undefined);
}

async function returned({ code, state, token, device }) {
    const was = way;
    way = null;
    if (!was) throw new Trouble("late");
    if (token) {
        const got = await createClient({ baseUrl: was.at }).loginRequest({ type: "m.login.token", token, initial_device_display_name: device });
        return start({ at: was.at, user: got.user_id, device: got.device_id, access: got.access_token }, true);
    }
    if (!code || state !== was.state) throw new Trouble("late");
    const got = await was.oauth.completeAuthorizationCodeGrant(code, was.back);
    const who = await createClient({ baseUrl: was.at, accessToken: got.access_token }).whoami();
    return start({ at: was.at, user: who.user_id, device: who.device_id ?? was.oauth.context.deviceId, access: got.access_token, refresh: got.refresh_token, oauth: was.id }, true);
}

// ── being signed in ──
const key = (words) => Uint8Array.from(atob(words), (c) => c.charCodeAt(0));

async function start(session, fresh = false) {
    if (here.client) await stop();
    if (fresh) {
        session.store = `playrax-${crypto.randomUUID()}`;
        session.lock = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))));
        if (!(await say("session", { session }))) throw new Trouble("disk");       // nothing goes on before it is written down
    }
    say("how", { how: "starting", user: session.user });
    const store = new IndexedDBStore({ indexedDB, dbName: session.store });
    const client = createClient({
        baseUrl: session.at, userId: session.user, deviceId: session.device, accessToken: session.access, refreshToken: session.refresh, oauthClientId: session.oauth, store, timelineSupport: true, cryptoCallbacks: trust.callbacks, verificationMethods: ["m.sas.v1"], disableVoip: true, useAuthorizationHeader: true,
        onTokenRefresh: ({ accessToken, refreshToken }) => say("session", { session: Object.assign(session, { access: accessToken, refresh: refreshToken ?? session.refresh }) }),
    });
    await store.startup();               // what was there the last time. It has to know its client before
    Object.assign(here, { client, session, synced: false, first: true });
    client.on(HttpApiEvent.SessionLoggedOut, () => out("out"));
    await client.initRustCrypto({ storageKey: key(session.lock), cryptoDatabasePrefix: session.store });
    trust.begin(here.strict);
    for (const part of [rooms, room, trust]) part.listen(client);
    client.on(RoomEvent.Redaction, (event, it) => rings.get(it?.roomId)?.id === event.event.redacts && hush(it.roomId));
    client.on(ClientEvent.Sync, (state, before) => {
        if (state === SyncState.Prepared || state === SyncState.Syncing && !here.synced) {
            here.synced = true;
            rooms.all();
            trust.tell();
            myself();
            setTimeout(() => here.client === client && trust.keys(), 1500);
        }
        if (state !== before) say("how", { how: state === SyncState.Error || state === SyncState.Reconnecting ? "offline" : here.synced ? "on" : "starting", user: session.user });
    });
    client.on(RoomEvent.Timeline, (event, it, begin, _gone, about) => !begin && about?.liveEvent && news(event, it));
    client.on(ClientEvent.AccountData, (e) => e.getType() === "m.ignored_user_list" && rooms.all());
    client.on("User.displayName", (_e, user) => user.userId === session.user && myself());
    client.on("User.avatarUrl", (_e, user) => user.userId === session.user && myself());
    await client.startClient({ initialSyncLimit: 20, lazyLoadMembers: true, threadSupport: true, pendingEventOrdering: PendingEventOrdering.Detached });
    return { user: session.user };
}

async function myself() {
    const { client } = here, about = await client.getProfileInfo(client.getUserId()).catch(() => ({}));
    let manage = "";
    if (here.session.oauth) manage = (await client.getAuthMetadata().catch(() => null))?.account_management_uri ?? "";
    say("me", { me: { id: client.getUserId(), name: about.displayname ?? client.getUserId(), picture: about.avatar_url ?? "", server: client.getDomain(), device: client.getDeviceId(), manage, calls: await call.does.can().catch(() => false) } });
}

here.myself = myself;

// ── ringing ──
const DECLINE = "org.matrix.msc4310.rtc.decline";
const rings = new Map();                // the rooms that ring, and how each is watched

function watch(it, id, until) {
    unwatch(it.roomId);
    const began = Date.now(), me = here.client.getUserId();
    let was = rooms.calling(it).length > 0, last = "";
    const timer = setInterval(() => {
        const live = rooms.calling(it), now = live.join(" ");
        was ||= live.length > 0;
        if (now !== last) { last = now; rooms.touch(it.roomId); }                            // Playrax is told who is in it now
        if (live.includes(me) || !live.length && (was || Date.now() - began > 6000)) hush(it.roomId);     // answered elsewhere, or given up
        else if (Date.now() > until) unwatch(it.roomId);
    }, 800);
    rings.set(it.roomId, { id, timer });
}

function unwatch(room) {
    clearInterval(rings.get(room)?.timer);
    rings.delete(room);
}

function hush(room) {
    if (!rings.has(room)) return;
    unwatch(room);
    say("quiet", { room });
}

async function news(event, it) {         // something new, if somebody wants to be told
    const { client } = here;
    if (!here.synced || !it || Date.now() - event.getTs() > FRESH) return;
    if (event.getSender() === client.getUserId()) {          // their own: all that matters is that a call was turned down on another device
        if (!rings.has(it.roomId)) return;
        if (event.isEncrypted()) await client.decryptEventIfNeeded(event).catch(() => {});
        if (event.getType() === DECLINE) hush(it.roomId);
        return;
    }
    if (event.isEncrypted() || event.getType() === "m.room.encrypted") {
        await client.decryptEventIfNeeded(event).catch(() => {});
        if (event.getType() === "m.room.encrypted") return;
    }
    if (event.isRelation("m.replace")) return;
    if (event.getType() === "org.matrix.msc4075.rtc.notification") return ring(event, it);
    const does = client.getPushActionsForEvent(event);
    if (!does?.notify || it.getMyMembership() === "invite") return;
    const now = event.isRelation("m.annotation") ? null : written(event.getType(), event.getContent(), event.replyEventId);
    if (!now) return;
    say("news", { room: it.roomId, name: it.name, id: event.getId(), thread: event.threadRootId ?? "", who: event.sender?.name ?? event.getSender(), picture: event.sender?.getMxcAvatarUrl() ?? "", kind: now.kind, text: (now.text || now.file?.name || "").slice(0, 300), loud: Boolean(does.tweaks?.highlight), direct: Boolean(rooms.other(it)) });
}

function ring(event, it) {               // somebody calls, or has begun a call
    const about = event.getContent(), me = here.client.getUserId(), sent = Math.min(about.sender_ts ?? event.getTs(), event.getTs() + 20000), until = sent + Math.min(about.lifetime ?? 30000, 90000);
    const meant = about["m.mentions"]?.room === true || about["m.mentions"]?.user_ids?.includes(me);
    if (!meant || Date.now() > until || call.inCall() === it.roomId || rooms.loudness(it) === "none") return;
    const live = rooms.calling(it);
    if (live.includes(me)) return;       // on another device of theirs
    watch(it, event.getId(), until);
    say("ring", { room: it.roomId, name: it.name, id: event.getId(), who: event.sender?.name ?? event.getSender(), picture: event.sender?.getMxcAvatarUrl() ?? "", rings: about.notification_type === "ring", until, video: about["m.call.intent"] !== "audio" });
}

async function stop() {
    for (const room of [...rings.keys()]) unwatch(room);
    await call.does.leave().catch(() => {});
    here.client?.stopClient();
    here.client = null;
    here.synced = false;
    for (const part of [rooms, room, trust]) part.forget();
}

async function out(why = "") {           // everything that was kept here goes with it
    const { client, session } = here;
    if (!client) return;
    here.client = null;
    client.stopClient();
    if (!why) await client.logout(false).catch(() => {});
    await client.clearStores({ cryptoDatabasePrefix: session.store }).catch(() => {});
    here.synced = false;
    for (const part of [rooms, room, trust]) part.forget();
    await say("session", { session: null, why });
    say("how", { how: "none", why });
}

// ── what Playrax asks for ──
const DOES = {
    look, enter, web, returned, start: ({ session, strict }) => ((here.strict = strict), start(session)), out: () => out(), stop,
    refresh() {                          // somebody has the feeling that something is missing
        here.client.retryImmediately();
        rooms.all();
        myself();
    },
    picture: media.picture, file: media.file,
    ...Object.fromEntries(Object.entries({ room: room.does, people: people.does, trust: trust.does, call: call.does }).flatMap(([part, does]) => Object.entries(does).map(([name, run]) => [`${part}.${name}`, run]))),
};
const OPEN = new Set(["look", "enter", "web", "returned", "start", "out", "stop"]);

globalThis.playrax = {
    async ask(id, what, about) {
        try {
            if (!(what in DOES)) throw new Trouble("unknown", what);
            if (!OPEN.has(what) && !here.client) throw new Trouble("out");
            const extra = what === "call.join" ? { get: media.whole } : {};
            say("answer", { id, value: (await DOES[what]({ ...about, ...extra })) ?? null });
        } catch (e) {
            say("answer", { id, wrong: wrong(e) });
        }
    },
};
say("ready");
