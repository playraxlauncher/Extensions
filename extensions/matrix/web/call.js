// Calls: Element Call in a frame of this page. It is given what it asks for through this account, and never the account itself.
// In a room that is encrypted everybody's sound and picture are encrypted with a key of their own, which goes to the others' devices alone.
import { AutoDiscovery, ClientEvent, MatrixError, MatrixEventEvent, RoomStateEvent } from "matrix-js-sdk";
import { MatrixRTCSessionEvent } from "matrix-js-sdk/lib/matrixrtc/index.js";
import { RoomStickyEventsEvent } from "matrix-js-sdk/lib/models/room-sticky-events.js";
import { ClientWidgetApi, OpenIDRequestState, Widget, WidgetDriver } from "matrix-widget-api";
import { base, here, say, Trouble } from "./talk.js";
import { other, touch } from "./rooms.js";

const MUTE = "io.element.device_mute", FOCI = "org.matrix.msc4143.rtc_foci";
let on = null;                          // the call this device is in

// Where the server has what calls go through. Without that there are none.
export async function transports() {
    const { client } = here;
    try {
        const some = await client.getRTCTransports();
        if (some?.length) return some;
    } catch { /* it may still say so in the other place */ }
    const said = await AutoDiscovery.getRawClientConfig(client.getDomain()).catch(() => null);
    return Array.isArray(said?.[FOCI]) ? said[FOCI] : [];
}

class Driver extends WidgetDriver {
    constructor(room, mxc) {
        super();
        Object.assign(this, { room, mxc });
    }
    get id() { return this.room.roomId; }
    async validateCapabilities(wanted) { return new Set([...wanted].filter((c) => !c.includes("m.room.message"))); }
    getKnownRooms() { return [this.id]; }
    #here(room) { if (room && room !== this.id) throw new Error("only the room of the call"); return this.id; }
    async sendEvent(type, content, key = null, room = null) {
        const id = this.#here(room), { client } = here;
        const sent = key !== null ? await client.sendStateEvent(id, type, content, key) : type === "m.room.redaction" ? await client.redactEvent(id, content.redacts) : await client.sendEvent(id, type, content);
        return { roomId: id, eventId: sent.event_id };
    }
    async sendStickyEvent(long, type, content, room = null) {
        const id = this.#here(room);
        return { roomId: id, eventId: (await here.client._unstable_sendStickyEvent(id, long, null, type, content)).event_id };
    }
    async sendDelayedEvent(delay, type, content, key = null, room = null) {
        const id = this.#here(room), { client } = here;
        const sent = key !== null ? await client._unstable_sendDelayedStateEvent(id, { delay }, type, content, key) : await client._unstable_sendDelayedEvent(id, { delay }, null, type, content);
        return { roomId: id, delayId: sent.delay_id };
    }
    async sendDelayedStickyEvent(delay, long, type, content, room = null) {
        const id = this.#here(room);
        return { roomId: id, delayId: (await here.client._unstable_sendStickyDelayedEvent(id, long, { delay }, null, type, content)).delay_id };
    }
    async cancelScheduledDelayedEvent(id) { await here.client._unstable_cancelScheduledDelayedEvent(id); }
    async restartScheduledDelayedEvent(id) { await here.client._unstable_restartScheduledDelayedEvent(id); }
    async sendScheduledDelayedEvent(id) { await here.client._unstable_sendScheduledDelayedEvent(id); }
    async sendToDevice(type, encrypted, to) {
        const { client } = here;
        if (!encrypted) return client.queueToDevice({ eventType: type, batch: Object.entries(to).flatMap(([userId, some]) => Object.entries(some).map(([deviceId, payload]) => ({ userId, deviceId, payload }))) });
        const same = new Map();                           // most of them are given the same thing
        for (const [userId, some] of Object.entries(to)) for (const [deviceId, content] of Object.entries(some)) {
            const words = JSON.stringify(content);
            if (!same.has(words)) same.set(words, []);
            same.get(words).push({ userId, deviceId });
        }
        await Promise.all([...same].map(([words, devices]) => client.encryptAndSendToDevice(type, devices, JSON.parse(words))));
    }
    async readRoomTimeline(room, type, sort, key, limit, since) {
        const out = [], events = this.#here(room) && this.room.getLiveTimeline().getEvents();
        for (let i = events.length - 1; i >= 0 && !(limit > 0 && out.length >= limit); i--) {
            const e = events[i];
            if (since !== undefined && e.getId() === since) break;
            if (e.getType() !== type || e.isState() !== (key !== undefined) && key !== undefined || sort !== undefined && e.getContent().msgtype !== sort || key !== undefined && e.getStateKey() !== key) continue;
            out.push(e.getEffectiveEvent());
        }
        return out;
    }
    async readRoomState(room, type, key) {
        const state = this.#here(room) && this.room.getLiveTimeline().getState("f");
        const some = key === undefined ? state?.getStateEvents(type) ?? [] : [state?.getStateEvents(type, key)].filter(Boolean);
        return some.map((e) => e.getEffectiveEvent());
    }
    async readStickyEvents(room) { return this.#here(room) && [...this.room._unstable_getStickyEvents()].map((e) => e.getEffectiveEvent()); }
    async readRoomAccountData() { return []; }
    async readEventRelations(id, room, relation, type, from, to, limit, direction) {
        const found = await here.client.relations(this.#here(room), id, relation ?? null, type ?? null, { from, to, limit, dir: direction });
        return { chunk: found.events.map((e) => e.getEffectiveEvent()), nextBatch: found.nextBatch ?? undefined, prevBatch: found.prevBatch ?? undefined };
    }
    askOpenID(observer) { here.client.getOpenIdToken().then((token) => observer.update({ state: OpenIDRequestState.Allowed, token }), () => observer.update({ state: OpenIDRequestState.Blocked })); }
    async getMediaConfig() { return here.client.getMediaConfig(true); }
    async getRtcTransports() { return { rtc_transports: await transports() }; }
    async getRtcLivekitToken(about) { return here.client.getLivekitToken(about); }
    async delegateRtcLivekitDelayedLeave(about) { return here.client.delegateDelayedLeave(about); }
    async downloadFile(mxc) { return { file: await this.mxc(mxc) }; }
    processError(e) { return e instanceof MatrixError ? { matrix_api_error: e.asWidgetApiErrorData() } : undefined; }
}

const state = () => (on ? { room: on.room.roomId, name: on.room.name, there: on.there, mic: on.mic, camera: on.camera, hidden: on.room.hasEncryptionStateEvent(), video: on.video, people: people(on.room) } : { room: "" });
export const tell = () => say("call", { call: state() });

export function people(room) {
    const session = here.client.matrixRTC.getRoomSession(room), seen = new Map();
    for (const m of session.memberships) {
        if (m.isExpired()) continue;
        if (!seen.has(m.userId)) {
            const member = room.getMember(m.userId);
            seen.set(m.userId, { id: m.userId, name: member?.name ?? m.userId, picture: member?.getMxcAvatarUrl() ?? "", heard: [] });
        }
        seen.get(m.userId).heard.push(...new Set([m.rtcBackendIdentity, ...(m.backendIdentities ?? []), `${m.userId}:${m.deviceId}`].filter(Boolean)));      // what each of their devices is called where the sound comes from
    }
    return [...seen.values()];
}

async function join({ room: id, video, look, lang, fonts, get }) {
    if (on) {
        if (on.room.roomId === id) return;
        await leave();
    }
    const { client } = here, room = client.getRoom(id);
    if (!room) throw new Trouble("nowhere");
    if (!(await transports()).length) throw new Trouble("nocalls");
    const direct = Boolean(other(room)) && room.getInvitedAndJoinedMemberCount() <= 2, others = people(room).length > 0;
    const about = new URLSearchParams({
        widgetId: `playrax-${crypto.randomUUID()}`, parentUrl: location.origin, roomId: id, userId: client.getUserId(), deviceId: client.getDeviceId(), baseUrl: client.baseUrl, displayName: client.getUser(client.getUserId())?.displayName ?? "", lang: lang || "en", theme: look || "dark",
        intent: `${others ? "join_existing" : "start_call"}${direct ? "_dm" : ""}${video ? "" : "_voice"}`, skipLobby: "true", header: "none", background: "solid", confineToRoom: "true", allowIceFallback: "false", enableE2EE: String(room.hasEncryptionStateEvent()),
    });
    for (const font of fonts ?? []) about.append("font", font);
    const url = `${base}/call/index.html#?${about}`, frame = document.createElement("iframe");
    frame.allow = "microphone; camera; display-capture; autoplay; fullscreen; speaker-selection; hid; clipboard-write";
    const widget = new Widget({ id: about.get("widgetId"), creatorUserId: client.getUserId(), type: "m.custom", name: "Element Call", url, waitForIframeLoad: false, data: {} });
    document.body.append(frame);
    const api = new ClientWidgetApi(widget, frame, new Driver(room, get));
    const call = on = { room, frame, api, there: false, mic: true, camera: Boolean(video), video: Boolean(video), undo: [] };
    api.setViewedRoomId(id);
    const answer = (action, run) => api.on(`action:${action}`, (e) => {
        e.preventDefault();
        run(e.detail.data ?? {});
        api.transport.reply(e.detail, {});
    });
    answer("io.element.join", () => { call.there = true; tell(); });
    answer("im.vector.hangup", () => ended(call));
    answer("io.element.close", () => ended(call));
    answer("set_always_on_screen", () => {});
    answer(MUTE, (now) => { call.mic = now.audio_enabled ?? call.mic; call.camera = now.video_enabled ?? call.camera; tell(); });

    const listen = (from, what, run) => { from.on(what, run); call.undo.push(() => from.off(what, run)); };
    const fed = new Set();
    const feed = (e) => {
        if (e.getRoomId() !== id || e.isBeingDecrypted() || e.isDecryptionFailure() || e.getType() === "m.room.encrypted" || fed.has(e.getId())) return;
        fed.add(e.getId());
        api.feedEvent(e.getEffectiveEvent()).catch(() => {});
    };
    listen(client, ClientEvent.Event, (e) => client.decryptEventIfNeeded(e).then(() => feed(e), () => {}));
    listen(client, MatrixEventEvent.Decrypted, (e) => Date.now() - e.getTs() < 120000 && feed(e));
    listen(client, RoomStateEvent.Events, (e) => e.getRoomId() === id && api.feedStateUpdate(e.getEffectiveEvent()).catch(() => {}));
    listen(client, ClientEvent.ReceivedToDeviceMessage, ({ message, encryptionInfo }) => api.feedToDevice(message, encryptionInfo != null).catch(() => {}));
    listen(room, RoomStickyEventsEvent.Update, (added, updated) => [...added, ...updated.map((u) => u.current)].forEach(feed));
    listen(client.matrixRTC.getRoomSession(room), MatrixRTCSessionEvent.MembershipsChanged, tell);
    document.body.classList.add("call");
    frame.src = url;
    tell();
}

function ended(call) {
    if (on !== call) return;
    on = null;
    for (const undo of call.undo) undo();
    document.body.classList.remove("call");
    setTimeout(() => { call.api.stop(); call.frame.remove(); }, 400);       // it has an answer coming, and says goodbye
    touch(call.room.roomId);
    tell();
}

async function leave() {
    const call = on;
    if (!call) return;
    await Promise.race([call.api.transport.send("im.vector.hangup", {}).catch(() => {}), new Promise((go) => setTimeout(go, 3000))]);
    ended(call);
}

export const does = {
    join, leave,
    async set({ mic, camera }) {
        if (!on) return;
        const now = await on.api.transport.send(MUTE, { ...(mic === undefined ? {} : { audio_enabled: mic }), ...(camera === undefined ? {} : { video_enabled: camera }) });
        on.mic = now.audio_enabled ?? on.mic;
        on.camera = now.video_enabled ?? on.camera;
        tell();
    },
    look: ({ look }) => on?.api.updateTheme({ name: look }).catch(() => {}),
    decline: ({ room, id }) => here.client.sendRtcDecline(room, id),
    can: async () => (await transports()).length > 0,
};
export const inCall = () => on?.room.roomId ?? "";
