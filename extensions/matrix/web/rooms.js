// The rooms there are, each as Playrax shows it in a list. Only what has changed is said again.
import { ClientEvent, KnownMembership, NotificationCountType, RoomEvent, RoomMemberEvent, RoomStateEvent, MatrixEventEvent, UserEvent, EventType, PushRuleKind } from "matrix-js-sdk";
import { MatrixRTCSessionManagerEvents } from "matrix-js-sdk/lib/matrixrtc/index.js";
import { here, say, soon } from "./talk.js";
import { written } from "./words.js";

const said = new Map();                 // what was said of each, as it was said
const news = new Set();                 // those that have to be looked at again
const SPACE_CHILD = "m.space.child", MARKED = "m.marked_unread", MARKED_BEFORE = "com.famedly.marked_unread";

export const joined = (room) => room.getMyMembership() === KnownMembership.Join;

export function directs() {
    const out = new Map();
    for (const [who, rooms] of Object.entries(here.client.getAccountData(EventType.Direct)?.getContent() ?? {})) if (Array.isArray(rooms)) for (const id of rooms) out.set(id, who);
    return out;
}

// Whom a room is with, if it is a chat with one person.
export function other(room, known = directs()) {
    return known.get(room.roomId) ?? room.getDMInviter() ?? "";
}

// How loud a room is: "all", "mentions", "none", or "" for what is usual.
export function loudness(room) {
    const rules = here.client.pushRules?.global;
    const quiet = rules?.override?.find((r) => r.enabled !== false && r.rule_id === room.roomId && r.conditions?.some((c) => c.kind === "event_match" && c.key === "room_id" && c.pattern === room.roomId));
    if (quiet && !quiet.actions.includes("notify")) return "none";
    const own = here.client.getRoomPushRule("global", room.roomId);
    return own && own.enabled !== false ? (own.actions.includes("notify") ? "all" : "mentions") : "";
}

export async function loud(room, how) {
    const { client } = here, id = room.roomId;
    const drop = (kind) => client.deletePushRule("global", kind, id).catch((e) => { if (e?.httpStatus !== 404) throw e; });
    await drop(PushRuleKind.Override);
    await drop(PushRuleKind.RoomSpecific);
    if (how === "none") await client.addPushRule("global", PushRuleKind.Override, id, { conditions: [{ kind: "event_match", key: "room_id", pattern: id }], actions: [] });
    else if (how) await client.addPushRule("global", PushRuleKind.RoomSpecific, id, { actions: how === "all" ? ["notify", { set_tweak: "sound", value: "default" }] : [] });
    client.setPushRules(await client.getPushRules());
    touch(id);
}

// The last thing in it that somebody said.
function latest(room) {
    let best = null;
    const threads = room.getThreads().map((t) => t.replyToEvent).filter(Boolean);
    for (const some of [threads, room.getLiveTimeline().getEvents()]) {
        for (let i = some.length - 1; i >= 0; i--) {
            const event = some[i];
            if (event.isRedacted() || event.isRelation("m.replace") || event.isState()) continue;
            const now = event.isDecryptionFailure() || event.isEncrypted() && !event.getClearContent() ? { kind: "hidden", text: "" } : written(event.getType(), event.getContent(), event.replyEventId);
            if (!now) continue;
            if (!best || event.getTs() > best.time) best = { time: event.getTs(), who: event.getSender(), name: event.sender?.name ?? event.getSender(), kind: now.kind, text: (now.text || now.file?.name || "").slice(0, 200) };
            break;
        }
    }
    return best;
}

export function calling(room) {
    const session = here.client.matrixRTC.getActiveRoomSession(room);
    return [...new Set((session?.memberships ?? []).filter((m) => !m.isExpired()).map((m) => m.userId))];
}

function marked(room) {
    return [MARKED, MARKED_BEFORE].some((type) => room.getAccountData(type)?.getContent()?.unread === true);
}

function describe(room, known) {
    const { client } = here, me = client.getUserId(), mine = room.getMyMembership(), state = room.getLiveTimeline().getState("f");
    if (mine !== KnownMembership.Join && mine !== KnownMembership.Invite && mine !== KnownMembership.Knock) return null;
    const next = state?.getStateEvents("m.room.tombstone", "")?.getContent()?.replacement_room;
    if (next && client.getRoom(next)?.getMyMembership() === KnownMembership.Join) return null;           // it goes on somewhere else, and they are there
    const with_ = room.isSpaceRoom() ? "" : other(room, known), them = with_ ? client.getUser(with_) : null, tags = room.tags ?? {};
    const inviter = mine === KnownMembership.Invite ? room.getMember(me)?.events.member?.getSender() ?? "" : "";
    const unread = room.getUnreadNotificationCount(NotificationCountType.Total), last = latest(room);
    return {
        id: room.roomId, name: room.name, topic: String(state?.getStateEvents("m.room.topic", "")?.getContent()?.topic ?? "").slice(0, 600), picture: room.getMxcAvatarUrl() ?? (with_ ? room.getAvatarFallbackMember()?.getMxcAvatarUrl() ?? null : null) ?? "",
        kind: room.isSpaceRoom() ? "space" : with_ ? "person" : "group", with: with_, there: mine, by: inviter, byName: inviter ? room.getMember(inviter)?.name ?? inviter : "",
        unread, mentions: room.getUnreadNotificationCount(NotificationCountType.Highlight), marked: marked(room), loud: loudness(room), first: "m.favourite" in tags, low: "m.lowpriority" in tags, hidden: room.hasEncryptionStateEvent(),
        people: room.getJoinedMemberCount(), alias: room.getCanonicalAlias() ?? "", last, time: last?.time ?? Math.max(0, room.getLastActiveTimestamp()), calling: calling(room),
        state: them?.presence ?? "", note: them?.presenceStatusMsg ?? "", inside: room.isSpaceRoom() ? (state?.getStateEvents(SPACE_CHILD) ?? []).filter((e) => Array.isArray(e.getContent().via)).map((e) => e.getStateKey()) : [],
        writes: mine === KnownMembership.Join && room.maySendMessage(), next: next ?? "",
    };
}

const tell = soon(180, () => {
    if (!here.client || !here.synced) return;
    const known = directs(), changed = [], gone = [];
    for (const id of news) {
        const room = here.client.getRoom(id);
        const now = room ? describe(room, known) : null;
        if (!now) {
            if (said.delete(id)) gone.push(id);
            continue;
        }
        const words = JSON.stringify(now);
        if (said.get(id) !== words) {
            said.set(id, words);
            changed.push(now);
        }
    }
    news.clear();
    if (changed.length || gone.length || here.first) say("rooms", { changed, gone, whole: Boolean(here.first) });
    here.first = false;
});

export function touch(id) {
    if (id) news.add(id);
    tell();
}

// Everything, from the beginning. What was said before is forgotten first: Playrax takes this for all there is, and
// a list of only what had changed since the last time was every other chat gone.
export function all() {
    said.clear();
    for (const room of here.client.getRooms()) news.add(room.roomId);
    here.first = true;
    tell();
}

export function listen(client) {
    const of = (room) => touch(room?.roomId ?? (typeof room === "string" ? room : ""));
    for (const event of [RoomEvent.Name, RoomEvent.Tags, RoomEvent.AccountData, RoomEvent.MyMembership, RoomEvent.UnreadNotifications, RoomEvent.Summary]) client.on(event, (a, b) => of(a?.roomId ? a : b?.roomId ? b : a));
    client.on(RoomEvent.Receipt, (_e, room) => of(room));
    client.on(RoomEvent.Timeline, (_e, room, start) => !start && of(room));
    client.on(RoomEvent.Redaction, (_e, room) => of(room));
    client.on(RoomStateEvent.Events, (e) => touch(e.getRoomId()));
    client.on(RoomMemberEvent.Membership, (_e, member) => touch(member.roomId));
    client.on(MatrixEventEvent.Decrypted, (e) => touch(e.getRoomId()));
    client.on(ClientEvent.Room, of);
    client.on(ClientEvent.DeleteRoom, of);
    client.on(ClientEvent.AccountData, (e) => ["m.direct", "m.push_rules"].includes(e.getType()) && all_quietly());
    for (const event of [UserEvent.Presence, UserEvent.CurrentlyActive, UserEvent.LastPresenceTs]) client.on(event, (_e, user) => {
        for (const [id, who] of directs()) if (who === user?.userId) touch(id);
    });
    client.matrixRTC.on(MatrixRTCSessionManagerEvents.SessionStarted, touch);
    client.matrixRTC.on(MatrixRTCSessionManagerEvents.SessionEnded, touch);
}

function all_quietly() {
    for (const room of here.client.getRooms()) news.add(room.roomId);
    tell();
}

export function forget() {
    said.clear();
    news.clear();
}
