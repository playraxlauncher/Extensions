// Rooms, spaces and people: making, finding, joining and leaving them, who may do what, and the account itself.
import { EventType, KnownMembership } from "matrix-js-sdk";
import { here, Trouble } from "./talk.js";
import { face } from "./media.js";
import { all, loud, other, touch } from "./rooms.js";

const need = (id) => {
    const room = here.client.getRoom(id);
    if (!room) throw new Trouble("nowhere");
    return room;
};
const state = (room) => room.getLiveTimeline().getState("f");
const servers = (id) => [...new Set([id?.split(":").slice(1).join(":")].filter(Boolean))];

async function direct(id, who, on = true) {
    const { client } = here, now = structuredClone(client.getAccountData(EventType.Direct)?.getContent() ?? {});
    for (const some of Object.keys(now)) now[some] = (now[some] ?? []).filter((r) => r !== id);
    if (on && who) (now[who] ??= []).push(id);
    await client.setAccountData(EventType.Direct, now);
    touch(id);
}

const LEVELS = { talk: ["events_default", 0], events: ["state_default", 50], invite: ["invite", 0], remove: ["kick", 50], ban: ["ban", 50], redact: ["redact", 50], usual: ["users_default", 0] };

export const does = {
    async chat({ who }) {                // with one person: the one there is, or a new one, encrypted
        const { client } = here;
        for (const id of client.getAccountData(EventType.Direct)?.getContent()?.[who] ?? []) {
            const room = client.getRoom(id);
            if (room?.getMyMembership() === KnownMembership.Join && ["join", "invite"].includes(room.getMember(who)?.membership)) return id;
        }
        const { room_id } = await client.createRoom({ preset: "trusted_private_chat", visibility: "private", is_direct: true, invite: [who], initial_state: [{ type: "m.room.encryption", state_key: "", content: { algorithm: "m.megolm.v1.aes-sha2" } }] });
        await direct(room_id, who);
        return room_id;
    },
    async make({ name, topic, open, alias, hidden, space, people, inside, picture }) {
        const { client } = here, first = [];
        if (hidden && !space) first.push({ type: "m.room.encryption", state_key: "", content: { algorithm: "m.megolm.v1.aes-sha2" } });
        if (inside) {
            first.push({ type: "m.space.parent", state_key: inside, content: { canonical: true, via: [client.getDomain()] } });
            if (!open) first.push({ type: "m.room.join_rules", state_key: "", content: { join_rule: "restricted", allow: [{ type: "m.room_membership", room_id: inside }] } });
        }
        if (picture) first.push({ type: "m.room.avatar", state_key: "", content: { url: await face(picture.address, picture.type) } });
        // Everybody in a call says there that they are, so everybody has to be allowed to.
        const levels = space ? { events_default: 100 } : { events: { "org.matrix.msc3401.call.member": 0, "org.matrix.msc3401.call": 50 } };
        const { room_id } = await client.createRoom({ name, topic: topic || undefined, preset: open ? "public_chat" : "private_chat", visibility: "private", room_alias_name: open && alias ? alias : undefined, invite: people ?? [], initial_state: first, creation_content: space ? { type: "m.space" } : {}, power_level_content_override: levels });
        if (inside) await client.sendStateEvent(inside, "m.space.child", { via: [client.getDomain()], suggested: false }, room_id).catch(() => {});
        return room_id;
    },
    async join({ room, via }) {
        const { client } = here, known = client.getRoom(room), who = known ? other(known) : "";
        const found = await client.joinRoom(room, { viaServers: via?.length ? via : room.startsWith("!") ? servers(room) : undefined });
        if (who) await direct(found.roomId, who);
        return found.roomId;
    },
    knock: async ({ room, via, reason }) => (await here.client.knockRoom(room, { viaServers: via, reason })).room_id,
    async leave({ room }) {
        const was = here.client.getRoom(room)?.getMyMembership();
        await here.client.leave(room);
        if (was !== KnownMembership.Join) await here.client.forget(room).catch(() => {});
        touch(room);
    },
    async ignore({ who, on }) {
        const now = here.client.getIgnoredUsers();
        await here.client.setIgnoredUsers(on ? [...new Set([...now, who])] : now.filter((o) => o !== who));
    },
    ignored: () => here.client.getIgnoredUsers(),
    async tag({ room, first, low }) {
        for (const [tag, on] of [["m.favourite", first], ["m.lowpriority", low]]) if (on !== undefined) await (on ? here.client.setRoomTag(room, tag, { order: 0.5 }) : here.client.deleteRoomTag(room, tag));
        touch(room);
    },
    async mark({ room, on }) {
        await here.client.setRoomAccountData(room, "m.marked_unread", { unread: on });
        touch(room);
    },
    loud: ({ room, how }) => loud(need(room), how),
    direct: ({ room, who, on }) => direct(room, who, on),

    // ── who is in it, and what they may do ──
    async members({ room }) {
        const it = need(room);
        await it.loadMembersIfNeeded();
        const about = (m) => ({ id: m.userId, name: m.name, picture: m.getMxcAvatarUrl() ?? "", level: Number.isFinite(m.powerLevel) ? m.powerLevel : 100, there: m.membership, state: here.client.getUser(m.userId)?.presence ?? "", note: here.client.getUser(m.userId)?.presenceStatusMsg ?? "" });
        return it.getMembers().filter((m) => ["join", "invite", "ban", "knock"].includes(m.membership)).map(about).sort((a, b) => b.level - a.level || a.name.localeCompare(b.name)).slice(0, 3000);
    },
    may({ room }) {                      // what somebody themselves may do in it
        const it = need(room), now = state(it), me = here.client.getUserId(), mine = it.getMember(me)?.powerLevel ?? 0, can = (what) => now.hasSufficientPowerLevelFor(what, mine), says = (type) => now.maySendStateEvent(type, me);
        return { level: Number.isFinite(mine) ? mine : 100, invite: it.canInvite(me), remove: can("kick"), ban: can("ban"), redact: can("redact"), name: says("m.room.name"), topic: says("m.room.topic"), picture: says("m.room.avatar"), hide: says("m.room.encryption"), rules: says("m.room.join_rules"), history: says("m.room.history_visibility"),
            levels: says("m.room.power_levels"), pin: says("m.room.pinned_events"), inside: says("m.space.child"), call: says("org.matrix.msc3401.call.member"), everybody: now.mayTriggerNotifOfType("room", me), upgrade: says("m.room.tombstone") };
    },
    async details({ room }) {
        const it = need(room), now = state(it), said = (type) => now.getStateEvents(type, "")?.getContent() ?? {}, levels = said("m.room.power_levels");
        return { name: said("m.room.name").name ?? "", topic: said("m.room.topic").topic ?? "", rule: said("m.room.join_rules").join_rule ?? "invite", history: said("m.room.history_visibility").history_visibility ?? "shared", hidden: it.hasEncryptionStateEvent(), alias: it.getCanonicalAlias() ?? "", version: it.getVersion(), who: other(it),
            levels: Object.fromEntries(Object.entries(LEVELS).map(([k, [name, usual]]) => [k, levels[name] ?? usual])), call: levels.events?.["org.matrix.msc3401.call.member"] ?? levels.state_default ?? 50, may: does.may({ room }), listed: (await here.client.getRoomDirectoryVisibility(room).catch(() => ({}))).visibility === "public" };
    },
    invite: ({ room, who, reason }) => here.client.invite(room, who, reason ? { reason } : {}),
    remove: ({ room, who, reason }) => here.client.kick(room, who, reason || undefined),
    ban: ({ room, who, reason, on }) => (on ? here.client.ban(room, who, reason || undefined) : here.client.unban(room, who)),
    level: ({ room, who, level }) => here.client.setPowerLevel(room, who, level),
    async change({ room, name, topic, rule, history, hidden, picture, levels, call, listed }) {
        const { client } = here, it = need(room), send = (type, content) => client.sendStateEvent(room, type, content, "");
        if (name !== undefined) await client.setRoomName(room, name);
        if (topic !== undefined) await client.setRoomTopic(room, topic);
        if (rule !== undefined) await send("m.room.join_rules", { ...state(it).getStateEvents("m.room.join_rules", "")?.getContent(), join_rule: rule });
        if (history !== undefined) await send("m.room.history_visibility", { history_visibility: history });
        if (hidden && !it.hasEncryptionStateEvent()) await send("m.room.encryption", { algorithm: "m.megolm.v1.aes-sha2" });      // there is no way back from that
        if (picture !== undefined) await send("m.room.avatar", picture ? { url: await face(picture.address, picture.type) } : {});
        if (listed !== undefined) await client.setRoomDirectoryVisibility(room, listed ? "public" : "private");
        if (levels || call !== undefined) {
            const now = structuredClone(state(it).getStateEvents("m.room.power_levels", "")?.getContent() ?? {});
            for (const [k, v] of Object.entries(levels ?? {})) if (k in LEVELS) now[LEVELS[k][0]] = v;
            if (call !== undefined) now.events = { ...now.events, "org.matrix.msc3401.call.member": call };
            await send("m.room.power_levels", now);
        }
    },
    async upgrade({ room }) {
        const { version } = await need(room).getRecommendedVersion();
        return (await here.client.upgradeRoom(room, version)).replacement_room;
    },

    // ── finding ──
    async people({ words }) {
        const { client } = here, found = await client.searchUserDirectory({ term: words, limit: 20 }).catch(() => ({ results: [] }));
        const out = found.results.map((u) => ({ id: u.user_id, name: u.display_name ?? u.user_id, picture: u.avatar_url ?? "" }));
        if (/^@[^:\s]+:\S+$/.test(words) && !out.some((u) => u.id === words)) {
            const about = await client.getProfileInfo(words).catch(() => null);
            if (about) out.unshift({ id: words, name: about.displayname ?? words, picture: about.avatar_url ?? "" });
        }
        return out;
    },
    async directory({ words, server, since }) {
        const found = await here.client.publicRooms({ server: server || undefined, limit: 40, since: since || undefined, filter: { generic_search_term: words || undefined } });
        return { rooms: found.chunk.map((r) => ({ id: r.room_id, name: r.name ?? r.canonical_alias ?? r.room_id, topic: String(r.topic ?? "").slice(0, 300), picture: r.avatar_url ?? "", people: r.num_joined_members, alias: r.canonical_alias ?? "", rule: r.join_rule ?? "public", space: r.room_type === "m.space", there: here.client.getRoom(r.room_id)?.getMyMembership() === KnownMembership.Join, via: server ? [server] : [] })), next: found.next_batch ?? "" };
    },
    async inside({ room }) {             // what is in a space, also what somebody is not in themselves
        const { rooms } = await here.client.getRoomHierarchy(room, 80, 1);
        const via = new Map((rooms.find((r) => r.room_id === room)?.children_state ?? []).map((c) => [c.state_key, c.content?.via ?? []]));
        return rooms.filter((r) => r.room_id !== room).map((r) => ({ id: r.room_id, name: r.name ?? r.canonical_alias ?? r.room_id, topic: String(r.topic ?? "").slice(0, 300), picture: r.avatar_url ?? "", people: r.num_joined_members, alias: r.canonical_alias ?? "", rule: r.join_rule ?? "", space: r.room_type === "m.space", there: here.client.getRoom(r.room_id)?.getMyMembership() === KnownMembership.Join, via: via.get(r.room_id) ?? [] }));
    },
    put_inside: ({ space, room, on }) => here.client.sendStateEvent(space, "m.space.child", on ? { via: [here.client.getDomain()] } : {}, room),

    // ── the account ──
    async profile({ who }) {
        const { client } = here, about = await client.getProfileInfo(who).catch(() => ({})), user = client.getUser(who);
        return { id: who, name: about.displayname ?? user?.displayName ?? who, picture: about.avatar_url ?? "", state: user?.presence ?? "", note: user?.presenceStatusMsg ?? "", active: user?.lastActiveAgo ?? 0, ignored: client.isUserIgnored(who), rooms: client.getRooms().filter((r) => r.getMyMembership() === "join" && !r.isSpaceRoom() && r.getMember(who)?.membership === "join").map((r) => r.roomId).slice(0, 40) };
    },
    async myself({ name, picture, state, note }) {
        const { client } = here;
        if (name !== undefined) await client.setDisplayName(name);
        if (picture !== undefined) await client.setAvatarUrl(picture ? await face(picture.address, picture.type) : "");
        if (state !== undefined) {
            await client.setSyncPresence(state === "offline" ? "offline" : state === "unavailable" ? "unavailable" : "online");
            await client.setPresence({ presence: state, status_msg: note ?? "" }).catch(() => {});
        }
        await here.myself();
    },
    async peek_link({ url, time }) {
        const said = await here.client.getUrlPreview(url, time || Date.now());
        return { title: String(said["og:title"] ?? "").slice(0, 200), text: String(said["og:description"] ?? "").slice(0, 300), picture: said["og:image"]?.startsWith?.("mxc://") ? said["og:image"] : "", site: String(said["og:site_name"] ?? "").slice(0, 100) };
    },
    refresh: () => all(),
};
