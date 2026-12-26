// What was written in the rooms that are open. Each is a view of its own: a room, a thread in it, or a room around something older.
import { Direction, EventStatus, EventType, KnownMembership, MatrixEventEvent, RelationType, RoomEvent, RoomMemberEvent, RoomStateEvent, ThreadEvent, TimelineWindow } from "matrix-js-sdk";
import { CryptoEvent } from "matrix-js-sdk/lib/crypto-api/index.js";
import { here, say, soon, Trouble } from "./talk.js";
import { attach } from "./media.js";
import { calling, touch } from "./rooms.js";
import { written } from "./words.js";

const PAGE = 40, MOST = 600, FETCH = 100, AHEAD = 120;       // on the page at once, at most there, asked of the server at once, and kept ready above
const views = new Map();                // by the name Playrax has given each
const fetched = new Map();              // what is answered and is not on the page, by its id
const shields = new Map();              // how far each can be trusted, by its id
const STATES = new Set(["m.room.member", "m.room.name", "m.room.topic", "m.room.avatar", "m.room.create", "m.room.encryption", "m.room.tombstone", "m.room.pinned_events", "m.room.power_levels", "m.room.join_rules", "m.room.history_visibility"]);

here.find = async (roomId, id) => {
    const room = here.client.getRoom(roomId);
    const known = room?.findEventById(id) ?? fetched.get(id);
    if (known) return known;
    const event = here.client.getEventMapper()(await here.client.fetchRoomEvent(roomId, id));
    await here.client.decryptEventIfNeeded(event).catch(() => {});
    fetched.set(id, event);
    return event;
};

function happened(event) {               // something that was not written, but done: Playrax has the words for it
    const type = event.getType(), now = event.getContent(), was = event.getPrevContent(), about = { what: type.slice(7), whom: event.getStateKey() ?? "", name: "", more: "" };
    if (type === "m.room.member") {
        about.name = String(now.displayname ?? was.displayname ?? event.getStateKey() ?? "");
        about.more = String(now.reason ?? "").slice(0, 200);
        const self = event.getSender() === event.getStateKey(), [a, b] = [was.membership, now.membership];
        if (a === b) {
            if (b !== KnownMembership.Join) return null;
            if ((was.displayname ?? "") !== (now.displayname ?? "")) return { ...about, what: "renamed", name: String(now.displayname ?? ""), more: String(was.displayname ?? "") };
            if (was.avatar_url !== now.avatar_url) return { ...about, what: "face" };
            return null;
        }
        about.what = { invite: "invited", ban: "banned", knock: "knocked", join: "joined", leave: self ? (a === KnownMembership.Invite ? "declined" : "left") : a === KnownMembership.Ban ? "unbanned" : a === KnownMembership.Invite ? "uninvited" : "removed" }[b] ?? "";
        return about.what ? about : null;
    }
    const words = { "m.room.name": now.name, "m.room.topic": now.topic, "m.room.join_rules": now.join_rule, "m.room.history_visibility": now.history_visibility }[type];
    about.more = String(words ?? "").slice(0, 300);
    return about;
}

class View {
    constructor(name, room, thread) {
        Object.assign(this, { name, room, thread, said: new Map(), order: "", rest: "", window: null, busy: false });
        this.tell = soon(60, () => this.look());
    }

    get set() {
        return this.thread ? this.room.getThread(this.thread)?.timelineSet ?? null : this.room.getUnfilteredTimelineSet();
    }

    async load(at) {
        if (this.thread && !this.set) {                    // one nobody has answered in yet
            const root = await here.find(this.room.roomId, this.thread);
            if (!this.room.getThread(this.thread)) this.room.createThread(this.thread, root, [], true);
        }
        this.window = new TimelineWindow(here.client, this.set, { windowLimit: MOST });
        await this.window.load(at, PAGE);
        this.look();                                       // what there is already, while the rest is on its way
        if (this.count() < 30) await this.earlier();
        else this.ahead();
    }

    async earlier() {
        for (let i = 0, had = this.count(); i < 12 && this.window.canPaginate(Direction.Backward); i++) {
            if (!this.above()) await this.fetch();
            if (!(await this.window.paginate(Direction.Backward, PAGE)) || this.count() - had >= 20) break;       // what nobody sees does not count
        }
        this.look();
        this.ahead();
    }

    above() {                            // how many are here already, over the first on the page
        const at = this.window.getTimelineIndex(Direction.Backward);
        return at ? Math.max(0, at.index - at.minIndex()) : 0;
    }

    fetch() {
        const at = this.window.getTimelineIndex(Direction.Backward)?.timeline;
        return at?.getPaginationToken(Direction.Backward) ? here.client.paginateEventTimeline(at, { backwards: true, limit: FETCH }) : Promise.resolve(false);
    }

    async ahead() {                      // what comes next is fetched before somebody has scrolled there
        if (this.busy) return;
        this.busy = true;
        try {
            for (let i = 0; i < 3 && views.get(this.name) === this && this.above() < AHEAD; i++) if (!(await this.fetch())) break;
        } catch { /* it is asked for again by whoever scrolls */ } finally {
            this.busy = false;
        }
    }

    async later() {
        if (this.window.canPaginate(Direction.Forward)) await this.window.paginate(Direction.Forward, PAGE);
        this.look();
    }

    count() {
        return this.window.getEvents().filter((e) => this.shown(e)).length;
    }

    shown(event) {
        if (event.isRelation(RelationType.Replace) || event.isRelation(RelationType.Annotation)) return false;
        if (event.isRedacted()) return !event.isState() && [EventType.RoomMessage, EventType.RoomMessageEncrypted, EventType.Sticker].includes(event.getType());
        const type = event.getType();
        if (event.isState()) return STATES.has(type) && happened(event) !== null;
        if (event.isDecryptionFailure() || event.isBeingDecrypted() || type === EventType.RoomMessageEncrypted) return true;
        return type === EventType.RTCNotification || type === EventType.CallInvite || written(type, event.getContent(), null) !== null;
    }

    likes(id) {
        const some = this.set?.relations.getChildEventsForEvent(id, RelationType.Annotation, EventType.Reaction)?.getSortedAnnotationsByKey() ?? [], me = here.client.getUserId();
        return some.map(([key, events]) => {
            const good = [...events].filter((e) => !e.isRedacted());
            return { key: String(key).slice(0, 60), who: good.map((e) => e.sender?.name ?? e.getSender()).slice(0, 30), count: good.length, mine: good.find((e) => e.getSender() === me)?.getId() ?? "" };
        }).filter((l) => l.count);
    }

    poll(event, about) {
        const poll = this.room.polls.get(event.getId()), votes = new Map();
        if (poll && !poll.asked) {
            poll.asked = true;
            poll.getResponses().then(() => this.tell(), () => {});
            for (const what of ["Poll.Responses", "Poll.End"]) poll.on(what, () => this.tell());
        }
        for (const e of poll?.asked ? poll.responses?.getRelations() ?? [] : []) {
            const had = votes.get(e.getSender());
            const c = e.getContent(), said = c["m.selections"] ?? c["org.matrix.msc3381.poll.response"]?.answers ?? c["m.poll.response"]?.answers;
            if (Array.isArray(said) && (!had || had.time < e.getTs())) votes.set(e.getSender(), { time: e.getTs(), said: said.slice(0, about.most) });
        }
        const me = here.client.getUserId();
        return { ...about, over: Boolean(poll?.isEnded), voted: votes.size, mine: votes.get(me)?.said ?? [], answers: about.answers.map((a) => ({ ...a, count: [...votes.values()].filter((v) => v.said.includes(a.id)).length })) };
    }

    shield(event) {                      // what is known about how safe it was on its way, and by whom it is
        const id = event.getId();
        if (!this.room.hasEncryptionStateEvent() || event.isState() || event.isRedacted() || event.status || event.getSender() === here.client.getUserId()) return "";
        if (!event.isEncrypted()) return event.getTs() > (this.room.getLiveTimeline().getState("f")?.getStateEvents("m.room.encryption", "")?.getTs() ?? 0) ? "open" : "";
        if (event.isDecryptionFailure()) return "";
        if (!shields.has(id)) {
            shields.set(id, "");
            here.client.getCrypto()?.getEncryptionInfoForEvent(event).then((info) => {
                const now = !info || !info.shieldColour ? "" : `${info.shieldColour === 2 ? "red" : "grey"}:${info.shieldReason ?? 0}`;
                if (now) shields.set(id, now), this.tell();
            }, () => {});
        }
        return shields.get(id);
    }

    describe(event) {
        const id = event.getId(), me = here.client.getUserId(), type = event.getType(), sender = event.sender ?? this.room.getMember(event.getSender());
        const out = { id, who: event.getSender(), name: sender?.name ?? event.getSender(), picture: sender?.getMxcAvatarUrl() ?? "", time: event.getTs(), mine: event.getSender() === me, kind: "", text: "", html: "" };
        if (event.isRedacted()) return { ...out, kind: "deleted", by: event.getRedactionEvent()?.sender ?? "" };
        if (event.isState()) return { ...out, kind: "event", about: happened(event) };
        if (event.status) out.status = event.status === EventStatus.NOT_SENT ? "failed" : event.status === EventStatus.SENT ? "" : "sending";
        if (event.isDecryptionFailure()) return { ...out, kind: "locked", why: event.decryptionFailureReason ?? "" };
        if (event.isBeingDecrypted() || type === EventType.RoomMessageEncrypted) return { ...out, kind: "locked", why: "soon" };
        if (type === EventType.RTCNotification) return { ...out, kind: "call", about: { ring: event.getContent().notification_type === "ring", on: calling(this.room).length > 0 } };
        if (type === EventType.CallInvite) return { ...out, kind: "call", about: { old: true } };
        const answers = event.replyEventId && !(this.thread && event.getRelation()?.is_falling_back) ? event.replyEventId : "";
        Object.assign(out, written(type, event.getContent(), answers));
        if (out.poll) out.poll = this.poll(event, out.poll);
        if (event.replacingEvent()) out.edited = true;
        if (answers) out.answers = this.answered(answers);
        const likes = this.likes(id), shield = this.shield(event), thread = this.thread ? null : event.getThread();
        if (likes.length) out.likes = likes;
        if (shield) out.shield = shield;
        if (thread?.length && (thread.id === id || thread.rootEvent?.getId() === id)) {
            const last = thread.replyToEvent;
            out.thread = { count: thread.length, name: last?.sender?.name ?? "", text: (last && written(last.getType(), last.getContent(), last.replyEventId)?.text || "").slice(0, 120), unread: this.room.getThreadUnreadNotificationCount(thread.id) };
        }
        if (this.pinned.includes(id)) out.pinned = true;
        const deletes = this.room.getLiveTimeline().getState("f");
        if (out.mine ? deletes?.maySendRedactionForEvent(event, me) : deletes?.hasSufficientPowerLevelFor("redact", this.room.getMember(me)?.powerLevel ?? 0)) out.deletes = true;
        return out;
    }

    answered(id) {
        const event = this.room.findEventById(id) ?? fetched.get(id);
        if (!event) {
            fetched.set(id, null);
            here.find(this.room.roomId, id).then(() => this.tell(), () => {});
            return { id, name: "", text: "" };
        }
        const now = event.isRedacted() || event.isDecryptionFailure() ? null : written(event.getType(), event.getContent(), event.replyEventId);
        return { id, who: event.getSender(), name: event.sender?.name ?? this.room.getMember(event.getSender())?.name ?? event.getSender(), text: (now?.text || now?.file?.name || "").slice(0, 240), kind: now?.kind ?? "deleted" };
    }

    look() {
        if (!this.window || views.get(this.name) !== this) return;
        const live = !this.window.canPaginate(Direction.Forward), me = here.client.getUserId();
        this.pinned = this.room.getLiveTimeline().getState("f")?.getStateEvents("m.room.pinned_events", "")?.getContent()?.pinned ?? [];
        const waiting = live ? this.room.getPendingEvents().filter((e) => (e.threadRootId ?? "") === (this.thread ?? "") || (this.thread ? false : e.threadRootId === e.getId())) : [];
        const events = [...this.window.getEvents(), ...waiting].filter((e, i, some) => this.shown(e) && some.findIndex((o) => o.getId() === e.getId()) === i);
        const changed = [], order = [];
        for (const event of events) {
            const now = this.describe(event), words = JSON.stringify(now);
            order.push(now.id);
            if (this.said.get(now.id) !== words) this.said.set(now.id, words), changed.push(now);
        }
        const own = live && !this.thread ? this.room.getEventReadUpTo(me, true) : null;
        const seen = {};
        if (!this.thread) for (const member of this.room.getJoinedMemberCount() <= 60 ? this.room.getJoinedMembers() : []) {
            const at = member.userId === me ? null : this.room.getEventReadUpTo(member.userId);
            if (at) (seen[at] ??= []).push({ id: member.userId, name: member.name, picture: member.getMxcAvatarUrl() ?? "" });
        }
        const rest = { more: this.window.canPaginate(Direction.Backward), live, seen, own, typing: this.room.getJoinedMembers().filter((m) => m.typing && m.userId !== me).map((m) => m.name), pinned: this.pinned };
        const line = JSON.stringify(order), other = JSON.stringify(rest);
        if (!changed.length && line === this.order && other === this.rest) return;
        [this.order, this.rest] = [line, other];
        say("view", { view: this.name, room: this.room.roomId, thread: this.thread ?? "", order, changed, ...rest });
    }
}

const each = (room, run) => {
    for (const view of views.values()) if (view.room.roomId === (room?.roomId ?? room)) run(view);
};

export function listen(client) {
    client.on(RoomEvent.Timeline, (event, room, start, _removed, data) => {
        if (start || !data?.liveEvent) return each(room, (v) => v.tell());
        const by = room?.getMember(event.getSender());
        if (by?.typing) by.typing = false;                   // it has been written, whatever the server still thinks
        each(room, (view) => {
            if (view.window && data.timeline.getTimelineSet() === view.set) view.window.paginate(Direction.Forward, 1, false).then(() => view.tell(), () => {});
            else view.tell();
        });
    });
    client.on(RoomEvent.TimelineReset, (room, set) => each(room, (view) => view.window && set === view.set && view.load().catch(() => {})));
    for (const what of [RoomEvent.LocalEchoUpdated, RoomEvent.Redaction]) client.on(what, (_e, room) => each(room, (v) => v.tell()));
    client.on(RoomEvent.Receipt, (_e, room) => each(room, (v) => v.tell()));
    for (const what of [MatrixEventEvent.Decrypted, MatrixEventEvent.Replaced, MatrixEventEvent.RelationsCreated]) client.on(what, (e) => each(e.getRoomId?.(), (v) => v.tell()));
    client.on(RoomMemberEvent.Typing, (_e, member) => each(member.roomId, (v) => v.tell()));
    client.on(RoomStateEvent.Events, (e) => each(e.getRoomId(), (v) => v.tell()));
    for (const what of [ThreadEvent.New, ThreadEvent.Update, ThreadEvent.NewReply]) client.on(what, (thread) => each(thread.room ?? thread.roomId, (v) => v.tell()));
    for (const what of [CryptoEvent.UserTrustStatusChanged, CryptoEvent.KeysChanged, CryptoEvent.DevicesUpdated]) client.on(what, () => {
        shields.clear();
        for (const view of views.values()) view.tell();
    });
}

export function forget() {
    views.clear();
    fetched.clear();
    shields.clear();
}

const need = (id) => {
    const room = here.client.getRoom(id);
    if (!room) throw new Trouble("nowhere");
    return room;
};
const looked = (name) => {
    const view = views.get(name);
    if (!view?.window) throw new Trouble("nowhere");
    return view;
};
const inThread = (thread, id) => (thread ? { rel_type: "m.thread", event_id: thread, is_falling_back: !id, "m.in_reply_to": { event_id: id || thread } } : id ? { "m.in_reply_to": { event_id: id } } : null);

export const does = {
    async open({ view, room, thread, at }) {
        const it = new View(view, need(room), thread || null);
        views.set(view, it);
        it.room.loadMembersIfNeeded().then(() => it.tell(), () => {});
        here.client.getCrypto()?.prepareToEncrypt(it.room);
        await it.load(at || undefined);
    },
    shut: ({ view }) => void views.delete(view),
    earlier: ({ view }) => looked(view).earlier(),
    later: ({ view }) => looked(view).later(),

    async write({ room, thread, text, formatted, kind, answers, edits, people, everybody }) {
        const { client } = here;
        need(room);
        const content = { msgtype: { emote: "m.emote", notice: "m.notice" }[kind] ?? "m.text", body: text, ...(formatted ? { format: "org.matrix.custom.html", formatted_body: formatted } : {}), "m.mentions": { ...(people?.length ? { user_ids: people } : {}), ...(everybody ? { room: true } : {}) } };
        if (edits) {
            const { "m.mentions": mentions, ...anew } = content;
            await client.sendEvent(room, EventType.RoomMessage, { ...anew, body: `* ${text}`, ...(formatted ? { formatted_body: `* ${formatted}` } : {}), "m.mentions": {}, "m.new_content": { ...anew, "m.mentions": mentions }, "m.relates_to": { rel_type: "m.replace", event_id: edits } });
            return;
        }
        const relates = inThread(thread, answers);
        if (answers) {                                       // whoever is answered is told
            const who = (await here.find(room, answers).catch(() => null))?.getSender();
            if (who && who !== client.getUserId() && !(people ?? []).includes(who)) content["m.mentions"].user_ids = [...(people ?? []), who];
        }
        await client.sendEvent(room, thread || null, EventType.RoomMessage, { ...content, ...(relates ? { "m.relates_to": relates } : {}) });
    },
    async attach({ room, thread, answers, ...about }) {
        const content = await attach(about, need(room).hasEncryptionStateEvent()), relates = inThread(thread, answers);
        await here.client.sendEvent(room, thread || null, EventType.RoomMessage, { ...content, ...(relates ? { "m.relates_to": relates } : {}) });
    },
    async like({ room, id, key, mine }) {
        if (mine) await here.client.redactEvent(room, mine);
        else await here.client.sendEvent(room, EventType.Reaction, { "m.relates_to": { rel_type: "m.annotation", event_id: id, key } });
    },
    async forward({ room, id, to }) {        // as it is, with its file, and without what it answered
        const { "m.relates_to": _relates, "m.mentions": _mentions, "m.new_content": anew, ...content } = structuredClone((await here.find(room, id)).getContent());
        await here.client.sendEvent(to, EventType.RoomMessage, { ...content, ...(anew ?? {}), "m.mentions": {} });
    },
    remove: ({ room, id, reason }) => here.client.redactEvent(room, id, undefined, reason ? { reason } : undefined),
    async again({ room, id }) {
        const event = need(room).getPendingEvents().find((e) => e.getId() === id);
        if (event) await here.client.resendEvent(event, need(room));
    },
    drop({ room, id }) {
        const event = need(room).getPendingEvents().find((e) => e.getId() === id);
        if (event) here.client.cancelPendingEvent(event);
    },
    async vote({ room, id, answers }) {
        await here.client.sendEvent(room, "org.matrix.msc3381.poll.response", { "m.relates_to": { rel_type: "m.reference", event_id: id }, "org.matrix.msc3381.poll.response": { answers } });
    },
    async ask({ room, thread, asks, answers, most, secret }) {
        const some = answers.map((words, i) => ({ id: `${i}-${crypto.randomUUID().slice(0, 8)}`, "org.matrix.msc1767.text": words }));
        const about = { question: { "org.matrix.msc1767.text": asks, body: asks, msgtype: "m.text" }, kind: `org.matrix.msc3381.poll.${secret ? "undisclosed" : "disclosed"}`, max_selections: most, answers: some }, relates = inThread(thread, "");
        await here.client.sendEvent(room, thread || null, "org.matrix.msc3381.poll.start", { "org.matrix.msc3381.poll.start": about, "org.matrix.msc1767.text": `${asks}\n${answers.map((a, i) => `${i + 1}. ${a}`).join("\n")}`, ...(relates ? { "m.relates_to": relates } : {}) });
    },
    close_poll: ({ room, id }) => here.client.sendEvent(room, "org.matrix.msc3381.poll.end", { "m.relates_to": { rel_type: "m.reference", event_id: id }, "org.matrix.msc3381.poll.end": {}, "org.matrix.msc1767.text": "The poll has ended." }),
    async pin({ room, id, on }) {
        const state = need(room).getLiveTimeline().getState("f")?.getStateEvents("m.room.pinned_events", "")?.getContent()?.pinned ?? [];
        await here.client.sendStateEvent(room, "m.room.pinned_events", { pinned: on ? [...state.filter((o) => o !== id), id] : state.filter((o) => o !== id) }, "");
    },
    async pins({ room }) {
        const view = Object.assign(new View("", need(room), null), { pinned: [] });
        const ids = view.room.getLiveTimeline().getState("f")?.getStateEvents("m.room.pinned_events", "")?.getContent()?.pinned ?? [];
        const some = await Promise.all(ids.slice(-50).reverse().map((id) => here.find(room, id).catch(() => null)));
        return some.filter((e) => e && !e.isRedacted()).map((e) => view.describe(e));
    },
    async threads({ room }) {
        const it = need(room);
        await it.createThreadsTimelineSets().catch(() => null);
        await it.fetchRoomThreads().catch(() => {});
        const view = Object.assign(new View("", it, null), { pinned: [] });
        return it.getThreads().filter((t) => t.rootEvent && t.length).sort((a, b) => (b.replyToEvent?.getTs() ?? 0) - (a.replyToEvent?.getTs() ?? 0)).slice(0, 100).map((t) => view.describe(t.rootEvent));
    },
    typing: ({ room, on }) => here.client.sendTyping(room, on, 20000).catch(() => {}),
    async seen({ room, thread, quietly }) {
        const it = need(room), kind = quietly ? "m.read.private" : "m.read";
        const last = thread ? it.getThread(thread)?.replyToEvent : it.getLiveTimeline().getEvents().findLast((e) => !e.status);
        if (!last || last.status) return;
        if (thread) await here.client.sendReadReceipt(last, kind);
        else {
            await here.client.setRoomReadMarkers(room, last.getId(), quietly ? undefined : last, quietly ? last : undefined);
            for (const t of it.getThreads()) if (it.getThreadUnreadNotificationCount(t.id) && t.replyToEvent) await here.client.sendReadReceipt(t.replyToEvent, kind).catch(() => {});
            for (const type of ["m.marked_unread", "com.famedly.marked_unread"]) if (it.getAccountData(type)?.getContent()?.unread) await here.client.setRoomAccountData(room, type, { unread: false });
        }
        touch(room);
    },
    async search({ room, words }) {                          // the server cannot read what is encrypted, so what is here is looked through
        const it = need(room), view = Object.assign(new View("", it, null), { pinned: [] }), wanted = words.toLowerCase();
        if (!it.hasEncryptionStateEvent()) {
            const found = await here.client.searchRoomEvents({ term: words, filter: { rooms: [room], limit: 40 } });
            return found.results.map((r) => view.describe(r.context.getEvent()));
        }
        const window = new TimelineWindow(here.client, it.getUnfilteredTimelineSet(), { windowLimit: 5000 });
        await window.load(undefined, 100);
        const end = Date.now() + 20000;
        while (window.getEvents().length < 4000 && Date.now() < end && window.canPaginate(Direction.Backward) && await window.paginate(Direction.Backward, 100));
        await Promise.all(window.getEvents().map((e) => here.client.decryptEventIfNeeded(e).catch(() => {})));
        return window.getEvents().filter((e) => view.shown(e) && !e.isState() && !e.isRedacted() && !e.isDecryptionFailure() && JSON.stringify([e.getContent().body, e.getContent().filename]).toLowerCase().includes(wanted)).slice(-60).reverse().map((e) => view.describe(e));
    },
    async source({ room, id }) {
        const event = await here.find(room, id);
        return JSON.stringify(event.getEffectiveEvent(), null, 2);
    },
};
